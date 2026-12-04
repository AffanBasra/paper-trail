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


def cmd_generate(args: argparse.Namespace) -> None:
    from paper_trail.synth.generate import generate, seed_master_data

    out = Path(args.out or f"data/generated/seed_{args.seed}")
    sc = generate(out, args.seed)
    n_docs = len(sc.purchase_orders) + len(sc.grns) + len(sc.invoices)
    print(f"Wrote {n_docs} documents and their ground truth to {out}")
    if not args.no_db:
        with db.connect() as conn:
            db.reset(conn)
            seed_master_data(conn, sc)
        print(f"Reset the database and loaded {len(sc.suppliers)} suppliers, master data only")


def cmd_load_truth(args: argparse.Namespace) -> None:
    from collections import Counter

    from paper_trail.load import load_truth
    from paper_trail.match import three_way_match

    with db.connect() as conn:
        counts = load_truth(conn, Path(args.folder))
        print(f"Loaded new documents: {counts} (already loaded files are skipped)")
        results = three_way_match(conn)
        conn.commit()
    found = Counter(issue.code for issues in results.values() for issue in issues)
    print(f"Three-way match on {len(results)} invoices: {dict(found) or 'no problems'}")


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

    gen = commands.add_parser("generate", help="make the synthetic documents and seed the DB")
    gen.add_argument("--seed", type=int, default=42)
    gen.add_argument("--out", help="output folder (default data/generated/seed_<seed>)")
    gen.add_argument("--no-db", action="store_true", help="write files only, do not touch the DB")
    gen.set_defaults(func=cmd_generate)

    truth = commands.add_parser(
        "load-truth", help="load ground truth into the DB as if extraction were perfect"
    )
    truth.add_argument("--folder", default="data/generated/seed_42")
    truth.set_defaults(func=cmd_load_truth)

    args = parser.parse_args(argv)
    args.func(args)
