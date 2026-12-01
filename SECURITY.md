# Sécurité — Logger 0.5.1

## Modèle de menace (résumé)

Application web multi-utilisateurs (Flask + SQLite, une base par utilisateur) hébergeant des carnets de vol : données personnelles
et professionnelles. Menaces visées : prise de contrôle de comptes (identifiants par défaut, force brute, session volée),
actions déclenchées à l'insu d'un utilisateur connecté (CSRF), élévation de privilèges, fuite entre utilisateurs, fichiers
téléversés malveillants, injection de contenu (CSS/formules), exposition réseau et chaîne d'approvisionnement.

## Contrôles en place

| Domaine | Contrôle |
|---|---|
| Démarrage | Refus de démarrer sans `SECRET_KEY` solide (ou génération aléatoire persistée en 0600) ni mot de passe admin conforme ; aucun identifiant par défaut |
| Mots de passe | Argon2id (paramètres explicites), 15–256 caractères, mots de passe courants refusés, ancien hachage migré à la connexion |
| Connexion | Limitation par couple compte+IP, par IP et par compte (fenêtre glissante 15 min), réponse identique pour compte inconnu / mauvais mot de passe / compte désactivé / blocage, temps de calcul équivalent |
| Sessions | Cookie `HttpOnly`, `SameSite=Lax`, `Secure` ; expiration inactive (60 min) et absolue (12 h) ; version de session : révocation immédiate au changement de mot de passe, de rôle, à la désactivation ou sur demande |
| CSRF | Jeton sur tous les formulaires et appels `fetch` (Flask-WTF) ; déconnexion en POST ; test automatique de toutes les routes POST |
| Autorisations | Chaque route porte `login_required` ou `admin_required` (vérifié par test) ; 403 pour les non-admins ; dernier admin actif protégé ; pas d'auto-élévation ni d'auto-désactivation ; réauthentification (10 min) pour la gestion des comptes ; les effacements de données (`CLEAR`) demandent la confirmation saisie, pas le mot de passe (choix assumé : protégé par la session et l'authentification du proxy) |
| Données | Une base SQLite par utilisateur, chemins dérivés d'un nom validé ; comptes supprimés archivés dans `users/.deleted/`, jamais hérités |
| En-têtes | CSP avec nonce (aucun script inline ni externe), `X-Frame-Options`, `nosniff`, `Referrer-Policy`, `Permissions-Policy`, `Cache-Control: no-store`, HSTS optionnel |
| Entrées | Limite de taille des requêtes, contrôle anti-bombe ZIP des .xlsx, `defusedxml`, YAML sans ancres/alias, valeurs CSS validées, neutralisation des formules CSV/Excel |
| Erreurs | Pages d'erreur génériques avec référence de requête ; détails dans les logs seulement |
| Audit | Journal `security_events` (UTC, événement, résultat, compte, IP, requête, cible), page admin `/security`, rétention 180 jours, aucune donnée secrète, caractères de contrôle neutralisés |
| Déploiement | Conteneur non-root, `cap_drop: ALL`, `no-new-privileges`, port lié à 127.0.0.1, healthcheck, dépendances épinglées, CI qui teste, audite les dépendances et ne publie jamais depuis une pull request |

## Limites connues et recommandations

- **MFA non implémenté dans l'application.** Elle doit être imposée en amont (reverse proxy avec authentification à deux facteurs, VPN) ; une amélioration possible serait TOTP + codes de secours.
- **Limitation de connexion stockée dans SQLite** : valable pour une instance (plusieurs workers inclus). Plusieurs instances derrière un équilibreur demanderaient un stockage partagé.
- **`style-src 'unsafe-inline'`** subsiste (attributs `style=` dans les gabarits). Les scripts, eux, sont strictement limités (nonce + fichiers locaux).
- **CSP et conteneur non validés en navigateur / Docker réel** lors de cette livraison : en cas de blocage inattendu, `CSP_REPORT_ONLY=1` la passe en mode signalement.
- **Épinglage** : l'image de base (`python:3.12-slim`) et les actions GitHub sont référencées par étiquette, pas par empreinte ; les épingler (`@sha256:…`, `uses: …@<sha>`) est recommandé.
- **Verrouillage par compte** : un attaquant peut gêner temporairement un compte (40 échecs/15 min toutes sources). C'est un compromis assumé ; le journal l'affiche.
- **Sauvegardes** : les exports et `users.db.pre-migration-*.bak` contiennent des données sensibles : les stocker chiffrés et les purger.
- `users/.deleted/` n'est jamais purgé automatiquement : `python manage.py purge-deleted --days N [--dry-run]` (suppression définitive).
- **Cookie de session signé, non chiffré** : qui obtient `SECRET_KEY` peut forger une session. Garder la clé hors du volume de données (`SECRET_KEY_FILE`) et ne pas la sauvegarder avec lui.

## Ajouts de la version 0.5.0

- **Journal** : une tentative de connexion sur un compte inexistant n'enregistre plus le texte saisi (qui peut être un mot de passe collé au mauvais endroit) mais une empreinte courte `unknown:<hmac>`. La table de limitation `login_failures` (purgée après 24 h, jamais affichée) conserve le texte saisi pour compter les tentatives.
- **Dernier administrateur** : la vérification et la modification (rôle, désactivation, suppression) se font dans une même transaction SQLite verrouillée ; deux admins ne peuvent plus se retirer les droits en même temps.
- **Mot de passe provisoire** : tant qu'il n'est pas changé, les actions du profil (e-mail, identité, qualifications, image de licence) sont refusées côté serveur, pas seulement la navigation.
- **Récupération** : `manage.py activate`, `manage.py set-role`, `manage.py purge-deleted`.
- **HSTS** : envoyé dès que `HSTS_ENABLED=1`, y compris derrière un proxy TLS (l'application y voit du HTTP).
- **Secrets** : `SECRET_KEY_FILE` et `ADMIN_PASSWORD_FILE` lisent la valeur dans un fichier.
- **Proxy** : un avertissement est écrit dans les logs si `X-Forwarded-For` arrive alors que `TRUSTED_PROXIES=0`.
- **API de statut** (`GET /api/status`, port 8001, lecture seule) : voir la version 0.5.1 ci-dessous.
- Non traité (à faire à la main) : épinglage par empreinte de l'image de base et des actions GitHub (nécessite l'accès au registre).

## Changements de la version 0.5.1

- **API de statut simplifiée** : plus de jeton. Désactivée par défaut (`STATUS_API=false`), activée par `STATUS_API=true`. Elle reste cloisonnée par port (répond sur 8001 seulement, 404 sur 8000). Risque assumé : toute machine qui atteint le port 8001 lit des agrégats (version, nombre de vols, heures, dates d'import, compteurs de sécurité) ; aucun nom d'utilisateur ni détail de vol. Ne jamais router le port 8001 par le proxy ou le tunnel.
- **Ports publiés** : le compose publie 8000 et 8001 sur toutes les interfaces (`LOGGER_BIND`, `LOGGER_PORT`, `STATUS_BIND` et `STATUS_HOST_PORT` supprimés). Un appareil du réseau local joint donc l'application sans passer par Authelia ni CrowdSec ; elle reste protégée par sa propre connexion. Vérifier qu'aucune redirection de port du routeur ne vise 8000 ou 8001.
- **Icônes** : `logo.svg` et `icon-*.png` sont servis sans connexion avec `Cross-Origin-Resource-Policy: cross-origin` (tous les autres fichiers restent `same-origin`).

## Signaler une vulnérabilité

Contacter les mainteneurs en privé (pas de ticket public) avec les étapes de reproduction.
