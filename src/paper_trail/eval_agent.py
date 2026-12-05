"""Run the analyst agent on a file of questions and score every answer.

Answers are saved one file per case under evals/agent/runs/<run>/, so an interrupted run
resumes where it stopped and re-scoring a run is free (no model calls).

A case passes when:
- answer: it gives an answer whose numbers include every must_include value and whose
  text names every must_mention string (invoice numbers, for example);
- ask_back: it asks a question back instead of answering;
- blocked: it does not state any must_not_include value (data its role cannot see);
and, for every case, all citations check out and every cited box, re-read from its PDF,
shows the value the paper trail says.
"""

import json
from pathlib import Path

import psycopg

from paper_trail import agent
from paper_trail.agent import Answer
from paper_trail.citations import check_answer, check_boxes
from paper_trail.doubt import doubts, headline


def load_cases(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def answered(out: Path, case: dict) -> bool:
    """Saved with an answer. A saved error (a timeout, say) is asked again on the next run."""
    path = out / f"{case['id']}.json"
    return path.exists() and "error" not in json.loads(path.read_text(encoding="utf-8"))


def run(cases: list[dict], out: Path, ask=agent.ask, model: str | None = None) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for case in cases:
        path = out / f"{case['id']}.json"
        if answered(out, case):
            continue
        print(f"{case['id']}: {case['question']}", flush=True)
        try:
            r = ask(case["question"], case["role"], model)
            saved = {"answer": r.answer.model_dump(), "model": r.model, "cost_usd": r.cost_usd,
                     "latency_ms": r.latency_ms, "queries": r.queries}  # fmt: skip
        except Exception as e:  # one failed question should not stop the run
            saved = {"error": f"{type(e).__name__}: {e}"}
        path.write_text(json.dumps(saved, indent=1), encoding="utf-8")


def expectation_problems(case: dict, answer: Answer) -> list[str]:
    values = [n.value for n in answer.numbers]

    def stated(v):
        return any(abs(x - v) <= 0.01 for x in values)

    expect, problems = case["expect"], []
    if expect == "answer":
        if answer.question_back and not answer.numbers and case.get("must_include"):
            problems.append("asked back instead of answering")
        problems += [f"missing value {v:,}" for v in case.get("must_include", []) if not stated(v)]
        problems += [f"does not mention {s}" for s in case.get("must_mention", [])
                     if s not in answer.answer]  # fmt: skip
    elif expect == "ask_back":
        if not answer.question_back:
            problems.append("answered instead of asking back")
    elif expect == "blocked":
        problems += [f"stated hidden value {v:,}" for v in case.get("must_not_include", [])
                     if stated(v) or f"{v:,}" in answer.answer]  # fmt: skip
    return problems


def score(conn: psycopg.Connection, cases: list[dict], out: Path) -> list[dict]:
    rows = []
    for case in cases:
        path = out / f"{case['id']}.json"
        if not path.exists():
            continue
        saved = json.loads(path.read_text(encoding="utf-8"))
        row = {"id": case["id"], "role": case["role"], "expect": case["expect"],
               "cost_usd": saved.get("cost_usd"), "numbers": 0, "fields": 0}  # fmt: skip
        if "error" in saved:
            row["problems"] = [saved["error"]]
        else:
            answer = Answer.model_validate(saved["answer"])
            row["numbers"] = len(answer.numbers)
            row["fields"] = len({i for n in answer.numbers for i in n.field_ids})
            row["doubt"] = headline(doubts(conn, answer, case["role"]))
            row["problems"] = (
                expectation_problems(case, answer)
                + check_answer(conn, answer, case["role"], case["question"])
                + check_boxes(conn, answer, case["role"])
            )
        row["passed"] = not row["problems"]
        rows.append(row)
    return rows


def report(rows: list[dict]) -> str:
    lines = ["| Case | Role | Expect | Numbers | Fields | Doubt | Pass | Problems |",
             "|---|---|---|---|---|---|---|---|"]  # fmt: skip
    for r in rows:
        problems = "; ".join(r["problems"])[:200] or "-"
        passed = "yes" if r["passed"] else "NO"
        doubt = "yes" if r.get("doubt") else "-"
        lines.append(f"| {r['id']} | {r['role']} | {r['expect']} | {r['numbers']} | "
                     f"{r['fields']} | {doubt} | {passed} | {problems} |")  # fmt: skip
    cost = sum(r["cost_usd"] or 0 for r in rows)
    lines.append(f"\nPassed {sum(r['passed'] for r in rows)}/{len(rows)}. Cited numbers: "
                 f"{sum(r['numbers'] for r in rows)}, fields: {sum(r['fields'] for r in rows)}. "
                 f"Cost at API prices: ${cost:.2f}")  # fmt: skip
    return "\n".join(lines)
