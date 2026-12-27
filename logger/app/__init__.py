import logging
import hmac
import hashlib
import os
import secrets
from datetime import timedelta
from pathlib import Path

from flask import Flask, Response, g, render_template, request
from flask_wtf.csrf import CSRFError, CSRFProtect
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix

csrf = CSRFProtect()
_WEAK_SECRET_MARKERS = ("change-me", "changeme", "dev-change", "secret", "password", "example", "default")

SETUP_HELP = """\
Incomplete setup: no account exists and ADMIN_PASSWORD is not set.
Two safe ways to create the first administrator:
  1) set ADMIN_USERNAME and ADMIN_PASSWORD (15 characters minimum, not a common value) in .env, then restart;
  2) run:  docker compose run --rm logger python manage.py init-admin
     (a random password is shown only once in the terminal and must be changed at first login)."""


class SetupError(RuntimeError):
    """Unsafe or incomplete startup configuration: the application refuses to start."""


# app icons (favicon, Homepage widget...): the only files readable from another origin
ICON_FILES = {"logo.svg", "icon-512.png", "icon-192.png", "icon-180.png"}


def _env_bool(name, default):
    value = os.environ.get(name)
    return default if value is None else value.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name, default):
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        raise SetupError(f"{name} must be an integer.")


def _env_secret(name):
    """Value of NAME or, if NAME_FILE is set, content of that file (Docker/systemd secret kept outside the data volume)."""
    path = os.environ.get(f"{name}_FILE")
    if path:
        try:
            return Path(path).read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise SetupError(f"{name}_FILE illisible : {exc}")
    return os.environ.get(name, "")


def _check_secret_key(value):
    if len(value or "") < 32:
        raise SetupError("SECRET_KEY too short (32 characters minimum). Leave the variable empty: a random key will be generated and "
                         "kept in appdata/.secret_key, or generate one with  python -c \"import secrets; print(secrets.token_hex(32))\"")
    if any(marker in value.lower() for marker in _WEAK_SECRET_MARKERS):
        raise SetupError("Demo or predictable SECRET_KEY refused. Leave the variable empty for a persisted random key.")


def _load_or_create_secret_key():
    from .db import appdata_root
    path = appdata_root() / ".secret_key"
    if path.exists():
        value = path.read_text().strip()
        _check_secret_key(value)
    else:
        value = secrets.token_hex(32)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as handle:
            handle.write(value)
    os.chmod(path, 0o600)
    return value


def create_app(test_config=None, *, require_admin=True):
    os.umask(0o077)                                   # files created as 0600, folders as 0700
    app = Flask(__name__)
    base = Path(app.root_path).parent
    production = os.environ.get("LOGGER_ENV", "production").strip().lower() != "development"
    absolute_hours = _env_int("SESSION_ABSOLUTE_HOURS", 12)
    app.config.from_mapping(
        PRODUCTION=production,
        SECRET_KEY=_env_secret("SECRET_KEY") or None,
        ADMIN_USERNAME=os.environ.get("ADMIN_USERNAME", "admin"),
        ADMIN_PASSWORD=_env_secret("ADMIN_PASSWORD"),
        APPDATA_DIR=os.environ.get("APPDATA_DIR", str(base / "appdata")),
        USERS_DIR=os.environ.get("USERS_DIR", str(base / "users")),
        #  session cookies
        SESSION_COOKIE_NAME="logger_session", SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=_env_bool("COOKIE_SECURE", production), SESSION_COOKIE_PATH="/",
        PERMANENT_SESSION_LIFETIME=timedelta(hours=absolute_hours),
        SESSION_ABSOLUTE_SECONDS=absolute_hours * 3600,
        SESSION_IDLE_SECONDS=_env_int("SESSION_IDLE_MINUTES", 60) * 60,
        REAUTH_SECONDS=_env_int("REAUTH_MINUTES", 10) * 60,
        #  requests
        MAX_CONTENT_LENGTH=_env_int("MAX_UPLOAD_MB", 50) * 1024 * 1024,
        WTF_CSRF_TIME_LIMIT=None,                     # the token is bound to the session, which has its own expiry
        #  network / headers / log
        TRUSTED_PROXIES=_env_int("TRUSTED_PROXIES", 0),
        HSTS_ENABLED=_env_bool("HSTS_ENABLED", False),
        CSP_REPORT_ONLY=_env_bool("CSP_REPORT_ONLY", False),
        SECURITY_LOG_RETENTION_DAYS=_env_int("SECURITY_LOG_RETENTION_DAYS", 180),
        STATUS_API=_env_bool("STATUS_API", False),            # status API (port 8001): disabled by default
    )
    if test_config:
        app.config.update(test_config)
    app.config["APP_VERSION"] = (base / "VERSION").read_text().strip()

    if not app.logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        app.logger.addHandler(handler)
    app.logger.setLevel(logging.INFO)

    n_proxies = app.config["TRUSTED_PROXIES"]
    if n_proxies > 0:                                 # proxy headers are read only if their number is explicitly declared
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=n_proxies, x_proto=n_proxies, x_host=n_proxies)
    if production and not app.config["SESSION_COOKIE_SECURE"]:
        app.logger.warning("COOKIE_SECURE=0 : the session cookie will travel unencrypted (HTTP). Trusted local network only.")

    from .auth import auth_bp, load_logged_in_user
    from .accounts import accounts_bp, init_accounts_db, count_accounts, create_account
    from .converter.views import converter_bp
    from .yamledit import yaml_bp
    from .converter.catalog import ensure_defaults
    from .refdata import init_location_db, init_aircrafts_db
    from .db import startup_lock
    from .main import main_bp
    from .audit import audit_bp
    from .reports import reports_bp
    from .breakdown import breakdown_bp
    from .worldmap import worldmap_bp
    from .graph import graph_bp
    from .hubs import hubs_bp
    from .manual import manual_bp
    from .export import export_bp
    from .securityview import security_bp
    from .status import early_checks, status_bp
    from .entities import entities_bp
    from .profiles_admin import profiles_bp
    from .staging import review_bp
    from .seclog import log_event

    Path(app.config["USERS_DIR"]).mkdir(parents=True, exist_ok=True)

    app.before_request(early_checks)                  # port isolation (status API on 8001 only)
    app.before_request(load_logged_in_user)           # before CSRFProtect: g.user/g.csp_nonce exist for error pages
    csrf.init_app(app)

    with app.app_context(), startup_lock():
        if app.config["SECRET_KEY"]:
            _check_secret_key(app.config["SECRET_KEY"])
        else:
            app.config["SECRET_KEY"] = _load_or_create_secret_key()
        init_accounts_db()
        init_location_db()
        init_aircrafts_db()
        ensure_defaults()
        if require_admin and count_accounts() == 0:
            password = app.config.get("ADMIN_PASSWORD", "")
            if not password:
                raise SetupError(SETUP_HELP)
            try:
                create_account(app.config["ADMIN_USERNAME"], password, role="admin")
            except ValueError as exc:
                raise SetupError(f"ADMIN_PASSWORD / ADMIN_USERNAME refused: {exc}")
            log_event("admin_bootstrap", username=app.config["ADMIN_USERNAME"], reason="created from the environment configuration")
    app.config["ADMIN_PASSWORD"] = ""                 # not kept in the configuration once initialisation is done

    for blueprint in (auth_bp, accounts_bp, converter_bp, yaml_bp, main_bp, audit_bp, reports_bp, breakdown_bp, worldmap_bp, graph_bp, hubs_bp, manual_bp, export_bp, security_bp, entities_bp, profiles_bp, review_bp, status_bp):
        app.register_blueprint(blueprint)

    @app.url_defaults
    def version_static_files(endpoint, values):
        """Adds a version fingerprint to static URLs: browsers and proxies reload them after an update."""
        if endpoint == "static":
            # fingerprint, not the version number: anonymous visitors must not learn the version
            key = str(app.config["SECRET_KEY"]).encode()
            values.setdefault("v", hmac.new(key, app.config["APP_VERSION"].encode(), hashlib.sha256).hexdigest()[:10])

    @app.route("/healthz")
    def healthz():
        return Response("ok", mimetype="text/plain")

    @app.context_processor
    def inject_nonce():
        return {"csp_nonce": g.get("csp_nonce", "")}

    @app.after_request
    def security_headers(response):
        headers, nonce = response.headers, g.get("csp_nonce", "")
        policy = "; ".join([
            "default-src 'self'", f"script-src 'self' 'nonce-{nonce}'", "style-src 'self' 'unsafe-inline'",
            "img-src 'self' data: blob: https://tiles.openfreemap.org", "font-src 'self'", "connect-src 'self' https://tiles.openfreemap.org", "object-src 'none'",
            "base-uri 'none'", "form-action 'self'", "frame-ancestors 'none'"])
        headers.setdefault("Content-Security-Policy-Report-Only" if app.config["CSP_REPORT_ONLY"] else "Content-Security-Policy", policy)
        headers.setdefault("X-Content-Type-Options", "nosniff")
        headers.setdefault("X-Frame-Options", "DENY")
        headers.setdefault("Referrer-Policy", "same-origin")
        headers.setdefault("Permissions-Policy", "accelerometer=(), camera=(), geolocation=(), gyroscope=(), microphone=(), payment=(), usb=()")
        headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        icon = request.endpoint == "static" and (request.view_args or {}).get("filename") in ICON_FILES
        headers.setdefault("Cross-Origin-Resource-Policy", "cross-origin" if icon else "same-origin")
        if request.endpoint != "static":
            headers.setdefault("Cache-Control", "no-store")
        if app.config["HSTS_ENABLED"]:                # behind a TLS proxy the app sees HTTP: sent whenever requested (ignored by browsers over plain HTTP)
            headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        return response

    messages = {400: "Invalid request or expired security token: reload the page and try again.", 401: "Authentification requise.",
                403: "Access denied.", 404: "Page not found.", 405: "Method not allowed.",
                413: "File or request too large.", 429: "Too many requests."}

    def error_response(code, message):
        if request.headers.get("Sec-Fetch-Mode", "navigate") != "navigate":      # fetch()/XHR : texte brut
            return Response(message, status=code, mimetype="text/plain")
        return render_template("error.html", code=code, message=message, request_id=g.get("request_id", "-")), code

    @app.errorhandler(CSRFError)
    def csrf_error(error):
        log_event("csrf_failure", "denied", target=request.endpoint, reason=error.description)
        return error_response(400, messages[400])

    @app.errorhandler(HTTPException)
    def http_error(error):
        return error_response(error.code or 500, messages.get(error.code, "Error."))

    @app.errorhandler(Exception)
    def unhandled_error(error):
        app.logger.exception("Unhandled error (request %s)", g.get("request_id", "-"))
        return error_response(500, "Internal error. Give the reference below to the administrator.")

    return app
