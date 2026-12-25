# Application mobile Kickas (Flutter) — guide de l'API

Ce document s'adresse à l'équipe qui développe l'application Android / iOS en Flutter.
L'application utilise **la même API que le site** (`/api/v1`) : seules les routes
« appareils » ci-dessous sont propres au mobile.

## 1. Client Dart généré depuis OpenAPI

La spécification est servie par l'API :

- JSON : `GET {API}/api/v1/openapi.json`
- Documentation interactive : `{API}/docs`

Générer le client (Dio) :

```bash
npx @openapitools/openapi-generator-cli generate \
  -i http://localhost:8000/api/v1/openapi.json \
  -g dart-dio -o packages/gocab_api \
  --additional-properties=pubName=gocab_api,nullableFields=true
```

Régénérez-le à chaque évolution de l'API (le dossier `packages/gocab_api` ne se modifie pas à la main).

Depuis un émulateur Android, l'API locale est sur `http://10.0.2.2:8000` ; depuis le simulateur iOS, `http://localhost:8000`.

## 2. Authentification

| Étape | Route | Corps |
|---|---|---|
| Connexion | `POST /auth/login` | formulaire `application/x-www-form-urlencoded` : `username`, `password` |
| Inscription client | `POST /auth/register` | JSON (voir OpenAPI) |
| Rafraîchir | `POST /auth/refresh` | `{"refresh_token": "…"}` |
| Déconnexion | `POST /auth/logout` | `{"refresh_token": "…"}` |
| Utilisateur courant | `GET /auth/me` | — |

- Le jeton d'accès dure **30 min**, le refresh token **30 jours** et **change à chaque rafraîchissement** (rotation) : enregistrez toujours le nouveau.
- Rangez les deux jetons dans `flutter_secure_storage`, jamais dans `SharedPreferences`.
- Intercepteur Dio : sur une réponse `401`, appelez `/auth/refresh` **une seule fois** (verrou partagé entre requêtes simultanées), rejouez la requête, et sinon renvoyez vers l'écran de connexion.
- Les erreurs métier renvoient `{"detail": "message en français"}`, à afficher tel quel.

### 2.1 Connexion des clients par téléphone (code à usage unique)

| Étape | Route | Corps | Réponse |
|---|---|---|---|
| Recevoir un code | `POST /auth/otp/request` | `{"phone": "0758123456", "channel": "sms"\|"whatsapp"}` | numéro normalisé, opérateur, `resend_in` (s) ; `debug_code` en mode console |
| Vérifier | `POST /auth/otp/verify` | `{"phone": "+2250758123456", "code": "482013"}` | `status: "authenticated"` + jetons, ou `status: "profile_required"` + `signup_token` |
| Créer le compte | `POST /auth/otp/signup` | `{"signup_token": "…", "name": "…", "kind": "particulier"\|"mecanicien"\|"revendeur"}` | `201` + jetons |

Code de 6 chiffres valable 5 min, 5 essais, un nouvel envoi après 45 s, 5 envois par heure et par numéro,
20 par heure et par adresse IP. Erreurs : `422` (numéro ou code invalide), `429` (trop de demandes),
`403` (compte non client, désactivé, ou jeton d'inscription expiré), `502` (le fournisseur n'a pas
accepté le message : rien n'est enregistré, le client peut réessayer tout de suite ou changer de canal).

**Mise en service Orange SMS** (`OTP_PROVIDER=orange`, choix de Kickas ; SMS seulement, vers tous les
opérateurs ivoiriens) :

1. Sur developer.orange.com : créer une application, y ajouter l'API « SMS Côte d'Ivoire », puis copier
   le Client ID et le Client secret dans `.env` → `ORANGE_SMS_CLIENT_ID`, `ORANGE_SMS_CLIENT_SECRET`.
2. « Request SN » : demander l'expéditeur **Kickas** (5 jours ouvrés, 15 pour MTN). Remplir
   `ORANGE_SMS_SENDER` **après** la confirmation d'Orange : un nom non validé est refusé (erreur 400).
3. Acheter un forfait SMS. Il est daté : vide ou expiré, plus personne ne peut se connecter.
4. `python -m scripts.orange_sms` affiche les SMS restants ;
   `python -m scripts.orange_sms +2250700000000` envoie un code d'essai (1 SMS du forfait).

**Mise en service Infobip** (`OTP_PROVIDER=infobip`, voir `.env.example`) :

1. Compte Infobip : relever l'URL propre au compte (`xxxxx.api.infobip.com`) → `INFOBIP_BASE_URL`,
   et créer une clé API avec les droits SMS et WhatsApp → `INFOBIP_API_KEY`.
2. SMS : demander à Infobip l'enregistrement de l'expéditeur alphanumérique **Kickas** pour la
   Côte d'Ivoire (Orange, MTN, Moov ; compter quelques jours). → `INFOBIP_SMS_SENDER`.
3. WhatsApp (facultatif ; sans ces deux réglages, l'API répond « Choisissez SMS ») :
   - connecter un numéro WhatsApp Business au compte Infobip → `INFOBIP_WHATSAPP_SENDER`
     (format international sans « + », ex. `2250700000000`) ;
   - créer un modèle de catégorie **Authentication**, langue français, avec le bouton
     « Copier le code », et attendre l'approbation de Meta → `INFOBIP_WHATSAPP_TEMPLATE` (nom du modèle).
     Sans bouton : `INFOBIP_WHATSAPP_COPY_BUTTON=false`.
4. Redémarrer l'API, puis demander un code sur un vrai numéro par SMS puis par WhatsApp.
   Les refus d'Infobip sont détaillés dans les journaux de l'API (numéro masqué) ; le client ne voit
   qu'un message simple.

`OTP_PROVIDER=console` ne fonctionne qu'avec `DEBUG=true` : aucun message n'est envoyé, le code est
écrit dans les journaux et renvoyé à l'application, qui l'affiche dans un bandeau « Mode test ».

## 3. Notifications push (Firebase Cloud Messaging)

### 3.1 Cycle de vie du jeton

1. Après la connexion (et à chaque ouverture de l'application) :
   `FirebaseMessaging.instance.getToken()` puis **`POST /devices`**.
2. Dans `FirebaseMessaging.instance.onTokenRefresh` : **`POST /devices`** avec le nouveau jeton.
3. À la déconnexion, **avant** `/auth/logout` (le jeton d'accès doit encore être valide) :
   **`DELETE /devices?token=…`**, puis `FirebaseMessaging.instance.deleteToken()`.

`POST /devices` est idempotent : un jeton déjà connu est mis à jour (et rattaché au compte
connecté s'il appartenait à un autre compte sur le même téléphone).

```json
POST /api/v1/devices
{
  "token": "<jeton FCM>",
  "platform": "android",          // "android" | "ios" | "web"
  "app_version": "1.0.0+12",      // facultatif
  "device_name": "Samsung Galaxy A14"   // facultatif
}
```

Autres routes :

| Route | Rôle |
|---|---|
| `GET /devices` | Téléphones enregistrés pour le compte connecté |
| `DELETE /devices?token=…` | Désinscrire ce téléphone (`204`, `404` si inconnu) |
| `POST /devices/test` | Envoie une notification de test à tous mes téléphones → `{"devices", "sent", "mode"}` |
| `GET /devices/outbox` | **Développement uniquement** (API en `DEBUG`) : notifications simulées, voir 3.4 |

Les jetons refusés par FCM (application désinstallée, jeton expiré) sont supprimés automatiquement par l'API.

### 3.2 Quand l'API envoie une notification

Le client est notifié automatiquement, sur tous ses téléphones :

| Événement | Titre | `data.type` |
|---|---|---|
| Message du vendeur (réponse, photo…) | « Message du vendeur » | `message` (`kind: text`) |
| Message lié à une commande (expédition + livreur, code de retrait, rappel de retrait, retour…) | « Commande CMD-… » | `message` |
| Offre de prix | « Nouvelle offre de prix » | `message` (`kind: offer`) |
| Facture mise à jour (remise) | « Facture mise à jour — CMD-… » | `message` (`kind: invoice`) |
| Commande confirmée / livrée / retirée / annulée (sans message du vendeur) | « Commande confirmée », … | `order_status` |
| Paiement reçu | « Paiement reçu » | `payment` |

Les actions faites par le client lui-même (annuler sa commande, confirmer la réception, refuser une offre)
ne déclenchent pas de notification. Le corps de la notification reprend les deux premières lignes du message
(180 caractères au plus).

### 3.3 Format reçu par l'application

```json
{
  "notification": { "title": "Commande CMD-2026-0015", "body": "Votre commande CMD-2026-0015 est en route. · Livreur : …" },
  "data": {
    "type": "message",                       // message | order_status | payment | test
    "kind": "text",                          // pour type=message : text | offer | invoice | photo
    "message_id": "…",                       // pour type=message
    "conversation_id": "…",
    "order_id": "…",                         // absent si le message ne concerne pas une commande
    "status": "shipped",                     // pour order_status / payment : statut actuel de la commande
    "route": "/boutique/commandes/<order_id>"
  }
}
```

- **Toutes les valeurs de `data` sont des chaînes.**
- `data.route` est le chemin de l'écran à ouvrir. Il reprend les URL du site : `/boutique/messages`,
  `/boutique/commandes/<id>`, `/boutique`. Avec `go_router`, déclarez les mêmes chemins : `context.go(data['route'])`.
- iOS : `aps.badge` = nombre de messages du vendeur non lus. Ouvrir la discussion (`GET /shop/conversations/mine`
  ou `GET /shop/conversations/{id}`) la marque lue côté serveur ; remettez alors la pastille à zéro dans l'application.
  `GET /shop/conversations/unread-count` donne le compteur à afficher sur l'onglet Messages.
- Répondre à un message précis (comme sur WhatsApp) : envoyer `reply_to_id` (id d'un message du même fil)
  avec `POST /shop/conversations/{id}/messages` (JSON) ou `/photo` (champ de formulaire). Chaque message
  renvoie `reply_to` : `{id, sender_role, sender_name, body (tronqué à 160 car.), kind, photo_thumbnail_url,
  item_designation}` ou `null`. Un id inconnu ou d'un autre fil donne 404. Si le message cité est supprimé,
  `reply_to` redevient `null`.
- Actions sur un message (`/shop/conversations/{id}/messages/{message_id}/…`, réponse : la discussion à jour ;
  `?order_id=` pour ne recevoir que les messages d'une commande) :
  - `PUT|DELETE …/pin` : épingler / désépingler (visible des deux côtés, 3 au plus : le 4e retire le plus ancien).
    La discussion renvoie `pinned_messages` (aperçus, le plus récent d'abord).
  - `PUT|DELETE …/star` : marquer important (personnel, l'autre partie ne le voit pas).
  - `POST …/report` `{reason: inappropriate|scam|harassment|spam|other, comment?}` : signaler un message
    de l'autre partie (un par personne, mis à jour s'il est renvoyé).
  - `DELETE /shop/conversations/{id}/messages/{message_id}?scope=everyone|me` : `everyone` = son propre message
    texte ou photo de moins de 48 h (l'autre voit « Message supprimé ») ; `me` = le masquer pour soi.
  - Champs de chaque message : `pinned`, `starred`, `deleted`, `forwarded`, `can_delete`, `reported`.
- Accusés de lecture et « messages non lus » (comme WhatsApp) : la discussion renvoie `peer_last_read_at`
  (dernière lecture par l'autre partie : ✓✓ bleus sur les messages envoyés avant) et `my_previous_read_at`
  (dernière lecture par la personne qui consulte AVANT cette ouverture, puisque l'ouverture marque le fil lu :
  sert à placer le séparateur « N messages non lus »).
  - Équipe seulement : `POST /conversations/{id}/messages/{message_id}/forward {conversation_ids: [...]}`
    (5 au plus) ; côté client, « Transférer » passe par le partage du téléphone.
- Android : canal **`commandes`** (`FCM_ANDROID_CHANNEL_ID`). Créez-le au démarrage avec
  `flutter_local_notifications` (importance haute), sinon Android 8+ affiche les notifications en silence.

À gérer dans l'application :

| Situation | API Flutter | Action |
|---|---|---|
| Application au premier plan | `FirebaseMessaging.onMessage` | FCM n'affiche rien : montrer une bannière interne ou une notification locale, et rafraîchir l'écran concerné (messages, commande) |
| Appui sur la notification, application en arrière-plan | `FirebaseMessaging.onMessageOpenedApp` | `context.go(data['route'])` |
| Appui, application fermée | `FirebaseMessaging.instance.getInitialMessage()` au démarrage | idem, après la restauration de session |

Permissions : `requestPermission()` sur iOS et sur Android 13+ (`POST_NOTIFICATIONS`). Demandez-la après une
première commande ou un premier message plutôt qu'au lancement.

### 3.4 Développer sans projet Firebase (mode journal)

Tant que l'API n'a pas d'identifiants FCM, elle est en **mode journal** : rien n'est envoyé aux téléphones,
mais chaque notification est écrite dans les logs et, en `DEBUG`, consultable via `GET /devices/outbox`
(dernières notifications du compte connecté, avec `title`, `body`, `data`, `badge`).
`POST /devices/test` renvoie alors `"mode": "log"`.

On peut ainsi développer et tester l'enregistrement du jeton et le routage `data.route` avant d'avoir le projet Firebase.

## 4. Mise en service de FCM (côté serveur)

1. Créer le projet Firebase et y ajouter les applications Android (`google-services.json`) et iOS (`GoogleService-Info.plist`).
   Ces deux fichiers vont dans l'application Flutter (`flutterfire configure`).
2. iOS : dans Firebase → Paramètres → Cloud Messaging, téléverser la **clé APNs** (.p8) du compte Apple Developer.
3. Firebase → Paramètres du projet → Comptes de service → **Générer une nouvelle clé privée**.
   Ranger le fichier JSON dans `secrets/` (ignoré par git). Ne jamais le commiter ni l'envoyer par messagerie.
4. Dans `.env` de l'API :

   ```env
   FCM_PROJECT_ID=gocab-225
   FCM_CREDENTIALS_FILE=/app/secrets/firebase-service-account.json
   ```

   (ou `FCM_CREDENTIALS_JSON` avec le contenu du fichier, pour un hébergeur sans fichiers). Redémarrer l'API.
5. Vérifier : `POST /devices/test` doit renvoyer `"mode": "fcm"` et `"sent" ≥ 1`.

## 5. Liens profonds (App Links / Universal Links)

Un lien du site partagé par WhatsApp, SMS ou e-mail (ex. `https://<site>/boutique/produits/<id>`) s'ouvre
directement dans l'application si elle est installée, sinon dans le navigateur.

### 5.1 Côté site (déjà en place)

Le site Next.js sert les deux fichiers de vérification. Leur contenu vient des variables d'environnement
du serveur web : il suffit de les renseigner puis de redémarrer le site, sans rebuild.

| Fichier | Variables (`.env.local` du site) |
|---|---|
| `/.well-known/assetlinks.json` | `ANDROID_PACKAGE_NAME`, `ANDROID_SHA256_CERT_FINGERPRINTS` (virgules) |
| `/.well-known/apple-app-site-association` | `IOS_APP_IDS` = `TEAMID.bundle.id` (virgules) |

Empreintes Android à déclarer : la clé de debug (tests), la clé d'upload, et surtout la clé
**Play App Signing** (Play Console → Test et publication → Intégrité de l'application), sinon les liens
ne s'ouvrent pas dans l'application installée depuis le Play Store.

```bash
keytool -list -v -keystore ~/.android/debug.keystore -alias androiddebugkey -storepass android | grep SHA256
```

Chemins ouverts par l'application (les mêmes que `data.route` des notifications) :

```
/boutique                 /boutique/messages
/boutique/produits/*      /boutique/panier
/boutique/commandes       /boutique/points-retrait
/boutique/commandes/*     /boutique/compte  et  /boutique/compte/*
```

`/boutique/paiement/*` reste volontairement sur le site (retour de paiement Mobile Money dans le navigateur
qui l'a lancé), comme tout l'espace d'administration.

Le site doit être en **HTTPS**, sur le domaine définitif, et ces URL doivent répondre `200` sans redirection.

### 5.2 Côté application

Android (`android/app/src/main/AndroidManifest.xml`, dans l'activité principale) :

```xml
<intent-filter android:autoVerify="true">
  <action android:name="android.intent.action.VIEW" />
  <category android:name="android.intent.category.DEFAULT" />
  <category android:name="android.intent.category.BROWSABLE" />
  <data android:scheme="https" android:host="VOTRE-DOMAINE" android:pathPrefix="/boutique" />
</intent-filter>
```

iOS : capacité **Associated Domains** dans Xcode, avec `applinks:VOTRE-DOMAINE` (et `webcredentials:VOTRE-DOMAINE`
pour partager les mots de passe enregistrés entre le site et l'application).

Flutter : `go_router` reçoit le chemin du lien et ouvre l'écran correspondant. Déclarez les mêmes routes que
ci-dessus et redirigez `/boutique/paiement/*` vers le navigateur (`url_launcher`) si un tel lien arrive quand même.

Vérifier :

```bash
adb shell pm verify-app-links --re-verify <package>
adb shell pm get-app-links <package>
```

Sur iOS, Apple lit le fichier via son CDN (mise à jour avec quelques heures de délai) :
`https://app-site-association.cdn-apple.com/a/v1/VOTRE-DOMAINE`.
