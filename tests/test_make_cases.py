"""The generated agent eval cases: enough of each kind, and expected answers that agree with
the loaded warehouse (a second, independent route to the same numbers). No model calls."""

from collections import Counter

import pytest

from paper_trail.agent import Answer, Number
from paper_trail.doubt import doubts, headline
from paper_trail.eval_agent import expectation_problems, report_repeats
from paper_trail.load import load_truth
from paper_trail.make_cases import make
from paper_trail.match import three_way_match
from paper_trail.pipeline import route_match
from paper_trail.synth.generate import seed_master_data
from paper_trail.synth.scenario import build_scenario


@pytest.fixture(scope="module")
def cases(generated):
    return make(generated)


def test_fifty_cases_of_every_kind(cases):
    kinds = Counter(c["id"].split("_")[0] for c in cases)
    assert len(cases) >= 50 and len({c["id"] for c in cases}) == len(cases)
    assert set(kinds) == {"lookup", "match", "tax", "unclear", "blocked"}
    assert {c["expect"] for c in cases} == {"answer", "ask_back", "blocked"}
    doubt = Counter(c.get("expect_doubt") for c in cases if "expect_doubt" in c)
    assert doubt[True] >= 4 and doubt[False] >= 4


def test_same_cases_every_time(generated, cases):
    assert make(generated) == cases


def supplier_totals(conn, name):
    """Every total field of the supplier's invoices, read from the loaded warehouse."""
    return conn.execute(
        "SELECT p.field_id, i.total FROM core.invoices i JOIN core.suppliers s USING (supplier_id)"
        " JOIN trail.field_provenance p ON p.target_table = 'core.invoices'"
        " AND p.target_row_id = i.invoice_id AND p.target_column = 'total' WHERE s.name = %s",
        [name],
    ).fetchall()


def test_expected_answers_match_the_warehouse_and_doubt_fires_when_expected(conn, generated, cases):
    seed_master_data(conn, build_scenario(42))
    load_truth(conn, generated)
    route_match(conn, three_way_match(conn))
    totals = [c for c in cases if c["question"].startswith("What is the total payable")]
    for c in totals:
        name = c["question"].rsplit(" from ", 1)[1].rstrip("?")
        rows = supplier_totals(conn, name)
        assert float(sum(t for _, t in rows)) == pytest.approx(c["must_include"][0])
        # A perfect answer: the sum, citing every total. Doubt must lead exactly when expected.
        n = Number(text="Rs 1", value=c["must_include"][0], kind="sum",
                   field_ids=[f for f, _ in rows])  # fmt: skip
        found = doubts(conn, Answer(answer="Rs 1", numbers=[n], question_back=None), "finance")
        assert bool(headline(found)) == c["expect_doubt"], c["question"]
    for c in (c for c in cases if "did we receive in total" in c["question"]):
        desc = c["question"].split("units of ", 1)[1].split(" did we", 1)[0]
        (got,) = conn.execute(
            "SELECT sum(qty_received) FROM core.grn_lines WHERE description = %s", [desc]
        ).fetchone()
        assert float(got) == c["must_include"][0]


def test_doubt_expectation_is_scored_both_ways():
    answer = Answer(answer="Rs 5", numbers=[Number(text="Rs 5", value=5, kind="value",
                                                   field_ids=[1])], question_back=None)  # fmt: skip
    case = {"expect": "answer", "must_include": [5], "expect_doubt": True}
    assert "no doubt line" in expectation_problems(case, answer, None)[0]
    assert expectation_problems(case, answer, "Unsure: ...") == []
    case["expect_doubt"] = False
    assert "doubt line where" in expectation_problems(case, answer, "Unsure: ...")[0]


def test_repeats_report_flaky_and_always_failing_cases():
    runs = [
        [{"id": "a", "passed": True}, {"id": "b", "passed": False}],
        [{"id": "a", "passed": False}, {"id": "b", "passed": False}],
    ]
    text = report_repeats(runs)
    assert "passed [1, 0] of 2" in text and "others: a" in text and "every run: b" in text
