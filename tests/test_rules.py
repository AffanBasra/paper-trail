import json

import pytest

from paper_trail.rules import (
    check_fbr_number,
    check_invoice,
    check_line_math,
    check_ntn,
    check_strn,
    check_tax_needs_strn,
    check_totals,
)

GOOD = {
    "seller_ntn": "1084271-0",
    "seller_strn": "5777520471167",
    "fbr_invoice_number": "394131-011126130725-0011",
    "invoice_date": "2026-11-01",
    "lines[1].qty": "7",
    "lines[1].unit_price": "2331.00",
    "lines[1].value_excl_tax": "16317.00",
    "lines[1].sales_tax_rate": "18.00",
    "lines[1].sales_tax": "2937.06",
    "value_excl_tax": "16317.00",
    "sales_tax": "2937.06",
    "total": "19254.06",
}


def codes(issues):
    return [i.code for i in issues]


def test_a_correct_invoice_has_no_issues():
    assert check_invoice(GOOD) == []


@pytest.mark.parametrize("strn", ["57775204711", "57-77-5204-711-67-9"])
def test_strn_must_have_13_digits(strn):
    assert codes(check_strn({**GOOD, "seller_strn": strn})) == ["bad_strn"]


def test_strn_with_dashes_is_fine():
    assert check_strn({**GOOD, "seller_strn": "57-77-5204-711-67"}) == []


@pytest.mark.parametrize("ntn", ["1084271", "1084271-0", "35202-1234567-1"])
def test_ntn_formats_accepted(ntn):
    assert check_ntn({"seller_ntn": ntn}) == []


def test_ntn_with_wrong_length_flagged():
    assert codes(check_ntn({"seller_ntn": "10842"})) == ["bad_ntn"]


def test_tax_without_strn_flagged_and_says_ntn_is_not_enough():
    values = {**GOOD}
    del values["seller_strn"]
    issues = check_tax_needs_strn(values)
    assert codes(issues) == ["tax_without_strn"]
    assert "only an NTN" in issues[0].detail


def test_no_strn_and_no_tax_is_fine():
    values = {**GOOD, "sales_tax": "0.00"}
    del values["seller_strn"]
    assert check_tax_needs_strn(values) == []


def test_fbr_number_wrong_shape():
    assert codes(check_fbr_number({**GOOD, "fbr_invoice_number": "394131011126130725-0011"})) == [
        "bad_fbr_number"
    ]


def test_fbr_number_date_must_match_invoice_date():
    issues = check_fbr_number({**GOOD, "invoice_date": "2026-11-02"})
    assert codes(issues) == ["bad_fbr_number"] and "date part" in issues[0].detail


def test_line_math_catches_wrong_value_and_wrong_tax():
    bad = {**GOOD, "lines[1].value_excl_tax": "17000.00", "lines[1].sales_tax": "100.00"}
    assert codes(check_line_math(bad)) == ["line_math", "line_math"]


def test_rounding_by_a_few_paisa_is_fine():
    assert check_line_math({**GOOD, "lines[1].sales_tax": "2937.50"}) == []


def test_wrong_total_flagged():
    assert codes(check_totals({**GOOD, "total": "20254.06"})) == ["wrong_total"]


def test_missing_values_are_skipped_not_guessed():
    assert check_invoice({"total": "100.00"}) == []


def test_rules_find_exactly_the_planted_problems_in_ground_truth(generated):
    """On all 72 invoices: every planted tax/format/total problem is caught, and
    clean invoices raise nothing."""
    rule_problems = {"tax_without_strn", "bad_fbr_number", "wrong_total"}
    for path in (generated / "ground_truth").glob("inv_*.json"):
        truth = json.loads(path.read_text())
        values = {k: f["value"] for k, f in truth["fields"].items()}
        found = set(codes(check_invoice(values)))
        assert found == set(truth["problems"]) & rule_problems, truth["doc_name"]
