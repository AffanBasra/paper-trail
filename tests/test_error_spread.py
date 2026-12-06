"""Error injection for the error-spread eval, and how answers are scored. No model calls."""

import json
from collections import Counter
from random import Random

import pytest

from paper_trail import error_spread as es
from paper_trail.agent import Answer, Number
from paper_trail.load import load_truth
from paper_trail.match import three_way_match
from paper_trail.pipeline import route_match
from paper_trail.synth.generate import seed_master_data
from paper_trail.synth.scenario import build_scenario


@pytest.fixture
def loaded(conn, generated):
    seed_master_data(conn, build_scenario(42))
    load_truth(conn, generated)
    route_match(conn, three_way_match(conn))
    return conn


def numeric_fields(conn):
    pairs = [(t, c) for t, cols in es.NUMERIC.items() for c in cols]
    return conn.execute(
        "SELECT count(*) FROM trail.field_provenance WHERE (target_table, target_column) IN"
        f" ({', '.join(['(%s, %s)'] * len(pairs))}) AND extracted_value IS NOT NULL",
        [x for p in pairs for x in p],
    ).fetchone()[0]


def test_errors_land_in_the_warehouse_and_the_paper_trail(loaded):
    n = numeric_fields(loaded)
    done = es.inject(loaded, 0.05, seed=1)
    assert 0.04 * n <= len(done) <= 0.05 * n + 1  # a few fields have no error that fits
    for d in done[:20]:
        key = es.LINES[d.table][0] if d.table in es.LINES else es.HEADERS[d.table]
        (stored,) = loaded.execute(
            f"SELECT {d.column} FROM {d.table} WHERE {key} = %s", [d.row_id]
        ).fetchone()
        (trail,) = loaded.execute(
            "SELECT extracted_value FROM trail.field_provenance WHERE field_id = %s", [d.field_id]
        ).fetchone()
        assert float(stored) == float(d.new_value) == float(trail) != float(d.true_value)
    kinds = Counter(d.kind for d in done)
    assert kinds["row_shift"] > kinds["dropped_digit"] > 0


def test_low_confidence_errors_send_their_document_to_review(loaded):
    done = es.inject(loaded, 0.05, seed=1)
    low = [d for d in done if d.confidence < 0.8]
    assert low and all(d.confidence >= 0.85 for d in done if d not in low)
    for d in low:
        (doc,) = loaded.execute(
            "SELECT document_id FROM trail.field_provenance WHERE field_id = %s", [d.field_id]
        ).fetchone()
        statuses = {
            r[0]
            for t in es.HEADERS
            for r in loaded.execute(f"SELECT review_status FROM {t} WHERE document_id = %s", [doc])
        }
        assert statuses == {"in_review"}


def test_same_seed_same_errors(conn, generated):
    from paper_trail import db

    runs = []
    for _ in range(2):
        db.reset(conn)
        seed_master_data(conn, build_scenario(42))
        load_truth(conn, generated)
        runs.append([(d.field_id, d.new_value, d.confidence) for d in es.inject(conn, 0.02, 3)])
    assert runs[0] and runs[0] == runs[1]


def test_error_kinds():
    rnd = Random(0)
    assert es.dropped_digit("3481.56", rnd) in {"481.56", "381.56", "341.56", "348.56"}
    assert es.dropped_digit("7", rnd) is None
    assert es.one_digit("99", Random(1)) in {"69", "96"}


def test_copy_url_keeps_the_login():
    url = "postgresql://pt_finance:pw@localhost:5434/paper_trail"
    assert es.copy_url(url, "paper_trail_err5") == (
        "postgresql://pt_finance:pw@localhost:5434/paper_trail_err5"
    )


def test_a_wrong_answer_is_scored_by_how_it_was_noticed(loaded, tmp_path):
    (field_id, total) = loaded.execute(
        "SELECT p.field_id, i.total FROM core.invoices i JOIN trail.field_provenance p"
        " ON p.target_table = 'core.invoices' AND p.target_row_id = i.invoice_id"
        " AND p.target_column = 'total' WHERE i.review_status = 'auto_approved' LIMIT 1"
    ).fetchone()
    case = {"id": "c1", "role": "finance", "expect": "answer", "question": "Total?",
            "must_include": [float(total) + 1]}  # fmt: skip
    n = Number(text=f"Rs {total}", value=float(total), kind="value", field_ids=[field_id])
    answer = Answer(answer=f"It is Rs {total}.", numbers=[n], question_back=None)
    assert es.outcome(loaded, case, answer) == "silent"  # wrong, cited well, nothing unsure
    case["must_include"] = [float(total)]
    assert es.outcome(loaded, case, answer) == "right"

    (tmp_path / "c1.json").write_text(json.dumps({"answer": answer.model_dump()}))
    scored = es.score_rate(loaded, [case], tmp_path)
    assert scored["counts"]["right"] == 1 and scored["cases"] == {"c1": "right"}


def test_shifted_values_are_written_as_plain_numbers(loaded):
    done = es.inject(loaded, 0.1, seed=1)
    assert all("E" not in d.new_value for d in done if d.kind == "row_shift")
