import psycopg
import pytest

from paper_trail import db

EXPECTED_TABLES = {
    "core.suppliers",
    "core.supplier_aliases",
    "core.products",
    "core.purchase_orders",
    "core.po_lines",
    "core.grns",
    "core.grn_lines",
    "core.invoices",
    "core.invoice_lines",
    "staging.extractions",
    "trail.documents",
    "trail.field_provenance",
    "trail.review_queue",
    "trail.runs",
}


def test_all_tables_exist(conn):
    rows = conn.execute(
        "SELECT table_schema || '.' || table_name FROM information_schema.tables"
        " WHERE table_schema IN ('core', 'staging', 'trail')"
    ).fetchall()
    assert {r[0] for r in rows} == EXPECTED_TABLES


def test_migrate_twice_applies_nothing_the_second_time(conn):
    assert db.migrate(conn) == []


def test_reset_twice_works(conn):
    db.reset(conn)
    assert db.reset(conn) == ["001_warehouse.sql", "002_roles.sql"]


def test_same_document_cannot_be_loaded_twice(conn):
    insert = (
        "INSERT INTO trail.documents (sha256, file_path, doc_type)"
        " VALUES ('abc', 'a.pdf', 'invoice')"
    )
    conn.execute(insert)
    with pytest.raises(psycopg.errors.UniqueViolation):
        conn.execute(insert)
    conn.rollback()
