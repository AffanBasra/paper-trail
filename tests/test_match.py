import json
from pathlib import Path

from paper_trail.load import load_truth
from paper_trail.match import (
    find_duplicates,
    find_po,
    find_supplier,
    pair_lines,
    po_key,
    three_way_match,
)
from paper_trail.synth.generate import seed_master_data
from paper_trail.synth.scenario import build_scenario

SUPPLIERS = [(1, "1084271-0"), (2, "2906594-0")]
ALIASES = [
    ("Al-Noor Traders", 1),
    ("Al Noor Trading Co.", 1),
    ("ALNOOR TRADERS", 1),
    ("Askari Tissues", 2),
]


def test_known_spellings_find_the_supplier():
    for name in ["Al-Noor Traders", "Al Noor Trading Co.", "ALNOOR TRADERS"]:
        assert find_supplier(name, None, SUPPLIERS, ALIASES) == 1


def test_new_spelling_is_matched_by_similarity():
    assert find_supplier("AL-NOOR TRADERS (PVT) LTD", None, SUPPLIERS, ALIASES) == 1


def test_ntn_beats_the_printed_name():
    assert find_supplier("Some Other Name", "2906594", SUPPLIERS, ALIASES) == 2


def test_unknown_supplier_is_not_guessed():
    assert find_supplier("Karachi Steel Mills", None, SUPPLIERS, ALIASES) is None


def test_po_number_variants_parse_to_the_same_key():
    assert po_key("PO-2026-0012") == po_key("PO 2026/12") == po_key("PO2026-012") == (2026, 12)
    assert po_key("po#0012") == (None, 12)
    assert po_key("no number") is None


def test_find_po_needs_exactly_one_match():
    pos = [(10, "PO-2026-0012", 1), (11, "PO-2026-0012", 2), (12, "PO-2026-0013", 1)]
    assert find_po("po#0012", 1, pos) == 10  # supplier narrows it to one
    assert find_po("po#0012", None, pos) is None  # two suppliers have a 12: do not guess


def test_lines_are_paired_by_description_not_position():
    invoice = [(1, "Bath Soap 100g x 72"), (2, "Black Tea 950g")]
    po = [(7, "Black Tea 950g"), (8, "Bath Soap 100g x 72")]
    assert pair_lines(invoice, po) == {1: 8, 2: 7}


def test_duplicates_by_invoice_number_ignoring_punctuation():
    base = {"supplier_id": 1, "fbr_invoice_number": None}
    invoices = [
        {**base, "invoice_id": 1, "invoice_number": "AL-1234"},
        {**base, "invoice_id": 2, "invoice_number": "AL 1234"},
        {**base, "invoice_id": 3, "invoice_number": "AL-9999"},
    ]
    assert find_duplicates(invoices) == {2: 1}


def test_match_finds_exactly_the_planted_problems(conn, generated):
    """On all 72 generated invoices: every planted overcharge, over-billing and
    duplicate is caught, every invoice links to its supplier and PO, and clean
    invoices (including correctly billed partial deliveries) raise nothing."""
    seed_master_data(conn, build_scenario(42))
    load_truth(conn, generated)
    results = three_way_match(conn)
    assert len(results) == 72

    names = dict(
        conn.execute(
            "SELECT i.invoice_id, d.file_path FROM core.invoices i JOIN trail.documents d"
            " USING (document_id)"
        ).fetchall()
    )
    match_problems = {"overcharge", "billed_more_than_received", "duplicate_invoice"}
    for invoice_id, issues in results.items():
        truth = json.loads(
            (generated / "ground_truth" / (Path(names[invoice_id]).stem + ".json")).read_text()
        )
        assert {i.code for i in issues} == set(truth["problems"]) & match_problems, truth[
            "doc_name"
        ]

    unlinked = conn.execute(
        "SELECT count(*) FROM core.invoices WHERE supplier_id IS NULL OR po_id IS NULL"
    ).fetchone()[0]
    assert unlinked == 0
