"""`paper-trail generate`: write every document, its ground truth, and master data.

Output (default data/generated/seed_42/):
    docs/<name>.pdf            the 200 documents, some of them "scanned"
    ground_truth/<name>.json   every value on the document, with page and box,
                               plus planted problems and links to PO/GRN/supplier
    master.json                suppliers (with spellings) and products
"""

import json
import random
import tempfile
from pathlib import Path

import psycopg

from paper_trail.synth.layouts import STYLES
from paper_trail.synth.render import draw_grn, draw_invoice, draw_po
from paper_trail.synth.scan import make_scanned
from paper_trail.synth.scenario import Scenario, build_scenario


def chain_number(doc_name: str) -> int:
    """'inv_012' -> 12. Every PO, GRN and invoice in one chain shares the number."""
    return int(doc_name.split("_")[-1])


def documents(sc: Scenario):
    """Yield (doc, doc_type, links) for all 200 documents.

    links say which PO, GRN and supplier a document really belongs to, whatever
    spelling or PO number format is printed on it.
    """
    for po in sc.purchase_orders:
        yield po, "po", {"supplier": po.supplier}
    for grn in sc.grns:
        po = sc.purchase_orders[chain_number(grn.doc_name) - 1]
        yield grn, "grn", {"supplier": grn.supplier, "po_number": po.po_number}
    for inv in sc.invoices:
        n = chain_number(inv.duplicate_of or inv.doc_name)
        links = {
            "supplier": inv.supplier,
            "po_number": sc.purchase_orders[n - 1].po_number,
            "grn_number": sc.grns[n - 1].grn_number,
            "duplicate_of": inv.duplicate_of,
        }
        yield inv, "invoice", links


def draw(doc, doc_type: str, sc: Scenario, path: Path) -> dict:
    if doc_type == "po":
        supplier = next(s for s in sc.suppliers if s.name == doc.supplier)
        return draw_po(doc, supplier, STYLES["po"], path)
    if doc_type == "grn":
        return draw_grn(doc, STYLES["grn"], path)
    return draw_invoice(doc, STYLES[doc.layout], path)


def generate(out_dir: Path, seed: int = 42) -> Scenario:
    sc = build_scenario(seed)
    (out_dir / "docs").mkdir(parents=True, exist_ok=True)
    (out_dir / "ground_truth").mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory() as tmp:
        for doc, doc_type, links in documents(sc):
            pdf = out_dir / "docs" / f"{doc.doc_name}.pdf"
            if doc.scanned:
                clean = Path(tmp) / pdf.name
                fields = draw(doc, doc_type, sc, clean)
                fields = make_scanned(clean, pdf, fields, random.Random(f"{seed}-{doc.doc_name}"))
            else:
                fields = draw(doc, doc_type, sc, pdf)
            truth = {
                "doc_name": doc.doc_name,
                "doc_type": doc_type,
                "layout": doc.layout,
                "scanned": doc.scanned,
                "file": f"docs/{pdf.name}",
                "fields": fields,
                "problems": getattr(doc, "problems", []),
                "links": links,
            }
            write_json(out_dir / "ground_truth" / f"{doc.doc_name}.json", truth)

    master = {
        "seed": seed,
        "suppliers": [
            {k: getattr(s, k) for k in ("name", "ntn", "strn", "address", "city", "spellings")}
            for s in sc.suppliers
        ],
        "products": [
            {k: getattr(p, k) for k in ("sku", "description", "hs_code", "unit")}
            for p in sc.products
        ],
    }
    write_json(out_dir / "master.json", master)
    return sc


def write_json(path: Path, data) -> None:
    path.write_text(json.dumps(data, indent=1, sort_keys=True, default=str), encoding="utf-8")


def seed_master_data(conn: psycopg.Connection, sc: Scenario) -> None:
    """Load suppliers, their spellings and products: what Ravi's ERP already knows."""
    for s in sc.suppliers:
        (supplier_id,) = conn.execute(
            "INSERT INTO core.suppliers (name, ntn, strn, address, city)"
            " VALUES (%s, %s, %s, %s, %s) RETURNING supplier_id",
            [s.name, s.ntn, s.strn, s.address, s.city],
        ).fetchone()
        for alias in s.spellings:
            conn.execute(
                "INSERT INTO core.supplier_aliases (alias, supplier_id) VALUES (%s, %s)",
                [alias, supplier_id],
            )
    for p in sc.products:
        conn.execute(
            "INSERT INTO core.products (sku, description, hs_code, unit) VALUES (%s, %s, %s, %s)",
            [p.sku, p.description, p.hs_code, p.unit],
        )
    conn.commit()
