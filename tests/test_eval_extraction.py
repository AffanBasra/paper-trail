import json

from paper_trail import eval_extraction as ev


def test_iou_and_value_comparison():
    assert ev.iou([0, 0, 10, 10], [0, 0, 10, 10]) == 1.0
    assert ev.iou([0, 0, 10, 10], [20, 20, 30, 30]) == 0.0
    assert ev.same_value("Al-Noor  Traders", "al-noor traders")
    assert not ev.same_value(None, "x") and not ev.same_value("19254.06", "19254.60")


def test_sample_keeps_duplicates_after_their_original(generated):
    names = [t["doc_name"] for t in ev.load_truths(generated, 0)]
    dup = json.loads((generated / "ground_truth" / "inv_dup_001.json").read_text())
    original = dup["links"]["duplicate_of"]
    assert names.index(original) < names.index("inv_dup_001")
    first = ev.load_truths(generated, 6)
    assert [t["doc_type"] for t in first] == ["po", "po", "grn", "grn", "invoice", "invoice"]


def test_perfect_answers_score_100_and_catch_everything(conn, generated, tmp_path):
    truths = ev.load_truths(generated, 0)
    ev.run(generated, tmp_path, truths, ev.truth_model)
    summary = ev.score(generated, tmp_path, truths, conn)
    everything = summary["groups"]["all"]
    assert everything["field_accuracy_pct"] == 100.0 and everything["invented_values"] == 0
    assert everything["box_accuracy_pct"] >= 95
    assert all(a == b for a, b in (c.split("/") for c in summary["catch_rate"].values()))
    assert summary["false_alarms"].startswith("0/")
    assert "| all | 200 |" in ev.report(summary)


def test_wrong_and_invented_values_are_counted(generated, tmp_path):
    truths = [t for t in ev.load_truths(generated, 0) if t["doc_name"] == "inv_001"]
    ev.run(generated, tmp_path, truths, ev.truth_model)
    answer = json.loads((tmp_path / "inv_001.json").read_text())
    answer["fields"]["total"]["value"] = "1.00"
    answer["fields"]["discount"] = {"value": "50.00", "text": "50.00", "confidence": 0.9}
    (tmp_path / "inv_001.json").write_text(json.dumps(answer))
    s = ev.score(generated, tmp_path, truths)["groups"]["all"]
    assert s["field_accuracy_pct"] < 100 and s["invented_values"] == 1


def test_failed_document_is_scored_not_dropped(generated, tmp_path):
    truths = [t for t in ev.load_truths(generated, 0) if t["doc_name"] == "inv_001"]

    def broken(t):
        def ask(model, page_text, schema):
            raise TimeoutError("down")

        return ask

    ev.run(generated, tmp_path, truths, broken)
    s = ev.score(generated, tmp_path, truths)["groups"]["all"]
    assert s["errors"] == 1 and s["field_accuracy_pct"] == 0.0
