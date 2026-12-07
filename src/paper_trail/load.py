"""Load one document's values into the warehouse, and record where each came from.

Values arrive as a flat dict keyed the same way as the ground truth files:
"total", "invoice_date", "lines[2].qty". Each entry has the value, the text it
was read from, its page and box, and a confidence. This module does not care
whether that dict came from ground truth or from Claude, so `load-truth` and real
extraction share it.

It stores what is printed. Linking a document to its supplier and PO
(supplier_id, po_id) is the matching step's job, not this one's.
"""

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

import psycopg

# field key -> column, per document type. Keys not listed (e.g. the supplier's
# address) are not stored in core tables.
HEADER_COLUMNS = {
    "invoice": {
        "invoice_number": "invoice_number",
        "fbr_invoice_number": "fbr_invoice_number",
        "invoice_date": "invoice_date",
        "supplier_name": "supplier_name_text",
        "po_number": "po_number_text",
        "seller_ntn": "seller_ntn",
        "seller_strn": "seller_strn",
        "buyer_ntn": "buyer_ntn",
        "buyer_strn": "buyer_strn",
        "value_excl_tax": "value_excl_tax",
        "sales_tax": "sales_tax",
        "discount": "discount",
        "total": "total",
    },
    "po": {"po_number": "po_number", "po_date": "po_date", "supplier_name": "supplier_name_text"},
    "grn": {
        "grn_number": "grn_number",
        "received_date": "received_date",
        "po_number": "po_number_text",
        "supplier_name": "supplier_name_text",
    },
}
LINE_COLUMNS = {
    "invoice": {
        k: k
        for k in (
            "description",
            "hs_code",
            "unit",
            "qty",
            "unit_price",
            "value_excl_tax",
            "sales_tax_rate",
            "sales_tax",
        )
    },
    "po": {"description": "description", "unit": "unit", "qty": "qty", "unit_price": "unit_price"},
    "grn": {"description": "description", "unit": "unit", "qty": "qty_received"},
}
TABLES = {
    "invoice": ("core.invoices", "invoice_id", "core.invoice_lines", "invoice_line_id"),
    "po": ("core.purchase_orders", "po_id", "core.po_lines", "po_line_id"),
    "grn": ("core.grns", "grn_id", "core.grn_lines", "grn_line_id"),
}
LINE_KEY = re.compile(r"^lines\[(\d+)\]\.(\w+)$")


@dataclass
class DocumentIn:
    file_path: Path
    doc_type: str  # 'invoice', 'po' or 'grn'
    fields: dict  # key -> {"value", "text", "page", "box", "confidence"}
    layout: str | None = None
    scanned: bool = False
    page_count: int | None = None
    review_status: str = "auto_approved"
    review_reasons: list[tuple[str, str]] = field(default_factory=list)  # (code, detail)


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_document(conn: psycopg.Connection, doc: DocumentIn) -> tuple[int, bool]:
    """Insert the document, its core rows and provenance. Returns (document_id, is_new).

    Loading the same file again does nothing: the file's SHA-256 is unique.
    """
    sha = file_sha256(doc.file_path)
    existing = conn.execute(
        "SELECT document_id FROM trail.documents WHERE sha256 = %s", [sha]
    ).fetchone()
    if existing:
        return existing[0], False

    (document_id,) = conn.execute(
        "INSERT INTO trail.documents (sha256, file_path, doc_type, layout, is_scanned, page_count)"
        " VALUES (%s, %s, %s, %s, %s, %s) RETURNING document_id",
        [sha, str(doc.file_path), doc.doc_type, doc.layout, doc.scanned, doc.page_count],
    ).fetchone()

    header_table, header_pk, line_table, line_pk = TABLES[doc.doc_type]
    header = {
        col: doc.fields[key]["value"]
        for key, col in HEADER_COLUMNS[doc.doc_type].items()
        if key in doc.fields
    }
    header["document_id"] = document_id
    header["review_status"] = doc.review_status
    if doc.doc_type == "invoice":
        header["invoice_kind"] = "fbr" if "fbr_invoice_number" in doc.fields else "manual"
    row_id = insert(conn, header_table, header, header_pk)
    for key, col in HEADER_COLUMNS[doc.doc_type].items():
        if key in doc.fields:
            provenance(conn, document_id, doc.fields[key], header_table, row_id, col)

    # Group "lines[N].x" keys by line number, then insert one row per line.
    lines: dict[int, dict[str, str]] = {}
    for key in doc.fields:
        m = LINE_KEY.match(key)
        if m and m.group(2) in LINE_COLUMNS[doc.doc_type]:
            lines.setdefault(int(m.group(1)), {})[m.group(2)] = key
    fk = TABLES[doc.doc_type][1]
    for line_no, keys in sorted(lines.items()):
        values = {
            LINE_COLUMNS[doc.doc_type][k]: doc.fields[key]["value"] for k, key in keys.items()
        }
        line_id = insert(conn, line_table, {fk: row_id, "line_no": line_no, **values}, line_pk)
        for k, key in keys.items():
            col = LINE_COLUMNS[doc.doc_type][k]
            provenance(conn, document_id, doc.fields[key], line_table, line_id, col)

    for code, detail in doc.review_reasons:
        conn.execute(
            "INSERT INTO trail.review_queue (document_id, reason_code, detail) VALUES (%s, %s, %s)",
            [document_id, code, detail],
        )
    return document_id, True


def insert(conn: psycopg.Connection, table: str, values: dict, pk: str) -> int:
    # Table and column names come from the constants above, never from documents.
    cols = ", ".join(values)
    marks = ", ".join(["%s"] * len(values))
    sql = f"INSERT INTO {table} ({cols}) VALUES ({marks}) RETURNING {pk}"
    return conn.execute(sql, list(values.values())).fetchone()[0]


def provenance(conn, document_id: int, f: dict, table: str, row_id: int, column: str) -> None:
    box = f.get("box") or [None] * 4
    conn.execute(
        "INSERT INTO trail.field_provenance (document_id, page, x0, y0, x1, y1, source_text,"
        " extracted_value, confidence, target_table, target_row_id, target_column)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
        [document_id, f.get("page"), *box, f.get("text"), f["value"], f.get("confidence"),
         table, row_id, column],
    )  # fmt: skip


def load_truth(conn: psycopg.Connection, folder: Path) -> dict[str, int]:
    """Load a generated folder's ground truth as if extraction were perfect.

    POs first, then GRNs, then invoices. Returns how many new documents of each type.
    Documents are routed like real extraction: one that breaks a rule (a planted wrong total,
    say) goes to review. Three-way match problems are routed after, by pipeline.route_match.
    """
    from paper_trail.pipeline import review_reasons  # pipeline imports this module

    truths = [json.loads(p.read_text()) for p in sorted((folder / "ground_truth").glob("*.json"))]
    order = {"po": 0, "grn": 1, "invoice": 2}
    counts = {"po": 0, "grn": 0, "invoice": 0}
    for t in sorted(truths, key=lambda t: (order[t["doc_type"]], t["doc_name"])):
        fields = {k: {**f, "confidence": 1.0} for k, f in t["fields"].items()}
        reasons = review_reasons(t["doc_type"], fields)
        doc = DocumentIn(
            file_path=folder / t["file"],
            doc_type=t["doc_type"],
            fields=fields,
            layout=t["layout"],
            scanned=t["scanned"],
            page_count=1,
            review_status="in_review" if reasons else "auto_approved",
            review_reasons=reasons,
        )
        _, is_new = load_document(conn, doc)
        counts[t["doc_type"]] += is_new
    conn.commit()
    return counts
