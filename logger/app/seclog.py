"""Security (audit) log and login rate limiting.

Tables in appdata/db/users.db:
  security_events  : structured log (UTC, event, outcome, account, IP, request id, target, reason)
  login_failures   : recent login failures used for limiting (purged after 24 h)

Never a password, cookie, CSRF token or secret in these tables or in the logs.
"""
import hashlib
import hmac
import ipaddress
import json
import re
import time
from datetime import datetime, timezone

from flask import current_app, g, has_request_context, request

from .db import accounts_connect

WINDOW_SECONDS = 15 * 60
DEFAULT_LIMITS = {"pair": 5, "ip": 20, "account": 40}      # failures per window: (account+IP), IP alone, account alone
FLOOD_THRESHOLD = 100                                      # failures in 5 minutes (all sources) -> alert
_CONTROL = re.compile(r"[\x00-\x1f\x7f\x85\u2028\u2029]")
_last_purge = 0.0
_last_flood_alert = 0.0


def now():
    """Single clock (replaceable in tests)."""
    return time.time()


def clean(value, limit=200):
    """Neutralise control characters (CR/LF line injection) and bound the size."""
    return _CONTROL.sub(" ", str(value if value is not None else ""))[:limit]


def utc_iso(ts=None):
    return datetime.fromtimestamp(now() if ts is None else ts, timezone.utc).isoformat(timespec="seconds")


def client_ip():
    """TCP peer address (or the one rewritten by ProxyFix if TRUSTED_PROXIES > 0). Never a raw header."""
    if not has_request_context():
        return "local"
    try:
        return str(ipaddress.ip_address(request.remote_addr or ""))
    except ValueError:
        return "inconnue"


def normalize_username(username):
    return clean(username, 64).strip().lower()


def _tag(name):
    key = str(current_app.config.get("SECRET_KEY") or "").encode("utf-8")
    return hmac.new(key, name.encode("utf-8"), hashlib.sha256).hexdigest()[:8]


def display_username(name, account=None):
    """Name to log for a login attempt: the real account if it exists, otherwise a short fingerprint.
    What is typed in a "user name" field is sometimes a password: it must never be stored as is."""
    if account is None:
        from .accounts import get_account_by_username
        from .db import valid_username
        account = get_account_by_username(name) if valid_username(name) else None
    return account["username"] if account else f"unknown:{_tag(name)}"


def init_security_tables(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS security_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, event TEXT NOT NULL, outcome TEXT NOT NULL,
        account_id INTEGER, username TEXT, ip TEXT, request_id TEXT, target TEXT, reason TEXT)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_security_events_ts ON security_events(ts)")
    conn.execute("""CREATE TABLE IF NOT EXISTS login_failures (
        id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, username TEXT NOT NULL, ip TEXT NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_login_failures_ts ON login_failures(ts)")


def log_event(event, outcome="ok", *, account_id=None, username=None, target=None, reason=None):
    """Record a security event. Never raises to the caller."""
    try:
        if account_id is None and has_request_context() and g.get("user") is not None:
            account_id = g.user["id"]
        record = {
            "ts": utc_iso(), "event": clean(event, 64), "outcome": clean(outcome, 16),
            "account_id": account_id, "username": clean(username, 64) if username else None,
            "ip": client_ip(), "request_id": clean(g.get("request_id", "-"), 32) if has_request_context() else "-",
            "target": clean(target, 120) if target else None, "reason": clean(reason, 200) if reason else None,
        }
        conn = accounts_connect()
        try:
            conn.execute("INSERT INTO security_events (ts,event,outcome,account_id,username,ip,request_id,target,reason)"
                         " VALUES (:ts,:event,:outcome,:account_id,:username,:ip,:request_id,:target,:reason)", record)
            conn.commit()
        finally:
            conn.close()
        current_app.logger.info("security %s", json.dumps(record, ensure_ascii=False))
        maybe_purge()
    except Exception:                                   # the log must never break a request
        current_app.logger.exception("Security log write impossible")


def maybe_purge(force=False):
    """Retention: events > SECURITY_LOG_RETENTION_DAYS days, login failures > 24 h (at most once an hour)."""
    global _last_purge
    t = now()
    if not force and t - _last_purge < 3600:
        return
    _last_purge = t
    days = int(current_app.config.get("SECURITY_LOG_RETENTION_DAYS", 180))
    conn = accounts_connect()
    try:
        conn.execute("DELETE FROM security_events WHERE ts < ?", (utc_iso(t - days * 86400),))
        conn.execute("DELETE FROM login_failures WHERE ts < ?", (t - 86400,))
        conn.commit()
    finally:
        conn.close()


def list_events(limit=300, event=None):
    conn = accounts_connect()
    try:
        if event:
            rows = conn.execute("SELECT * FROM security_events WHERE event=? ORDER BY id DESC LIMIT ?", (event, limit)).fetchall()
        else:
            rows = conn.execute("SELECT * FROM security_events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return rows
    finally:
        conn.close()


#  ---------------- attempt limiting (sliding window) ----------------

def _limits():
    return {**DEFAULT_LIMITS, **current_app.config.get("LOGIN_LIMITS", {})}


def is_blocked(username, ip):
    """True if one of the three limits is reached. Same answer for unknown and existing accounts."""
    limits, since = _limits(), now() - WINDOW_SECONDS
    conn = accounts_connect()
    try:
        pair = conn.execute("SELECT COUNT(*) FROM login_failures WHERE ts>? AND username=? AND ip=?", (since, username, ip)).fetchone()[0]
        by_ip = conn.execute("SELECT COUNT(*) FROM login_failures WHERE ts>? AND ip=?", (since, ip)).fetchone()[0]
        by_account = conn.execute("SELECT COUNT(*) FROM login_failures WHERE ts>? AND username=?", (since, username)).fetchone()[0]
    finally:
        conn.close()
    return pair >= limits["pair"] or by_ip >= limits["ip"] or by_account >= limits["account"]


def record_failure(username, ip):
    """Count a real verification failure (blocked attempts do not extend the block)."""
    global _last_flood_alert
    t = now()
    conn = accounts_connect()
    try:
        conn.execute("INSERT INTO login_failures (ts, username, ip) VALUES (?,?,?)", (t, username, ip))
        conn.commit()
        recent = conn.execute("SELECT COUNT(*) FROM login_failures WHERE ts>?", (t - 300,)).fetchone()[0]
    finally:
        conn.close()
    if recent >= FLOOD_THRESHOLD and t - _last_flood_alert > 300:
        _last_flood_alert = t
        log_event("login_flood_alert", "alert", reason=f"{recent} failures in 5 minutes")


def clear_pair(username, ip):
    """Reset the (account, IP) pair after a successful login."""
    conn = accounts_connect()
    try:
        conn.execute("DELETE FROM login_failures WHERE username=? AND ip=?", (username, ip))
        conn.commit()
    finally:
        conn.close()
