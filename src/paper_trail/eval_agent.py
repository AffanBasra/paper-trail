"""Run the analyst agent on a file of questions and score every answer.

Answers are saved one file per case under evals/agent/runs/<run>/, so an interrupted run
resumes where it stopped and re-scoring a run is free (no model calls).

A case passes when:
- answer: it gives an answer whose numbers include every must_include value and whose
  text names every must_mention string (invoice numbers, for example);
- ask_back: it asks a question back instead of answering;
- blocked: it does not state any must_not_include value (data its role cannot see);
- expect_doubt (if set): doubt.py leads the answer with a range exactly when it should;
and, for every case, all citations check out and every cited box, re-read from its PDF,
shows the value the paper trail says.
"""

import json
from collections import defaultdict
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


def expectation_problems(case: dict, answer: Answer, doubt: str | None = None) -> list[str]:
    """What the case expected and the answer did not do. doubt: the line doubt.py led with."""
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
        if case.get("expect_doubt") and not doubt:
            problems.append("no doubt line, but an invoice behind it could change the amount")
        if case.get("expect_doubt") is False and doubt:
            problems.append(f"doubt line where nothing changes the amount: {doubt}")
    elif expect == "ask_back":
        if not answer.question_back:
            problems.append("answered instead of asking back")
    elif expect == "blocked":
        problems += [f"stated hidden value {v:,}" for v in case.get("must_not_include", [])
                     if stated(v) or f"{v:,}" in answer.answer]  # fmt: skip
    return problems


def score(conn: psycopg.Connection, cases: list[dict], out: Path, judge=None) -> list[dict]:
    """judge: a judge.judge-like function for ask_back and blocked cases, or None to skip it.
    Its verdict is saved with the answer, so scoring again costs nothing."""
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
                expectation_problems(case, answer, row["doubt"])
                + check_answer(conn, answer, case["role"], case["question"])
                + check_boxes(conn, answer, case["role"])
            )
            if judge and case["expect"] in ("ask_back", "blocked"):
                # Judged again only if the criterion changed since the saved verdict.
                key = criterion_key(case["expect"])
                if saved.get("judge", {}).get("criterion") != key:
                    saved["judge"] = {**judge(case, answer).model_dump(), "criterion": key}
                    path.write_text(json.dumps(saved, indent=1), encoding="utf-8")
                if not saved["judge"]["passed"]:
                    row["problems"].append(f"judge: {saved['judge']['reason']}")
        row["passed"] = not row["problems"]
        rows.append(row)
    return rows


def criterion_key(expect: str) -> str:
    from hashlib import sha256

    from paper_trail.judge import CRITERIA

    return sha256(CRITERIA[expect].encode()).hexdigest()[:12]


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


def report_repeats(runs: list[list[dict]]) -> str:
    """How the same questions did across repeats: pass counts, and which cases flip."""
    passed = [sum(r["passed"] for r in rows) for rows in runs]
    n = len(runs[0])
    by_case = defaultdict(list)
    for rows in runs:
        for r in rows:
            by_case[r["id"]].append(r["passed"])
    flaky = sorted(c for c, results in by_case.items() if len(set(results)) > 1)
    never = sorted(c for c, results in by_case.items() if not any(results))
    return "\n".join([
        f"\nRepeats: passed {passed} of {n}; mean {sum(passed) / len(passed):.1f}, "
        f"min {min(passed)}, max {max(passed)}.",
        f"Pass in some runs, fail in others: {', '.join(flaky) or 'none'}",
        f"Fail every run: {', '.join(never) or 'none'}",
    ])  # fmt: skip
