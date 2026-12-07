"""How much of an answer rests on unchecked data, and what the number could really be.

Works from the field_ids each number cites, after the agent has answered, so it does not
depend on the model remembering to mention doubt.

A cited field is unsure when its document is in review, or when it was read with low
confidence and no person has approved it. An unsure field's range covers its own value and
the other readings the documents themselves point to:
  - a wrong total: what the invoice's value, tax and discount add up to
  - an overcharge: the PO price (and the line, tax and total that price gives)
  - billed more than received: the quantity still to be billed (and what that gives)
  - charged tax without an STRN: no tax
  - a duplicate invoice counted together with its original: nothing (no double counting)
A low-confidence value with no other reading cannot be bounded: its range is unknown.
"""

from dataclasses import dataclass, field
from decimal import Decimal

import psycopg

from paper_trail import settings
from paper_trail.agent import Answer
from paper_trail.citations import PROVENANCE, as_number, check_number
from paper_trail.match import LineCheck, check_invoices

HEADERS = {
    "core.invoices": ("invoice_id", "invoice_number"),
    "core.purchase_orders": ("po_id", "po_number"),
    "core.grns": ("grn_id", "grn_number"),
}
REASON_WORDS = {
    "wrong_total": "total does not add up",
    "overcharge": "price above the PO",
    "billed_more_than_received": "billed more than received",
    "tax_without_strn": "tax charged without an STRN",
    "duplicate_invoice": "possible duplicate",
    "bad_fbr_number": "FBR number does not check out",
    "low_confidence": "read with low confidence",
}


@dataclass
class Doubt:
    text: str  # the number as written in the answer
    value: float
    low: float | None  # None: cannot be bounded
    high: float | None
    share: float  # 0-1: how much of the number rests on unchecked data
    reasons: list[str] = field(default_factory=list)  # "SI-9525 in review: total does not add up"
    kind: str = "value"  # as the agent cited it; "other" (a percentage, say) gets no range
    lead: bool = True  # worth naming before the answer (see doubts)


@dataclass
class Field:
    field_id: int
    table: str
    row_id: int
    column: str
    value: float | None
    confidence: float | None
    document_id: int


def alternatives(
    conn, f: Field, reasons: set[str], checks: dict[int, LineCheck], counted_twice: bool
) -> list[float]:
    """Other readings of one unsure field, from the checks its document failed.

    counted_twice: the field is on a duplicate whose original the same number also uses.
    """
    if f.value is None or f.table not in ("core.invoices", "core.invoice_lines"):
        return []
    if counted_twice:  # the amounts and quantities should not count twice
        return [0.0] if f.column in ("total", "sales_tax", "value_excl_tax", "qty") else []
    if f.table == "core.invoice_lines":
        line = line_row(conn, f.row_id)
        fair = fair_line(line, checks.get(f.row_id))
        if f.column == "sales_tax" and "tax_without_strn" in reasons:
            return [0.0]
        alt = {"unit_price": fair["price"], "qty": fair["qty"], "value_excl_tax": fair["value"],
               "sales_tax": fair["tax"]}.get(f.column)  # fmt: skip
        return [float(alt)] if alt is not None and float(alt) != f.value else []

    inv = invoice_row(conn, f.row_id)
    alts = []
    excl, tax, discount = (
        inv[k] or Decimal(0) for k in ("value_excl_tax", "sales_tax", "discount")
    )
    if "wrong_total" in reasons:
        lines_value = sum((ln["value_excl_tax"] or Decimal(0)) for ln in inv["lines"])
        if f.column == "total":
            alts += [excl + tax - discount, lines_value + tax - discount]
        elif f.column == "value_excl_tax":
            alts.append(lines_value)
    if "tax_without_strn" in reasons:
        if f.column == "sales_tax":
            alts.append(Decimal(0))
        elif f.column == "total" and inv["total"] is not None:
            alts.append(inv["total"] - tax)
    if reasons & {"overcharge", "billed_more_than_received"}:
        fair = [fair_line(ln, checks.get(ln["invoice_line_id"])) for ln in inv["lines"]]
        extra = sum((x["extra_value"] for x in fair), Decimal(0))
        extra_tax = sum((x["extra_tax"] for x in fair), Decimal(0))
        base = {"value_excl_tax": inv["value_excl_tax"], "sales_tax": inv["sales_tax"],
                "total": inv["total"]}.get(f.column)  # fmt: skip
        less = {"value_excl_tax": extra, "sales_tax": extra_tax, "total": extra + extra_tax}
        if base is not None and f.column in less and less[f.column]:
            alts.append(base - less[f.column])
    return [float(a) for a in alts if float(a) != f.value]


def fair_line(line: dict, check: LineCheck | None) -> dict:
    """The line as the PO and GRNs say it should be, and how much more was billed."""
    qty, price = line["qty"], line["unit_price"]
    rate = line_rate(line)
    if qty is None or price is None or check is None:
        return {"qty": None, "price": None, "value": None, "tax": None,
                "extra_value": Decimal(0), "extra_tax": Decimal(0)}  # fmt: skip
    tolerance = 1 + Decimal(settings.PRICE_TOLERANCE_PERCENT) / 100
    fair_price = check.po_price if check.po_price and price > check.po_price * tolerance else price
    fair_qty = max(check.allowed_qty, Decimal(0)) if qty > check.allowed_qty else qty
    cents = Decimal("0.01")
    value = (fair_qty * fair_price).quantize(cents)
    extra = (line["value_excl_tax"] or qty * price) - value
    return {
        "qty": fair_qty,
        "price": fair_price,
        "value": value,
        "tax": (value * rate).quantize(cents),
        "extra_value": extra,
        "extra_tax": (extra * rate).quantize(cents),
    }


def line_rate(line: dict) -> Decimal:
    """The line's tax rate as a fraction: printed, or else its tax over its value."""
    if line["sales_tax_rate"] is not None:
        return line["sales_tax_rate"] / 100
    if line["sales_tax"] is not None and line["value_excl_tax"]:
        return line["sales_tax"] / line["value_excl_tax"]
    return Decimal(0)


def line_row(conn, invoice_line_id: int) -> dict:
    cur = conn.cursor(row_factory=psycopg.rows.dict_row)
    return cur.execute(
        "SELECT invoice_line_id, qty, unit_price, value_excl_tax, sales_tax_rate, sales_tax"
        " FROM core.invoice_lines WHERE invoice_line_id = %s",
        [invoice_line_id],
    ).fetchone()


def invoice_row(conn, invoice_id: int) -> dict:
    cur = conn.cursor(row_factory=psycopg.rows.dict_row)
    inv = cur.execute(
        "SELECT value_excl_tax, sales_tax, discount, total FROM core.invoices"
        " WHERE invoice_id = %s",
        [invoice_id],
    ).fetchone()
    inv["lines"] = cur.execute(
        "SELECT invoice_line_id, qty, unit_price, value_excl_tax, sales_tax_rate, sales_tax"
        " FROM core.invoice_lines WHERE invoice_id = %s",
        [invoice_id],
    ).fetchall()
    return inv


def documents(conn, document_ids: list[int]) -> dict[int, dict]:
    """document_id -> printed number, review status and open review reasons."""
    docs = {}
    for table, (_pk, number) in HEADERS.items():
        for doc_id, printed, status in conn.execute(
            f"SELECT document_id, {number}, review_status FROM {table} WHERE document_id = ANY(%s)",
            [document_ids],
        ):
            docs[doc_id] = {"number": printed or f"document {doc_id}", "status": status,
                            "reasons": set()}  # fmt: skip
    for doc_id, code in conn.execute(
        "SELECT document_id, reason_code FROM trail.review_queue"
        " WHERE status = 'open' AND document_id = ANY(%s)",
        [document_ids],
    ):
        if doc_id in docs:
            docs[doc_id]["reasons"].add(code)
    return docs


def unsure(f: Field, doc: dict) -> bool:
    if doc["status"] == "approved":  # a person checked it
        return False
    low = f.confidence is not None and f.confidence < settings.REVIEW_CONFIDENCE
    return doc["status"] == "in_review" or low


def doubts(conn: psycopg.Connection, answer: Answer, role: str) -> list[Doubt]:
    """A Doubt for every number that rests, even partly, on unsure fields.

    Numbers whose citations do not check out are skipped: a range built on the wrong
    fields would mislead, and check_answer already reports them.
    """
    ids = sorted({i for n in answer.numbers for i in n.field_ids})
    if not ids:
        return []
    fields = {
        row[0]: Field(*row[:4], as_number(row[4]), as_number(row[5]), row[6])
        for row in conn.execute(
            "SELECT field_id, target_table, target_row_id, target_column, extracted_value,"
            f" confidence, document_id FROM {PROVENANCE[role]} WHERE field_id = ANY(%s)",
            [ids],
        )
    }
    docs = documents(conn, sorted({f.document_id for f in fields.values()}))
    _, checks, duplicates = check_invoices(conn, link=False)
    line_ids = [f.row_id for f in fields.values() if f.table == "core.invoice_lines"]
    invoice_of_line = dict(conn.execute(
        "SELECT invoice_line_id, invoice_id FROM core.invoice_lines"
        " WHERE invoice_line_id = ANY(%s)", [line_ids],
    ).fetchall())  # fmt: skip

    def invoice_of(f: Field) -> int | None:
        if f.table == "core.invoices":
            return f.row_id
        return invoice_of_line.get(f.row_id)

    rows = {i: (f.table, f.row_id, f.value) for i, f in fields.items()}
    # Named before the answer: totals and counts, where unchecked rows hide, and the main
    # number when there is only one. A list of per-document values is the evidence the
    # reader is already looking at; their ranges show when a number is clicked.
    amounts = [n for n in answer.numbers if n.kind in ("value", "sum")]
    out = []
    for n in answer.numbers:
        if check_number(rows, n):
            continue
        cited = [fields[i] for i in n.field_ids if i in fields and fields[i].document_id in docs]
        shaky = [f for f in cited if unsure(f, docs[f.document_id])]
        if not shaky:
            continue
        why = sorted({reason_text(docs[f.document_id], f) for f in shaky})
        used = {invoice_of(f) for f in cited} - {None}
        twice = {i for i in used if duplicates.get(i) in used}  # duplicate and original both in
        if n.kind == "count":
            counted = {(f.table, f.row_id) for f in cited}
            shaky_rows = {(f.table, f.row_id) for f in shaky}
            dup = {(f.table, f.row_id) for f in shaky if invoice_of(f) in twice}
            if dup:  # name what could change the count
                why = sorted({reason_text(docs[f.document_id], f) for f in shaky
                              if invoice_of(f) in twice})  # fmt: skip
            share = len(shaky_rows) / len(counted)
            out.append(Doubt(n.text, n.value, n.value - len(dup), n.value, share, why, "count"))
            continue
        if n.kind not in ("value", "sum"):  # a percentage or difference: share only
            share = len(shaky) / len(cited)
            out.append(Doubt(n.text, n.value, None, None, share, why, n.kind, lead=False))
            continue
        lows, highs, bounded = [], [], True
        for f in cited:
            readings = [f.value] if f.value is not None else []
            if f in shaky:
                reasons = docs[f.document_id]["reasons"]
                alts = alternatives(conn, f, reasons, checks, invoice_of(f) in twice)
                weak = f.confidence is not None and f.confidence < settings.REVIEW_CONFIDENCE
                if not alts and weak:
                    bounded = False  # read with low confidence and nothing to compare it with
                readings += alts
            lows.append(min(readings, default=0.0))
            highs.append(max(readings, default=0.0))
        if n.kind == "value":
            low, high = min(lows), max(highs)
        else:
            low, high = sum(lows), sum(highs)
        total = sum(abs(f.value or 0) for f in cited) or 1
        share = sum(abs(f.value or 0) for f in shaky) / total
        lead = n.kind == "sum" or len(amounts) == 1
        if not bounded:
            low = high = None
        out.append(Doubt(n.text, n.value, low, high, share, why, n.kind, lead))
    return out


def reason_text(doc: dict, f: Field) -> str:
    codes = sorted(doc["reasons"]) or (["low_confidence"] if doc["status"] != "in_review" else [])
    words = ", ".join(REASON_WORDS.get(c, c.replace("_", " ")) for c in codes)
    state = "in review" if doc["status"] == "in_review" else "unchecked"
    return f"{doc['number']} {state}" + (f": {words}" if words else "")


def amount(x: float) -> str:
    return f"{x:,.0f}" if x == int(x) else f"{x:,.2f}"


def headline(found: list[Doubt]) -> str | None:
    """One line to put before the answer, or None.

    Only numbers that could really be different, and by enough to matter, are named. That a
    document is in review the agent already says (its prompt asks it to); the range it cannot
    work out, so this adds it.
    """
    big = [d for d in found if d.lead and d.share >= settings.DOUBT_SHARE]
    ranged = [d for d in big if d.low is None or d.low != d.high]
    if not ranged:
        return None
    parts = [
        f"{d.text} rests on a value read with low confidence, so it is unsure" if d.low is None
        else f"{d.text} could be anywhere from {amount(d.low)} to {amount(d.high)}"
        for d in ranged
    ]  # fmt: skip
    reasons = sorted({r for d in ranged for r in d.reasons})
    return "Unsure: " + "; ".join(parts) + ". Why: " + "; ".join(reasons) + "."
