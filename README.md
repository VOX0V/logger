# Logger

Multi-user Flask application (pilot logbook): raw Excel/CSV data is imported into a raw database per user, converted with YAML rules into a work database, then shown and printed as a logbook.

## Data

```
appdata/                  shared volume
  db/users.db             accounts and security log
  db/location.db          locations
  db/aircrafts.db         aircraft
users/<user>/             one folder per account
  <user>_data.db          raw data
  <user>_logbook.db       work data
  <user>_journal.db       import and conversion journal
  <user>_*.yml            layout, reports, breakdown and converter settings
```

Defaults shipped in the image (`defaults/`) are copied on first use, so an update never overwrites your settings.

## Install

Copy `.env.example` to `.env`, set `ADMIN_PASSWORD` (15 characters minimum) or use `manage.py init-admin`, then:

    docker compose pull
    docker compose up -d

Put an HTTPS reverse proxy in front of port 8000 and set `TRUSTED_PROXIES` to the number of proxies. The session cookie is HTTPS only: for direct HTTP access on a trusted local network, set `COOKIE_SECURE=0`.

## Accounts

- Only administrators create accounts. A new account must change its password at first login.
- Deleting an account moves its folder to `users/.deleted/`.
- Recovery: `docker compose run --rm logger python manage.py <command>` with `init-admin`, `reset-password <user>`, `activate <user>`, `set-role <user> admin|user`, `list-users` or `purge-deleted --days N [--dry-run]`.

## Status API

`GET /api/status` on port 8001, disabled by default (`STATUS_API=true`). Read only, aggregated data, no authentication: never route this port through the proxy or tunnel.

## Icons

`/static/logo.svg` and `/static/icon-512.png`, `icon-192.png`, `icon-180.png` are served without login (for Homepage widgets).

## Development

Tests run in CI (`cd logger && python -m pytest`), together with a dependency audit. See [SECURITY.md](SECURITY.md).
