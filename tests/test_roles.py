"""The agent's read-only roles, checked with raw SQL and through safe-warehouse-mcp itself."""

import asyncio
import json
import os

import psycopg
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from paper_trail import db
from paper_trail.load import load_truth
from paper_trail.warehouse import ROLES, server_config

HIDDEN = {  # tax and payable amounts procurement must not see
    "core.invoices": {"sales_tax", "further_tax", "extra_tax", "st_withheld", "fed", "total"},
    "core.invoice_lines": {"sales_tax_rate", "sales_tax"},
}


@pytest.fixture
def login(conn, monkeypatch):
    """Returns role -> URL of the test database as that role, with logins switched on.

    Reuses the password from .env when it is set, so running the tests does not change
    the password your dev MCP server logs in with (roles are shared by both databases).
    """

    def url(role: str) -> str:
        user, var, _ = ROLES[role]
        given = os.environ.get(var)
        password = conninfo_to_dict(given)["password"] if given else "test-only"
        result = make_conninfo(os.environ["TEST_DATABASE_URL"], user=user, password=password)
        monkeypatch.setenv(var, result)
        db.set_role_logins(conn)
        conn.commit()
        return result

    return url


def test_procurement_cannot_read_tax_even_with_raw_sql(conn, login, generated):
    load_truth(conn, generated)
    with psycopg.connect(login("procurement")) as as_procurement:
        for table, columns in HIDDEN.items():
            for column in columns:
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    as_procurement.execute(f"SELECT {column} FROM {table}")
                as_procurement.rollback()
                view = table.replace("core.", "procurement.")
                with pytest.raises(psycopg.errors.UndefinedColumn):
                    as_procurement.execute(f"SELECT {column} FROM {view}")
                as_procurement.rollback()
        # Not through the paper trail either: no extracted tax value is visible.
        seen = as_procurement.execute(
            "SELECT DISTINCT target_table, target_column FROM procurement.field_provenance"
        ).fetchall()
        assert seen and not [(t, c) for t, c in seen if c in HIDDEN.get(t, set())]
        # A failing cast on a hidden row would print its value in the error, so the
        # view's own filter must run first: this returns no rows instead of raising.
        assert not as_procurement.execute(
            "SELECT 1 FROM procurement.field_provenance"
            " WHERE target_column = 'sales_tax' AND extracted_value::int = 0"
        ).fetchall()
        assert as_procurement.execute("SELECT count(*) FROM procurement.invoices").fetchone()[0]


def test_the_row_hiding_view_is_a_security_barrier(conn):
    options = conn.execute(
        "SELECT reloptions FROM pg_class WHERE oid = 'procurement.field_provenance'::regclass"
    ).fetchone()[0]
    assert "security_barrier=true" in options


def test_views_hide_exactly_the_columns_the_trail_hides(conn):
    """If a tax column is added to core later, it must be hidden in both places."""
    for table, hidden in HIDDEN.items():
        schema, name = table.split(".")
        core, view = (
            {
                r[0]
                for r in conn.execute(
                    "SELECT column_name FROM information_schema.columns"
                    " WHERE table_schema = %s AND table_name = %s",
                    [s, name],
                )
            }
            for s in (schema, "procurement")
        )
        assert core - view == hidden


def test_finance_reads_tax_but_not_staging_and_cannot_write(conn, login, generated):
    load_truth(conn, generated)
    with psycopg.connect(login("finance")) as as_finance:
        assert as_finance.execute("SELECT sum(sales_tax) FROM core.invoices").fetchone()[0] > 0
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            as_finance.execute("SELECT * FROM staging.extractions")
        as_finance.rollback()
        with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
            as_finance.execute("UPDATE core.invoices SET total = 0")


async def call(config: dict, tool: str, arguments: dict):
    server = StdioServerParameters(command=config["command"], args=config["args"], env={
        **os.environ, **config["env"]})  # fmt: skip
    async with stdio_client(server) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        return await session.call_tool(tool, arguments)


def test_agent_sees_only_its_role_through_mcp(conn, login):
    login("procurement")
    listed = asyncio.run(call(server_config("procurement"), "list_tables", {}))
    tables = json.loads(listed.content[0].text)["tables"]
    assert tables and {t["schema"] for t in tables} == {"procurement"}

    denied = asyncio.run(
        call(
            server_config("procurement"), "run_query", {"query": "SELECT total FROM core.invoices"}
        )
    )
    assert denied.is_error
