"""The synthetic world of Ravi Distribution (Pvt) Ltd, Lahore.

Builds suppliers, products and purchase order -> goods receipt -> invoice chains,
then plants labelled problems in some invoices. This module only decides the
data. Drawing the PDFs happens elsewhere.

Same seed -> same scenario, so every eval run sees the same documents.
"""

import json
import random
import tomllib
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

TAX_RULES_FILE = Path(__file__).resolve().parents[3] / "config" / "pk_tax_rules.toml"

PROBLEM_TYPES = (
    "overcharge",  # invoice price above the PO price
    "billed_more_than_received",  # invoice qty above the GRN qty
    "duplicate_invoice",  # the same invoice sent twice
    "tax_without_strn",  # sales tax charged by a supplier with no STRN
    "bad_fbr_number",  # FBR invoice number in the wrong format or wrong date
    "wrong_total",  # total does not add up
)

# How many of each planted problem a scenario gets (duplicates are extra documents).
PROBLEM_PLAN = {
    "overcharge": 6,
    "billed_more_than_received": 6,
    "tax_without_strn": 5,
    "bad_fbr_number": 5,
    "wrong_total": 5,
}
N_CHAINS = 64
N_DUPLICATES = 8  # 64 POs + 64 GRNs + 64 invoices + 8 duplicates = 200 documents

BUYER_NAME = "Ravi Distribution (Pvt) Ltd"
BUYER_NTN = "4417823-6"
BUYER_STRN = "3277876154321"
BUYER_ADDRESS = "14-B Industrial Estate, Kot Lakhpat, Lahore"

STREETS = ["Main Bazaar", "GT Road", "Circular Road", "Mall Road"]
CITIES = ["Lahore", "Karachi", "Faisalabad", "Gujranwala", "Sialkot", "Multan", "Rawalpindi"]

# Fictional trader names. The first one gets three spellings on purpose.
SUPPLIER_NAMES = [
    "Al-Noor Traders",
    "Mehran Foods (Pvt) Ltd",
    "Indus Soap Works",
    "Pak Gulf Oils",
    "Shalimar Tea Company",
    "Karakoram Rice Mills",
    "Sohni Detergents",
    "Chenab Packaging",
    "Zaitoon Edible Oils",
    "Barkat General Store",
    "Faisal Biscuits Factory",
    "Ravi Hygiene Products",
    "Margalla Beverages",
    "Taj Spices",
    "Sitara Home Care",
    "Bolan Salt Works",
    "Lahore Paper Products",
    "Crescent Dairy Supplies",
    "Hamza Enterprises",
    "Usman & Sons",
    "Noor Jahan Cosmetics",
    "Kashmir Matches",
    "Sindh Sugar Agency",
    "Rehmat Flour Mills",
    "Gulberg Trading Co.",
    "Saeed Brothers",
    "Madina Wholesale",
    "Pak Star Plastics",
    "Askari Tissues",
    "Qadri Traders",
    "Habib Oil Mills",
    "Iqbal Distribution Services",
    "Shan-e-Punjab Foods",
    "Anwar Glass Works",
    "Rizwan Hosiery",
    "Bismillah Enterprises",
    "Fazal Din Traders",
    "Zamzam Water Co.",
    "Khyber Matches",
    "Sapphire Cleaning Products",
]
AL_NOOR_SPELLINGS = ["Al-Noor Traders", "Al Noor Trading Co.", "ALNOOR TRADERS"]
N_UNREGISTERED = 6  # suppliers with no STRN

# (description, synthetic HS code, unit, price range in Rs per unit)
PRODUCTS = [
    ("Bath Soap 100g x 72", "3401.1100", "Carton", (3800, 5200)),
    ("Washing Powder 1kg x 12", "3402.2000", "Carton", (2900, 3900)),
    ("Cooking Oil 5L Tin", "1517.9000", "Tin", (2400, 3100)),
    ("Banaspati Ghee 1kg x 12", "1516.2000", "Carton", (5600, 6900)),
    ("Black Tea 950g", "0902.3000", "Pack", (1450, 1900)),
    ("Basmati Rice 25kg", "1006.3000", "Bag", (7200, 9400)),
    ("Sugar 50kg", "1701.9900", "Bag", (6800, 8200)),
    ("Wheat Flour 20kg", "1101.0000", "Bag", (2300, 2900)),
    ("Iodised Salt 800g x 24", "2501.0000", "Carton", (1100, 1500)),
    ("Red Chilli Powder 200g x 24", "0904.2200", "Carton", (3300, 4400)),
    ("Glucose Biscuits x 48", "1905.3100", "Carton", (1600, 2100)),
    ("Shampoo 400ml x 12", "3305.1000", "Carton", (4700, 6100)),
    ("Toothpaste 150g x 36", "3306.1000", "Carton", (5200, 6600)),
    ("Dishwash Bar x 48", "3401.2000", "Carton", (2600, 3400)),
    ("Floor Cleaner 1L x 12", "3402.9000", "Carton", (2800, 3600)),
    ("Tissue Box x 24", "4818.2000", "Carton", (2200, 2900)),
    ("Safety Matches x 100", "3605.0000", "Carton", (900, 1250)),
    ("Mineral Water 1.5L x 6", "2201.1000", "Pack", (420, 560)),
    ("Juice 1L x 12", "2009.8900", "Carton", (2300, 3000)),
    ("Milk Powder 900g", "0402.2100", "Tin", (1800, 2300)),
    ("Plastic Bags 1kg", "3923.2100", "Kg", (380, 520)),
    ("Corrugated Boxes x 50", "4819.1000", "Bundle", (3100, 4000)),
    ("Hand Wash 250ml x 24", "3401.3000", "Carton", (4100, 5300)),
    ("Face Cream 50g x 24", "3304.9900", "Carton", (3600, 4800)),
]

CENT = Decimal("0.01")


def money(x) -> Decimal:
    return Decimal(x).quantize(CENT, rounding=ROUND_HALF_UP)


@dataclass
class Supplier:
    name: str  # canonical name in Ravi's master data
    ntn: str
    strn: str | None  # None = not registered for sales tax
    address: str
    city: str
    spellings: list[str]  # how the name appears on documents
    invoice_kind: str  # 'fbr' or 'manual'
    layout: str  # which invoice template this supplier uses
    fbr_prefix: str | None  # 6-character prefix of its FBR invoice numbers
    skus: list[str]


@dataclass
class Product:
    sku: str
    description: str
    hs_code: str
    unit: str
    price: Decimal


@dataclass
class Line:
    line_no: int
    sku: str
    description: str
    hs_code: str
    unit: str
    qty: int
    unit_price: Decimal | None = None  # GRN lines have no price
    value_excl_tax: Decimal | None = None
    sales_tax_rate: Decimal | None = None
    sales_tax: Decimal | None = None


@dataclass
class PurchaseOrder:
    doc_name: str
    po_number: str
    supplier: str
    po_date: date
    lines: list[Line]
    layout: str = "po"
    scanned: bool = False


@dataclass
class GoodsReceipt:
    doc_name: str
    grn_number: str
    po_number_text: str
    supplier_name_text: str
    supplier: str
    received_date: date
    lines: list[Line]
    layout: str = "grn"
    scanned: bool = False


@dataclass
class Invoice:
    doc_name: str
    kind: str  # 'fbr' or 'manual'
    layout: str
    scanned: bool
    invoice_number: str
    fbr_invoice_number: str | None
    invoice_date: date
    supplier_name_text: str
    supplier: str
    supplier_address: str
    po_number_text: str
    seller_ntn: str
    seller_strn: str | None
    lines: list[Line]
    value_excl_tax: Decimal = Decimal(0)
    sales_tax: Decimal = Decimal(0)
    discount: Decimal = Decimal(0)
    total: Decimal = Decimal(0)
    problems: list[str] = field(default_factory=list)
    duplicate_of: str | None = None


@dataclass
class Scenario:
    seed: int
    suppliers: list[Supplier]
    products: list[Product]
    purchase_orders: list[PurchaseOrder]
    grns: list[GoodsReceipt]
    invoices: list[Invoice]


def standard_tax_rate() -> Decimal:
    rules = tomllib.loads(TAX_RULES_FILE.read_text(encoding="utf-8"))
    return Decimal(str(rules["standard_sales_tax"]["rate_percent"]))


def digits(rng: random.Random, n: int) -> str:
    return str(rng.randint(1, 9)) + "".join(str(rng.randint(0, 9)) for _ in range(n - 1))


def name_variants(name: str) -> list[str]:
    """Other ways a clerk might write this supplier's name."""
    short = name.replace(" (Pvt) Ltd", "").replace(" Co.", "")
    return sorted({name, name.upper(), short})


def po_number_variants(year: int, n: int) -> list[str]:
    """The canonical PO number first, then ways suppliers retype it."""
    return [f"PO-{year}-{n:04d}", f"PO {year}/{n}", f"po#{n:04d}", f"PO{year}-{n:03d}"]


def make_suppliers(rng: random.Random) -> list[Supplier]:
    unregistered = set(rng.sample(range(1, len(SUPPLIER_NAMES)), N_UNREGISTERED))
    suppliers = []
    for i, name in enumerate(SUPPLIER_NAMES):
        registered = i not in unregistered
        # Unregistered suppliers cannot issue FBR e-invoices, so they use manual ones.
        kind = rng.choice(["fbr", "manual"]) if registered else "manual"
        city = rng.choice(CITIES)
        suppliers.append(
            Supplier(
                name=name,
                ntn=f"{digits(rng, 7)}-{rng.randint(0, 9)}",
                strn=digits(rng, 13) if registered else None,
                address=f"Shop {rng.randint(1, 300)}, {rng.choice(STREETS)}, {city}",
                city=city,
                spellings=AL_NOOR_SPELLINGS if i == 0 else name_variants(name),
                invoice_kind=kind,
                layout=f"{kind}_{rng.choice('abc')}",
                fbr_prefix=digits(rng, 6) if kind == "fbr" else None,
                skus=rng.sample(
                    [f"SKU-{j + 1:03d}" for j in range(len(PRODUCTS))], rng.randint(3, 6)
                ),
            )
        )
    return suppliers


def make_products(rng: random.Random) -> list[Product]:
    return [
        Product(f"SKU-{i + 1:03d}", desc, hs, unit, money(rng.randint(lo, hi)))
        for i, (desc, hs, unit, (lo, hi)) in enumerate(PRODUCTS)
    ]


def price_invoice(inv: Invoice, rate: Decimal) -> None:
    """Fill line values, tax and totals the way a correct invoice would."""
    for line in inv.lines:
        line.value_excl_tax = money(line.qty * line.unit_price)
        line.sales_tax_rate = rate
        line.sales_tax = money(line.value_excl_tax * rate / 100)
    inv.value_excl_tax = sum(line.value_excl_tax for line in inv.lines)
    inv.sales_tax = sum(line.sales_tax for line in inv.lines)
    inv.total = inv.value_excl_tax + inv.sales_tax - inv.discount


def fbr_number(prefix: str, when: datetime, seq: int) -> str:
    return f"{prefix}-{when:%d%m%y%H%M%S}-{seq:04d}"


def build_scenario(seed: int = 42) -> Scenario:
    rng = random.Random(seed)
    rate = standard_tax_rate()
    suppliers = make_suppliers(rng)
    products = {p.sku: p for p in make_products(rng)}

    plan = [p for p, n in PROBLEM_PLAN.items() for _ in range(n)]
    plan += [None] * (N_CHAINS - len(plan))
    rng.shuffle(plan)

    pos, grns, invoices = [], [], []
    for n, problem in enumerate(plan, start=1):
        # Pick a supplier that can carry this problem.
        if problem == "tax_without_strn":
            candidates = [s for s in suppliers if s.strn is None]
        elif problem == "bad_fbr_number":
            candidates = [s for s in suppliers if s.invoice_kind == "fbr"]
        else:
            candidates = suppliers
        sup = rng.choice(candidates)
        po_variants = po_number_variants(2026, n)

        po_date = date(2026, 7, 1) + timedelta(days=rng.randint(0, 120))
        po_lines = []
        for line_no, sku in enumerate(
            rng.sample(sup.skus, rng.randint(1, min(4, len(sup.skus)))), 1
        ):
            p = products[sku]
            qty = rng.randint(5, 120)
            po_lines.append(Line(line_no, sku, p.description, p.hs_code, p.unit, qty, p.price))
        pos.append(PurchaseOrder(f"po_{n:03d}", po_variants[0], sup.name, po_date, po_lines))

        # Goods receipt: sometimes less than ordered arrives.
        partial = problem == "billed_more_than_received" or rng.random() < 0.25
        short_line = rng.randrange(len(po_lines))
        grn_lines = []
        for i, pl in enumerate(po_lines):
            qty = (
                pl.qty - rng.randint(1, max(1, pl.qty // 3))
                if partial and i == short_line
                else pl.qty
            )
            grn_lines.append(Line(pl.line_no, pl.sku, pl.description, pl.hs_code, pl.unit, qty))
        received = po_date + timedelta(days=rng.randint(2, 12))
        grns.append(
            GoodsReceipt(
                f"grn_{n:03d}",
                f"GRN-{2026}-{n:04d}",
                rng.choice(po_variants),
                rng.choice(sup.spellings),
                sup.name,
                received,
                grn_lines,
                scanned=rng.random() < 0.3,
            )
        )

        # Invoice: normally bills what was received, at the PO price.
        inv_lines = []
        for pl, gl in zip(po_lines, grn_lines, strict=True):
            qty = pl.qty if problem == "billed_more_than_received" else gl.qty
            inv_lines.append(
                Line(pl.line_no, pl.sku, pl.description, pl.hs_code, pl.unit, qty, pl.unit_price)
            )
        if problem == "overcharge":
            line = rng.choice(inv_lines)
            line.unit_price = money(line.unit_price * Decimal(str(1 + rng.uniform(0.06, 0.15))))

        inv_date = received + timedelta(days=rng.randint(0, 7))
        issued_at = datetime.combine(
            inv_date, time(rng.randint(9, 18), rng.randint(0, 59), rng.randint(0, 59))
        )
        inv = Invoice(
            doc_name=f"inv_{n:03d}",
            kind=sup.invoice_kind,
            layout=sup.layout,
            scanned=rng.random() < 0.35,
            invoice_number=f"{sup.name[:2].upper()}-{rng.randint(1000, 9999)}",
            fbr_invoice_number=fbr_number(sup.fbr_prefix, issued_at, rng.randint(1, 60))
            if sup.fbr_prefix
            else None,
            invoice_date=inv_date,
            supplier_name_text=rng.choice(sup.spellings),
            supplier=sup.name,
            supplier_address=sup.address,
            po_number_text=rng.choice(po_variants),
            seller_ntn=sup.ntn,
            seller_strn=sup.strn,
            lines=inv_lines,
            discount=money(rng.choice([0, 0, 0, 500, 1000]))
            if sup.invoice_kind == "manual"
            else Decimal(0),
            problems=[problem] if problem else [],
        )
        # A supplier with no STRN must not charge sales tax; the planted ones do.
        charges_tax = sup.strn is not None or problem == "tax_without_strn"
        price_invoice(inv, rate if charges_tax else Decimal(0))
        if problem == "wrong_total":
            inv.total += money(rng.choice([100, 900, 1000, 10000]))
        if problem == "bad_fbr_number":
            if rng.random() < 0.5:  # date part does not match the invoice date
                inv.fbr_invoice_number = fbr_number(
                    sup.fbr_prefix, issued_at - timedelta(days=rng.randint(3, 40)), 1
                )
            else:  # wrong shape
                inv.fbr_invoice_number = inv.fbr_invoice_number.replace("-", "", 1)
        invoices.append(inv)

    # The same invoice sent a second time. A real resend is a reprint or a scan,
    # so its file always differs from the first one (an identical file would just
    # be recognised as the same document and skipped).
    for k, original in enumerate(rng.sample(invoices, N_DUPLICATES), start=1):
        dup = Invoice(
            **{
                **asdict_shallow(original),
                "doc_name": f"inv_dup_{k:03d}",
                "scanned": not original.scanned,
            }
        )
        dup.problems = original.problems + ["duplicate_invoice"]
        dup.duplicate_of = original.doc_name
        invoices.append(dup)

    return Scenario(seed, suppliers, list(products.values()), pos, grns, invoices)


def asdict_shallow(obj) -> dict:
    """Field values of a dataclass without deep-copying nested objects."""
    return {name: getattr(obj, name) for name in obj.__dataclass_fields__}


def to_json(scenario: Scenario) -> str:
    """Stable JSON text of the whole scenario (used for hashing and debugging)."""
    return json.dumps(asdict(scenario), default=str, sort_keys=True, indent=1)
