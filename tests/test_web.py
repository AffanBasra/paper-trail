"""The web app on the loaded test warehouse: the queue, a document's trail, visitor approvals."""

import pytest
from fastapi.testclient import TestClient

from paper_trail import web


@pytest.fixture
def client(loaded):
    web.app.dependency_overrides[web.connect] = lambda: loaded
    yield TestClient(web.app)
    web.app.dependency_overrides.clear()


def in_review(conn):
    return conn.execute(
        "SELECT i.document_id, i.invoice_number FROM core.invoices i"
        " WHERE review_status = 'in_review' ORDER BY invoice_id LIMIT 1"
    ).fetchone()


def test_home_counts_documents(client, loaded):
    waiting = loaded.execute(
        "SELECT count(*) FROM core.invoices WHERE review_status = 'in_review'"
    ).fetchone()[0]
    page = client.get("/").text
    assert "200</span>" in page and f">{waiting}</span>" in page


def test_queue_lists_documents_in_review_with_their_reasons(client, loaded):
    doc_id, number = in_review(loaded)
    page = client.get("/review").text
    assert f'href="/documents/{doc_id}"' in page and number in page and 'class="chip warn"' in page


def test_document_shows_every_field_on_its_page(client, loaded):
    doc_id, number = in_review(loaded)
    fields = loaded.execute(
        "SELECT count(*) FROM trail.field_provenance WHERE document_id = %s AND x0 IS NOT NULL",
        [doc_id],
    ).fetchone()[0]
    page = client.get(f"/documents/{doc_id}").text
    assert number in page and page.count('class="box') == fields and "Approve" in page
    image = client.get(f"/documents/{doc_id}/pages/1.jpg")
    assert image.status_code == 200 and image.content[:2] == b"\xff\xd8"  # a JPEG
    assert client.get("/documents/999999").status_code == 404


def test_approval_is_kept_for_the_visitor_only(client, loaded):
    doc_id, _ = in_review(loaded)
    client.post(f"/documents/{doc_id}/approve")
    assert "Approved by you" in client.get("/review").text
    assert "Undo approval" in client.get(f"/documents/{doc_id}").text
    status = loaded.execute(
        "SELECT review_status FROM core.invoices WHERE document_id = %s", [doc_id]
    ).fetchone()[0]
    assert status == "in_review"  # the shared warehouse is untouched
    assert "Approved by you" not in TestClient(web.app).get("/review").text  # another visitor
    client.post(f"/documents/{doc_id}/undo")
    assert "Approved by you" not in client.get("/review").text
