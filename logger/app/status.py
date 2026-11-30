"""API de statut en lecture seule : GET /api/status, servie UNIQUEMENT sur le port dédié 8001 (jamais sur le port 8000).

- Désactivée tant que STATUS_API_TOKEN n'est pas défini (32 caractères minimum) : tout répond 404.
- Authentification : en-tête « Authorization: Bearer <jeton> » (comparaison en temps constant).
- Données agrégées de tous les comptes, sans aucun nom d'utilisateur ni donnée de vol détaillée.
- Cloisonnement par port : sur 8001 seule cette route existe ; sur 8000 elle répond 404 (elle ne passe donc jamais
  par le reverse proxy / le tunnel si celui-ci ne pointe que vers 8000).
- Résultat mis en cache 30 s (un client qui interroge souvent ne recalcule pas les totaux à chaque requête).
"""
import hmac
import sqlite3
import time
from datetime import datetime, timezone

from flask import Blueprint, Response, current_app, jsonify, request

from . import fields as efields
from .db import accounts_connect, user_root
from .seclog import log_event, utc_iso

STATUS_PORT = 8001
CACHE_SECONDS = 30
HOUR_MEASURES = ("total", "single_engine", "multi_engine", "ifr")     # mesures de graph/10_hours.yml (copie éditée prise en compte)
_STARTED = time.time()
_cache = {"key": None, "at": 0.0, "data": None}
_state = {"proxy_warned": False, "denied_logged": 0.0}

status_bp = Blueprint("status", __name__)


def server_port():
    """Port TCP sur lequel gunicorn a reçu la requête (None hors gunicorn, par exemple en test)."""
    sock = request.environ.get("gunicorn.socket")
    try:
        return sock.getsockname()[1] if sock is not None else None
    except (AttributeError, OSError, IndexError, TypeError):
        return None


def _not_found():
    return Response("Not found.", status=404, mimetype="text/plain")


def early_checks():
    """Avant tout le reste : cloisonne les deux ports et signale un en-tête de proxy ignoré."""
    on_status_port = server_port() == STATUS_PORT
    if on_status_port != (request.endpoint == "status.status"):
        return _not_found()
    cfg = current_app.config
    if (not on_status_port and not _state["proxy_warned"] and cfg.get("PRODUCTION") and cfg.get("TRUSTED_PROXIES") == 0
            and request.headers.get("X-Forwarded-For")):
        _state["proxy_warned"] = True
        current_app.logger.warning("X-Forwarded-For reçu alors que TRUSTED_PROXIES=0 : toutes les requêtes semblent venir de l'IP du proxy, "
                                   "les limites de connexion par IP sont donc communes à tous les clients. Voir .env.example.")
    return None


def _iso(text):
    """« 2026-11-30 14:05:09 » (UTC, format du journal) -> ISO 8601 ; None si absent ou illisible."""
    try:
        return datetime.strptime(str(text), "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).isoformat(timespec="seconds")
    except (TypeError, ValueError):
        return None


def _readonly(path):
    """Connexion SQLite en lecture seule, ou None si le fichier n'existe pas (aucun fichier n'est jamais créé ici)."""
    if not path.is_file():
        return None
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    return conn


def _collect(now):
    from . import graph, workdb          # imports tardifs : ces modules importent auth, qui importe seclog

    conn = accounts_connect()
    try:
        accounts = conn.execute("SELECT username, role, active FROM accounts").fetchall()
        since = utc_iso(now - 86400)
        failed = conn.execute("SELECT COUNT(*) FROM security_events WHERE event='login_failure' AND ts>?", (since,)).fetchone()[0]
        alerts = conn.execute("SELECT COUNT(*) FROM security_events WHERE outcome='alert' AND ts>?", (since,)).fetchone()[0]
        last_login = conn.execute("SELECT MAX(ts) FROM security_events WHERE event='login_success'").fetchone()[0]
    finally:
        conn.close()

    measures, _charts, _problems = graph.load_graphs()
    wanted = [name for name in HOUR_MEASURES if name in measures]
    hours = {name: 0.0 for name in wanted}
    flights, last_flight, last_import, last_convert = 0, "", "", ""
    for account in accounts:
        try:
            root = user_root(account["username"])
        except ValueError:
            continue
        logbook = _readonly(root / f"{account['username']}_logbook.db")
        if logbook is not None:
            try:
                for row in efields.work_rows(logbook):
                    flights += 1
                    env = {str(k).lower(): v for k, v in row.items()}
                    for name in wanted:
                        try:
                            hours[name] += float(workdb._eval(measures[name], env, lambda _m: None) or 0)
                        except (TypeError, ValueError, ArithmeticError):
                            pass
                    day = str(env.get("date") or "")[:10]
                    if len(day) == 10 and day[:4].isdigit():
                        last_flight = max(last_flight, day)
            except sqlite3.Error:
                pass
            finally:
                logbook.close()
        journal = _readonly(root / f"{account['username']}_journal.db")
        if journal is not None:
            try:
                last_import = max(last_import, journal.execute("SELECT MAX(created_at) FROM journal WHERE kind='import'").fetchone()[0] or "")
                last_convert = max(last_convert, journal.execute("SELECT MAX(created_at) FROM journal WHERE kind='convert'").fetchone()[0] or "")
            except sqlite3.Error:
                pass
            finally:
                journal.close()

    return {
        "app": "logger",
        "version": current_app.config["APP_VERSION"],
        "status": "ok",
        "generated_at": utc_iso(now),
        "uptime_seconds": int(now - _STARTED),
        "accounts": {"total": len(accounts), "active": sum(1 for a in accounts if a["active"]),
                     "admins": sum(1 for a in accounts if a["role"] == "admin" and a["active"])},
        "logbook": {"flights": flights, "hours": {name: round(value, 2) for name, value in hours.items()},
                    "last_flight_date": last_flight or None},
        "activity": {"last_import_at": _iso(last_import), "last_conversion_at": _iso(last_convert)},
        "security": {"last_login_at": last_login, "failed_logins_24h": failed, "alerts_24h": alerts},
    }


def snapshot():
    cfg, now = current_app.config, time.time()
    key = (cfg["APPDATA_DIR"], cfg["USERS_DIR"])
    if _cache["data"] is None or _cache["key"] != key or now - _cache["at"] >= CACHE_SECONDS:
        _cache.update(key=key, at=now, data=_collect(now))
    return _cache["data"]


def _denied():
    """401 ; l'événement n'est journalisé qu'une fois par minute (pas d'inondation du journal)."""
    now = time.time()
    if now - _state["denied_logged"] > 60:
        _state["denied_logged"] = now
        log_event("status_api_denied", "denied")
    return Response("Unauthorized.", status=401, mimetype="text/plain", headers={"WWW-Authenticate": 'Bearer realm="logger-status"'})


@status_bp.route("/api/status")
def status():
    token = current_app.config.get("STATUS_API_TOKEN") or ""
    if not token:
        return _not_found()
    header = request.headers.get("Authorization", "")
    given = header[7:].strip() if header[:7].lower() == "bearer " else ""
    if not hmac.compare_digest(given.encode("utf-8"), token.encode("utf-8")):
        return _denied()
    return jsonify(snapshot())
