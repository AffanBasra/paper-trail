import json

from paper_trail.load import (
    HEADER_COLUMNS,
    LINE_COLUMNS,
    LINE_KEY,
    DocumentIn,
    load_document,
    load_truth,
)


def count(conn, table):
    return conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


def stored_keys(truth):
    """Field keys of a ground-truth file that have a column in the warehouse."""
    t = truth["doc_type"]
    for key in truth["fields"]:
        m = LINE_KEY.match(key)
        if (m and m.group(2) in LINE_COLUMNS[t]) or key in HEADER_COLUMNS[t]:
            yield key


def test_load_truth_loads_all_200_documents(conn, generated):
    assert load_truth(conn, generated) == {"po": 64, "grn": 64, "invoice": 72}
    assert count(conn, "trail.documents") == 200
    assert count(conn, "core.invoices") == 72


def test_loading_twice_adds_nothing(conn, generated):
    load_truth(conn, generated)
    before = count(conn, "trail.field_provenance")
    assert load_truth(conn, generated) == {"po": 0, "grn": 0, "invoice": 0}
    assert count(conn, "trail.field_provenance") == before
    assert count(conn, "trail.documents") == 200


def test_every_stored_value_has_its_page_and_box(conn, generated):
    load_truth(conn, generated)
    truths = [json.loads(p.read_text()) for p in (generated / "ground_truth").glob("*.json")]
    expected = sum(len(list(stored_keys(t))) for t in truths)
    assert count(conn, "trail.field_provenance") == expected
    assert (
        conn.execute("SELECT count(*) FROM trail.field_provenance WHERE x0 IS NULL").fetchone()[0]
        == 0
    )


def test_invoice_total_traces_back_to_its_box(conn, generated):
    load_truth(conn, generated)
    truth = json.loads((generated / "ground_truth" / "inv_001.json").read_text())
    row = conn.execute(
        "SELECT i.total, p.page, p.x0, p.y0, p.x1, p.y1, p.source_text"
        " FROM core.invoices i JOIN trail.documents d USING (document_id)"
        " JOIN trail.field_provenance p ON p.target_table = 'core.invoices'"
        "  AND p.target_row_id = i.invoice_id AND p.target_column = 'total'"
        " WHERE d.file_path LIKE %s",
        ["%inv_001.pdf"],
    ).fetchone()
    gt = truth["fields"]["total"]
    assert f"{row[0]:.2f}" == gt["value"]
    assert [float(v) for v in row[2:6]] == gt["box"]
    assert row[6] == gt["text"]


def test_document_with_unreadable_total_still_loads_for_review(conn, generated):
    truth = json.loads((generated / "ground_truth" / "inv_002.json").read_text())
    fields = {k: f for k, f in truth["fields"].items() if k != "total"}
    doc = DocumentIn(
        generated / truth["file"],
        "invoice",
        fields,
        review_status="in_review",
        review_reasons=[("missing_field", "total not found")],
    )
    document_id, is_new = load_document(conn, doc)
    total, status = conn.execute(
        "SELECT total, review_status FROM core.invoices WHERE document_id = %s", [document_id]
    ).fetchone()
    assert is_new and total is None and status == "in_review"
    assert count(conn, "trail.review_queue") == 1
