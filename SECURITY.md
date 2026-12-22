# 🔒 Politique de sécurité

## Signaler une vulnérabilité

**N'ouvre pas d'issue publique** pour une faille de sécurité.

Utilise le signalement privé de GitHub :
👉 [Signaler une vulnérabilité](https://github.com/DinoRu/gocab-225-backend/security/advisories/new)

Merci d'indiquer :

- le type de vulnérabilité (injection, contournement d'authentification, fuite de données…) ;
- l'endpoint ou le fichier concerné ;
- les étapes pour la reproduire ;
- l'impact estimé.

## Délais

| Étape | Délai visé |
|---|---|
| Accusé de réception | 72 h |
| Première évaluation | 7 jours |
| Correctif (selon gravité) | 30 jours |

Nous te tiendrons informé·e de l'avancement et te créditerons dans le correctif si tu le souhaites.

## Périmètre

Sont concernés : l'authentification JWT, le contrôle d'accès par rôle, l'exposition de données financières, l'injection SQL et la génération de documents PDF/Excel.
