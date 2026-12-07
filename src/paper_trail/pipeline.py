"""Extract documents, decide which need a human, and load them with their paper trail.

A document goes to the review queue (review_status = 'in_review') when:
  - a required value is missing,
  - a value was read with low confidence,
  - a value's printed text could not be found on the page (no box to show),
  - a tax rule fails (invoices), or
  - the three-way match finds a problem (route_match, after all documents load).
Everything else is auto-approved. Every model call is logged in trail.runs.
"""

import json
import re
from pathlib import Path

import psycopg

from paper_trail import settings
from paper_trail.extract import cost, extract_document
from paper_trail.load import DocumentIn, file_sha256, load_document
from paper_trail.pages import read_words
from paper_trail.rules import check_invoice

TYPE_ORDER = {"po": 0, "grn": 1, "invoice": 2}  # POs first so invoices can match them
PREFIXES = {"po": "po", "grn": "grn", "inv": "invoice", "invoice": "invoice"}


def doc_type_for(path: Path) -> str:
    """From the folder (data/real/invoice/x.pdf) or the file name prefix (inv_001.pdf)."""
    if path.parent.name in TYPE_ORDER:
        return path.parent.name
    prefix = re.split(r"[_\-\s]", path.stem.lower())[0]
    if prefix in PREFIXES:
        return PREFIXES[prefix]
    raise ValueError(f"{path}: put it in an invoice/, po/ or grn/ folder so its type is known")


def chain_number(name: str) -> float:
    """7 for 'po_007' or 'inv_007'. Other names sort after numbered ones, by name."""
    m = re.fullmatch(r"[a-z]+_(\d+)", name.lower())
    return int(m.group(1)) if m else float("inf")


def pick(paths: list[Path], sample: int) -> list[Path]:
    """Documents in processing order. A sample takes whole chains (po_007, grn_007, inv_007)
    so the three-way match has something to match."""

    def key(p: Path):
        return (chain_number(p.stem), TYPE_ORDER[doc_type_for(p)], p.name)

    chosen = sorted(paths, key=key)[: sample or None]
    return sorted(chosen, key=lambda p: (TYPE_ORDER[doc_type_for(p)], key(p)))


def estimate_cost(paths: list[Path], model: str) -> float | None:
    """Rough USD before a paid run: page text at ~4 characters a token, plus fixed overheads."""
    total = 0.0
    for p in paths:
        input_tokens = len(read_words(p).text()) // 4 + settings.EST_PROMPT_TOKENS
        c = cost(model, input_tokens, settings.EST_OUTPUT_TOKENS)
        if c is None:
            return None
        total += c
    return total


def review_reasons(doc_type: str, fields: dict) -> list[tuple[str, str]]:
    reasons = []
    missing = [k for k in settings.REQUIRED_FIELDS[doc_type] if k not in fields]
    if missing:
        reasons.append(("missing_field", ", ".join(missing)))
    unsure = sorted(k for k, f in fields.items() if f["confidence"] < settings.REVIEW_CONFIDENCE)
    if unsure:
        reasons.append(("low_confidence", ", ".join(unsure)))
    no_box = sorted(k for k, f in fields.items() if "box" not in f)
    if no_box:
        reasons.append(("not_located", ", ".join(no_box)))
    if doc_type == "invoice":
        values = {k: f["value"] for k, f in fields.items()}
        reasons += [(i.code, i.detail) for i in check_invoice(values)]
    return reasons


def log_run(conn, document_id, model, ex=None, error=None) -> None:
    conn.execute(
        "INSERT INTO trail.runs (kind, document_id, model, input_tokens, output_tokens, cost_usd,"
        " latency_ms, error) VALUES ('extraction', %s, %s, %s, %s, %s, %s, %s)",
        [document_id, model, ex and ex.input_tokens, ex and ex.output_tokens,
         ex and ex.cost_usd, ex and ex.latency_ms, error],
    )  # fmt: skip


def run_document(conn: psycopg.Connection, path: Path, ask=None, model=None) -> str:
    """Extract, route and load one file.

    Returns 'skipped', 'auto_approved', 'in_review' or 'error'.
    """
    if conn.execute(
        "SELECT 1 FROM trail.documents WHERE sha256 = %s", [file_sha256(path)]
    ).fetchone():
        return "skipped"  # already loaded: do not pay for it twice
    doc_type = doc_type_for(path)
    try:
        ex = extract_document(path, doc_type, ask=ask, model=model)
    except Exception as e:  # any provider error: log it, keep going with the next file
        log_run(conn, None, model, error=f"{path.name}: {type(e).__name__}: {e}")
        conn.commit()
        return "error"

    reasons = review_reasons(doc_type, ex.fields)
    status = "in_review" if reasons else "auto_approved"
    document_id, _ = load_document(
        conn,
        DocumentIn(path, doc_type, ex.fields, None, ex.scanned, ex.page_count, status, reasons),
    )
    conn.execute(
        "INSERT INTO staging.extractions (document_id, payload, model) VALUES (%s, %s, %s)",
        [document_id, json.dumps(ex.fields), ex.model],
    )
    log_run(conn, document_id, ex.model, ex)
    conn.commit()
    return status


def route_match(conn: psycopg.Connection, results: dict) -> int:
    """Send invoices with three-way match problems to review. Safe to run again.
    Returns how many new review items were added."""
    added = 0
    for invoice_id, issues in results.items():
        if not issues:
            continue
        (document_id,) = conn.execute(
            "UPDATE core.invoices SET review_status = 'in_review' WHERE invoice_id = %s"
            " RETURNING document_id",
            [invoice_id],
        ).fetchone()
        for issue in issues:
            added += conn.execute(
                "INSERT INTO trail.review_queue (document_id, reason_code, detail)"
                " SELECT %s, %s, %s WHERE NOT EXISTS (SELECT 1 FROM trail.review_queue"
                "  WHERE document_id = %s AND reason_code = %s AND detail IS NOT DISTINCT FROM %s)",
                [document_id, issue.code, issue.detail, document_id, issue.code, issue.detail],
            ).rowcount
    conn.commit()
    return added
