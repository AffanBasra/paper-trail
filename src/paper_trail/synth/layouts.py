"""Invoice templates. Each supplier always uses one of these.

FBR layouts (fbr_a/b/c) are electronic sales tax invoices with an FBR invoice
number and QR code. They differ in fonts, labels, date and number formats,
block positions and column order, like real suppliers' ERP printouts do.
"""

from paper_trail.synth.render import Style

COMMON_LABELS = {
    "buyer": "Buyer:",
    "seller_ntn": "NTN:",
    "seller_strn": "STRN:",
    "buyer_ntn": "NTN:",
    "buyer_strn": "STRN:",
    "invoice_number": "Invoice No:",
    "invoice_date": "Date:",
    "po_number": "PO Ref:",
    "fbr_invoice_number": "FBR Invoice No:",
    "value_excl_tax": "Value excl. Sales Tax",
    "sales_tax": "Sales Tax",
    "discount": "Discount",
    "total": "Total Amount",
    "qr_caption": "Scan to verify with FBR",
}

FULL_COLUMNS = [
    ("line_no", "Sr", 22),
    ("description", "Description", 150),
    ("hs_code", "HS Code", 58),
    ("unit", "Unit", 42),
    ("qty", "Qty", 34),
    ("unit_price", "Rate", 60),
    ("value_excl_tax", "Value excl. Tax", 68),
    ("sales_tax_rate", "ST %", 30),
    ("sales_tax", "Sales Tax", 56),
]

STYLES = {
    "fbr_a": Style(
        name="fbr_a",
        title="SALES TAX INVOICE",
        font="Helvetica",
        bold="Helvetica-Bold",
        date_format="%d-%m-%Y",
        thousands=True,
        currency_prefix="",
        labels=COMMON_LABELS,
        seller_xy=(40, 60),
        buyer_xy=(40, 125),
        meta_xy=(340, 60),
        table_top=210,
        columns=FULL_COLUMNS,
        qr=True,
    ),
    "fbr_b": Style(
        name="fbr_b",
        title="Tax Invoice (FBR Digital Invoicing)",
        font="Times-Roman",
        bold="Times-Bold",
        date_format="%d/%m/%Y",
        thousands=False,
        currency_prefix="",
        labels={
            **COMMON_LABELS,
            "seller_strn": "Sales Tax Reg. No:",
            "buyer_strn": "Sales Tax Reg. No:",
            "invoice_number": "Inv. Ref No:",
            "po_number": "Your PO No:",
            "value_excl_tax": "Value Excluding Tax",
            "total": "Grand Total",
        },
        seller_xy=(320, 60),
        buyer_xy=(40, 60),
        meta_xy=(40, 135),
        table_top=215,
        columns=[FULL_COLUMNS[i] for i in (0, 2, 1, 4, 3, 5, 6, 7, 8)],
        totals_x=340,
        qr=True,
    ),
    "fbr_c": Style(
        name="fbr_c",
        title="E-INVOICE / SALES TAX INVOICE",
        font="Courier",
        bold="Courier-Bold",
        date_format="%d %b %Y",
        thousands=True,
        currency_prefix="Rs ",
        labels={**COMMON_LABELS, "fbr_invoice_number": "FBR Inv #:", "total": "Payable"},
        seller_xy=(40, 60),
        buyer_xy=(330, 60),
        meta_xy=(40, 125),
        table_top=200,
        columns=[
            ("line_no", "#", 18),
            ("description", "Item", 130),
            ("hs_code", "HS", 60),
            ("qty", "Qty", 34),
            ("unit", "UOM", 42),
            ("unit_price", "Price", 70),
            ("value_excl_tax", "Amount", 74),
            ("sales_tax_rate", "Rate", 34),
            ("sales_tax", "ST", 64),
        ],
        totals_x=300,
        qr=True,
    ),
}
