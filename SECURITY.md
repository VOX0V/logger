# Security

## Threat model

Multi-user web application storing personal and professional data. Targets: account takeover, CSRF, privilege escalation, leaks between users, malicious uploads, CSS and formula injection, network exposure and supply chain.

## Controls

| Area | Control |
|---|---|
| Startup | Refuses weak `SECRET_KEY` (or generates one, mode 0600) and weak admin password; no default credentials |
| Passwords | Argon2id, 15 to 256 characters, common passwords refused |
| Login | Rate limits per account+IP, IP and account; identical answer for every failure |
| Sessions | `HttpOnly`, `SameSite=Lax`, `Secure` cookie; idle and absolute expiry; immediate revocation |
| CSRF | Token on every form and `fetch` call; logout by POST |
| Authorisation | Every route is protected (checked by a test); last active admin protected; re-authentication for account management |
| Data | One SQLite database per user; deleted accounts archived and never inherited |
| Headers | CSP with nonce, `X-Frame-Options`, `nosniff`, optional HSTS |
| Inputs | Request size limit, ZIP bomb check, `defusedxml`, YAML without aliases, CSS validation, formula neutralisation |
| Logs | Security log readable by admins, 180 days retention, no secrets |
| Deployment | Non-root container, `cap_drop: ALL`, `no-new-privileges`, healthcheck, pinned dependencies |

## Known limits

- No built-in MFA: enforce it upstream (for example Authelia).
- Login rate limiting is stored in SQLite: single instance only.
- `style-src 'unsafe-inline'` remains for `style=` attributes.
- The compose file publishes ports 8000 and 8001 on all interfaces: the local network reaches the app without the proxy. Never forward these ports on the router.
- Base image and GitHub actions are pinned by tag, not by digest.
- The session cookie is signed, not encrypted: protect `SECRET_KEY`.
- Exports and database backups contain sensitive data.

## Reporting a vulnerability

Contact the maintainers privately with reproduction steps.
