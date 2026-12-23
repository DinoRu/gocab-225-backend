<div align="center">

# 🔧 Kickas — API de gestion des pièces détachées

**API backend de gestion des pièces détachées automobiles et des ventes** : catalogue, commandes fournisseurs, inventaire, approvisionnement, ventes clients, facturation et tarifs.

[![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-async-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-4169E1?logo=postgresql&logoColor=white)](https://www.postgresql.org/)
[![SQLAlchemy](https://img.shields.io/badge/SQLAlchemy-2.0-D71F00)](https://www.sqlalchemy.org/)
[![Licence](https://img.shields.io/badge/licence-propriétaire-lightgrey)](#-licence)
[![Issues](https://img.shields.io/github/issues/DinoRu/gocab-225-backend)](https://github.com/DinoRu/gocab-225-backend/issues)
[![Contributions](https://img.shields.io/badge/contributions-bienvenues-brightgreen)](CONTRIBUTING.md)

[Fonctionnalités](#-fonctionnalités) · [Démarrage rapide](#-démarrage-rapide) · [Architecture](#️-architecture) · [Contribuer](#-contribuer) · [Signaler un problème](https://github.com/DinoRu/gocab-225-backend/issues/new/choose)

</div>

---

## 📋 À propos

**Kickas** est une application de gestion conçue pour un distributeur de pièces détachées et gestionnaire de flotte automobile à Abidjan (Côte d'Ivoire). Elle couvre l'ensemble du cycle métier :

- côté **achats** : du catalogue de pièces jusqu'au paiement des fournisseurs, en passant par les bons de commande, l'inventaire tournant et les besoins d'approvisionnement ;
- côté **ventes** : clients, proformas, commandes, bons de livraison, factures PDF, encaissements et relevés de compte client.

Ce dépôt contient l'**API backend** (FastAPI). Le frontend (Next.js) est hébergé dans un dépôt séparé.

---

## ✨ Fonctionnalités

### Achats & stock

| Module | Description |
|---|---|
| 🚗 **Catalogue** | Marques, modèles et pièces. Une pièce peut être compatible avec plusieurs modèles de plusieurs marques (many-to-many), ou universelle. |
| 📚 **Catalogue de référence** | Fiches pièces indépendantes du stock (`/catalogue`) : référence, fabricant, catégorie, compatibilités par modèle (années, motorisation), références équivalentes OEM / autres fabricants, photos depuis la galerie ou un lien en ligne, stockées sur S3 (AWS S3, R2…). Recherche tolérante aux tirets/espaces et sur les réf. équivalentes. |
| 🏭 **Fournisseurs** | Référentiel fournisseurs utilisé par les bons de commande et les paiements. |
| 📄 **Bons de commande** | Cycle brouillon → envoyé → reçu, export **PDF** et **Excel**. |
| 📝 **Demandes d'achat** | Demandes internes avant émission d'un bon de commande, avec document PDF. |
| 📥 **Besoins d'approvisionnement** | Le magasinier signale les pièces manquantes ; l'admin transforme un besoin en un ou plusieurs bons (éclatement multi-fournisseurs). |
| 🏢 **Demandes des centres** | Les centres expriment leurs besoins ; l'admin suit le statut et génère une liste de préparation. |
| 📦 **Inventaire** | Comptage tournant : les sorties sont calculées entre deux comptages (stock précédent + entrées − compté), anomalies signalées, historique audité. |
| 💳 **Paiements fournisseurs** | Registre des demandes de paiement à transmettre à la finance, avec priorités et export Excel. |

### Ventes & tarifs

| Module | Description |
|---|---|
| 👤 **Clients & produits** | Fichier clients et catalogue de produits vendus, avec unités de mesure. |
| 🧾 **Proformas** | Devis PDF convertibles en commande en un clic. |
| 🛒 **Commandes clients** | Lignes, quantités, TVA applicable ou non, livraisons partielles et bons de livraison PDF. |
| 🧮 **Factures** | Génération de factures PDF à partir d'une commande. |
| 💰 **Encaissements** | Paiements partiels ou soldes, calcul du reste dû. |
| 📒 **Relevé client** | Grand livre par client, exportable en PDF. |
| 🛒 **Boutique (catalogue client)** | Comptes **client** (rôle `client`, rattachés à une fiche client) : consultation des pièces publiées avec prix HT/TTC, stock et délai de livraison, panier, commande avec réservation du stock, suivi et annulation. Côté admin (`/catalogue-orders`) : confirmation → expédition → livraison, annulation (stock rendu) et conversion en vente. |
| 🏷️ **Tarifs** | Grille de prix par fournisseur, article, marque et modèle de véhicule. Un article monte sur un ou plusieurs modèles, de marques différentes, ou sur tous (universel). Comparaison de tous les articles en Excel (`GET /tariffs/comparison/export`) : une colonne par fournisseur, meilleur prix et écart. |

### Visite sans compte
- Pièces, filtres, avis, vidéos, statuts et points de retrait se lisent sans jeton (`ShopVisitor`), au prix public
  et 100 pièces par page au plus. Un jeton expiré reste refusé (401) pour que l'app le renouvelle.
- `POST /shop/cart/preview` calcule le panier d'un visiteur sans rien enregistrer ; `POST /shop/cart/merge`
  l'ajoute au panier du client connecté (même pièce : la plus grande quantité, donc sans risque si on le rejoue).

### Statuts de la boutique
- Photos et vidéos (30 s au plus) en bulle sur l'accueil de l'app et du site, avec début et fin d'affichage
- Vidéos converties en MP4 H.264 720p par ffmpeg, fourni par le paquet `imageio-ffmpeg` (rien à installer)
- Vues, clics, partages (clients distincts) et commandes dans les 7 jours après un clic
- Exemples : `docker exec -w /app -e PYTHONPATH=/app parts_orders_api python scripts/seed_statuses.py [--purge]`

### Vidéos de la boutique
- Fil vertical plein écran (60 s au plus par vidéo), sans date de fin : non vues d'abord, celles des véhicules du client en tête
- J'aime, partage, ajout au panier de la pièce présentée ; vues, lectures complètes, clics et commandes par vidéo
- Exemples : `docker exec -w /app -e PYTHONPATH=/app parts_orders_api python scripts/seed_videos.py [--purge]`

### Transverse

| Module | Description |
|---|---|
| 📊 **Tableaux de bord & statistiques** | Volumes par pièce, marque, modèle ; indicateurs de ventes. |
| 👥 **Utilisateurs & rôles** | Authentification JWT (access + refresh token) et contrôle d'accès par rôle. |

---

## 🧱 Stack technique

| Couche | Outils |
|---|---|
| Web | **FastAPI** (async), **Uvicorn** |
| Données | **PostgreSQL 16**, **SQLAlchemy 2.0** (async, `asyncpg`), **Alembic** |
| Validation | **Pydantic v2**, `pydantic-settings` |
| Sécurité | JWT (`python-jose`), hachage `bcrypt` / `argon2` |
| Documents | **reportlab** (PDF), **openpyxl** (Excel) |
| Tests | **pytest**, `pytest-asyncio`, `httpx` |
| Outillage | **Docker**, Docker Compose |

---

## 🏛️ Architecture

Le projet suit une **architecture en couches stricte** :

```
Route (API)  →  Service (logique métier)  →  Repository (accès données)  →  SQLAlchemy  →  PostgreSQL
```

| Couche | Responsabilité | Ne fait **jamais** |
|---|---|---|
| **Route** (`app/api`) | Validation entrées/sorties, permissions | De logique métier |
| **Service** (`app/services`) | Règles métier, orchestration, transactions (`commit`) | D'accès SQL direct |
| **Repository** (`app/repositories`) | Construction des requêtes | De `commit` |

Les erreurs d'intégrité de la base sont traduites en réponses HTTP propres (404 / 409 / 422) dans `app/core/exceptions.py`.

### Structure du projet

```
app/
├── api/            # Routes v1 + dépendances d'authentification
├── assets/         # Ressources statiques (logos pour les PDF)
├── core/           # Config, sécurité, exceptions, pagination, TVA, unités
├── database/       # Session et base déclarative
├── models/         # Modèles SQLAlchemy
├── repositories/   # Accès aux données
├── schemas/        # Schémas Pydantic (entrées/sorties)
└── services/       # Logique métier + génération PDF / Excel
alembic/            # Migrations de schéma
docker/             # Scripts d'initialisation PostgreSQL
scripts/            # Scripts utilitaires (création d'admin…)
tests/              # Tests d'intégration
```

---

## 🚀 Démarrage rapide

### Prérequis

- [Docker](https://www.docker.com/) et Docker Compose
- *ou* Python 3.12+ et un PostgreSQL 16 local

### 1. Cloner le dépôt

```bash
git clone https://github.com/DinoRu/gocab-225-backend.git
cd gocab-225-backend
```

### 2. Configurer l'environnement

```bash
cp .env.example .env
```

Générer une clé secrète pour le JWT, puis la coller dans `SECRET_KEY` :

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

### 3. Lancer l'API

**Avec Docker (recommandé)**

```bash
docker compose up --build
```

**Sans Docker**

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
alembic upgrade head
uvicorn app.main:app --reload
```

L'API répond sur **http://localhost:8000** :

- Documentation Swagger : http://localhost:8000/docs
- Schéma OpenAPI : http://localhost:8000/api/v1/openapi.json
- Santé : http://localhost:8000/health

### 4. Créer le premier administrateur

```bash
python -m scripts.create_admin --username admin --full-name "Administrateur" --role admin
```

Le mot de passe est demandé de façon masquée (jamais passé en argument).

---

## 🔐 Variables d'environnement

| Variable | Description | Exemple |
|---|---|---|
| `DATABASE_URL` | URL PostgreSQL (normalisée en `asyncpg` côté app) | `postgresql://user:pass@db:5432/gocab` |
| `SECRET_KEY` | Clé de signature des JWT — **secrète, jamais commitée** | *(48 caractères aléatoires)* |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | Durée de validité d'un token d'accès | `720` |
| `JWT_ALGORITHM` | Algorithme de signature | `HS256` |
| `CORS_ORIGINS` | Origines autorisées, séparées par des virgules | `https://gestion.example.com` |
| `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` | Identifiants du conteneur PostgreSQL (Docker) | — |
| `POSTGRES_PORT` | Port exposé de PostgreSQL | `5432` |
| `PORT` | Port d'écoute en production (fourni par la plateforme) | `8000` |

> ⚠️ Le fichier `.env` est ignoré par Git. Seul `.env.example` (sans valeurs) est versionné.

---

## 👤 Rôles & permissions

Trois rôles, aux périmètres cloisonnés **côté API** (pas seulement dans l'interface) :

| Module | 👑 Admin | 📦 Magasinier | 🏢 Centre |
|---|:---:|:---:|:---:|
| Inventaire | ✅ Complet | ✅ Complet | ⛔ |
| Besoins d'approvisionnement | ✅ Tous | ✅ Les siens | ⛔ |
| Demandes des centres | ✅ Toutes | ⛔ | ✅ Les siennes |
| Pièces / Marques / Modèles | ✅ Complet | 👁️ Lecture | 👁️ Lecture |
| Bons de commande, fournisseurs, paiements | ✅ Complet | ⛔ | ⛔ |
| Ventes, factures, tarifs | ✅ Complet | ⛔ | ⛔ |
| Statistiques, utilisateurs | ✅ Complet | ⛔ | ⛔ |

> Un utilisateur non admin ne reçoit jamais les montants financiers, même par un appel direct à l'API.

---

## 🗃️ Migrations

```bash
# Appliquer toutes les migrations
alembic upgrade head

# Générer une migration après modification d'un modèle
alembic revision --autogenerate -m "description du changement"
```

En production, `start.sh` applique les migrations au démarrage avant de lancer Uvicorn.

---

## 🧪 Tests

```bash
# En local
pytest -q

# Dans Docker, contre la base de test
docker compose --profile test run --rm test
```

Les tests d'intégration couvrent les règles métier : cycles de vie, permissions, calculs d'inventaire, éclatement des besoins en bons, protection du « dernier admin »…

---

## ☁️ Déploiement

L'API est prévue pour **Railway** (backend + PostgreSQL managé), le frontend pour **Vercel**.

- `start.sh` exécute `alembic upgrade head` puis `uvicorn` sur `$PORT`.
- `CORS_ORIGINS` doit contenir l'URL du frontend de production.
- Utiliser une `SECRET_KEY` de production **différente** de celle de développement.

---

## 🤝 Contribuer

Les retours sont les bienvenus ! Avant de commencer, lis le [guide de contribution](CONTRIBUTING.md).

- 🐛 **Un bug ?** Ouvre une issue avec le modèle [Rapport de bug](https://github.com/DinoRu/gocab-225-backend/issues/new?template=bug_report.yml).
- 💡 **Une idée ?** Propose-la avec le modèle [Demande de fonctionnalité](https://github.com/DinoRu/gocab-225-backend/issues/new?template=feature_request.yml).
- 🔧 **Une correction ?** Ouvre une pull request en suivant le [modèle de PR](.github/pull_request_template.md).
- 🔒 **Une faille de sécurité ?** Ne l'expose pas publiquement : suis la [politique de sécurité](SECURITY.md).

Merci de respecter le [code de conduite](CODE_OF_CONDUCT.md) dans tous les échanges.

---

## 📄 Licence

Projet **propriétaire** — © DFG Group (Kickas). Tous droits réservés.

Le code est consultable publiquement et les issues comme les pull requests sont ouvertes, mais **aucun droit de réutilisation, de copie ou de redistribution n'est accordé**. En contribuant, tu acceptes que ta contribution soit intégrée au projet sous ces mêmes conditions (voir [CONTRIBUTING.md](CONTRIBUTING.md#-licence-des-contributions)).

---

<div align="center">
<sub>Construit avec soin pour Kickas · Abidjan, Côte d'Ivoire</sub>
</div>
