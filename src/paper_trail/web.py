"""The web app: the review queue and each document's paper trail, for people without Claude.

Run with `uv run uvicorn paper_trail.web:app`. It reads the warehouse as the read-only
finance role (WAREHOUSE_FINANCE_URL) and never writes to it. The site is a public demo, so
a visitor's approvals and fixes live in their own browser (a cookie) and nobody else sees
them. Ask runs the analyst agent, and Upload reads a visitor's own PDF, on the visitor's own
API key (Anthropic or OpenRouter; Google AI Studio for Upload only), which is used for that
one request and never stored or logged. An
uploaded PDF is read, checked and shown, then deleted: it never reaches the database.
"""

import base64
import csv
import io
import json
import os
import re
import tempfile
import threading
import time
from functools import lru_cache, partial
from pathlib import Path
from typing import Annotated

import psycopg
import pypdfium2 as pdfium
from fastapi import Depends, FastAPI, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from PIL import ImageDraw

from paper_trail import agent, settings, viewer
from paper_trail.citations import check_answer, check_boxes
from paper_trail.doubt import REASON_WORDS, doubts
from paper_trail.extract import ask_anthropic, ask_openai_compatible, extract_document
from paper_trail.pipeline import review_reasons

HERE = Path(__file__).parent
EDITS = "pt_edits"  # cookie: what this visitor changed: {"approved": [12], "fixed": {"7": "90"}}
PAGE_SCALE = 1.5
ROLE = "finance"  # the web app reads as finance; doubt ranges need its view of core tables
EXAMPLES = [
    "Which invoices charged sales tax without an STRN?",
    "How much have we been invoiced in total by Karakoram Rice Mills?",
    "Which invoices billed for more than we received?",
]

# No /docs, /redoc or /openapi.json: the site is pages for people, not a public API.
app = FastAPI(title="paper-trail", docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = Jinja2Templates(directory=HERE / "templates")
templates.env.globals["openrouter_model"] = settings.OPENROUTER_DEFAULT_MODEL
templates.env.globals["gemini_model"] = settings.GEMINI_DEFAULT_MODEL
templates.env.globals["model_lists"] = {
    "openrouter": settings.OPENROUTER_MODELS,
    "gemini": settings.GEMINI_MODELS,
}
# Static files are linked as /static/style.css?v=<last change>, so a browser never keeps an
# old copy after a deploy.
templates.env.globals["v"] = int(max(f.stat().st_mtime for f in (HERE / "static").iterdir()))

# Every document with its printed number, supplier, date and review status.
DOCUMENTS = """
SELECT d.document_id, d.doc_type, d.file_path, d.page_count, d.is_scanned,
       h.number, h.supplier, h.date, h.status
FROM trail.documents d JOIN (
    SELECT document_id, invoice_number, supplier_name_text, invoice_date, review_status
      FROM core.invoices
    UNION ALL SELECT document_id, po_number, supplier_name_text, po_date, review_status
      FROM core.purchase_orders
    UNION ALL SELECT document_id, grn_number, supplier_name_text, received_date, review_status
      FROM core.grns
) h (document_id, number, supplier, date, status) USING (document_id)
"""

# Every value read from one document, with the line it belongs to, in reading order.
FIELDS = """
SELECT p.field_id, p.page, p.x0, p.y0, p.x1, p.y1, p.source_text, p.extracted_value,
       p.confidence, p.target_column,
       coalesce(il.line_no, pl.line_no, gl.line_no) AS line_no,
       coalesce(il.description, pl.description, gl.description) AS line
FROM trail.field_provenance p
LEFT JOIN core.invoice_lines il
       ON p.target_table = 'core.invoice_lines' AND il.invoice_line_id = p.target_row_id
LEFT JOIN core.po_lines pl ON p.target_table = 'core.po_lines' AND pl.po_line_id = p.target_row_id
LEFT JOIN core.grn_lines gl
       ON p.target_table = 'core.grn_lines' AND gl.grn_line_id = p.target_row_id
WHERE p.document_id = %s
ORDER BY p.page, p.y0, p.x0
"""


def connect():
    with psycopg.connect(os.environ["WAREHOUSE_FINANCE_URL"]) as conn:
        yield conn


Conn = Annotated[psycopg.Connection, Depends(connect)]


def edits(request: Request) -> dict:
    try:
        saved = json.loads(request.cookies[EDITS])
        return {"approved": [int(i) for i in saved.get("approved", [])],
                "fixed": {int(k): str(v) for k, v in saved.get("fixed", {}).items()}}  # fmt: skip
    except (KeyError, ValueError, TypeError, AttributeError):
        return {"approved": [], "fixed": {}}


def saved(to: str, changed: dict) -> RedirectResponse:
    out = RedirectResponse(to, status_code=303)
    out.set_cookie(EDITS, json.dumps(changed), samesite="lax", httponly=True,
                   max_age=30 * 24 * 3600)  # fmt: skip
    return out


def rows(conn: psycopg.Connection, sql: str, params=()) -> list[dict]:
    return conn.cursor(row_factory=psycopg.rows.dict_row).execute(sql, params).fetchall()


def documents(conn: psycopg.Connection, approved: list[int], where: str = "", params=()) -> list:
    docs = rows(conn, DOCUMENTS + where, params)
    reasons = {}
    for r in rows(conn, "SELECT document_id, reason_code, detail FROM trail.review_queue"
                        " WHERE status = 'open' ORDER BY review_id"):  # fmt: skip
        words = REASON_WORDS.get(r["reason_code"], r["reason_code"].replace("_", " "))
        reasons.setdefault(r["document_id"], []).append({"words": words, "detail": r["detail"]})
    for d in docs:
        d["file_path"] = d["file_path"].replace("\\", "/")  # stored with \ on Windows
        d["reasons"] = reasons.get(d["document_id"], [])
        d["by_you"] = d["status"] == "in_review" and d["document_id"] in approved
        if d["by_you"]:
            d["status"] = "approved"
    return docs


@app.get("/")
def home(request: Request):
    return templates.TemplateResponse(request, "home.html")


@app.get("/review")
def review(request: Request, conn: Conn):
    docs = documents(conn, edits(request)["approved"], " ORDER BY h.date, h.number")
    waiting = [d for d in docs if d["status"] == "in_review"]
    mine = [d for d in docs if d["by_you"]]
    return templates.TemplateResponse(request, "review.html", {"waiting": waiting, "mine": mine})


@app.get("/documents/{document_id}")
def document(document_id: int, request: Request, conn: Conn):
    mine = edits(request)
    found = documents(conn, mine["approved"], " WHERE document_id = %s", [document_id])
    if not found:
        raise HTTPException(404, "No such document")
    fields = rows(conn, FIELDS, [document_id])
    for f in fields:
        for k in ("x0", "y0", "x1", "y1", "confidence"):  # numeric in Postgres: Decimal here
            f[k] = None if f[k] is None else float(f[k])
        f["low"] = f["confidence"] is not None and f["confidence"] < settings.REVIEW_CONFIDENCE
        f["label"] = f["target_column"].replace("_", " ")
        if f["field_id"] in mine["fixed"]:  # this visitor corrected it
            f["read"], f["extracted_value"] = f["extracted_value"], mine["fixed"][f["field_id"]]
    pages = [{"n": n, "src": f"/documents/{document_id}/pages/{n}.jpg",
              **page_size(found[0]["file_path"], n)}
             for n in range(1, (found[0]["page_count"] or 1) + 1)]  # fmt: skip
    return templates.TemplateResponse(
        request, "document.html", {"doc": found[0], "fields": fields, "pages": pages}
    )


@app.post("/documents/{document_id}/fix")
def fix(document_id: int, request: Request, field_id: Annotated[int, Form()],
        value: Annotated[str, Form()] = ""):  # fmt: skip
    """Correct one value, for this visitor only. An empty value takes the fix back."""
    mine = edits(request)
    if value.strip():
        mine["fixed"][field_id] = value.strip()[:200]
    else:
        mine["fixed"].pop(field_id, None)
    return saved(f"/documents/{document_id}#field-{field_id}", mine)


@app.post("/documents/{document_id}/{action}")
def change(document_id: int, action: str, request: Request):
    mine = edits(request)
    approved = set(mine["approved"])
    if action == "approve":
        approved.add(document_id)
    elif action == "undo":
        approved.discard(document_id)
    else:
        raise HTTPException(404)
    to = "/review" if action == "approve" else f"/documents/{document_id}"
    return saved(to, {**mine, "approved": sorted(approved)})


used = {"day": ""}  # asks and uploads today, on this server
used_lock = threading.Lock()  # FastAPI runs these routes on several threads at once


def over_cap(kind: str, limit: int) -> bool:
    """Count one more of this kind today; True if that goes over the day's limit."""
    today = time.strftime("%Y-%m-%d")
    with used_lock:
        if used["day"] != today:
            used.clear()
            used["day"] = today
        used[kind] = used.get(kind, 0) + 1
        return used[kind] > limit


@app.get("/ask")
def ask_form(request: Request):
    return templates.TemplateResponse(request, "ask.html", {"examples": EXAMPLES})


@app.post("/ask")
def ask(request: Request, conn: Conn, question: Annotated[str, Form()],
        api_key: Annotated[str, Form()], provider: Annotated[str, Form()] = "anthropic",
        model: Annotated[str, Form()] = ""):  # fmt: skip
    """Run the analyst agent as the finance role, on the visitor's key, and show the trail."""

    def again(error: str):
        return templates.TemplateResponse(
            request,
            "ask.html",
            {"examples": EXAMPLES, "question": question, "error": error},
            status_code=400,
        )

    question, api_key = question.strip()[:500], api_key.strip()
    if not question or not api_key:
        return again("Type a question and your API key.")
    if question.startswith("/"):  # the agent runs Claude Code, which treats "/..." as a command
        return again("Ask a question in words; it cannot start with /.")
    if provider not in ("anthropic", "openrouter"):  # never send a key to the wrong company
        return again("Ask works with an Anthropic or OpenRouter key.")
    if over_cap("ask", settings.WEB_DAILY_ASKS):
        return again("This demo has answered its questions for today. Try again tomorrow.")
    try:
        if provider == "openrouter":
            model = model.strip() or settings.OPENROUTER_DEFAULT_MODEL
            url = settings.OPENROUTER_ANTHROPIC_URL
            run = agent.ask(question, ROLE, model=model, api_key=api_key, base_url=url)
        else:
            run = agent.ask(question, ROLE, api_key=api_key)
    except Exception as e:  # the key never reaches the page or the log
        return again(f"The model call failed: {failure(e, api_key)}")
    answer = run.answer
    problems = check_answer(conn, answer, ROLE, question) + check_boxes(conn, answer, ROLE)
    back = '<p><a href="/ask">&larr; Ask another question</a></p>'
    page = viewer.build(conn, question, answer, ROLE, problems, doubts(conn, answer, ROLE), back)
    return HTMLResponse(page)


HEADER = {  # doc type -> its printed number and date fields
    "invoice": ("invoice_number", "invoice_date"),
    "po": ("po_number", "po_date"),
    "grn": ("grn_number", "received_date"),
}


@app.post("/upload")
def upload(request: Request, file: UploadFile, doc_type: Annotated[str, Form()],
           api_key: Annotated[str, Form()], provider: Annotated[str, Form()] = "anthropic",
           model: Annotated[str, Form()] = ""):  # fmt: skip
    """Read one PDF on the visitor's key, run the checks, show its trail, keep nothing."""

    def again(error: str):
        return templates.TemplateResponse(request, "home.html", {"error": error}, status_code=400)

    data, api_key = file.file.read(settings.WEB_MAX_UPLOAD_MB * 2**20 + 1), api_key.strip()
    if doc_type not in HEADER or not api_key:
        return again("Choose the document type and give your API key.")
    if provider not in ("anthropic", "openrouter", "gemini"):
        return again("Choose who your API key is for.")
    if not data.startswith(b"%PDF") or len(data) > settings.WEB_MAX_UPLOAD_MB * 2**20:
        return again(f"Upload one PDF of at most {settings.WEB_MAX_UPLOAD_MB} MB.")
    if over_cap("upload", settings.WEB_DAILY_UPLOADS):
        return again("This demo has read its documents for today. Try again tomorrow.")
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "upload.pdf"
        path.write_bytes(data)
        try:
            pdf = pdfium.PdfDocument(path)
        except pdfium.PdfiumError:
            return again("That file could not be opened as a PDF.")
        pages = len(pdf)
        pdf.close()  # else the temporary folder cannot be deleted on Windows
        if pages > settings.WEB_MAX_UPLOAD_PAGES:
            return again(f"Upload a PDF of at most {settings.WEB_MAX_UPLOAD_PAGES} pages.")
        try:
            if provider == "openrouter":
                url = settings.OPENROUTER_OPENAI_URL
                model = model.strip() or settings.OPENROUTER_DEFAULT_MODEL
                # OpenRouter tries the next model when one fails, and only sends to providers
                # that support structured outputs.
                fallbacks = [m for m in settings.OPENROUTER_FALLBACK_MODELS if m != model]
                options = {"models": [model, *fallbacks], "provider": {"require_parameters": True}}
                read = partial(ask_openai_compatible, api_key=api_key, base_url=url,
                               extra_body=options)  # fmt: skip
            elif provider == "gemini":
                url = settings.GEMINI_OPENAI_URL
                read = partial(ask_openai_compatible, api_key=api_key, base_url=url)
                model = model.strip() or settings.GEMINI_DEFAULT_MODEL
            else:
                read, model = partial(ask_anthropic, api_key=api_key), settings.EXTRACT_MODEL
            ex = extract_document(path, doc_type, ask=read, model=model)
        except Exception as e:  # the key never reaches the page or the log
            return again(f"The model call failed: {failure(e, api_key)}")
        images = [viewer.page_image(path, n) for n in range(1, ex.page_count + 1)]
        result = read_upload(ex, doc_type, images)
        result["downloads"] = {"csv": results_csv(result["fields"]),
                               "pdf": boxed_pdf(path, result["fields"])}  # fmt: skip
    return templates.TemplateResponse(request, "document.html", result)


def failure(e: Exception, api_key: str) -> str:
    """Why a model call failed, without the key. OpenRouter's own message is often just
    "Provider returned error"; the provider's reason is in its metadata."""
    body = getattr(e, "body", None)
    if isinstance(body, dict) and body.get("metadata"):
        meta = body["metadata"]
        text = f"{body.get('message')} ({meta.get('provider_name', '?')}): {meta.get('raw', '')}"
    else:
        text = str(e)
    return text.replace(api_key, "***")[:500]


def read_upload(ex, doc_type: str, images: list[dict]) -> dict:
    """An extraction in the shape document.html shows: the document, its fields, its pages."""
    values = {k: f["value"] for k, f in ex.fields.items()}
    number, date = HEADER[doc_type]
    reasons = [{"words": REASON_WORDS.get(code, code.replace("_", " ")), "detail": detail}
               for code, detail in review_reasons(doc_type, ex.fields)]  # fmt: skip
    doc = {"doc_type": doc_type, "is_scanned": ex.scanned, "number": values.get(number),
           "supplier": values.get("supplier_name"), "date": values.get(date),
           "status": "in_review" if reasons else "auto_approved", "reasons": reasons,
           "by_you": False, "uploaded": True, "model": ex.model, "cost": ex.cost_usd,
           "seconds": ex.latency_ms / 1000}  # fmt: skip
    fields = []
    for i, (key, f) in enumerate(ex.fields.items()):
        line = re.fullmatch(r"lines\[(\d+)\]\.(\w+)", key)
        box = f.get("box") or [None] * 4
        fields.append({
            "field_id": i, "page": f.get("page"), "x0": box[0], "y0": box[1], "x1": box[2],
            "y1": box[3], "extracted_value": f["value"], "confidence": f["confidence"],
            "low": f["confidence"] < settings.REVIEW_CONFIDENCE,
            "label": (line.group(2) if line else key).replace("_", " "),
            "line": line and (values.get(f"lines[{line.group(1)}].description")
                              or f"Line {line.group(1)}"),
        })  # fmt: skip
    pages = [{"n": n, **img} for n, img in enumerate(images, start=1)]
    return {"doc": doc, "fields": fields, "pages": pages}


def results_csv(fields: list[dict]) -> str:
    """What was read, one row per value, as a data: link the visitor can download."""
    out = io.StringIO()
    rows = csv.writer(out)
    rows.writerow(["field", "line", "value", "confidence", "needs_check",
                   "page", "x0", "y0", "x1", "y1"])  # fmt: skip
    for f in fields:
        box = [f["x0"], f["y0"], f["x1"], f["y1"]]
        rows.writerow([f["label"], f["line"] or "", f["extracted_value"], f["confidence"],
                       "yes" if f["low"] else "", f["page"], *box])  # fmt: skip
    return "data:text/csv;base64," + base64.b64encode(out.getvalue().encode("utf-8-sig")).decode()


def boxed_pdf(path: Path, fields: list[dict]) -> str:
    """The uploaded PDF with every value's box drawn on it, as a data: link to download.
    Boxes are in PDF points from the top left; the pages are drawn as images."""
    pdf = pdfium.PdfDocument(str(path))
    pages = []
    for n, page in enumerate(pdf, start=1):
        image = page.render(scale=viewer.SCALE).to_pil().convert("RGB")
        draw = ImageDraw.Draw(image)
        for f in fields:
            if f["page"] == n and f["x0"] is not None:
                box = [float(v) * viewer.SCALE for v in (f["x0"], f["y0"], f["x1"], f["y1"])]
                draw.rectangle(box, outline="#dc2626" if f["low"] else "#ea580c", width=3)
        pages.append(image)
    pdf.close()  # else the temporary folder cannot be deleted on Windows
    buffer = io.BytesIO()
    pages[0].save(buffer, "PDF", save_all=True, append_images=pages[1:],
                  resolution=72 * viewer.SCALE)  # fmt: skip
    return "data:application/pdf;base64," + base64.b64encode(buffer.getvalue()).decode()


@app.get("/documents/{document_id}/pages/{n}.jpg")
def page_image(document_id: int, n: int, conn: Conn):
    found = conn.execute(
        "SELECT file_path FROM trail.documents WHERE document_id = %s", [document_id]
    ).fetchone()
    path = found and found[0].replace("\\", "/")
    if not path or not Path(path).exists():
        raise HTTPException(404, "No such page")
    return Response(render(path, n), media_type="image/jpeg",
                    headers={"Cache-Control": "public, max-age=86400"})  # fmt: skip


@lru_cache(maxsize=256)
def page_size(path: str, n: int) -> dict:
    if not Path(path).exists():
        return {"w": 1, "h": 1}
    pdf = pdfium.PdfDocument(path)
    w, h = pdf[n - 1].get_size()
    pdf.close()
    return {"w": w, "h": h}


@lru_cache(maxsize=64)
def render(path: str, n: int) -> bytes:
    pdf = pdfium.PdfDocument(path)
    if not 1 <= n <= len(pdf):
        pdf.close()
        raise HTTPException(404, "No such page")
    buffer = io.BytesIO()
    pdf[n - 1].render(scale=PAGE_SCALE).to_pil().convert("RGB").save(buffer, "JPEG", quality=75)
    pdf.close()
    return buffer.getvalue()
