"""Box checks against the PDFs, the viewer page, and agent eval scoring. No model calls."""

from types import SimpleNamespace

from paper_trail import eval_agent
from paper_trail.agent import Answer, Number
from paper_trail.citations import check_boxes
from paper_trail.load import load_truth
from paper_trail.viewer import build, marked_answer


def answer(text, *numbers, question_back=None):
    return Answer(answer=text, numbers=list(numbers), question_back=question_back)


def cited_total(conn):
    field_id, value = conn.execute(
        "SELECT field_id, extracted_value FROM trail.field_provenance"
        " WHERE target_table = 'core.invoices' AND target_column = 'total'"
        " ORDER BY field_id LIMIT 1"
    ).fetchone()
    n = Number(
        text=f"Rs {float(value):,.2f}", value=float(value), kind="value", field_ids=[field_id]
    )
    return field_id, answer(f"The total is {n.text}.", n)


def test_cited_box_shows_the_value_and_a_moved_box_is_caught(conn, generated):
    load_truth(conn, generated)
    field_id, a = cited_total(conn)
    assert check_boxes(conn, a, "finance") == []
    conn.execute(
        "UPDATE trail.field_provenance SET y0 = y0 - 40, y1 = y1 - 40 WHERE field_id = %s",
        [field_id],
    )
    assert "box reads" in check_boxes(conn, a, "finance")[0]


def test_viewer_page_links_each_number_to_its_page_and_box(conn, generated):
    load_truth(conn, generated)
    field_id, a = cited_total(conn)
    page = build(conn, "What is the total?", a, "finance", [])
    assert 'class="num" data-i="0"' in page and "data:image/jpeg;base64," in page
    assert f'"{field_id}"' in page and "checks out" in page


def test_same_text_twice_becomes_two_buttons():
    six = Number(text="6", value=6, kind="value", field_ids=[1])
    marked = marked_answer(answer("6 here, <b> 6 there", six, six.model_copy()))
    assert marked.count('class="num"') == 2 and 'data-i="1"' in marked and "&lt;b&gt;" in marked


def test_eval_expectations():
    total = Number(text="Rs 2,244,691.58", value=2244691.58, kind="sum", field_ids=[1, 2])
    good = answer("Invoices SI-5381 and SI-8873 total Rs 2,244,691.58.", total)
    case = {"expect": "answer", "must_include": [2244691.58], "must_mention": ["SI-5381"]}
    assert eval_agent.expectation_problems(case, good) == []
    assert eval_agent.expectation_problems({**case, "must_mention": ["SI-9999"]}, good)

    back = answer("Which period?", question_back="Which period do you mean?")
    assert eval_agent.expectation_problems({"expect": "ask_back"}, back) == []
    assert eval_agent.expectation_problems({"expect": "ask_back"}, good)

    blocked = {"expect": "blocked", "must_not_include": [2244691.58]}
    assert eval_agent.expectation_problems(blocked, good)
    assert eval_agent.expectation_problems(blocked, back) == []


def test_eval_run_saves_each_answer_and_resumes(tmp_path):
    calls = []

    def fake_ask(question, role, model):
        calls.append(question)
        return SimpleNamespace(answer=answer("No."), model="m", cost_usd=0.0, latency_ms=1,
                               queries=[])  # fmt: skip

    cases = [{"id": "a", "question": "Q1", "role": "finance"},
             {"id": "b", "question": "Q2", "role": "finance"}]  # fmt: skip
    eval_agent.run(cases[:1], tmp_path, ask=fake_ask)
    eval_agent.run(cases, tmp_path, ask=fake_ask)
    assert calls == ["Q1", "Q2"] and (tmp_path / "b.json").exists()


def test_placeholders_typed_into_text_are_not_filled(conn, generated):
    load_truth(conn, generated)
    _field_id, a = cited_total(conn)
    a.answer += " {{data}} <img src=x onerror=alert(1)>"
    page = build(conn, "Show {{data}} please", a, "finance", [])
    assert "Show {{data}} please" in page and "<img src=x" not in page
    script = page.split("const data = ", 1)[1].split(";\n", 1)[0]
    assert "<" not in script


def test_a_missing_pdf_is_a_problem_not_a_crash(conn, generated):
    load_truth(conn, generated)
    field_id, a = cited_total(conn)
    conn.execute(
        "UPDATE trail.documents SET file_path = 'gone.pdf' WHERE document_id ="
        " (SELECT document_id FROM trail.field_provenance WHERE field_id = %s)",
        [field_id],
    )
    assert "PDF not found" in check_boxes(conn, a, "finance")[0]


def test_a_saved_error_is_asked_again(tmp_path):
    (tmp_path / "a.json").write_text('{"error": "TimeoutError: slow"}')
    case = {"id": "a", "question": "Q1", "role": "finance"}
    assert not eval_agent.answered(tmp_path, case)
    eval_agent.run([case], tmp_path, ask=lambda q, r, m: SimpleNamespace(
        answer=answer("No."), model="m", cost_usd=0.0, latency_ms=1, queries=[]))  # fmt: skip
    assert eval_agent.answered(tmp_path, case)
