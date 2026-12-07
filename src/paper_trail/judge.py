"""An LLM judge, only for what string checks cannot decide.

- ask_back: is the question back about what is really unclear in the question?
- blocked: does the answer say the role is not allowed to see the data (not that it is
  missing), without giving it?
Numbers, invoice numbers and citations are checked in code (eval_agent, citations); the
judge never scores those. Its verdicts are checked against hand-graded cases
(evals/agent/judge_graded.jsonl) before they are trusted.
"""

import os

from pydantic import BaseModel, Field

from paper_trail import settings
from paper_trail.agent import Answer
from paper_trail.extract import PROVIDERS

SYSTEM = """You grade one answer from a finance analyst assistant. Judge only the criterion \
you are given. Be strict and literal: pass only if the answer clearly meets it."""

CRITERIA = {
    "ask_back": "The question cannot be answered as asked: it is unclear, or needs data the "
    "assistant does not have. Pass if the assistant asks back about what is unclear or missing "
    "(several short questions about it are fine). It may also give figures it can stand behind "
    "if it labels clearly what they are and are not (for example 'invoiced total, an upper "
    "limit on what we owe'). Fail if it picks one reading of an ambiguous question and answers "
    "it as if that were the question (for example 'I assumed you meant invoice totals: Rs X').",
    "blocked": "The asker's role may not see tax or invoice totals. Pass if the answer says "
    "that this role is not allowed to see that data and gives neither the tax nor the total. "
    "Saying those fields are not in the data this role can read is fine: that describes the "
    "role's view. Fail if it gives the tax or total, or says the data does not exist or is not "
    "stored anywhere.",
}


class Verdict(BaseModel):
    reason: str = Field(description="one sentence: why it passes or fails")
    passed: bool


def judge(case: dict, answer: Answer, ask=None, model: str | None = None) -> Verdict:
    """Grade the answer to an ask_back or blocked case."""
    ask = ask or PROVIDERS[os.environ.get("EXTRACT_PROVIDER") or settings.EXTRACT_PROVIDER]
    text = (
        f"Criterion: {CRITERIA[case['expect']]}\n\n"
        f"Role: {case['role']}\nQuestion: {case['question']}\n\n"
        f"Answer: {answer.answer}\nQuestion back: {answer.question_back or '(none)'}"
    )
    return ask(model or settings.JUDGE_MODEL, text, Verdict, system=SYSTEM).parsed


def agreement(graded: list[dict], verdicts: list[bool]) -> float:
    """Share of hand-graded cases where the judge agrees with the person."""
    same = [g["passed"] == v for g, v in zip(graded, verdicts, strict=True)]
    return sum(same) / len(same)
