import hashlib
import re
from collections import Counter

import pytest

from paper_trail.synth.scenario import (
    AL_NOOR_SPELLINGS,
    N_DUPLICATES,
    PROBLEM_PLAN,
    build_scenario,
    to_json,
)

FBR_REGEX = re.compile(r"^[A-Z0-9]{6}-(\d{6})\d{6}-\d{4}$")


@pytest.fixture(scope="module")
def sc():
    return build_scenario(seed=42)


def chain(sc, inv):
    """The PO and GRN behind an invoice (duplicates point at their original)."""
    n = (inv.duplicate_of or inv.doc_name).split("_")[-1]
    po = next(p for p in sc.purchase_orders if p.doc_name == f"po_{n}")
    grn = next(g for g in sc.grns if g.doc_name == f"grn_{n}")
    return po, grn


def test_same_seed_same_scenario():
    a = hashlib.sha256(to_json(build_scenario(7)).encode()).hexdigest()
    b = hashlib.sha256(to_json(build_scenario(7)).encode()).hexdigest()
    assert a == b


def test_different_seed_different_scenario():
    assert to_json(build_scenario(1)) != to_json(build_scenario(2))


def test_two_hundred_documents(sc):
    assert len(sc.purchase_orders) + len(sc.grns) + len(sc.invoices) == 200


def test_every_problem_type_is_planted(sc):
    counts = Counter(p for inv in sc.invoices for p in inv.problems)
    assert counts["duplicate_invoice"] == N_DUPLICATES
    for problem, n in PROBLEM_PLAN.items():
        assert counts[problem] >= n  # a duplicate of a bad invoice repeats its problem


def test_al_noor_appears_with_three_spellings(sc):
    al_noor = next(s for s in sc.suppliers if s.name == "Al-Noor Traders")
    assert al_noor.spellings == AL_NOOR_SPELLINGS


def test_unregistered_suppliers_charge_no_tax_unless_planted(sc):
    for inv in sc.invoices:
        if inv.seller_strn is None:
            planted = "tax_without_strn" in inv.problems
            assert (inv.sales_tax > 0) == planted, inv.doc_name


def test_totals_add_up_unless_planted(sc):
    for inv in sc.invoices:
        correct = inv.value_excl_tax + inv.sales_tax - inv.discount
        assert (inv.total != correct) == ("wrong_total" in inv.problems), inv.doc_name


def test_fbr_numbers_valid_unless_planted(sc):
    for inv in sc.invoices:
        if inv.kind != "fbr":
            assert inv.fbr_invoice_number is None
            continue
        m = FBR_REGEX.match(inv.fbr_invoice_number)
        valid = bool(m) and m.group(1) == f"{inv.invoice_date:%d%m%y}"
        assert valid != ("bad_fbr_number" in inv.problems), inv.doc_name


def test_quantities_and_prices_match_unless_planted(sc):
    for inv in sc.invoices:
        po, grn = chain(sc, inv)
        over_qty = any(il.qty > gl.qty for il, gl in zip(inv.lines, grn.lines, strict=True))
        over_price = any(
            il.unit_price > pl.unit_price for il, pl in zip(inv.lines, po.lines, strict=True)
        )
        assert over_qty == ("billed_more_than_received" in inv.problems), inv.doc_name
        assert over_price == ("overcharge" in inv.problems), inv.doc_name


def test_some_deliveries_are_partial_without_any_problem(sc):
    clean_partial = [
        g
        for g, inv in zip(sc.grns, sc.invoices, strict=False)
        if not inv.problems
        and any(gl.qty < pl.qty for gl, pl in zip(g.lines, chain(sc, inv)[0].lines, strict=True))
    ]
    assert clean_partial


def test_duplicates_are_a_different_file_from_their_original(sc):
    by_name = {inv.doc_name: inv for inv in sc.invoices}
    dups = [inv for inv in sc.invoices if inv.duplicate_of]
    assert dups
    for dup in dups:
        assert dup.scanned != by_name[dup.duplicate_of].scanned
