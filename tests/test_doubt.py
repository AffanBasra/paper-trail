"""Doubt ranges on the planted problems. Expected values come from the ground truth files."""

import json
from decimal import Decimal

import pytest

from paper_trail.agent import Answer, Number
from paper_trail.doubt import doubts, headline
from paper_trail.load import load_truth
from paper_trail.match import three_way_match
from paper_trail.pipeline import route_match
from paper_trail.synth.generate import seed_master_data
from paper_trail.synth.scenario import build_scenario


@pytest.fixture
def loaded(conn, generated):
    """Master data, ground truth and the match's review routing, as `generate` + `load-truth`."""
    seed_master_data(conn, build_scenario(42))
    load_truth(conn, generated)
    route_match(conn, three_way_match(conn))
    return conn


def truth(generated, problem):
    """The first invoice whose only planted problem is this one."""
    for path in sorted((generated / "ground_truth").glob("inv_*.json")):
        t = json.loads(path.read_text(encoding="utf-8"))
        if t["problems"] == [problem]:
            return t
    raise AssertionError(problem)


def field_id(conn, invoice_number, column, line_no=None):
    if line_no is None:
        sql = ("SELECT p.field_id FROM trail.field_provenance p JOIN core.invoices i"
               " ON p.target_table = 'core.invoices' AND p.target_row_id = i.invoice_id"
               " WHERE i.invoice_number = %s AND p.target_column = %s"
               " ORDER BY i.invoice_id DESC LIMIT 1")  # fmt: skip
        return conn.execute(sql, [invoice_number, column]).fetchone()[0]
    sql = ("SELECT p.field_id FROM trail.field_provenance p JOIN core.invoice_lines l"
           " ON p.target_table = 'core.invoice_lines' AND p.target_row_id = l.invoice_line_id"
           " JOIN core.invoices i USING (invoice_id) WHERE i.invoice_number = %s"
           " AND l.line_no = %s AND p.target_column = %s"
           " ORDER BY i.invoice_id DESC LIMIT 1")  # fmt: skip
    return conn.execute(sql, [invoice_number, line_no, column]).fetchone()[0]


def one(conn, t, column, kind="value", line_no=None):
    """The Doubt for a single number citing one field of truth invoice t."""
    key = column if line_no is None else f"lines[{line_no}].{column}"
    ids = [field_id(conn, t["fields"]["invoice_number"]["value"], column, line_no)]
    n = Number(text=key, value=float(t["fields"][key]["value"]), kind=kind, field_ids=ids)
    found = doubts(conn, Answer(answer=key, numbers=[n], question_back=None), "finance")
    return found[0] if found else None


def value(t, key):
    f = t["fields"].get(key)
    return Decimal(f["value"]) if f else Decimal(0)


def test_wrong_total_ranges_to_what_the_invoice_adds_up_to(loaded, generated):
    t = truth(generated, "wrong_total")
    if value(t, "total") == value(t, "value_excl_tax") + value(t, "sales_tax") - value(
        t, "discount"
    ):
        pytest.skip("this invoice's planted error is in the lines, not the total")
    d = one(loaded, t, "total")
    expected = float(value(t, "value_excl_tax") + value(t, "sales_tax") - value(t, "discount"))
    assert d.share == 1.0
    assert expected in (d.low, d.high) and float(value(t, "total")) in (d.low, d.high)


def test_overcharge_ranges_down_to_the_po_price(loaded, generated):
    t = truth(generated, "overcharge")
    po = json.loads(
        (generated / "ground_truth" / t["doc_name"].replace("inv", "po")).with_suffix(".json")
        .read_text(encoding="utf-8")
    )  # fmt: skip
    po_prices = {po["fields"][k.replace("unit_price", "description")]["value"]: po["fields"][k]
                 for k in po["fields"] if k.endswith("unit_price")}  # fmt: skip
    for k, f in t["fields"].items():
        if k.endswith(".unit_price"):
            desc = t["fields"][k.replace("unit_price", "description")]["value"]
            if Decimal(f["value"]) > Decimal(po_prices[desc]["value"]) * Decimal("1.02"):
                line_no = int(k[6 : k.index("]")])
                d = one(loaded, t, "unit_price", line_no=line_no)
                assert (d.low, d.high) == (float(po_prices[desc]["value"]), float(f["value"]))
                total = one(loaded, t, "total")
                assert total.low < total.high == float(value(t, "total"))
                return
    raise AssertionError("no overcharged line found")


def test_billed_more_than_received_ranges_down_to_the_quantity_received(loaded, generated):
    t = truth(generated, "billed_more_than_received")
    grn = json.loads(
        (generated / "ground_truth" / t["doc_name"].replace("inv", "grn")).with_suffix(".json")
        .read_text(encoding="utf-8")
    )  # fmt: skip
    got = {grn["fields"][k.replace("qty", "description")]["value"]: Decimal(f["value"])
           for k, f in grn["fields"].items() if k.endswith(".qty")}  # fmt: skip
    for k, f in t["fields"].items():
        if k.endswith(".qty"):
            desc = t["fields"][k.replace("qty", "description")]["value"]
            if Decimal(f["value"]) > got[desc]:
                d = one(loaded, t, "qty", line_no=int(k[6 : k.index("]")]))
                assert (d.low, d.high) == (float(got[desc]), float(f["value"]))
                return
    raise AssertionError("no over-billed line found")


def test_tax_without_strn_ranges_to_no_tax(loaded, generated):
    t = truth(generated, "tax_without_strn")
    tax = one(loaded, t, "sales_tax")
    assert (tax.low, tax.high) == (0.0, float(value(t, "sales_tax")))
    total = one(loaded, t, "total")
    assert total.low == float(value(t, "total") - value(t, "sales_tax"))


def duplicate_pair(conn, generated):
    """(duplicate truth, original truth, total field ids of both, oldest first)."""
    dup = truth(generated, "duplicate_invoice")
    original = json.loads(
        (generated / "ground_truth" / f"{dup['links']['duplicate_of']}.json").read_text(
            encoding="utf-8"
        )
    )
    numbers = {t["fields"]["invoice_number"]["value"] for t in (dup, original)}
    ids = [r[0] for r in conn.execute(
        "SELECT p.field_id FROM trail.field_provenance p JOIN core.invoices i"
        " ON p.target_table = 'core.invoices' AND p.target_row_id = i.invoice_id"
        " WHERE i.invoice_number = ANY(%s) AND p.target_column = 'total' ORDER BY i.invoice_id",
        [list(numbers)],
    )]  # fmt: skip
    assert len(ids) == 2
    return dup, original, ids


def test_a_duplicate_counted_with_its_original_could_count_once(loaded, generated):
    dup, original, ids = duplicate_pair(loaded, generated)
    total = float(value(dup, "total") + value(original, "total"))
    n = Number(text="Rs 1", value=total, kind="sum", field_ids=ids)
    (d,) = doubts(loaded, Answer(answer="Rs 1", numbers=[n], question_back=None), "finance")
    assert (d.low, d.high) == (pytest.approx(float(value(original, "total"))), pytest.approx(total))
    assert headline([d]).startswith("Unsure: Rs 1 could be anywhere from")
    count = Number(text="2", value=2, kind="count", field_ids=ids)
    (c,) = doubts(loaded, Answer(answer="2", numbers=[count], question_back=None), "finance")
    assert (c.low, c.high) == (1, 2)


def test_a_duplicate_on_its_own_is_not_double_counted(loaded, generated):
    dup, _, ids = duplicate_pair(loaded, generated)
    n = Number(text="Rs 1", value=float(value(dup, "total")), kind="value", field_ids=ids[1:])
    (d,) = doubts(loaded, Answer(answer="Rs 1", numbers=[n], question_back=None), "finance")
    assert d.low == d.high and d.share == 1.0
    assert headline([d]) is None  # in review, but nothing to add: the agent says that itself


def test_a_clean_invoice_has_no_doubt(loaded, generated):
    for path in sorted((generated / "ground_truth").glob("inv_*.json")):
        t = json.loads(path.read_text(encoding="utf-8"))
        if not t["problems"]:
            assert one(loaded, t, "total") is None
            return


def test_a_sum_mixing_checked_and_unchecked_invoices(loaded, generated):
    clean = next(
        json.loads(p.read_text(encoding="utf-8"))
        for p in sorted((generated / "ground_truth").glob("inv_*.json"))
        if not json.loads(p.read_text(encoding="utf-8"))["problems"]
    )
    taxed = truth(generated, "tax_without_strn")
    ids = [
        field_id(loaded, t["fields"]["invoice_number"]["value"], "total") for t in (clean, taxed)
    ]
    total = float(value(clean, "total") + value(taxed, "total"))
    n = Number(text="Rs 1", value=total, kind="sum", field_ids=ids)
    (d,) = doubts(loaded, Answer(answer="Rs 1", numbers=[n], question_back=None), "finance")
    assert d.low == pytest.approx(total - float(value(taxed, "sales_tax")))
    assert d.high == pytest.approx(total)
    assert d.share == pytest.approx(float(value(taxed, "total")) / total)


def test_approved_by_a_person_is_no_longer_unsure(loaded, generated):
    t = truth(generated, "tax_without_strn")
    loaded.execute(
        "UPDATE core.invoices SET review_status = 'approved' WHERE invoice_number = %s",
        [t["fields"]["invoice_number"]["value"]],
    )
    assert one(loaded, t, "sales_tax") is None


def test_low_confidence_with_no_other_reading_cannot_be_bounded(loaded, generated):
    clean = next(
        json.loads(p.read_text(encoding="utf-8"))
        for p in sorted((generated / "ground_truth").glob("inv_*.json"))
        if not json.loads(p.read_text(encoding="utf-8"))["problems"]
    )
    fid = field_id(loaded, clean["fields"]["invoice_number"]["value"], "total")
    loaded.execute("UPDATE trail.field_provenance SET confidence = 0.4 WHERE field_id = %s", [fid])
    d = one(loaded, clean, "total")
    assert d.low is None and "low confidence" in headline([d])


def test_small_unsure_share_does_not_lead_the_answer():
    from paper_trail.doubt import Doubt

    assert headline([Doubt("Rs 9", 9.0, 8.0, 9.0, 0.01, ["X in review"])]) is None


def test_viewer_leads_with_the_doubt_and_shows_each_range(loaded, generated):
    from paper_trail.viewer import build

    t = truth(generated, "tax_without_strn")
    ids = [field_id(loaded, t["fields"]["invoice_number"]["value"], "sales_tax")]
    n = Number(text="Rs 5", value=float(value(t, "sales_tax")), kind="value", field_ids=ids)
    a = Answer(answer="It is Rs 5.", numbers=[n], question_back=None)
    page = build(loaded, "How much?", a, "finance", [], doubts(loaded, a, "finance"))
    assert page.index('<p class="doubt">Unsure: Rs 5 could be') < page.index('class="answer"')
    assert '"doubts": {"0": {"low": 0.0' in page


def test_a_number_with_wrong_citations_gets_no_range(loaded, generated):
    t = truth(generated, "tax_without_strn")
    ids = [field_id(loaded, t["fields"]["invoice_number"]["value"], "total")]
    n = Number(text="Rs 7", value=float(value(t, "sales_tax")), kind="value", field_ids=ids)
    assert doubts(loaded, Answer(answer="Rs 7", numbers=[n], question_back=None), "finance") == []


def test_numbers_after_a_count_still_get_their_range(loaded, generated):
    t = truth(generated, "tax_without_strn")
    number = t["fields"]["invoice_number"]["value"]
    tax_id, total_id = field_id(loaded, number, "sales_tax"), field_id(loaded, number, "total")
    nums = [
        Number(text="1 invoice", value=1, kind="count", field_ids=[total_id]),
        Number(text="Rs 3", value=float(value(t, "sales_tax")), kind="value", field_ids=[tax_id]),
    ]
    found = doubts(
        loaded, Answer(answer="1 invoice, Rs 3", numbers=nums, question_back=None), "finance"
    )
    assert [d.text for d in found] == ["1 invoice", "Rs 3"] and found[1].low == 0.0


def test_a_list_of_flagged_values_does_not_repeat_itself_before_the_answer(loaded, generated):
    t = truth(generated, "tax_without_strn")
    number = t["fields"]["invoice_number"]["value"]
    tax, total = (field_id(loaded, number, c) for c in ("sales_tax", "total"))
    nums = [
        Number(text="Rs 3", value=float(value(t, "sales_tax")), kind="value", field_ids=[tax]),
        Number(text="Rs 4", value=float(value(t, "total")), kind="value", field_ids=[total]),
        Number(text="9%", value=9, kind="other", field_ids=[tax]),
    ]
    found = doubts(
        loaded, Answer(answer="Rs 3, Rs 4, 9%", numbers=nums, question_back=None), "finance"
    )
    assert [d.low for d in found][:2] == [0.0, float(value(t, "total") - value(t, "sales_tax"))]
    assert headline(found) is None  # the ranges show in the viewer, not before the answer
