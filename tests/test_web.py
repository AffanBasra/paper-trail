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


def test_home_is_the_intro_with_an_upload_form(client):
    page = client.get("/").text
    assert 'action="/upload"' in page and 'href="/review"' in page and "logo.svg" in page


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


def test_a_fix_is_shown_to_the_visitor_only(client, loaded):
    doc_id, _ = in_review(loaded)
    field_id, read = loaded.execute(
        "SELECT field_id, extracted_value FROM trail.field_provenance"
        " WHERE document_id = %s AND target_column = 'total'",
        [doc_id],
    ).fetchone()
    client.post(f"/documents/{doc_id}/fix", data={"field_id": field_id, "value": "12345.00"})
    page = client.get(f"/documents/{doc_id}").text
    assert "12345.00" in page and "fixed by you" in page and f"read: {read}" in page
    assert "fixed by you" not in TestClient(web.app).get(f"/documents/{doc_id}").text
    client.post(f"/documents/{doc_id}/fix", data={"field_id": field_id, "value": ""})
    assert "fixed by you" not in client.get(f"/documents/{doc_id}").text


def fake_run(loaded, seen):
    """An agent stand-in answering with one real, cited invoice total."""
    from paper_trail.agent import AgentRun, Answer, Number

    number, total, field_id = loaded.execute(
        "SELECT i.invoice_number, i.total, p.field_id FROM core.invoices i"
        " JOIN trail.field_provenance p ON p.target_table = 'core.invoices'"
        " AND p.target_row_id = i.invoice_id AND p.target_column = 'total' LIMIT 1"
    ).fetchone()

    def ask(question, role, model=None, api_key=None, base_url=None):
        seen.update(question=question, role=role, api_key=api_key)
        if base_url:
            seen.update(model=model, base_url=base_url)
        n = Number(text=f"{total}", value=float(total), kind="value", field_ids=[field_id])
        answer = Answer(answer=f"{number} totals {total}.", numbers=[n], question_back=None)
        return AgentRun(answer, "m", 0.0, 0, 0, 0, [])

    return ask


def test_ask_uses_the_visitors_key_and_shows_the_trail(client, loaded, monkeypatch):
    seen = {}
    monkeypatch.setattr(web.agent, "ask", fake_run(loaded, seen))
    page = client.post("/ask", data={"question": "Total?", "api_key": "sk-ant-test"}).text
    assert seen == {"question": "Total?", "role": "finance", "api_key": "sk-ant-test"}
    assert "Ask another question" in page and "checks out against the paper trail" in page
    assert "sk-ant-test" not in page


def test_ask_failure_never_shows_the_key(client, monkeypatch):
    def broken(question, role, model=None, api_key=None, base_url=None):
        raise RuntimeError(f"invalid x-api-key {api_key}")

    monkeypatch.setattr(web.agent, "ask", broken)
    reply = client.post("/ask", data={"question": "Total?", "api_key": "sk-ant-secret"})
    assert reply.status_code == 400 and "sk-ant-secret" not in reply.text and "***" in reply.text


def test_ask_stops_at_the_daily_cap(client, monkeypatch):
    monkeypatch.setattr(web.settings, "WEB_DAILY_ASKS", 0)
    reply = client.post("/ask", data={"question": "Total?", "api_key": "k"})
    assert reply.status_code == 400 and "for today" in reply.text


def fake_extract(generated, seen, confidence=0.95):
    """An extraction stand-in that 'reads' the ground truth of the first invoice."""
    import json

    from paper_trail.extract import Extraction

    truth = json.loads((generated / "ground_truth" / "inv_001.json").read_text(encoding="utf-8"))
    fields = {k: {**f, "confidence": confidence} for k, f in truth["fields"].items()}

    def extract(path, doc_type, ask=None, model=None):
        seen.update(doc_type=doc_type, api_key=ask.keywords["api_key"], exists=path.exists())
        if ask.func is not web.ask_anthropic:
            seen.update(read_with=ask.func.__name__, base_url=ask.keywords["base_url"], model=model)
            if "extra_body" in ask.keywords:
                seen.update(models=ask.keywords["extra_body"]["models"])
        return Extraction(fields, [], 1, False, "m", 0, 0, 0.001, 900)

    return truth, extract


def pdf_of(generated):
    return (generated / "docs" / "inv_001.pdf").read_bytes()


def test_an_upload_is_read_on_the_visitors_key_and_never_stored(client, loaded, generated,
                                                                  monkeypatch):  # fmt: skip
    seen = {}
    truth, extract = fake_extract(generated, seen)
    monkeypatch.setattr(web, "extract_document", extract)
    before = loaded.execute("SELECT count(*) FROM trail.documents").fetchone()[0]
    page = client.post("/upload", files={"file": ("a.pdf", pdf_of(generated))},
                       data={"doc_type": "invoice", "api_key": "sk-ant-u"}).text  # fmt: skip
    assert seen == {"doc_type": "invoice", "api_key": "sk-ant-u", "exists": True}
    assert truth["fields"]["invoice_number"]["value"] in page and "Nothing was stored" in page
    assert page.count('class="box') == sum("box" in f for f in truth["fields"].values())
    assert "data:image/jpeg;base64," in page and "sk-ant-u" not in page
    assert loaded.execute("SELECT count(*) FROM trail.documents").fetchone()[0] == before


def test_a_low_confidence_upload_says_what_to_check(client, generated, monkeypatch):
    _, extract = fake_extract(generated, {}, confidence=0.5)
    monkeypatch.setattr(web, "extract_document", extract)
    page = client.post("/upload", files={"file": ("a.pdf", pdf_of(generated))},
                       data={"doc_type": "invoice", "api_key": "k"}).text  # fmt: skip
    assert "Needs a person" in page and "What a person should check" in page


def test_upload_refuses_what_is_not_a_pdf(client):
    reply = client.post("/upload", files={"file": ("a.pdf", b"hello")},
                        data={"doc_type": "invoice", "api_key": "k"})  # fmt: skip
    assert reply.status_code == 400 and "Upload one PDF" in reply.text


def test_upload_failure_never_shows_the_key(client, generated, monkeypatch):
    def broken(path, doc_type, ask=None, model=None):
        raise RuntimeError(f"401 invalid key {ask.keywords['api_key']}")

    monkeypatch.setattr(web, "extract_document", broken)
    reply = client.post("/upload", files={"file": ("a.pdf", pdf_of(generated))},
                        data={"doc_type": "invoice", "api_key": "sk-ant-secret"})  # fmt: skip
    assert reply.status_code == 400 and "sk-ant-secret" not in reply.text


def test_an_openrouter_key_reads_with_the_openrouter_model(client, generated, monkeypatch):
    seen = {}
    _, extract = fake_extract(generated, seen)
    monkeypatch.setattr(web, "extract_document", extract)
    form = {"doc_type": "invoice", "api_key": "sk-or-k", "provider": "openrouter"}
    client.post("/upload", files={"file": ("a.pdf", pdf_of(generated))}, data=form)
    assert seen["read_with"] == "ask_openai_compatible" and seen["api_key"] == "sk-or-k"
    assert seen["base_url"] == web.settings.OPENROUTER_OPENAI_URL
    assert seen["model"] == web.settings.OPENROUTER_DEFAULT_MODEL
    assert seen["models"][1:] == web.settings.OPENROUTER_FALLBACK_MODELS


def test_a_provider_error_shows_its_reason_without_the_key():
    class ProviderError(Exception):
        meta = {"provider_name": "Google AI Studio", "raw": "429 rate-limited sk-or-k"}
        body = {"message": "Provider returned error", "metadata": meta}

    text = web.failure(ProviderError("x"), "sk-or-k")
    assert "Google AI Studio" in text and "429 rate-limited" in text and "sk-or-k" not in text


def test_an_openrouter_key_asks_through_openrouter(client, loaded, monkeypatch):
    seen = {}
    monkeypatch.setattr(web.agent, "ask", fake_run(loaded, seen))
    client.post("/ask", data={"question": "Total?", "api_key": "sk-or-k",
                              "provider": "openrouter", "model": "some/model:free"})  # fmt: skip
    assert seen["base_url"] == web.settings.OPENROUTER_ANTHROPIC_URL
    assert seen["model"] == "some/model:free" and seen["api_key"] == "sk-or-k"


def test_a_gemini_key_reads_with_gemini_but_cannot_ask(client, generated, monkeypatch):
    seen = {}
    _, extract = fake_extract(generated, seen)
    monkeypatch.setattr(web, "extract_document", extract)
    form = {"doc_type": "invoice", "api_key": "AIza-k", "provider": "gemini"}
    client.post("/upload", files={"file": ("a.pdf", pdf_of(generated))}, data=form)
    assert seen["read_with"] == "ask_openai_compatible" and seen["api_key"] == "AIza-k"
    assert seen["base_url"] == web.settings.GEMINI_OPENAI_URL
    assert seen["model"] == web.settings.GEMINI_DEFAULT_MODEL
    assert 'value="gemini"' in client.get("/").text
    assert 'value="gemini"' not in client.get("/ask").text


def test_an_upload_can_be_downloaded_as_values_and_a_boxed_pdf(client, generated, monkeypatch):
    import base64
    import re

    _, extract = fake_extract(generated, {})
    monkeypatch.setattr(web, "extract_document", extract)
    form = {"doc_type": "invoice", "api_key": "sk-ant-k"}
    page = client.post("/upload", files={"file": ("a.pdf", pdf_of(generated))}, data=form).text
    links = dict(re.findall(r'href="data:([a-z/]+);base64,([^"]+)"', page))
    values = base64.b64decode(links["text/csv"]).decode("utf-8-sig")
    assert values.startswith("field,line,value,confidence") and len(values.splitlines()) > 5
    assert base64.b64decode(links["application/pdf"]).startswith(b"%PDF")


def test_a_key_is_never_sent_to_a_provider_it_was_not_given_for(client, generated, monkeypatch):
    monkeypatch.setattr(web.agent, "ask", lambda *a, **k: pytest.fail("agent was called"))
    monkeypatch.setattr(web, "extract_document", lambda *a, **k: pytest.fail("model was called"))
    asked = client.post(
        "/ask", data={"question": "Total?", "api_key": "AIza-k", "provider": "gemini"}
    )
    assert asked.status_code == 400 and "Anthropic or OpenRouter" in asked.text
    form = {"doc_type": "invoice", "api_key": "k", "provider": "someone-else"}
    read = client.post("/upload", files={"file": ("a.pdf", pdf_of(generated))}, data=form)
    assert read.status_code == 400


def test_a_question_cannot_be_a_slash_command(client, monkeypatch):
    monkeypatch.setattr(web.agent, "ask", lambda *a, **k: pytest.fail("agent was called"))
    asked = client.post("/ask", data={"question": "/mcp", "api_key": "sk-ant-k"})
    assert asked.status_code == 400


def test_api_docs_are_not_served(client):
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404
