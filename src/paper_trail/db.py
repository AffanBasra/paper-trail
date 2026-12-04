"""Database connection and migrations.

Migrations are plain SQL files in db/migrations, applied in name order.
Each applied file is recorded in public.schema_migrations so it runs only once.
"""

import os
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "db" / "migrations"
APP_SCHEMAS = ["core", "staging", "trail", "procurement"]
# The agent's read-only roles (made in 002_roles.sql) and where each one's login is set.
ROLE_URLS = {"pt_finance": "WAREHOUSE_FINANCE_URL", "pt_procurement": "WAREHOUSE_PROCUREMENT_URL"}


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
    set_role_logins(conn)
    conn.commit()
    return applied


def set_role_logins(conn: psycopg.Connection) -> None:
    """Let each read-only role log in with the password in its URL from .env.

    Keeps passwords out of the migrations. A role whose URL is not set stays NOLOGIN.
    """
    for role, var in ROLE_URLS.items():
        if not os.environ.get(var):
            continue
        parts = conninfo_to_dict(os.environ[var])
        if parts.get("user") != role:
            raise SystemExit(f"{var} must log in as {role}, not {parts.get('user')!r}")
        conn.execute(
            sql.SQL("ALTER ROLE {} LOGIN PASSWORD {}").format(
                sql.Identifier(role), sql.Literal(parts.get("password"))
            )
        )


def reset(conn: psycopg.Connection) -> list[str]:
    """Drop all app schemas and the migration log, then migrate from scratch."""
    for schema in APP_SCHEMAS:
        conn.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
    conn.execute("DROP TABLE IF EXISTS public.schema_migrations")
    conn.commit()
    return migrate(conn)
