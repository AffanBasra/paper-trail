"""Extraction eval: how well a model reads documents, measured against ground truth.

Two steps, so paid model calls are made once and scoring can be re-run for free:

1. run:   extract every sampled document, save each answer as JSON under
          evals/extraction/runs/<run name>/
2. score: compare the saved answers with ground truth and report
          - field accuracy   (value read correctly)
          - box accuracy     (of correct values, box overlaps the true box, IoU > 0.5)
          - invented values  (model gave a value the document does not have)
          - catch rate       (planted problems sent to review) and false alarms
          broken down by layout, FBR vs manual, clean vs scanned, plus cost and time.

A folder to evaluate holds `ground_truth/*.json`, each naming its PDF in "file". The
synthetic folders already look like that; real documents in data/real/ get the same,
hand-written. A real label may leave out "box"; then only its value is scored.
"""

import json
from collections import defaultdict
from pathlib import Path

from paper_trail.extract import Reply, extract_document
from paper_trail.load import DocumentIn, load_document
from paper_trail.locate import LINE_KEY
from paper_trail.pipeline import TYPE_ORDER, chain_number, review_reasons
from paper_trail.schemas import SCHEMAS

IOU_MIN = 0.5
RULE_PROBLEMS = {"tax_without_strn", "bad_fbr_number", "wrong_total"}
MATCH_PROBLEMS = {"overcharge", "billed_more_than_received", "duplicate_invoice"}
# Review reasons about reading quality, not about the invoice itself.
ROUTING_ONLY = {"missing_field", "low_confidence", "not_located"}


# ---------- step 1: run ----------


def load_truths(folder: Path, sample: int) -> list[dict]:
    """Ground truth files, as whole chains (po/grn/inv with the same number), POs first."""
    truths = [json.loads(p.read_text()) for p in sorted((folder / "ground_truth").glob("*.json"))]

    def chain(t):
        # A resent duplicate belongs with the invoice it copies, and arrives after it.
        name = (t.get("links") or {}).get("duplicate_of") or t["doc_name"]
        return (chain_number(name), TYPE_ORDER[t["doc_type"]], t["doc_name"])

    chosen = sorted(truths, key=chain)[: sample or None]
    return sorted(chosen, key=lambda t: (TYPE_ORDER[t["doc_type"]], chain(t)))


def answer_from_truth(truth: dict) -> dict:
    """What a perfect model would answer: the schema filled in from ground truth."""
    schema = SCHEMAS[truth["doc_type"]]
    f = truth["fields"]

    def read(key):
        if key not in f:
            return {"value": None, "source_text": None, "confidence": 1.0}
        return {"value": f[key]["value"], "source_text": f[key]["text"], "confidence": 1.0}

    out = {name: read(name) for name in schema.model_fields if name != "lines"}
    line_schema = schema.model_fields["lines"].annotation.__args__[0]
    n_lines = len({k.split("]")[0] for k in f if k.startswith("lines[")})
    out["lines"] = [
        {name: read(f"lines[{n}].{name}") for name in line_schema.model_fields}
        for n in range(1, n_lines + 1)
    ]
    return out


def truth_model(t: dict):
    """A free stand-in for a model, answering from ground truth. Used to check the eval itself."""
    return lambda model, page_text, schema: Reply(schema.model_validate(answer_from_truth(t)), 0, 0)


def run(folder: Path, out: Path, truths: list[dict], ask_for=None, model=None) -> None:
    """Extract each document and save the answer. Documents already saved are skipped."""
    out.mkdir(parents=True, exist_ok=True)
    for t in truths:
        path = out / f"{t['doc_name']}.json"
        if path.exists():
            continue
        record = {"doc_name": t["doc_name"]}
        try:
            ask = ask_for(t) if ask_for else None
            ex = extract_document(folder / t["file"], t["doc_type"], ask=ask, model=model)
            record |= {
                "fields": ex.fields,
                "model": ex.model,
                "cost_usd": ex.cost_usd,
                "latency_ms": ex.latency_ms,
                "scanned_detected": ex.scanned,
            }
        except Exception as e:  # a failed document is scored as all-wrong, not dropped
            record |= {"fields": {}, "error": f"{type(e).__name__}: {e}"}
        path.write_text(json.dumps(record, indent=1))


# ---------- step 2: score ----------


def same_value(a: str | None, b: str | None) -> bool:
    if a is None or b is None:
        return False
    return " ".join(a.split()).casefold() == " ".join(b.split()).casefold()


def iou(a, b) -> float:
    x0, y0, x1, y1 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    inter = max(0, x1 - x0) * max(0, y1 - y0)
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union else 0.0


def in_schema(doc_type: str, key: str) -> bool:
    """Is this ground-truth key something the schema asks the model for?"""
    schema = SCHEMAS[doc_type]
    if m := LINE_KEY.match(key):
        line_schema = schema.model_fields["lines"].annotation.__args__[0]
        return m.group(2) in line_schema.model_fields
    return key in schema.model_fields


def groups(t: dict) -> list[str]:
    layout = t.get("layout") or "unknown"
    kind = "fbr" if layout.startswith("fbr") else "manual" if layout.startswith("manual") else ""
    out = ["all", f"layout:{layout}", "scanned" if t.get("scanned") else "clean"]
    return out + ([f"kind:{kind}"] if t["doc_type"] == "invoice" and kind else [])


def score_document(t: dict, answer: dict) -> dict:
    got = answer["fields"]
    c = defaultdict(float)
    for key, f in t["fields"].items():
        if not in_schema(t["doc_type"], key):
            continue
        c["fields"] += 1
        if not same_value(got.get(key, {}).get("value"), f["value"]):
            continue
        c["correct"] += 1
        if f.get("box"):
            c["boxes"] += 1
            box = got[key].get("box")
            c["box_correct"] += bool(box) and iou(box, f["box"]) > IOU_MIN
    c["invented"] = sum(1 for k in got if k not in t["fields"])
    c["docs"] = 1
    c["errors"] = int("error" in answer)
    c["cost_usd"] = answer.get("cost_usd") or 0
    c["latency_ms"] = answer.get("latency_ms") or 0
    return c


def flagged_by_rules(t: dict, answer: dict) -> set[str]:
    return {code for code, _ in review_reasons(t["doc_type"], answer["fields"])}


def match_codes(conn, folder: Path, truths: list[dict], answers: dict) -> dict[str, set[str]]:
    """Load the extracted documents into an empty warehouse and run the three-way match.
    Returns {doc_name: problem codes}. Needs master.json (supplier list)."""
    from paper_trail import db
    from paper_trail.match import three_way_match
    from paper_trail.synth.generate import seed_master_data
    from paper_trail.synth.scenario import build_scenario

    seed = json.loads((folder / "master.json").read_text())["seed"]
    db.reset(conn)
    seed_master_data(conn, build_scenario(seed))
    doc_ids = {}
    for t in truths:
        doc = DocumentIn(folder / t["file"], t["doc_type"], answers[t["doc_name"]]["fields"])
        doc_ids[load_document(conn, doc)[0]] = t["doc_name"]
    results = three_way_match(conn)
    rows = conn.execute("SELECT invoice_id, document_id FROM core.invoices").fetchall()
    conn.commit()
    return {doc_ids[d]: {i.code for i in results[inv]} for inv, d in rows}


def score(folder: Path, out: Path, truths: list[dict], conn=None) -> dict:
    answers = {
        t["doc_name"]: json.loads((out / f"{t['doc_name']}.json").read_text()) for t in truths
    }
    by_group = defaultdict(lambda: defaultdict(float))
    for t in truths:
        for name, value in score_document(t, answers[t["doc_name"]]).items():
            for g in groups(t):
                by_group[g][name] += value

    matched = {}
    if conn is not None and (folder / "master.json").exists():
        matched = match_codes(conn, folder, truths, answers)
    checked = RULE_PROBLEMS | (MATCH_PROBLEMS if matched else set())
    planted, caught, clean, false_alarms = defaultdict(int), defaultdict(int), 0, 0
    for t in (t for t in truths if t["doc_type"] == "invoice"):
        found = flagged_by_rules(t, answers[t["doc_name"]]) | matched.get(t["doc_name"], set())
        problems = set(t.get("problems", [])) & checked
        for p in problems:
            planted[p] += 1
            caught[p] += p in found
        if not problems:
            clean += 1
            false_alarms += bool(found - ROUTING_ONLY)

    return {
        "groups": {g: summarize(c) for g, c in sorted(by_group.items())},
        "catch_rate": {p: f"{caught[p]}/{planted[p]}" for p in sorted(planted)},
        "false_alarms": f"{false_alarms}/{clean} clean invoices flagged by a rule or the match",
    }


def summarize(c: dict) -> dict:
    def pct(a, b):
        return round(100 * c[a] / c[b], 1) if c[b] else None

    return {
        "docs": int(c["docs"]),
        "errors": int(c["errors"]),
        "field_accuracy_pct": pct("correct", "fields"),
        "box_accuracy_pct": pct("box_correct", "boxes"),
        "invented_values": int(c["invented"]),
        "cost_usd": round(c["cost_usd"], 4),
        "cost_per_doc_usd": round(c["cost_usd"] / c["docs"], 5),
        "seconds_per_doc": round(c["latency_ms"] / c["docs"] / 1000, 2),
    }


def report(summary: dict) -> str:
    """The summary as markdown tables, ready to paste into RESULTS.md."""

    def cell(v):
        return "n/a" if v is None else str(v)

    lines = [
        "| Group | Docs | Errors | Field accuracy % | Box accuracy % | Invented | $/doc | s/doc |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for g, s in summary["groups"].items():
        lines.append(
            f"| {g} | {s['docs']} | {s['errors']} | {cell(s['field_accuracy_pct'])} | "
            f"{cell(s['box_accuracy_pct'])} | {s['invented_values']} | "
            f"{s['cost_per_doc_usd']} | {s['seconds_per_doc']} |"
        )
    lines += ["", "| Planted problem | Caught |", "|---|---|"]
    lines += [f"| {p} | {c} |" for p, c in summary["catch_rate"].items()]
    lines += ["", f"False alarms: {summary['false_alarms']}"]
    return "\n".join(lines)
