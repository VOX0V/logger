"""Command-line administration (recovery without bypassing the security controls).

    python manage.py init-admin [--username admin]   first administrator (random password shown ONCE)
    python manage.py reset-password <user>           new random password (shown ONCE, to change at login)
    python manage.py list-users                      accounts, roles and state
    python manage.py activate <user>                 reactivate a disabled account
    python manage.py set-role <user> <admin|user>    change the role (revokes their sessions)
    python manage.py purge-deleted --days N [--dry-run]    permanently delete users/.deleted/ older than N days

Generated passwords are written to the terminal's standard output only, never to logs.
"""
import argparse
import sys

from app import create_app
from app import passwords


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    init = sub.add_parser("init-admin"); init.add_argument("--username", default="admin")
    reset = sub.add_parser("reset-password"); reset.add_argument("username")
    sub.add_parser("list-users")
    act = sub.add_parser("activate"); act.add_argument("username")
    role = sub.add_parser("set-role"); role.add_argument("username"); role.add_argument("role", choices=["admin", "user"])
    purge = sub.add_parser("purge-deleted"); purge.add_argument("--days", type=int, required=True); purge.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    app = create_app(require_admin=False)
    with app.app_context():
        from app.accounts import (count_accounts, create_account, get_account_by_username, list_accounts, set_active, set_password, set_role)
        from app.seclog import log_event
        if args.command == "init-admin":
            if count_accounts() > 0:
                print("Already initialised: accounts exist. Use reset-password to recover access.", file=sys.stderr)
                return 1
            password = passwords.generate_password()
            create_account(args.username, password, role="admin", must_change=True)
            log_event("admin_bootstrap", username=args.username, reason="created with manage.py init-admin")
            print(f"Administrator \"{args.username}\" created.\nInitial password (shown only once): {password}\n"
                  "It must be changed at first login.")
        elif args.command == "reset-password":
            account = get_account_by_username(args.username)
            if not account:
                print("Compte introuvable.", file=sys.stderr)
                return 1
            password = passwords.generate_password()
            set_password(account["id"], password, must_change=True)       # also revokes all their sessions
            log_event("password_reset_cli", target=account["username"], reason="sessions revoked")
            print(f"New password for \"{account['username']}\" (shown only once): {password}\n"
                  "It must be changed at next login; all their sessions have been revoked.")
        elif args.command in ("activate", "set-role"):
            account = get_account_by_username(args.username)
            if not account:
                print("Compte introuvable.", file=sys.stderr)
                return 1
            try:
                if args.command == "activate":
                    set_active(account["id"], True)
                    log_event("account_enable", target=account["username"], reason="manage.py activate")
                    print(f"Account \"{account['username']}\" reactivated.")
                else:
                    set_role(account["id"], args.role)
                    log_event("account_role_change", target=account["username"], reason=f"manage.py set-role {args.role}")
                    print(f"Role of \"{account['username']}\": {args.role} (sessions revoked if the role changed).")
            except ValueError as exc:
                print(str(exc), file=sys.stderr)
                return 1
        elif args.command == "purge-deleted":
            if args.days < 1:
                print("--days doit valoir au moins 1.", file=sys.stderr)
                return 1
            from app.db import purge_deleted
            names = purge_deleted(args.days, dry_run=args.dry_run)
            if not args.dry_run and names:
                log_event("deleted_purge", reason=f"{len(names)} folder(s) older than {args.days} days deleted (manage.py)")
            print(f"{'To delete' if args.dry_run else 'Deleted'} ({len(names)}): " + (", ".join(names) or "none"))
        else:
            for a in list_accounts():
                print(f"{a['username']:<32} {a['role']:<6} {'active' if a['active'] else 'DISABLED'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
