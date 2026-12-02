"""Draw documents as PDFs and record where every value was drawn.

Because we draw the PDF ourselves, we know the exact box of each value. That box
is the ground truth for the "paper trail": later, extraction must find the same
box. Boxes use pdfplumber's coordinates: PDF points, origin at the top left.
"""

from dataclasses import dataclass, field, replace
from decimal import Decimal
from pathlib import Path

from reportlab.graphics import renderPDF
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase.pdfmetrics import getFont, stringWidth
from reportlab.pdfgen import canvas

PAGE_W, PAGE_H = A4


@dataclass
class Style:
    """Everything that makes one supplier's invoice template look different."""

    name: str
    title: str
    font: str  # 'Helvetica', 'Times-Roman' or 'Courier'
    bold: str
    date_format: str  # strftime pattern
    thousands: bool  # 1,234.00 vs 1234.00
    currency_prefix: str  # '' or 'Rs '
    labels: dict[str, str]  # field key -> printed label
    seller_xy: tuple[float, float]  # (x, top) of the seller block
    buyer_xy: tuple[float, float]
    meta_xy: tuple[float, float]  # invoice number, date, PO reference
    table_top: float
    columns: list[tuple[str, str, float]]  # (line field, header, width)
    totals_x: float = 360
    qr: bool = False


@dataclass
class Recorder:
    """A reportlab canvas that remembers the box of every value it draws."""

    path: Path
    fields: dict = field(default_factory=dict)

    def __post_init__(self):
        # invariant=1 removes timestamps and random IDs, so the same input
        # gives byte-identical PDFs.
        self.c = canvas.Canvas(str(self.path), pagesize=A4, invariant=1)

    def text(self, x, top, s, font, size=9, key=None, value=None, align="left"):
        """Draw `s` with its top edge `top` points below the top of the page."""
        width = stringWidth(s, font, size)
        if align == "right":
            x -= width
        face = getFont(font).face
        descent = face.descent / 1000 * size  # negative
        baseline = PAGE_H - top - size - descent
        self.c.setFont(font, size)
        self.c.drawString(x, baseline, s)
        if key:
            self.fields[key] = {
                "value": value if value is not None else s,
                "text": s,
                "page": 1,
                "box": [round(x, 2), round(top, 2), round(x + width, 2), round(top + size, 2)],
            }
        return x + width

    def hline(self, x0, x1, top):
        self.c.line(x0, PAGE_H - top, x1, PAGE_H - top)

    def qr(self, data, x, top, size=80):
        widget = QrCodeWidget(data)
        bx0, by0, bx1, by1 = widget.getBounds()
        drawing = Drawing(
            size, size, transform=[size / (bx1 - bx0), 0, 0, size / (by1 - by0), 0, 0]
        )
        drawing.add(widget)
        renderPDF.draw(drawing, self.c, x, PAGE_H - top - size)

    def save(self) -> dict:
        self.c.showPage()
        self.c.save()
        return self.fields


def fmt_money(amount: Decimal, style: Style, prefix: bool = True) -> str:
    """Money as this template prints it. Table cells skip the "Rs " prefix."""
    s = f"{amount:,.2f}" if style.thousands else f"{amount:.2f}"
    return style.currency_prefix + s if prefix else s


def labelled(r: Recorder, style: Style, x, top, key, text, value=None, label_w=95):
    """Draw 'Label:  value' and record the value's box under `key`."""
    r.text(x, top, style.labels[key], style.bold)
    r.text(x + label_w, top, text, style.font, key=key, value=value)


def draw_invoice(inv, style: Style, path: Path) -> dict:
    """Draw one supplier invoice. Returns the ground-truth fields."""
    from paper_trail.synth.scenario import BUYER_ADDRESS, BUYER_NAME, BUYER_NTN, BUYER_STRN

    r = Recorder(path)
    f, b = style.font, style.bold
    r.text(PAGE_W / 2 - stringWidth(style.title, b, 14) / 2, 30, style.title, b, size=14)

    x, top = style.seller_xy
    r.text(x, top, inv.supplier_name_text, b, size=11, key="supplier_name")
    r.text(x, top + 15, inv.supplier_address, f, key="supplier_address")
    labelled(r, style, x, top + 28, "seller_ntn", inv.seller_ntn)
    if inv.seller_strn:
        labelled(r, style, x, top + 40, "seller_strn", inv.seller_strn)

    x, top = style.buyer_xy
    r.text(x, top, style.labels["buyer"], b)
    r.text(x, top + 13, BUYER_NAME, f, key="buyer_name")
    r.text(x, top + 25, BUYER_ADDRESS, f)
    labelled(r, style, x, top + 37, "buyer_ntn", BUYER_NTN)
    labelled(r, style, x, top + 49, "buyer_strn", BUYER_STRN)

    x, top = style.meta_xy
    date_text = inv.invoice_date.strftime(style.date_format)
    labelled(r, style, x, top, "invoice_number", inv.invoice_number)
    labelled(r, style, x, top + 12, "invoice_date", date_text, inv.invoice_date.isoformat())
    labelled(r, style, x, top + 24, "po_number", inv.po_number_text)
    if inv.fbr_invoice_number:
        labelled(r, style, x, top + 36, "fbr_invoice_number", inv.fbr_invoice_number)

    top, x1 = draw_table(r, style, inv.lines, style.table_top)
    totals = [("value_excl_tax", inv.value_excl_tax), ("sales_tax", inv.sales_tax)]
    if inv.discount:
        totals.append(("discount", inv.discount))
    totals.append(("total", inv.total))
    draw_totals(r, style, totals, top, x1)

    if style.qr and inv.fbr_invoice_number:
        r.qr(inv.fbr_invoice_number, 40, top + 20)
        r.text(40, top + 104, style.labels["qr_caption"], f, size=7)

    return r.save()


def draw_table(r: Recorder, style: Style, lines, top) -> tuple[float, float]:
    """Draw the items table. Returns (top of the space below it, right edge)."""
    f, b = style.font, style.bold
    x0, x1 = 40, 40 + sum(w for _, _, w in style.columns)
    r.hline(x0, x1, top - 3)
    x = x0
    for _, header, width in style.columns:
        r.text(x + 2, top, header, b, size=8)
        x += width
    r.hline(x0, x1, top + 12)
    for i, line in enumerate(lines):
        row_top = top + 18 + i * 14
        x = x0
        for col, _, width in style.columns:
            text, value = cell(line, col, style)
            key = f"lines[{line.line_no}].{col}" if col != "line_no" else None
            if col in ("description", "hs_code", "unit", "line_no"):
                r.text(x + 2, row_top, text, f, size=8, key=key, value=value)
            else:
                r.text(x + width - 3, row_top, text, f, size=8, key=key, value=value, align="right")
            x += width
    bottom = top + 18 + len(lines) * 14 + 6
    r.hline(x0, x1, bottom)
    return bottom, x1


def draw_totals(r: Recorder, style: Style, totals, top, x1) -> None:
    """Right-aligned 'Label   amount' rows under the table."""
    for k, (key, amount) in enumerate(totals):
        t = top + 10 + k * 14
        r.text(style.totals_x, t, style.labels[key], style.bold)
        text = fmt_money(amount, style)
        r.text(x1 - 3, t, text, style.font, key=key, value=f"{amount:.2f}", align="right")


def draw_po(po, supplier, style: Style, path: Path) -> dict:
    """Draw a purchase order issued by Ravi Distribution."""
    from paper_trail.synth.scenario import BUYER_ADDRESS, BUYER_NAME, money

    r = Recorder(path)
    f, b = style.font, style.bold
    r.text(40, 30, BUYER_NAME, b, size=13, key="buyer_name")
    r.text(40, 46, BUYER_ADDRESS, f)
    r.text(400, 30, style.title, b, size=13)
    x, top = style.meta_xy
    labelled(r, style, x, top, "po_number", po.po_number)
    date_text = po.po_date.strftime(style.date_format)
    labelled(r, style, x, top + 12, "po_date", date_text, po.po_date.isoformat())
    x, top = style.seller_xy
    r.text(x, top, style.labels["supplier"], b)
    r.text(x, top + 13, supplier.name, f, key="supplier_name")
    r.text(x, top + 25, supplier.address, f)
    labelled(r, style, x, top + 37, "seller_ntn", supplier.ntn)

    lines = [replace(ln, value_excl_tax=money(ln.qty * ln.unit_price)) for ln in po.lines]
    top, x1 = draw_table(r, style, lines, style.table_top)
    draw_totals(r, style, [("total", sum(ln.value_excl_tax for ln in lines))], top, x1)
    r.text(40, top + 60, "All prices exclude sales tax. Authorised by: Purchase Manager", f, size=8)
    return r.save()


def draw_grn(grn, style: Style, path: Path) -> dict:
    """Draw a goods received note filled in at Ravi's warehouse."""
    from paper_trail.synth.scenario import BUYER_NAME

    r = Recorder(path)
    f, b = style.font, style.bold
    r.text(40, 30, BUYER_NAME, b, size=13, key="buyer_name")
    r.text(40, 46, "Warehouse: Kot Lakhpat, Lahore", f)
    r.text(380, 30, style.title, b, size=13)
    x, top = style.meta_xy
    labelled(r, style, x, top, "grn_number", grn.grn_number)
    date_text = grn.received_date.strftime(style.date_format)
    labelled(r, style, x, top + 12, "received_date", date_text, grn.received_date.isoformat())
    labelled(r, style, x, top + 24, "po_number", grn.po_number_text)
    x, top = style.seller_xy
    labelled(r, style, x, top, "supplier_name", grn.supplier_name_text, label_w=60)

    top, _ = draw_table(r, style, grn.lines, style.table_top)
    r.text(40, top + 30, "Received by: ____________________    Store Keeper", f)
    return r.save()


def cell(line, col: str, style: Style) -> tuple[str, str]:
    """Printed text and normalized value for one table cell."""
    v = getattr(line, col)
    if col in ("unit_price", "value_excl_tax", "sales_tax"):
        return fmt_money(v, style, prefix=False), f"{v:.2f}"
    if col == "sales_tax_rate":
        return f"{v:g}%", f"{v:.2f}"
    return str(v), str(v)
