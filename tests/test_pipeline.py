import json
from pathlib import Path

import pytest

from paper_trail.eval_extraction import answer_from_truth
from paper_trail.extract import Reply
from paper_trail.match import three_way_match
from paper_trail.pipeline import doc_type_for, pick, route_match, run_document
from paper_trail.synth.generate import seed_master_data
from paper_trail.synth.scenario import build_scenario


def truth(generated, name):
    return json.loads((generated / "ground_truth" / f"{name}.json").read_text())


def model_from_truth(generated, change=None):
    """A stub model that answers each file from its ground truth. Counts its calls."""

    def ask(model, page_text, schema):
        ask.calls += 1
        answer = answer_from_truth(truth(generated, ask.current))
        if change:
            change(answer)
        return Reply(schema.model_validate(answer), 1000, 200)

    ask.calls = 0
    return ask


def run(conn, generated, ask, name):
    ask.current = name
    return run_document(conn, generated / "docs" / f"{name}.pdf", ask=ask, model="claude-haiku-5-5")


def count(conn, sql, *args):
    return conn.execute(sql, args).fetchone()[0]


def test_doc_type_from_folder_or_prefix():
    assert doc_type_for(Path("data/real/invoice/scan 3.pdf")) == "invoice"
    assert doc_type_for(Path("docs/inv_dup_002.pdf")) == "invoice"
    assert doc_type_for(Path("docs/grn_010.pdf")) == "grn"
    with pytest.raises(ValueError):
        doc_type_for(Path("misc/bill.pdf"))


def test_sample_takes_whole_chains_pos_first():
    paths = [Path(f"{p}_{n:03d}.pdf") for n in (1, 2, 3) for p in ("inv", "grn", "po")]
    assert [p.stem for p in pick(paths, 6)] == [
        "po_001",
        "po_002",
        "grn_001",
        "grn_002",
        "inv_001",
        "inv_002",
    ]


def test_clean_chain_is_auto_approved_logged_and_not_paid_for_twice(conn, generated):
    ask = model_from_truth(generated)
    outcomes = [run(conn, generated, ask, n) for n in ("po_001", "grn_001", "inv_001")]
    assert outcomes == ["auto_approved"] * 3
    assert count(conn, "SELECT count(*) FROM trail.runs WHERE error IS NULL") == 3
    assert count(conn, "SELECT count(*) FROM staging.extractions") == 3
    assert count(conn, "SELECT count(*) FROM trail.review_queue") == 0
    assert run(conn, generated, ask, "inv_001") == "skipped" and ask.calls == 3


def test_low_confidence_goes_to_review(conn, generated):
    def unsure_total(answer):
        answer["total"]["confidence"] = 0.4

    assert run(conn, generated, model_from_truth(generated, unsure_total), "inv_001") == "in_review"
    assert (
        count(conn, "SELECT detail FROM trail.review_queue WHERE reason_code = 'low_confidence'")
        == "total"
    )


def test_planted_tax_problem_goes_to_review(conn, generated):
    name = next(
        p.stem for p in sorted((generated / "ground_truth").glob("inv_*.json"))
        if "tax_without_strn" in json.loads(p.read_text())["problems"]
    )  # fmt: skip
    assert run(conn, generated, model_from_truth(generated), name) == "in_review"
    assert (
        count(
            conn, "SELECT count(*) FROM trail.review_queue WHERE reason_code = 'tax_without_strn'"
        )
        == 1
    )


def test_model_error_is_logged_and_nothing_loaded(conn, generated):
    def broken(model, page_text, schema):
        raise TimeoutError("provider timed out")

    assert run_document(conn, generated / "docs" / "inv_001.pdf", ask=broken, model="m") == "error"
    assert "TimeoutError" in count(conn, "SELECT error FROM trail.runs")
    assert count(conn, "SELECT count(*) FROM trail.documents") == 0


def test_match_problems_routed_once(conn, generated):
    seed_master_data(conn, build_scenario(42))
    name = next(
        p.stem for p in sorted((generated / "ground_truth").glob("inv_*.json"))
        if "overcharge" in json.loads(p.read_text())["problems"]
    )  # fmt: skip
    chain = name.split("_")[1]
    ask = model_from_truth(generated)
    for n in (f"po_{chain}", f"grn_{chain}", name):
        run(conn, generated, ask, n)
    assert route_match(conn, three_way_match(conn)) >= 1
    assert route_match(conn, three_way_match(conn)) == 0  # running again adds nothing
    assert count(conn, "SELECT review_status FROM core.invoices") == "in_review"
