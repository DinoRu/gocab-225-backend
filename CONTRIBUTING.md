# 🤝 Guide de contribution

Merci de l'intérêt que tu portes à **Kickas** ! Ce guide explique comment signaler un problème, proposer une amélioration ou soumettre du code.

## 📌 Avant de commencer

- Cherche dans les [issues existantes](https://github.com/DinoRu/gocab-225-backend/issues) pour éviter les doublons.
- Pour une évolution importante (nouveau module, changement de schéma, refonte), **ouvre d'abord une issue** pour en discuter avant d'écrire du code.
- Respecte le [code de conduite](CODE_OF_CONDUCT.md).
- Une faille de sécurité ne se signale **jamais** dans une issue publique : voir [SECURITY.md](SECURITY.md).

## 🐛 Signaler un bug

Utilise le modèle **Rapport de bug** et fournis :

1. l'endpoint concerné (méthode + chemin, ex. `POST /api/v1/sales/orders`) ;
2. le rôle de l'utilisateur (`admin`, `magazinier`, `centre`) ;
3. la requête envoyée et la réponse obtenue (code HTTP + corps) ;
4. le comportement attendu.

> ⚠️ Retire toute donnée sensible (tokens, mots de passe, données clients réelles) avant de publier.

## 💡 Proposer une fonctionnalité

Utilise le modèle **Demande de fonctionnalité** en décrivant le besoin métier avant la solution technique.

## 🔧 Soumettre une pull request

### 1. Préparer l'environnement

```bash
git clone https://github.com/<ton-compte>/gocab-225-backend.git
cd gocab-225-backend
cp .env.example .env
docker compose up --build
```

### 2. Créer une branche

Pars de `main` et nomme la branche selon le type de changement :

| Préfixe | Usage |
|---|---|
| `feat/` | Nouvelle fonctionnalité |
| `fix/` | Correction de bug |
| `refactor/` | Restructuration sans changement de comportement |
| `docs/` | Documentation |
| `test/` | Tests uniquement |

```bash
git checkout -b fix/calcul-reste-du
```

### 3. Respecter l'architecture

- **Route** : validation et permissions uniquement, aucune logique métier.
- **Service** : règles métier et transactions — c'est lui qui `commit`.
- **Repository** : construction des requêtes, ne `commit` jamais.
- Toute modification de modèle s'accompagne d'une **migration Alembic** :

  ```bash
  alembic revision --autogenerate -m "description courte"
  ```

  Relis toujours la migration générée avant de la committer.

### 4. Tester

```bash
pytest -q
```

Ajoute des tests pour tout nouveau comportement ou bug corrigé (voir `tests/factory.py` pour créer rapidement des données).

### 5. Committer

Messages courts, à l'impératif, en français ou en anglais :

```
fix(sales): corrige le calcul du reste dû après un paiement partiel
feat(tariff): ajoute l'import en masse des modèles
```

### 6. Ouvrir la pull request

- Cible la branche `main`.
- Remplis le modèle de PR et lie l'issue concernée (`Closes #123`).
- Une PR = un sujet. Les PR courtes sont relues plus vite.

## 🏷️ Labels des issues

| Label | Signification |
|---|---|
| `bug` | Comportement incorrect |
| `enhancement` | Nouvelle fonctionnalité ou amélioration |
| `documentation` | Documentation |
| `good first issue` | Idéal pour une première contribution |
| `help wanted` | Aide extérieure bienvenue |
| `question` | Demande d'information |
| `wontfix` | Ne sera pas traité |

## 📜 Licence des contributions

Ce projet est **propriétaire** (voir [README](README.md#-licence)). En soumettant une contribution (code, documentation, suggestion), tu déclares en être l'auteur et tu accordes à Kickas le droit perpétuel, irrévocable et gratuit de l'utiliser, la modifier et la distribuer dans le cadre du projet. Tu ne reçois en retour aucun droit de réutilisation du code du projet.
