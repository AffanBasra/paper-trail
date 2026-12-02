import pdfplumber
import pytest

from paper_trail.synth.layouts import STYLES
from paper_trail.synth.render import draw_invoice
from paper_trail.synth.scenario import build_scenario

PAD = 1.0  # points of slack around each recorded box


def text_in_box(page, box):
    x0, top, x1, bottom = box
    return page.within_bbox((x0 - PAD, top - PAD, x1 + PAD, bottom + PAD)).extract_text()


def one_invoice_per_layout(kind):
    sc = build_scenario(42)
    seen = {}
    for inv in sc.invoices:
        if inv.kind == kind and inv.layout not in seen:
            seen[inv.layout] = inv
    return sorted(seen.items())


@pytest.mark.parametrize("layout,inv", one_invoice_per_layout("fbr"))
def test_every_recorded_box_holds_exactly_its_text(tmp_path, layout, inv):
    path = tmp_path / f"{inv.doc_name}.pdf"
    fields = draw_invoice(inv, STYLES[layout], path)
    assert "fbr_invoice_number" in fields and "total" in fields
    with pdfplumber.open(path) as pdf:
        page = pdf.pages[0]
        for key, f in fields.items():
            assert text_in_box(page, f["box"]) == f["text"], key


def test_all_three_fbr_layouts_are_used():
    assert [layout for layout, _ in one_invoice_per_layout("fbr")] == ["fbr_a", "fbr_b", "fbr_c"]


def test_same_invoice_gives_identical_pdf_bytes(tmp_path):
    _, inv = one_invoice_per_layout("fbr")[0]
    draw_invoice(inv, STYLES[inv.layout], tmp_path / "a.pdf")
    draw_invoice(inv, STYLES[inv.layout], tmp_path / "b.pdf")
    assert (tmp_path / "a.pdf").read_bytes() == (tmp_path / "b.pdf").read_bytes()
