"""Database connection and migrations.

Migrations are plain SQL files in db/migrations, applied in name order.
Each applied file is recorded in public.schema_migrations so it runs only once.
"""

import os
from pathlib import Path

import psycopg

MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "db" / "migrations"
APP_SCHEMAS = ["core", "staging", "trail"]


def database_url() -> str:
    return os.environ["DATABASE_URL"]


def connect(url: str | None = None) -> psycopg.Connection:
    return psycopg.connect(url or database_url())


def migrate(conn: psycopg.Connection) -> list[str]:
    """Apply migrations that have not run yet. Returns the names applied."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS public.schema_migrations ("
        " name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
    )
    done = {row[0] for row in conn.execute("SELECT name FROM public.schema_migrations")}
    applied = []
    for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
        if path.name in done:
            continue
        conn.execute(path.read_text(encoding="utf-8"))
        conn.execute("INSERT INTO public.schema_migrations (name) VALUES (%s)", [path.name])
        applied.append(path.name)
    conn.commit()
    return applied


def reset(conn: psycopg.Connection) -> list[str]:
    """Drop all app schemas and the migration log, then migrate from scratch."""
    for schema in APP_SCHEMAS:
        conn.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
    conn.execute("DROP TABLE IF EXISTS public.schema_migrations")
    conn.commit()
    return migrate(conn)
