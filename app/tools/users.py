"""Create the first administrator (design §16.1). Later users are added on the Users page.

Usage:
  python -m app.tools.users create-admin [--email admin@example.com] [--name "Admin Name"]

A missing email or name is asked for. The password is asked for twice and never echoed or
passed as an argument.
"""

import argparse
import getpass
import sys

from app.dashboard.users import AccountError, create_user
from app.db.session import transaction


def create_admin(email: str, name: str) -> int:
    email = email or input("Email: ")
    name = name or input("Name: ")
    password = getpass.getpass("Password: ")
    if getpass.getpass("Repeat password: ") != password:
        raise AccountError("The passwords do not match.")
    with transaction() as session:
        return create_user(session, email, name, "admin", password, actor_id=None).id


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.tools.users")
    commands = parser.add_subparsers(dest="command", required=True)
    admin = commands.add_parser("create-admin", help="create an administrator account")
    admin.add_argument("--email", default="", help="asked for if missing")
    admin.add_argument("--name", default="", help="asked for if missing")
    args = parser.parse_args(argv)
    try:
        user_id = create_admin(args.email, args.name)
    except AccountError as exc:
        print(f"Not created: {exc}", file=sys.stderr)
        return 1
    print(f"Created administrator {user_id}.")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
