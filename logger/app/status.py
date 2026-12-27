"""Read-only status API: GET /api/status, served ONLY on the dedicated port 8001 (never on port 8000).

- Disabled by default: STATUS_API=true in .env to enable it (otherwise everything answers 404). No token.
- Data aggregated over all accounts, with no user name and no detailed flight data.
- Port isolation: on 8001 only this route exists; on 8000 it answers 404 (so it never goes through
  the reverse proxy / tunnel as long as they only point to 8000).
- Result cached for 30 s (a client polling often does not recompute the totals on every request).
"""
import sqlite3
import time
from datetime import datetime, timezone

from flask import Blueprint, Response, current_app, jsonify, request

from . import fields as efields
from .db import accounts_connect, user_root
from .seclog import utc_iso

STATUS_PORT = 8001
CACHE_SECONDS = 30
HOUR_MEASURES = ("total", "single_engine", "multi_engine", "ifr")     # measures of graph/10_hours.yml (edited copy taken into account)
_STARTED = time.time()
_cache = {"key": None, "at": 0.0, "data": None}
_state = {"proxy_warned": False}

status_bp = Blueprint("status", __name__)


def server_port():
    """TCP port on which gunicorn received the request (None outside gunicorn, e.g. in tests)."""
    sock = request.environ.get("gunicorn.socket")
    try:
        return sock.getsockname()[1] if sock is not None else None
    except (AttributeError, OSError, IndexError, TypeError):
        return None


def _not_found():
    return Response("Not found.", status=404, mimetype="text/plain")


def early_checks():
    """Before anything else: isolate the two ports and report an ignored proxy header."""
    on_status_port = server_port() == STATUS_PORT
    if on_status_port != (request.endpoint == "status.status"):
        return _not_found()
    cfg = current_app.config
    if (not on_status_port and not _state["proxy_warned"] and cfg.get("PRODUCTION") and cfg.get("TRUSTED_PROXIES") == 0
            and request.headers.get("X-Forwarded-For")):
        _state["proxy_warned"] = True
        current_app.logger.warning("X-Forwarded-For received while TRUSTED_PROXIES=0: every request seems to come from the proxy IP, "
                                   "so the per-IP login limits are shared by all clients. See .env.example.")
    return None


def _iso(text):
    """"2026-11-30 14:05:09" (UTC, log format) -> ISO 8601; None if missing or unreadable."""
    try:
        return datetime.strptime(str(text), "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).isoformat(timespec="seconds")
    except (TypeError, ValueError):
        return None


def _readonly(path):
    """Read-only SQLite connection, or None if the file does not exist (no file is ever created here)."""
    if not path.is_file():
        return None
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    return conn


def _collect(now):
    from . import graph, workdb          # late imports: these modules import auth, which imports seclog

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


@status_bp.route("/api/status")
def status():
    if not current_app.config.get("STATUS_API"):
        return _not_found()
    return jsonify(snapshot())
