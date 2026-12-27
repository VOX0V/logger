"""Account management: global database appdata/db/users.db, independent from each user's data.

Security: Argon2id hashing (old hashes migrated at login), password policy, accounts that can be
disabled, session version (immediate revocation), protected last administrator, recent re-authentication
for every sensitive operation, audit log.
"""
import re
import sqlite3
from datetime import datetime, timezone

from flask import Blueprint, render_template, request, redirect, url_for, flash, g, session

from . import passwords
from .auth import admin_required, login_required, fresh_login_required, start_session, verify_with_throttle
from .db import accounts_connect, accounts_db_path, archive_user_dir, valid_username
from .models import init_user_db
from .seclog import init_security_tables, log_event

accounts_bp = Blueprint("accounts", __name__, url_prefix="/accounts")
ROLES = ("admin", "user")
#  profile actions refused until the temporary password has been changed (account created or reset by an admin)
_PROFILE_ACTIONS = {"email", "pilot", "qualification_add", "qualification_delete", "license_upload", "license_delete"}

#  columns added after version 0.1.x (automatic migration, with a backup first)
_NEW_COLUMNS = {
    "email": "TEXT",
    "active": "INTEGER NOT NULL DEFAULT 1",
    "session_version": "INTEGER NOT NULL DEFAULT 0",
    "must_change": "INTEGER NOT NULL DEFAULT 0",
    "password_changed_at": "TEXT",
}


def _now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _backup_accounts_db():
    """Consistent copy of users.db before any schema migration (rollback plan)."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    target = accounts_db_path().with_name(f"users.db.pre-migration-{stamp}.bak")
    source, dest = accounts_connect(), sqlite3.connect(target)
    try:
        source.backup(dest)
    finally:
        dest.close(); source.close()
    return target


def init_accounts_db():
    conn = accounts_connect()
    conn.execute("""CREATE TABLE IF NOT EXISTS accounts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT NOT NULL UNIQUE,
        password_hash TEXT NOT NULL,
        role TEXT NOT NULL DEFAULT 'user',
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        email TEXT,
        active INTEGER NOT NULL DEFAULT 1,
        session_version INTEGER NOT NULL DEFAULT 0,
        must_change INTEGER NOT NULL DEFAULT 0,
        password_changed_at TEXT
    )""")
    existing = {r[1] for r in conn.execute("PRAGMA table_info(accounts)")}
    missing = {k: v for k, v in _NEW_COLUMNS.items() if k not in existing}
    if missing:
        conn.commit(); conn.close()
        _backup_accounts_db()
        conn = accounts_connect()
        for name, decl in missing.items():
            conn.execute(f"ALTER TABLE accounts ADD COLUMN {name} {decl}")
    duplicates = [r[0] for r in conn.execute("SELECT lower(username) FROM accounts GROUP BY lower(username) HAVING COUNT(*) > 1")]
    if duplicates:                                          # never start without the uniqueness guarantee
        conn.commit(); conn.close()
        from . import SetupError
        raise SetupError("Duplicate accounts (case ignored): " + ", ".join(sorted(duplicates)) + ". Rename or delete the duplicates in users.db, then restart.")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_accounts_username_nocase ON accounts(username COLLATE NOCASE)")
    init_security_tables(conn)
    conn.commit(); conn.close()


def count_accounts():
    conn = accounts_connect(); n = conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]; conn.close(); return n


def list_accounts():
    conn = accounts_connect()
    rows = conn.execute("SELECT id, username, role, active, must_change, created_at FROM accounts ORDER BY username").fetchall()
    conn.close(); return rows


def get_account_by_id(account_id):
    conn = accounts_connect()
    row = conn.execute("SELECT * FROM accounts WHERE id=?", (account_id,)).fetchone()
    conn.close(); return row


def get_account_by_username(username):
    conn = accounts_connect()
    row = conn.execute("SELECT * FROM accounts WHERE username=? COLLATE NOCASE", (username,)).fetchone()
    conn.close(); return row


def create_account(username, password, role="user", *, must_change=False):
    username = (username or "").strip()
    if not valid_username(username):
        raise ValueError("Invalid username (3-32 characters, letters/digits/_/-).")
    if role not in ROLES:
        raise ValueError("Invalid role.")
    passwords.check_policy(password, username)
    if get_account_by_username(username):
        raise ValueError("This username already exists.")
    conn = accounts_connect()
    try:
        conn.execute("INSERT INTO accounts (username, password_hash, role, must_change, password_changed_at) VALUES (?,?,?,?,?)",
                     (username, passwords.hash_password(password), role, 1 if must_change else 0, _now_iso()))
        conn.commit()
    except sqlite3.IntegrityError:
        raise ValueError("This username already exists.")
    finally:
        conn.close()
    archive_user_dir(username)      # orphan folder of an old account with the same name: set aside, never inherited
    init_user_db(username)
    return get_account_by_username(username)


def _bump_sessions(conn, account_id):
    conn.execute("UPDATE accounts SET session_version = session_version + 1 WHERE id=?", (account_id,))


def set_password(account_id, new_password, *, must_change=False):
    """Change the password and revoke ALL sessions of the account."""
    account = get_account_by_id(account_id)
    if not account:
        raise ValueError("Account not found.")
    passwords.check_policy(new_password, account["username"])
    conn = accounts_connect()
    conn.execute("UPDATE accounts SET password_hash=?, must_change=?, password_changed_at=? WHERE id=?",
                 (passwords.hash_password(new_password), 1 if must_change else 0, _now_iso(), account_id))
    _bump_sessions(conn, account_id)
    conn.commit(); conn.close()


def revoke_sessions(account_id):
    conn = accounts_connect(); _bump_sessions(conn, account_id); conn.commit(); conn.close()


def set_email(account_id, email):
    """E-mail address of the logbook owner (printed at the bottom of the pages). Empty = clear."""
    email = (email or "").strip()
    if email and (len(email) > 254 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email)):
        raise ValueError("Invalid email address.")
    conn = accounts_connect()
    conn.execute("UPDATE accounts SET email=? WHERE id=?", (email or None, account_id))
    conn.commit(); conn.close()


def _is_last_active_admin(conn, account):
    """True if this account is the last active administrator (read in the current transaction)."""
    if not (account["role"] == "admin" and account["active"]):
        return False
    return conn.execute("SELECT COUNT(*) FROM accounts WHERE role='admin' AND active=1 AND id!=?", (account["id"],)).fetchone()[0] == 0


def _locked_account(conn, account_id):
    """Open an immediate write transaction (SQLite lock) and re-read the account inside it: two administrators
    cannot remove each other's rights at the same time (the "last admin" check and the change are atomic)."""
    conn.execute("BEGIN IMMEDIATE")
    account = conn.execute("SELECT * FROM accounts WHERE id=?", (account_id,)).fetchone()
    if not account:
        raise ValueError("Account not found.")
    return account


def set_role(account_id, role):
    if role not in ROLES:
        raise ValueError("Invalid role.")
    conn = accounts_connect()
    try:
        account = _locked_account(conn, account_id)
        if role == account["role"]:
            return
        if role != "admin" and _is_last_active_admin(conn, account):
            raise ValueError("Cannot remove the last administrator.")
        conn.execute("UPDATE accounts SET role=? WHERE id=?", (role, account_id))
        _bump_sessions(conn, account_id)                      # privilege change: existing sessions are revoked
        conn.commit()
    finally:
        conn.close()


def set_active(account_id, active):
    conn = accounts_connect()
    try:
        account = _locked_account(conn, account_id)
        if bool(account["active"]) == bool(active):
            return
        if not active and _is_last_active_admin(conn, account):
            raise ValueError("Cannot deactivate the last administrator.")
        conn.execute("UPDATE accounts SET active=? WHERE id=?", (1 if active else 0, account_id))
        if not active:
            _bump_sessions(conn, account_id)
        conn.commit()
    finally:
        conn.close()


def delete_account(account_id):
    conn = accounts_connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        account = conn.execute("SELECT * FROM accounts WHERE id=?", (account_id,)).fetchone()
        if not account:
            return None
        if _is_last_active_admin(conn, account):
            raise ValueError("Cannot delete the last administrator.")
        conn.execute("DELETE FROM accounts WHERE id=?", (account_id,))
        conn.commit()
    finally:
        conn.close()
    archive_user_dir(account["username"])                 # data set aside (users/.deleted/), not erased
    return account


def verify_password(account, password, *, upgrade=True):
    """Verify a password; for an unknown account, spend the same time (no leak through response time).
    A valid old hash is replaced by an Argon2id hash with the current parameters."""
    if not account:
        passwords.burn(password if isinstance(password, str) else "")
        return False
    ok = passwords.verify(account["password_hash"], password)
    if ok and upgrade and passwords.needs_rehash(account["password_hash"]):
        conn = accounts_connect()
        conn.execute("UPDATE accounts SET password_hash=? WHERE id=?", (passwords.hash_password(password), account["id"]))
        conn.commit(); conn.close()
    return ok


# --- Routes ---

@accounts_bp.route("/me", methods=["GET", "POST"])
@login_required
def me():
    if request.method == "POST":
        action = request.form.get("action")
        if g.user["must_change"] and action in _PROFILE_ACTIONS:
            flash("Choose a new password first.")
            return redirect(url_for("accounts.me"))
        if action == "email":
            try:
                set_email(g.user["id"], request.form.get("email", ""))
                flash("Email address saved.")
            except ValueError as exc:
                flash(str(exc))
            return redirect(url_for("accounts.me"))
        if action == "pilot":
            from .converter import catalog
            catalog.save_profile(request.form.get("pilot_name", ""), request.form.get("first_name", ""),
                                 request.form.get("employee_number", ""), g.username,
                                 license_number=request.form.get("license_number", ""), phone=request.form.get("phone", ""))
            flash("Identity saved. Click Refresh in logbook.db to apply the family name.")
            return redirect(url_for("accounts.me"))
        if action in ("qualification_add", "qualification_delete"):
            from datetime import date
            from .converter import catalog
            items = catalog.load_qualifications(g.username)
            if action == "qualification_add":
                name, expiry = request.form.get("name", "").strip(), request.form.get("expiry", "").strip()
                try:
                    date.fromisoformat(expiry)
                except ValueError:
                    expiry = ""
                if not name or not expiry:
                    flash("Enter the qualification name and a valid expiry date.")
                else:
                    catalog.save_qualifications(items + [{"name": name, "expiry": expiry}], g.username)
                    flash("Qualification added.")
            else:
                try:
                    del items[int(request.form.get("index", ""))]
                    catalog.save_qualifications(items, g.username)
                    flash("Qualification deleted.")
                except (ValueError, IndexError):
                    flash("Qualification not found.")
            return redirect(url_for("accounts.me"))
        if action == "license_upload":
            from . import license_image
            file = request.files.get("file")
            try:
                license_image.save(file.read(license_image.MAX_BYTES + 1) if file else b"", g.username)
                flash("License image saved.")
            except ValueError as exc:
                flash(str(exc))
            return redirect(url_for("accounts.me"))
        if action == "license_delete":
            from . import license_image
            license_image.delete(g.username)
            flash("License image deleted.")
            return redirect(url_for("accounts.me"))
        current = request.form.get("current_password", "")
        new = request.form.get("new_password", "")
        confirm = request.form.get("confirm_password", "")
        if not verify_with_throttle(g.user, current, event="password_change"):
            flash("Current password incorrect (or too many attempts, try again later).")
        elif new != confirm:
            flash("The confirmation does not match the new password.")
        else:
            try:
                set_password(g.user["id"], new)
            except ValueError as exc:
                flash(str(exc))
            else:
                start_session(get_account_by_id(g.user["id"]))      # fresh session; the other sessions are revoked
                log_event("password_change", account_id=g.user["id"], username=g.username, reason="other sessions revoked")
                flash("Password changed. Your other sessions have been signed out.")
        return redirect(url_for("accounts.me"))
    from .converter import catalog
    from datetime import date
    today = date.today()
    quals = [dict(q, days=(date.fromisoformat(q["expiry"]) - today).days) for q in catalog.load_qualifications(g.username)
             if len(q["expiry"]) == 10]
    from . import license_image
    return render_template("account_me.html", profile=catalog.load_profile(g.username), quals=quals,
                           license_url=license_image.url(g.username))


@accounts_bp.route("/me/license")
@login_required
def license_image_file():
    from flask import abort, send_file
    from . import license_image
    found = license_image.find(g.username)
    if not found:
        abort(404)
    path, mime = found
    response = send_file(path, mimetype=mime, conditional=True)
    response.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "private, max-age=3600"
    return response


@accounts_bp.route("/me/revoke-sessions", methods=["POST"])
@login_required
def revoke_my_sessions():
    account_id = g.user["id"]
    revoke_sessions(account_id)
    log_event("sessions_revoked", account_id=account_id, username=g.username, target="self")
    session.clear()
    flash("All your sessions have been signed out. Sign in again.")
    return redirect(url_for("auth.login"))


@accounts_bp.route("")
@admin_required
def list_view():
    return render_template("accounts_list.html", accounts=list_accounts())


@accounts_bp.route("/new", methods=["GET", "POST"])
@admin_required
@fresh_login_required
def new_account():
    if request.method == "POST":
        try:
            role = request.form.get("role", "user")
            account = create_account(request.form.get("username", ""), request.form.get("password", ""), role, must_change=True)
            log_event("account_create", target=f"{account['username']} role={role}")
            flash("Account created. The user will have to choose a new password at first sign-in.")
            return redirect(url_for("accounts.list_view"))
        except ValueError as exc:
            flash(str(exc))
    return render_template("account_form.html", account=None)


@accounts_bp.route("/<int:account_id>/edit", methods=["GET", "POST"])
@admin_required
@fresh_login_required
def edit_account(account_id):
    account = get_account_by_id(account_id)
    if not account:
        flash("Account not found."); return redirect(url_for("accounts.list_view"))
    is_self = account_id == g.user["id"]
    if request.method == "POST":
        try:
            new_password = request.form.get("password", "")
            role = request.form.get("role", account["role"])
            active = request.form.get("active") == "1"
            if is_self and (role != account["role"] or not active):
                raise ValueError("You cannot change your own role or deactivate your own account.")
            if new_password:
                if is_self:
                    raise ValueError("To change your own password, use “My account”.")
                set_password(account_id, new_password, must_change=True)
                log_event("password_reset_by_admin", target=account["username"])
            if role != account["role"]:
                set_role(account_id, role)
                log_event("account_role_change", target=account["username"], reason=f"{account['role']} -> {role}")
            if bool(account["active"]) != active:
                set_active(account_id, active)
                log_event("account_enable" if active else "account_disable", target=account["username"])
            flash("Account updated.")
            return redirect(url_for("accounts.list_view"))
        except ValueError as exc:
            flash(str(exc))
    return render_template("account_form.html", account=account)


@accounts_bp.route("/<int:account_id>/revoke-sessions", methods=["POST"])
@admin_required
@fresh_login_required
def revoke_account_sessions(account_id):
    account = get_account_by_id(account_id)
    if not account:
        flash("Account not found."); return redirect(url_for("accounts.list_view"))
    revoke_sessions(account_id)
    log_event("sessions_revoked", target=account["username"])
    flash("Sessions revoked." if account_id != g.user["id"] else "Sessions revoked (yours will be invalidated).")
    return redirect(url_for("accounts.list_view"))


@accounts_bp.route("/<int:account_id>/delete", methods=["POST"])
@admin_required
@fresh_login_required
def delete_account_route(account_id):
    if account_id == g.user["id"]:
        flash("You cannot delete your own account.")
        return redirect(url_for("accounts.list_view"))
    try:
        account = delete_account(account_id)
        if account:
            log_event("account_delete", target=account["username"], reason="data archived in users/.deleted/")
        flash("Account deleted. Its data was set aside in users/.deleted/ (not erased).")
    except ValueError as exc:
        flash(str(exc))
    return redirect(url_for("accounts.list_view"))
