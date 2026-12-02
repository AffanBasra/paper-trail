"""Command line entry point: `paper-trail <command>`."""

import argparse
import os
from pathlib import Path

from paper_trail import db


def load_dotenv(path: Path = Path(".env")) -> None:
    """Read KEY=VALUE lines from .env into the environment (real env vars win)."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())


def cmd_db_migrate(args: argparse.Namespace) -> None:
    with db.connect() as conn:
        applied = db.migrate(conn)
    print(f"Applied {len(applied)} migration(s): {', '.join(applied) or 'none'}")


def cmd_db_reset(args: argparse.Namespace) -> None:
    with db.connect() as conn:
        applied = db.reset(conn)
    print(f"Reset database. Applied: {', '.join(applied)}")


def main(argv: list[str] | None = None) -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(prog="paper-trail")
    commands = parser.add_subparsers(required=True)

    db_parser = commands.add_parser("db", help="database commands")
    db_commands = db_parser.add_subparsers(required=True)
    db_commands.add_parser("migrate", help="apply new migrations").set_defaults(func=cmd_db_migrate)
    db_commands.add_parser("reset", help="drop everything and migrate again").set_defaults(
        func=cmd_db_reset
    )

    args = parser.parse_args(argv)
    args.func(args)
