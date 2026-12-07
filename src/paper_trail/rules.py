"""Pakistani sales tax checks on one document.

Each check takes the document's values as a flat dict {key: plain string}, the
same keys as the ground truth ("total", "lines[2].qty"), and returns a list of
Issues. They read only values, never positions, so they work on any layout.

Rates and ID formats come from config/pk_tax_rules.toml, never from this file.
"""

import re
import tomllib
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

RULES_FILE = Path(__file__).resolve().parents[2] / "config" / "pk_tax_rules.toml"
RULES = tomllib.loads(RULES_FILE.read_text(encoding="utf-8"))

# Printed amounts are rounded per line, so allow one rupee of rounding difference.
ROUNDING = Decimal("1.00")


@dataclass(frozen=True)
class Issue:
    code: str
    detail: str
    keys: tuple[str, ...] = ()  # which fields it is about


def digits(s: str | None) -> str:
    return re.sub(r"\D", "", s or "")


def check_strn(values: dict) -> list[Issue]:
    strn = values.get("seller_strn")
    if strn and len(digits(strn)) != RULES["strn"]["digits"]:
        return [
            Issue(
                "bad_strn",
                f"STRN '{strn}' is not {RULES['strn']['digits']} digits",
                ("seller_strn",),
            )
        ]
    return []


def check_ntn(values: dict) -> list[Issue]:
    ntn = values.get("seller_ntn")
    if not ntn:
        return []
    n = digits(ntn)
    rule = RULES["ntn"]
    ok = len(n) == rule["digits"] or (rule["check_digit_optional"] and len(n) == rule["digits"] + 1)
    ok = ok or len(n) == rule["cnic_digits"]  # individuals use their CNIC as NTN
    return (
        []
        if ok
        else [Issue("bad_ntn", f"NTN '{ntn}' has the wrong number of digits", ("seller_ntn",))]
    )


def check_tax_needs_strn(values: dict) -> list[Issue]:
    """Only a person with an STRN may charge sales tax. An NTN alone is not enough."""
    tax = Decimal(values.get("sales_tax") or "0")
    strn_ok = len(digits(values.get("seller_strn"))) == RULES["strn"]["digits"]
    if tax > 0 and not strn_ok:
        why = "only an NTN is shown" if values.get("seller_ntn") else "no STRN is shown"
        return [
            Issue(
                "tax_without_strn",
                f"Charges Rs {tax} sales tax but {why}",
                ("sales_tax", "seller_strn"),
            )
        ]
    return []


def check_fbr_number(values: dict) -> list[Issue]:
    """FBR invoice number must match the pattern, and its DDMMYY must be the invoice date."""
    number = values.get("fbr_invoice_number")
    if not number:
        return []
    if not re.match(RULES["fbr_invoice_number"]["regex"], number):
        pattern = RULES["fbr_invoice_number"]["pattern"]
        return [
            Issue("bad_fbr_number", f"'{number}' does not match {pattern}", ("fbr_invoice_number",))
        ]
    invoice_date = values.get("invoice_date")
    if invoice_date:
        printed = date.fromisoformat(invoice_date).strftime("%d%m%y")
        if number.split("-")[1][:6] != printed:
            detail = f"date part {number.split('-')[1][:6]} is not the invoice date {invoice_date}"
            return [Issue("bad_fbr_number", detail, ("fbr_invoice_number", "invoice_date"))]
    return []


def line_numbers(values: dict) -> list[int]:
    return sorted({int(m.group(1)) for k in values if (m := re.match(r"lines\[(\d+)\]\.", k))})


def money(values: dict, key: str) -> Decimal | None:
    v = values.get(key)
    return Decimal(v) if v is not None else None


def check_line_math(values: dict) -> list[Issue]:
    """qty x price = value, and value x rate = tax, on every line (where printed)."""
    issues = []
    for n in line_numbers(values):
        p = f"lines[{n}]."
        qty, price, value = (money(values, p + k) for k in ("qty", "unit_price", "value_excl_tax"))
        if None not in (qty, price, value) and abs(qty * price - value) > ROUNDING:
            keys = (p + "qty", p + "unit_price", p + "value_excl_tax")
            issues.append(Issue("line_math", f"line {n}: {qty} x {price} is not {value}", keys))
        rate, tax = money(values, p + "sales_tax_rate"), money(values, p + "sales_tax")
        if None not in (value, rate, tax) and abs(value * rate / 100 - tax) > ROUNDING:
            keys = (p + "value_excl_tax", p + "sales_tax_rate", p + "sales_tax")
            issues.append(Issue("line_math", f"line {n}: {rate}% of {value} is not {tax}", keys))
    return issues


def check_totals(values: dict) -> list[Issue]:
    """Lines add up to the value, and value + tax - discount = total."""
    issues = []
    lines = line_numbers(values)
    value = money(values, "value_excl_tax")
    line_values = [money(values, f"lines[{n}].value_excl_tax") for n in lines]
    if (
        value is not None
        and lines
        and None not in line_values
        and abs(sum(line_values) - value) > ROUNDING
    ):
        issues.append(
            Issue(
                "wrong_total",
                f"lines add up to {sum(line_values)}, not {value}",
                ("value_excl_tax",),
            )
        )
    total = money(values, "total")
    if value is not None and total is not None:
        tax = money(values, "sales_tax") or Decimal(0)
        discount = money(values, "discount") or Decimal(0)
        expected = value + tax - discount
        if abs(expected - total) > ROUNDING:
            detail = f"{value} + {tax} - {discount} = {expected}, but total says {total}"
            issues.append(Issue("wrong_total", detail, ("total",)))
    return issues


INVOICE_CHECKS = [
    check_strn,
    check_ntn,
    check_tax_needs_strn,
    check_fbr_number,
    check_line_math,
    check_totals,
]


def check_invoice(values: dict) -> list[Issue]:
    return [issue for check in INVOICE_CHECKS for issue in check(values)]
