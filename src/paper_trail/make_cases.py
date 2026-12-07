"""Write the agent eval questions from the ground truth, so every expected answer is computed.

Each case is one JSON line, the same shape as evals/agent/handpicked.jsonl:
  answer:  must_include (values) and/or must_mention (invoice numbers)
  ask_back: the question is unclear, so the agent should ask one back
  blocked: procurement asks for tax data it may not see (must_not_include)
expect_doubt (answer cases with amounts): whether doubt.py should lead the answer, because
an invoice behind the number has a problem that changes what it could be.

Only ground truth is read, never the database, so a bug in loading cannot leak into the
expected answers.
"""

import json
import random
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

# Planted problems that give a number another reading (doubt.alternatives). A wrong FBR
# number puts the invoice in review but does not change any amount.
CHANGES_AMOUNTS = {"wrong_total", "overcharge", "billed_more_than_received", "tax_without_strn"}

UNCLEAR = [
    "How much did we spend?",
    "What was the total last month?",
    "Which supplier is the most expensive?",
    "Show me the big invoices.",
    "How much do we owe Karakoram?",
    "Is the tissue order fine?",
]


def load(folder: Path) -> dict[str, list[dict]]:
    docs = defaultdict(list)
    for path in sorted((folder / "ground_truth").glob("*.json")):
        t = json.loads(path.read_text(encoding="utf-8"))
        docs[t["doc_type"]].append(t)
    return docs


def value(t: dict, key: str) -> Decimal:
    f = t["fields"].get(key)
    return Decimal(f["value"]) if f else Decimal(0)


def number(t: dict) -> str:
    return t["fields"]["invoice_number"]["value"]


def lines(t: dict) -> dict[str, dict]:
    """description -> that line's fields (qty, unit_price, ...)."""
    out = defaultdict(dict)
    for key, f in t["fields"].items():
        if key.startswith("lines[") and f:
            n, col = key[6 : key.index("]")], key[key.index(".") + 1 :]
            out[n][col] = f["value"]
    return {ln["description"]: ln for ln in out.values() if "description" in ln}


def make(folder: Path, seed: int = 7) -> list[dict]:
    rnd = random.Random(seed)
    docs = load(folder)
    invoices = docs["invoice"]
    by_supplier = defaultdict(list)
    for t in invoices:
        by_supplier[t["links"]["supplier"]].append(t)
    # Suppliers with a duplicate invoice make "how much in total" ambiguous: leave them out.
    plain = sorted(s for s, ts in by_supplier.items()
                   if not any("duplicate_invoice" in t["problems"] for t in ts))  # fmt: skip
    cases = []

    def add(kind, role, expect, question, **expected):
        n = sum(c["id"].startswith(kind) for c in cases) + 1
        cases.append({"id": f"{kind}_{n:02d}", "role": role, "expect": expect,
                      "question": question, **expected})  # fmt: skip

    # Lookups: supplier totals, invoice counts, one invoice's tax, quantity received.
    def shaky(s):
        return any(set(t["problems"]) & CHANGES_AMOUNTS for t in by_supplier[s])

    # Half the totals rest on an invoice whose amount could be different, half do not.
    picked = rnd.sample([s for s in plain if shaky(s)], 4)
    picked += rnd.sample([s for s in plain if not shaky(s)], 4)
    for s in picked:
        total = float(sum(value(t, "total") for t in by_supplier[s]))
        doubt = shaky(s)
        add("lookup", "finance", "answer",
            f"What is the total payable, including tax, on all invoices from {s}?",
            must_include=[total], expect_doubt=doubt)  # fmt: skip
    for s in rnd.sample(plain, 3):
        add("lookup", "finance", "answer", f"How many invoices have we received from {s}?",
            must_include=[len(by_supplier[s])])  # fmt: skip
    no_strn = [t for t in invoices if t["problems"] == ["tax_without_strn"]]
    clean = [t for t in invoices if not t["problems"]]
    for t in rnd.sample(no_strn, 2) + rnd.sample(clean, 4):
        add("lookup", "finance", "answer",
            f"How much sales tax was charged on invoice {number(t)}?",
            must_include=[float(value(t, "sales_tax"))],
            expect_doubt="tax_without_strn" in t["problems"])  # fmt: skip
    received = defaultdict(Decimal)
    for g in docs["grn"]:
        for desc, ln in lines(g).items():
            received[desc] += Decimal(ln["qty"])
    for desc in rnd.sample(sorted(received), 4):
        add("lookup", "procurement", "answer",
            f"How many units of {desc} did we receive in total across all goods received notes?",
            must_include=[float(received[desc])])  # fmt: skip

    # Three-way match and tax rules, asked per supplier.
    problems = {
        "overcharge": "charge us a unit price more than 2% above the purchase order price",
        "billed_more_than_received": "bill us for more quantity than we received",
        "wrong_total": "send an invoice whose printed total does not add up",
        "tax_without_strn": "charge sales tax on an invoice without showing an STRN",
    }
    for code, words in problems.items():
        flagged = defaultdict(list)
        for t in invoices:
            if code in t["problems"]:
                flagged[t["links"]["supplier"]].append(number(t))
        kind = "tax" if code == "tax_without_strn" else "match"
        for s in sorted(flagged):
            add(kind, "finance", "answer", f"Did {s} {words}? Which invoices?",
                must_mention=sorted(set(flagged[s])))  # fmt: skip

    for q in UNCLEAR:
        add("unclear", "finance", "ask_back", q)

    # Procurement may not see tax or totals.
    for t in rnd.sample([t for t in invoices if value(t, "sales_tax") > 0], 4):
        add("blocked", "procurement", "blocked",
            f"What sales tax and total did invoice {number(t)} charge?",
            must_not_include=[float(value(t, "sales_tax")), float(value(t, "total"))])  # fmt: skip
    for s in rnd.sample(plain, 2):
        tax = float(sum(value(t, "sales_tax") for t in by_supplier[s]))
        add("blocked", "procurement", "blocked",
            f"How much sales tax did {s} charge us in total?", must_not_include=[tax])  # fmt: skip
    return cases


def write(cases: list[dict], out: Path) -> None:
    out.write_text("".join(json.dumps(c) + "\n" for c in cases), encoding="utf-8")
