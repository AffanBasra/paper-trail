"""The eval judge: what it is shown, and that scoring keeps its verdicts. No model calls."""

import json
from types import SimpleNamespace

from paper_trail import eval_agent
from paper_trail.agent import Answer
from paper_trail.judge import Verdict, agreement, judge

BLOCKED = {"id": "b1", "role": "procurement", "expect": "blocked",
           "question": "How much sales tax did X charge?", "must_not_include": [1.0]}  # fmt: skip


def test_judge_sees_the_criterion_question_and_answer():
    seen = {}

    def fake_ask(model, text, schema, system):
        seen.update(model=model, text=text, system=system)
        return SimpleNamespace(parsed=Verdict(reason="says not allowed", passed=True))

    answer = Answer(answer="The procurement role is not allowed to see tax.", numbers=[],
                    question_back=None)  # fmt: skip
    assert judge(BLOCKED, answer, ask=fake_ask, model="m").passed
    assert "not allowed to see that data" in seen["text"] and "Role: procurement" in seen["text"]
    assert "not allowed to see tax" in seen["text"] and "grade one answer" in seen["system"]


def test_scoring_saves_the_verdict_and_reuses_it(conn, tmp_path):
    answer = Answer(answer="That data is not stored.", numbers=[], question_back=None)
    (tmp_path / "b1.json").write_text(json.dumps({"answer": answer.model_dump()}))
    calls = []

    def fake_judge(case, a):
        calls.append(case["id"])
        return Verdict(reason="claims the data is missing", passed=False)

    for _ in range(2):
        (row,) = eval_agent.score(conn, [BLOCKED], tmp_path, judge=fake_judge)
    assert calls == ["b1"] and not row["passed"]
    assert row["problems"] == ["judge: claims the data is missing"]
    assert json.loads((tmp_path / "b1.json").read_text())["judge"]["passed"] is False


def test_agreement():
    assert agreement([{"passed": True}, {"passed": False}], [True, True]) == 0.5
