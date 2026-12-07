"""Three-way match: invoice vs purchase order vs goods received.

Runs on what is loaded in the warehouse. It first links each document to its
supplier and PO (the printed names and PO numbers are messy), then checks every
invoice:
  - the PO exists and is open
  - price is within tolerance of the PO price      -> overcharge
  - billed quantity is not more than was received  -> billed_more_than_received
  - the same invoice was not already submitted     -> duplicate_invoice

Nothing here knows about templates: it uses names, numbers and descriptions only.
"""

import re
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from difflib import SequenceMatcher

import psycopg

from paper_trail import settings
from paper_trail.rules import Issue, digits

LEGAL_WORDS = {"pvt", "private", "ltd", "limited", "co", "company", "inc"}


def normalize_name(name: str) -> str:
    """'Al Noor Trading Co.' -> 'alnoortrading'. Drops punctuation, case and legal-form words."""
    words = re.findall(r"[a-z0-9]+", name.lower())
    return "".join(w for w in words if w not in LEGAL_WORDS)


def similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio()


def find_supplier(name: str | None, ntn: str | None, suppliers, aliases) -> int | None:
    """Supplier id for a printed name/NTN, or None if we are not sure.

    suppliers: [(supplier_id, ntn)]; aliases: [(alias, supplier_id)].
    """
    if ntn:  # the NTN is a unique tax ID, so it beats any spelling
        for supplier_id, known in suppliers:
            if known and digits(known)[:7] == digits(ntn)[:7]:
                return supplier_id
    if not name:
        return None
    target = normalize_name(name)
    best, best_score = None, 0.0
    for alias, supplier_id in aliases:
        score = similarity(target, normalize_name(alias))
        if score > best_score:
            best, best_score = supplier_id, score
    return best if best_score >= settings.SUPPLIER_NAME_MATCH else None


def po_key(text: str | None) -> tuple[int | None, int] | None:
    """(year or None, sequence) from a PO number however it was typed.

    'PO-2026-0012', 'PO 2026/12', 'PO2026-012' -> (2026, 12); 'po#0012' -> (None, 12).
    """
    groups = re.findall(r"\d+", text or "")
    if not groups:
        return None
    seq = int(groups[-1])
    year = int(groups[0]) if len(groups) > 1 and len(groups[0]) == 4 else None
    return year, seq


def find_po(text: str | None, supplier_id: int | None, pos) -> int | None:
    """pos: [(po_id, po_number, supplier_id)]. The PO id, or None unless exactly one fits."""
    key = po_key(text)
    if key is None:
        return None
    year, seq = key
    hits = []
    for po_id, number, po_supplier in pos:
        po_year, po_seq = po_key(number)
        if po_seq != seq or (year and po_year and year != po_year):
            continue
        if supplier_id and po_supplier and supplier_id != po_supplier:
            continue
        hits.append(po_id)
    return hits[0] if len(hits) == 1 else None


def pair_lines(invoice_lines, po_lines) -> dict:
    """Match invoice lines to PO lines by description. Returns {invoice_line_id: po_line_id}."""
    pairs, used = {}, set()
    for inv_id, inv_desc in invoice_lines:
        best, best_score = None, 0.0
        for po_line_id, po_desc in po_lines:
            if po_line_id in used:
                continue
            score = similarity(normalize_name(inv_desc or ""), normalize_name(po_desc or ""))
            if score > best_score:
                best, best_score = po_line_id, score
        if best is not None and best_score >= settings.LINE_DESCRIPTION_MATCH:
            pairs[inv_id] = best
            used.add(best)
    return pairs


def link_documents(conn: psycopg.Connection) -> None:
    """Fill supplier_id and po_id on POs, GRNs and invoices from what was printed."""
    suppliers = conn.execute("SELECT supplier_id, ntn FROM core.suppliers").fetchall()
    aliases = conn.execute("SELECT alias, supplier_id FROM core.supplier_aliases").fetchall()
    for po_id, name in conn.execute(
        "SELECT po_id, supplier_name_text FROM core.purchase_orders"
    ).fetchall():
        sid = find_supplier(name, None, suppliers, aliases)
        conn.execute(
            "UPDATE core.purchase_orders SET supplier_id = %s WHERE po_id = %s", [sid, po_id]
        )
    pos = conn.execute("SELECT po_id, po_number, supplier_id FROM core.purchase_orders").fetchall()
    for grn_id, name, po_text in conn.execute(
        "SELECT grn_id, supplier_name_text, po_number_text FROM core.grns"
    ).fetchall():
        sid = find_supplier(name, None, suppliers, aliases)
        conn.execute(
            "UPDATE core.grns SET supplier_id = %s, po_id = %s WHERE grn_id = %s",
            [sid, find_po(po_text, sid, pos), grn_id],
        )
    for inv_id, name, ntn, po_text in conn.execute(
        "SELECT invoice_id, supplier_name_text, seller_ntn, po_number_text FROM core.invoices"
    ).fetchall():
        sid = find_supplier(name, ntn, suppliers, aliases)
        conn.execute(
            "UPDATE core.invoices SET supplier_id = %s, po_id = %s WHERE invoice_id = %s",
            [sid, find_po(po_text, sid, pos), inv_id],
        )


def find_duplicates(invoices) -> dict[int, int]:
    """{invoice_id: id of the earlier invoice it repeats}.

    Same supplier and same invoice number (ignoring case and punctuation), or the
    same FBR invoice number. invoices must be sorted oldest first.
    """
    seen, dups = {}, {}
    for inv in invoices:
        keys = []
        if inv["supplier_id"] and inv["invoice_number"]:
            keys.append(("no", inv["supplier_id"], normalize_name(inv["invoice_number"])))
        if inv["fbr_invoice_number"]:
            keys.append(("fbr", inv["fbr_invoice_number"]))
        earlier = next((seen[k] for k in keys if k in seen), None)
        if earlier:
            dups[inv["invoice_id"]] = earlier
        for k in keys:
            seen.setdefault(k, inv["invoice_id"])
    return dups


@dataclass(frozen=True)
class LineCheck:
    """What the PO and GRNs say one invoice line should be."""

    po_price: Decimal | None
    allowed_qty: Decimal  # received, less what earlier distinct invoices already billed


def three_way_match(conn: psycopg.Connection) -> dict[int, list[Issue]]:
    """Link documents, then check every invoice. Returns {invoice_id: issues}."""
    return check_invoices(conn)[0]


def check_invoices(
    conn: psycopg.Connection, link: bool = True
) -> tuple[dict[int, list[Issue]], dict[int, LineCheck], dict[int, int]]:
    """The three-way match, plus a LineCheck per paired invoice line (by invoice_line_id)
    and the duplicates found ({invoice_id: the earlier invoice_id it repeats}).

    link=False reads the links already stored, so a read-only connection can use it.
    """
    if link:
        link_documents(conn)
    cur = conn.cursor(row_factory=psycopg.rows.dict_row)
    invoices = cur.execute(
        "SELECT i.invoice_id, i.supplier_id, i.po_id, i.invoice_number, i.fbr_invoice_number,"
        " p.status AS po_status FROM core.invoices i LEFT JOIN core.purchase_orders p USING (po_id)"
        " ORDER BY i.invoice_date NULLS LAST, i.invoice_id"
    ).fetchall()
    po_lines = defaultdict(list)
    for r in cur.execute("SELECT po_id, po_line_id, description, unit_price FROM core.po_lines"):
        po_lines[r["po_id"]].append(r)
    received = defaultdict(Decimal)  # po_line_id -> qty received over all GRNs for that PO
    for r in cur.execute(
        "SELECT g.po_id, gl.description, gl.qty_received FROM core.grn_lines gl"
        " JOIN core.grns g USING (grn_id) WHERE g.po_id IS NOT NULL"
    ):
        pairs = pair_lines(
            [(0, r["description"])],
            [(p["po_line_id"], p["description"]) for p in po_lines[r["po_id"]]],
        )
        if 0 in pairs:
            received[pairs[0]] += r["qty_received"] or 0
    inv_lines = defaultdict(list)
    for r in cur.execute(
        "SELECT invoice_id, invoice_line_id, description, qty, unit_price FROM core.invoice_lines"
    ):
        inv_lines[r["invoice_id"]].append(r)

    duplicates = find_duplicates(invoices)
    billed = defaultdict(Decimal)  # po_line_id -> qty billed by earlier, distinct invoices
    tolerance = 1 + Decimal(settings.PRICE_TOLERANCE_PERCENT) / 100
    results, checks = {}, {}
    for inv in invoices:
        iid, issues = inv["invoice_id"], []
        if iid in duplicates:
            issues.append(
                Issue(
                    "duplicate_invoice",
                    f"repeats invoice id {duplicates[iid]}",
                    ("invoice_number",),
                )
            )
        if inv["po_id"] is None:
            issues.append(
                Issue(
                    "po_not_found",
                    "no single open PO matches the PO number printed",
                    ("po_number",),
                )
            )
            results[iid] = issues
            continue
        if inv["po_status"] != "open":
            issues.append(Issue("po_not_open", f"PO is {inv['po_status']}", ("po_number",)))
        lines = {p["po_line_id"]: p for p in po_lines[inv["po_id"]]}
        pairs = pair_lines(
            [(r["invoice_line_id"], r["description"]) for r in inv_lines[iid]],
            [(k, p["description"]) for k, p in lines.items()],
        )
        over_price, over_qty = [], []
        for r in inv_lines[iid]:
            po_line_id = pairs.get(r["invoice_line_id"])
            if po_line_id is None:
                issues.append(Issue("line_not_on_po", f"'{r['description']}' is not on the PO", ()))
                continue
            po_price = lines[po_line_id]["unit_price"]
            if (
                r["unit_price"] is not None
                and po_price is not None
                and r["unit_price"] > po_price * tolerance
            ):
                over_price.append(f"'{r['description']}' Rs {r['unit_price']} vs PO Rs {po_price}")
            # A duplicate is the same bill again: check it as if it stood alone.
            already = Decimal(0) if iid in duplicates else billed[po_line_id]
            checks[r["invoice_line_id"]] = LineCheck(po_price, received[po_line_id] - already)
            if r["qty"] is not None and already + r["qty"] > received[po_line_id]:
                got = received[po_line_id]
                over_qty.append(f"'{r['description']}' billed {already + r['qty']}, received {got}")
            if iid not in duplicates:
                billed[po_line_id] += r["qty"] or 0
        if over_price:
            issues.append(Issue("overcharge", "; ".join(over_price), ()))
        if over_qty:
            issues.append(Issue("billed_more_than_received", "; ".join(over_qty), ()))
        results[iid] = issues
    return results, checks, duplicates
