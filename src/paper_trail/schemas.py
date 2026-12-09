"""What Claude must return for each document type.

Every value comes with a confidence and the exact text it was read from. The
source text is what lets us find the value's box on the page afterwards, so the
paper trail never depends on where a template happens to put things.

`to_fields` flattens a parsed document into the same {key: {...}} shape as the
ground truth files, which is what the loader and the rule checks take.
"""

from datetime import date
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, Field, WithJsonSchema

# Pydantic tells the model a Decimal may be a number or a string, and some models then write
# "18%" or "1,250.00". Asking for a JSON number keeps them to plain numbers; Pydantic still
# reads a JSON number into an exact Decimal.
Number = Annotated[Decimal, WithJsonSchema({"type": "number"})]


class Read(BaseModel):
    """One value read from the document."""

    confidence: float = Field(ge=0, le=1, description="How sure you are, 0 to 1.")
    source_text: str | None = Field(
        description="The exact characters printed on the page for this value, copied as "
        "they appear (same spacing, commas, currency). null if the value is not on the page."
    )


class Text(Read):
    value: str | None


class Money(Read):
    value: Number | None = Field(description="Plain number, no commas or currency: 12345.00")


class Quantity(Read):
    value: Number | None


class Percent(Read):
    value: Number | None = Field(description="Percent as a number: 18 for 18%")


class Day(Read):
    value: date | None = Field(description="ISO date YYYY-MM-DD")


class InvoiceLine(BaseModel):
    description: Text
    hs_code: Text
    unit: Text
    qty: Quantity
    unit_price: Money = Field(description="Price per unit, excluding sales tax")
    value_excl_tax: Money
    sales_tax_rate: Percent
    sales_tax: Money


class Invoice(BaseModel):
    supplier_name: Text = Field(description="The seller, exactly as printed")
    seller_ntn: Text
    seller_strn: Text = Field(description="Sales Tax Registration Number of the seller")
    buyer_name: Text
    buyer_ntn: Text
    buyer_strn: Text
    invoice_number: Text = Field(description="The supplier's own invoice / serial / bill number")
    fbr_invoice_number: Text = Field(description="FBR e-invoice number, only if printed")
    invoice_date: Day
    po_number: Text = Field(description="Buyer's purchase order number, exactly as printed")
    value_excl_tax: Money
    sales_tax: Money
    discount: Money
    total: Money
    lines: list[InvoiceLine]


class PurchaseOrderLine(BaseModel):
    description: Text
    unit: Text
    qty: Quantity
    unit_price: Money


class PurchaseOrder(BaseModel):
    po_number: Text
    po_date: Day
    supplier_name: Text
    seller_ntn: Text
    lines: list[PurchaseOrderLine]


class GoodsReceiptLine(BaseModel):
    description: Text
    unit: Text
    qty: Quantity = Field(description="Quantity received")


class GoodsReceipt(BaseModel):
    grn_number: Text
    received_date: Day
    po_number: Text = Field(description="PO number exactly as written on the GRN")
    supplier_name: Text
    lines: list[GoodsReceiptLine]


SCHEMAS = {"invoice": Invoice, "po": PurchaseOrder, "grn": GoodsReceipt}


def normalize(r: Read) -> str | None:
    """A value as the same plain string the ground truth uses."""
    v = r.value
    if v is None:
        return None
    if isinstance(r, Money | Percent):
        return f"{v:.2f}"
    if isinstance(r, Quantity):
        return f"{v.normalize():f}"  # 12, 12.5
    if isinstance(r, Day):
        return v.isoformat()
    return v.strip()


def to_fields(doc: BaseModel) -> dict[str, dict]:
    """Flatten into {"total": {...}, "lines[1].qty": {...}}; values not on the page are left out."""
    fields = {}

    def add(key: str, r: Read) -> None:
        value = normalize(r)
        if value is not None:
            fields[key] = {"value": value, "text": r.source_text, "confidence": r.confidence}

    for name in type(doc).model_fields:
        attr = getattr(doc, name)
        if isinstance(attr, Read):
            add(name, attr)
    for n, line in enumerate(getattr(doc, "lines", []), start=1):
        for name in type(line).model_fields:
            add(f"lines[{n}].{name}", getattr(line, name))
    return fields
