import pdfplumber
import pytest

from paper_trail.synth.layouts import STYLES
from paper_trail.synth.render import draw_grn, draw_invoice, draw_po
from paper_trail.synth.scenario import build_scenario

PAD = 1.0  # points of slack around each recorded box


def text_in_box(page, box):
    x0, top, x1, bottom = box
    return page.within_bbox((x0 - PAD, top - PAD, x1 + PAD, bottom + PAD)).extract_text()


def assert_boxes_hold_their_text(path, fields):
    """Cropping the page to a field's box must give exactly that field's text."""
    with pdfplumber.open(path) as pdf:
        page = pdf.pages[0]
        for key, f in fields.items():
            assert text_in_box(page, f["box"]) == f["text"], key


def one_invoice_per_layout(kind):
    sc = build_scenario(42)
    seen = {}
    for inv in sc.invoices:
        if inv.kind == kind and inv.layout not in seen:
            seen[inv.layout] = inv
    return sorted(seen.items())


@pytest.mark.parametrize(
    "layout,inv", one_invoice_per_layout("fbr") + one_invoice_per_layout("manual")
)
def test_every_recorded_box_holds_exactly_its_text(tmp_path, layout, inv):
    path = tmp_path / f"{inv.doc_name}.pdf"
    fields = draw_invoice(inv, STYLES[layout], path)
    assert "total" in fields
    assert ("fbr_invoice_number" in fields) == (inv.kind == "fbr")
    assert_boxes_hold_their_text(path, fields)


def test_po_and_grn_boxes_hold_their_text(tmp_path):
    sc = build_scenario(42)
    po, grn = max(sc.purchase_orders, key=lambda p: len(p.lines)), sc.grns[0]
    supplier = next(s for s in sc.suppliers if s.name == po.supplier)
    fields = draw_po(po, supplier, STYLES["po"], tmp_path / "po.pdf")
    assert {"po_number", "po_date", "total", "lines[1].unit_price"} <= fields.keys()
    assert_boxes_hold_their_text(tmp_path / "po.pdf", fields)
    fields = draw_grn(grn, STYLES["grn"], tmp_path / "grn.pdf")
    assert {"grn_number", "received_date", "po_number", "lines[1].qty"} <= fields.keys()
    assert_boxes_hold_their_text(tmp_path / "grn.pdf", fields)


def test_all_six_invoice_layouts_are_used():
    assert [layout for layout, _ in one_invoice_per_layout("fbr")] == ["fbr_a", "fbr_b", "fbr_c"]
    manual = [layout for layout, _ in one_invoice_per_layout("manual")]
    assert manual == ["manual_a", "manual_b", "manual_c"]


def test_same_invoice_gives_identical_pdf_bytes(tmp_path):
    _, inv = one_invoice_per_layout("fbr")[0]
    draw_invoice(inv, STYLES[inv.layout], tmp_path / "a.pdf")
    draw_invoice(inv, STYLES[inv.layout], tmp_path / "b.pdf")
    assert (tmp_path / "a.pdf").read_bytes() == (tmp_path / "b.pdf").read_bytes()
