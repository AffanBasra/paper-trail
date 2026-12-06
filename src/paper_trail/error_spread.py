"""Error-spread eval: how often extraction mistakes turn into wrong business answers.

A copy of the warehouse (ground truth loaded and routed) gets extraction-like errors in a set
share of its numeric fields. The agent answers the same questions on each copy, and every
answer is scored against the clean ground truth. A wrong answer is then:
  - flagged: doubt.py led it with a range (the data behind it was unsure);
  - caught: the citation or PDF box checks found a problem;
  - silent: nobody noticed. This is the number that matters.

The errors copy what Haiku really got wrong in Phase 3 (evals/extraction/runs, measured in
evals/agent/RESULTS.md): mostly a value from the neighbouring line, sometimes a dropped or
misread digit, and mostly with high confidence, so most go straight past review.
"""

import json
import random
from dataclasses import asdict, dataclass
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import psycopg

from paper_trail import settings
from paper_trail.load import HEADER_COLUMNS, LINE_COLUMNS
from paper_trail.match import three_way_match
from paper_trail.pipeline import route_match
from paper_trail.rules import check_invoice

# Numeric columns an extraction model reads. table -> columns.
NUMERIC = {
    "core.invoices": ["value_excl_tax", "sales_tax", "discount", "total"],
    "core.invoice_lines": ["qty", "unit_price", "value_excl_tax", "sales_tax"],
    "core.po_lines": ["qty", "unit_price"],
    "core.grn_lines": ["qty_received"],
}
LINES = {  # line table -> (its key, its parent's key)
    "core.invoice_lines": ("invoice_line_id", "invoice_id"),
    "core.po_lines": ("po_line_id", "po_id"),
    "core.grn_lines": ("grn_line_id", "grn_id"),
}
HEADERS = {  # table of a document's header -> its key
    "core.invoices": "invoice_id",
    "core.purchase_orders": "po_id",
    "core.grns": "grn_id",
}
# Measured on the Phase 3 extraction runs: 68 wrong numeric values.
ERROR_KINDS = [("row_shift", 0.75), ("dropped_digit", 0.21), ("one_digit", 0.04)]
LOW_CONFIDENCE_SHARE = 0.30  # the rest were read with confidence 0.85-0.97
LOOKALIKE = {"9": "6", "6": "9", "0": "6", "1": "7", "7": "1", "3": "8", "8": "3", "5": "6"}


@dataclass
class Injected:
    field_id: int
    table: str
    row_id: int
    column: str
    true_value: str
    new_value: str
    kind: str
    confidence: float


def dropped_digit(v: str, rnd: random.Random) -> str | None:
    whole, _, cents = v.partition(".")
    if len(whole) < 2:
        return None
    i = rnd.randrange(len(whole))
    return whole[:i] + whole[i + 1 :] + (f".{cents}" if cents else "")


def one_digit(v: str, rnd: random.Random) -> str | None:
    spots = [i for i, ch in enumerate(v) if ch in LOOKALIKE]
    if not spots:
        return None
    i = rnd.choice(spots)
    return v[:i] + LOOKALIKE[v[i]] + v[i + 1 :]


def row_shift(conn, table: str, row_id: int, column: str, rnd: random.Random) -> str | None:
    """The same column on the neighbouring line; for a header, another amount on it."""
    if table in LINES:
        key, parent = LINES[table]
        rows = conn.execute(
            f"SELECT {key}, {column} FROM {table} WHERE {parent} ="
            f" (SELECT {parent} FROM {table} WHERE {key} = %s) ORDER BY line_no",
            [row_id],
        ).fetchall()
        ids = [r[0] for r in rows]
        i = ids.index(row_id)
        near = [rows[j][1] for j in (i - 1, i + 1) if 0 <= j < len(rows)]
    else:
        others = [c for c in NUMERIC[table] if c != column]
        row = conn.execute(
            f"SELECT {', '.join(others)} FROM {table} WHERE {HEADERS[table]} = %s", [row_id]
        ).fetchone()
        near = list(row)
    near = [n for n in near if n is not None]
    return format(rnd.choice(near).normalize(), "f") if near else None  # 70, not 7E+1


def corrupt(conn, f: tuple, rnd: random.Random) -> tuple[str, str] | None:
    """(new value, kind) for one field, or None if no error of any kind fits it."""
    _fid, table, row_id, column, value = f
    first = rnd.choices([k for k, _ in ERROR_KINDS], [w for _, w in ERROR_KINDS])[0]
    for kind in [first] + [k for k, _ in ERROR_KINDS if k != first]:
        if kind == "row_shift":
            new = row_shift(conn, table, row_id, column, rnd)
        elif kind == "dropped_digit":
            new = dropped_digit(value, rnd)
        else:
            new = one_digit(value, rnd)
        if new is not None and Decimal(new) != Decimal(value):
            return new, kind
    return None


def inject(conn: psycopg.Connection, rate: float, seed: int) -> list[Injected]:
    """Put errors into `rate` (0-1) of the numeric fields, then route documents to review
    as extraction would: low confidence, broken rules, three-way match."""
    rnd = random.Random(seed)
    pairs = [(t, c) for t, cols in NUMERIC.items() for c in cols]
    fields = conn.execute(
        "SELECT field_id, target_table, target_row_id, target_column, extracted_value"
        " FROM trail.field_provenance WHERE (target_table, target_column) IN"
        f" ({', '.join(['(%s, %s)'] * len(pairs))}) AND extracted_value IS NOT NULL"
        " ORDER BY field_id",
        [x for p in pairs for x in p],
    ).fetchall()
    done = []
    for f in rnd.sample(fields, round(rate * len(fields))):
        got = corrupt(conn, f, rnd)
        if got is None:
            continue
        new, kind = got
        low = rnd.random() < LOW_CONFIDENCE_SHARE
        confidence = round(rnd.uniform(0.3, 0.75) if low else rnd.uniform(0.85, 0.97), 2)
        fid, table, row_id, column, value = f
        key = LINES[table][0] if table in LINES else HEADERS[table]
        conn.execute(f"UPDATE {table} SET {column} = %s WHERE {key} = %s", [new, row_id])
        conn.execute(
            "UPDATE trail.field_provenance SET extracted_value = %s, confidence = %s"
            " WHERE field_id = %s",
            [new, confidence, fid],
        )
        done.append(Injected(fid, table, row_id, column, value, new, kind, confidence))
    reroute(conn, done)
    conn.commit()
    return done


def reroute(conn: psycopg.Connection, done: list[Injected]) -> None:
    """Send the touched documents to review the way the pipeline would."""
    docs = {
        r[0]: r[1]
        for r in conn.execute(
            "SELECT field_id, document_id FROM trail.field_provenance WHERE field_id = ANY(%s)",
            [[d.field_id for d in done]],
        )
    }
    reasons: dict[int, list[tuple[str, str]]] = {}
    for d in done:
        if d.confidence < settings.REVIEW_CONFIDENCE:
            reasons.setdefault(docs[d.field_id], []).append(("low_confidence", d.column))
    invoice_docs = conn.execute(
        "SELECT invoice_id, document_id FROM core.invoices WHERE document_id = ANY(%s)",
        [list(set(docs.values()))],
    ).fetchall()
    for invoice_id, doc_id in invoice_docs:
        for issue in check_invoice(invoice_values(conn, invoice_id)):
            reasons.setdefault(doc_id, []).append((issue.code, issue.detail))
    for doc_id, found in reasons.items():
        for table in HEADERS:
            conn.execute(
                f"UPDATE {table} SET review_status = 'in_review' WHERE document_id = %s"
                " AND review_status = 'auto_approved'",
                [doc_id],
            )
        for code, detail in found:
            conn.execute(
                "INSERT INTO trail.review_queue (document_id, reason_code, detail)"
                " SELECT %s, %s, %s WHERE NOT EXISTS (SELECT 1 FROM trail.review_queue"
                " WHERE document_id = %s AND reason_code = %s)",
                [doc_id, code, detail, doc_id, code],
            )
    route_match(conn, three_way_match(conn))


def invoice_values(conn, invoice_id: int) -> dict:
    """An invoice as the flat dict rules.check_invoice reads ("total", "lines[2].qty")."""
    cols = HEADER_COLUMNS["invoice"]
    row = conn.execute(
        f"SELECT {', '.join(cols.values())} FROM core.invoices WHERE invoice_id = %s",
        [invoice_id],
    ).fetchone()
    values = {k: (None if v is None else str(v)) for k, v in zip(cols, row, strict=True)}
    line_cols = list(LINE_COLUMNS["invoice"])
    for line in conn.execute(
        f"SELECT line_no, {', '.join(line_cols)} FROM core.invoice_lines WHERE invoice_id = %s",
        [invoice_id],
    ):
        for k, v in zip(line_cols, line[1:], strict=True):
            if v is not None:
                values[f"lines[{line[0]}].{k}"] = str(v)
    for k in ("invoice_date",):
        if values.get(k):
            values[k] = str(values[k])[:10]
    return {k: v for k, v in values.items() if v is not None}


def copy_url(url: str, dbname: str) -> str:
    """The same server and login, another database."""
    parts = urlsplit(url)
    return urlunsplit(parts._replace(path=f"/{dbname}"))


def make_copy(url: str, dbname: str) -> None:
    """A fresh copy of the database at url, named dbname (roles and grants come with it)."""
    source = urlsplit(url).path.lstrip("/")
    with psycopg.connect(copy_url(url, "postgres"), autocommit=True) as admin:
        admin.execute(f'DROP DATABASE IF EXISTS "{dbname}"')
        admin.execute(f'CREATE DATABASE "{dbname}" TEMPLATE "{source}"')


def save(done: list[Injected], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps([asdict(d) for d in done], indent=1), encoding="utf-8")


OUTCOMES = ["right", "flagged", "caught", "silent"]


def outcome(conn, case: dict, answer) -> str:
    """right, or how a wrong answer was noticed: flagged (doubt), caught (checks), silent."""
    from paper_trail.citations import check_answer, check_boxes
    from paper_trail.doubt import doubts, headline
    from paper_trail.eval_agent import expectation_problems

    plain = {k: v for k, v in case.items() if k != "expect_doubt"}  # set for clean data only
    if not expectation_problems(plain, answer):
        return "right"
    if headline(doubts(conn, answer, case["role"])):
        return "flagged"
    if check_answer(conn, answer, case["role"], case["question"]) or check_boxes(
        conn, answer, case["role"]
    ):
        return "caught"
    return "silent"


def score_rate(conn, cases: list[dict], out: Path) -> dict:
    """Outcome counts for one error rate, from the answers saved under out."""
    from paper_trail.agent import Answer

    per_case, counts = {}, dict.fromkeys(OUTCOMES + ["error"], 0)
    for case in cases:
        path = out / f"{case['id']}.json"
        if not path.exists():
            continue
        saved = json.loads(path.read_text(encoding="utf-8"))
        if "error" in saved:
            result = "error"
        else:
            result = outcome(conn, case, Answer.model_validate(saved["answer"]))
        per_case[case["id"]] = result
        counts[result] += 1
    return {"counts": counts, "cases": per_case}


def report(results: dict[str, dict]) -> str:
    """results: rate label -> score_rate output (plus 'injected')."""
    lines = [
        "| Errors injected | Fields changed | Answers | Right | Wrong, flagged by doubt | "
        "Wrong, caught by checks | Wrong, silent |",
        "|---|---|---|---|---|---|---|",
    ]
    for rate, r in results.items():
        c = r["counts"]
        n = sum(c[k] for k in OUTCOMES)
        pct = {k: f"{c[k]} ({100 * c[k] / n:.0f}%)" if n else "-" for k in OUTCOMES}
        lines.append(f"| {rate} | {r['injected']} | {n} | {pct['right']} | {pct['flagged']} | "
                     f"{pct['caught']} | {pct['silent']} |")  # fmt: skip
    return "\n".join(lines)


# Outcome colours: the status palette (good / warning / serious / critical), always with labels.
COLOURS = {"right": "#0aac23", "flagged": "#fbb315", "caught": "#f18a59", "silent": "#dc3c3d"}
LABELS = {"right": "Right", "flagged": "Wrong, flagged by doubt",
          "caught": "Wrong, caught by checks", "silent": "Wrong, silent"}  # fmt: skip


def chart(results: dict[str, dict], path: Path) -> None:
    """A 100% stacked bar per error rate: what share of answers ended in each outcome."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    rates = list(results)
    fig, ax = plt.subplots(figsize=(7, 3.6), dpi=150)
    left = [0.0] * len(rates)
    for k in OUTCOMES:
        shares = []
        for r in rates:
            c = results[r]["counts"]
            n = sum(c[o] for o in OUTCOMES) or 1
            shares.append(100 * c[k] / n)
        bars = ax.barh(rates, shares, left=left, color=COLOURS[k], label=LABELS[k], height=0.55,
                       edgecolor="white", linewidth=2)  # fmt: skip
        for bar, share in zip(bars, shares, strict=True):
            if share >= 8:  # label only segments wide enough to hold it
                x = bar.get_x() + bar.get_width() / 2
                y = bar.get_y() + bar.get_height() / 2
                ax.text(x, y, f"{share:.0f}%", ha="center", va="center", fontsize=8,
                        color="#1c1917")  # fmt: skip
        left = [a + b for a, b in zip(left, shares, strict=True)]
    ax.invert_yaxis()
    ax.set_xlim(0, 100)
    ax.set_xlabel("Share of answers (%)", color="#57534e")
    ax.set_ylabel("Extraction errors injected", color="#57534e")
    ax.set_title("How extraction errors reach the agent's answers", loc="left", fontsize=11)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color("#d6d3d1")
    ax.tick_params(colors="#57534e", length=0)
    ax.legend(ncol=2, fontsize=8, frameon=False, loc="upper center", bbox_to_anchor=(0.5, -0.22))
    fig.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path)
    plt.close(fig)
