"""Recover admin access from the server's shell.

    python -m app.auth.cli create-admin --email E [--name N]
    python -m app.auth.cli list-admins
    python -m app.auth.cli unlock --email E

This is the only way back in when every admin is locked out. The password is
prompted with getpass and never accepted on the command line, so it stays out of
shell history.
"""
from __future__ import annotations

import argparse
import getpass
import sys
from datetime import datetime, timezone
from typing import List, Optional


def _prepare() -> None:
    from app.auth.setup import prepare_auth
    from app.db_setup import prepare_database

    prepare_database(seed_rules=False)
    prepare_auth()


def _create_admin(email: str, name: str) -> int:
    from app.auth import store

    first = getpass.getpass("Password: ")
    second = getpass.getpass("Repeat the password: ")
    if first != second:
        print("The passwords do not match.", file=sys.stderr)
        return 1
    admin = store.create_admin_with_password(email, first, name or "")
    print(f"Admin {admin['email']} is ready. Sign in at /admin/login — you will be asked to choose a new password.")
    return 0


def _list_admins() -> int:
    from app.auth import store

    for a in store.list_admins():
        print(f"{a['email']:<40} {a['status']:<9} {'locked' if a.get('locked') else ''}".rstrip())
    return 0


def _unlock(email: str) -> int:
    from app.auth.context import unscoped
    from app.auth.models import Admin, User
    from app.database import SessionLocal

    email = (email or "").strip().lower()
    found = 0
    with unscoped():
        db = SessionLocal()
        try:
            for model in (Admin, User):
                for row in db.query(model).filter(model.email == email).all():
                    row.failed_logins, row.locked_until = 0, None
                    found += 1
            db.commit()
        finally:
            db.close()
    print("Unlocked." if found else "No account with that email.")
    return 0 if found else 1


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.auth.cli", description="Recover platform admin access.")
    sub = parser.add_subparsers(dest="command", required=True)
    p_create = sub.add_parser("create-admin", help="create an admin, or reset an existing admin's password")
    p_create.add_argument("--email", required=True)
    p_create.add_argument("--name", default="")
    sub.add_parser("list-admins", help="list the platform admins")
    p_unlock = sub.add_parser("unlock", help="clear the sign-in lockout of an account")
    p_unlock.add_argument("--email", required=True)
    args = parser.parse_args(argv)

    from app.auth.store import AuthError

    try:
        _prepare()
        if args.command == "create-admin":
            return _create_admin(args.email, args.name)
        if args.command == "list-admins":
            return _list_admins()
        return _unlock(args.email)
    except AuthError as exc:
        print(exc.message, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
