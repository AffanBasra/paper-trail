"""The web app: the review queue and each document's paper trail, for people without Claude.

Run with `uv run uvicorn paper_trail.web:app`. It reads the warehouse as the read-only
finance role (WAREHOUSE_FINANCE_URL) and never writes to it. The site is a public demo, so
a visitor's approvals live in their own browser (a cookie) and nobody else sees them.
"""

import io
import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Annotated

import psycopg
import pypdfium2 as pdfium
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from paper_trail import settings
from paper_trail.doubt import REASON_WORDS

HERE = Path(__file__).parent
EDITS = "pt_edits"  # cookie: what this visitor changed, e.g. {"approved": [12, 40]}
PAGE_SCALE = 1.5

app = FastAPI(title="paper-trail")
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = Jinja2Templates(directory=HERE / "templates")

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
        return {"approved": [int(i) for i in json.loads(request.cookies[EDITS])["approved"]]}
    except (KeyError, ValueError, TypeError):
        return {"approved": []}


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
def home(request: Request, conn: Conn):
    docs = documents(conn, edits(request)["approved"])
    count = {s: sum(d["status"] == s for d in docs) for s in ("auto_approved", "in_review")}
    return templates.TemplateResponse(request, "home.html", {"total": len(docs), **count})


@app.get("/review")
def review(request: Request, conn: Conn):
    docs = documents(conn, edits(request)["approved"], " ORDER BY h.date, h.number")
    waiting = [d for d in docs if d["status"] == "in_review"]
    mine = [d for d in docs if d["by_you"]]
    return templates.TemplateResponse(request, "review.html", {"waiting": waiting, "mine": mine})


@app.get("/documents/{document_id}")
def document(document_id: int, request: Request, conn: Conn):
    found = documents(conn, edits(request)["approved"], " WHERE document_id = %s", [document_id])
    if not found:
        raise HTTPException(404, "No such document")
    fields = rows(conn, FIELDS, [document_id])
    for f in fields:
        for k in ("x0", "y0", "x1", "y1", "confidence"):  # numeric in Postgres: Decimal here
            f[k] = None if f[k] is None else float(f[k])
        f["low"] = f["confidence"] is not None and f["confidence"] < settings.REVIEW_CONFIDENCE
        f["label"] = f["target_column"].replace("_", " ")
    pages = [{"n": n, **page_size(found[0]["file_path"], n)}
             for n in range(1, (found[0]["page_count"] or 1) + 1)]  # fmt: skip
    return templates.TemplateResponse(
        request, "document.html", {"doc": found[0], "fields": fields, "pages": pages}
    )


@app.post("/documents/{document_id}/{action}")
def change(document_id: int, action: str, request: Request):
    approved = set(edits(request)["approved"])
    if action == "approve":
        approved.add(document_id)
    elif action == "undo":
        approved.discard(document_id)
    else:
        raise HTTPException(404)
    to = "/review" if action == "approve" else f"/documents/{document_id}"
    out = RedirectResponse(to, status_code=303)
    out.set_cookie(EDITS, json.dumps({"approved": sorted(approved)}), samesite="lax",
                   httponly=True, max_age=30 * 24 * 3600)  # fmt: skip
    return out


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
        raise HTTPException(404, "No such page")
    buffer = io.BytesIO()
    pdf[n - 1].render(scale=PAGE_SCALE).to_pil().convert("RGB").save(buffer, "JPEG", quality=75)
    pdf.close()
    return buffer.getvalue()
