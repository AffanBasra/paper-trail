"""Check an agent's answer against the paper trail.

Works on the Answer object alone, so it does not care which model or agent loop wrote it.
For each number: are its field_ids real, visible to the role that answered, and do their
extracted values give the number? And is any number in the text left without a citation?
"""

import re
from pathlib import Path

import psycopg

from paper_trail.agent import Answer
from paper_trail.pages import read_words

# Provenance as each role sees it: a procurement answer may not rest on a hidden tax field.
PROVENANCE = {"finance": "trail.field_provenance", "procurement": "procurement.field_provenance"}

# A number standing on its own: not part of an id, date or code like SI-8873 or 2026-09-16.
NUMBER = re.compile(r"(?<![\w\-/.,])\d+(?:,\d{3})*(?:\.\d+)?(?![\w\-/]|[.,]\d)")
YEAR = re.compile(r"(19|20)\d\d")
MONTH = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?"
DATE = re.compile(rf"\b\d{{1,2}}\s+{MONTH}|{MONTH}\s+\d{{1,2}}\b")  # 4 Jul, Jul 4


def as_number(text: str | None) -> float | None:
    try:
        return float(str(text).replace(",", ""))
    except ValueError:
        return None


def uncited_numbers(answer: Answer, quoted: list[str] = (), question: str = "") -> list[str]:
    """Numbers written in the answer text that no cited number covers.

    quoted: text copied from documents (an item "Hand Wash 250ml x 24", an invoice number);
    numbers inside it are part of a name, not numbers to cite. Also fine: bare years, dates
    written with a month name, and numbers repeated from the question ("more than 2%").
    """
    text = DATE.sub(" ", answer.answer)
    for part in sorted([n.text for n in answer.numbers] + list(quoted), key=len, reverse=True):
        text = text.replace(part, " ")
    asked = set(NUMBER.findall(question))
    return [m for m in NUMBER.findall(text) if not YEAR.fullmatch(m) and m not in asked]


def check_number(rows: dict[int, tuple], number) -> str | None:
    """One problem with this number, or None. rows: field_id -> (table, row_id, value)."""
    if not number.field_ids:
        return f"{number.text}: no field ids"
    missing = sorted(set(number.field_ids) - set(rows))
    if missing:
        return f"{number.text}: field ids not in the paper trail for this role: {missing}"
    cited = [rows[i] for i in number.field_ids]
    if number.kind == "count":
        counted = len({(table, row_id) for table, row_id, _ in cited})
        if counted != number.value:
            return f"{number.text}: cites {counted} rows, not {number.value:g}"
    elif number.kind in ("value", "sum"):
        values = [as_number(v) for _, _, v in cited]
        if None in values:
            return f"{number.text}: cites a field that is not a number"
        if number.kind == "value":  # one value, possibly printed on several documents
            wrong = [v for v in values if abs(v - number.value) > 0.01]
            if wrong:
                return f"{number.text}: cited fields give {wrong[0]:,.2f}"
        elif abs(sum(values) - number.value) > 0.01 * len(values):
            return f"{number.text}: cited fields give {sum(values):,.2f}"
    return None


def check_answer(
    conn: psycopg.Connection, answer: Answer, role: str, question: str = ""
) -> list[str]:
    """Every problem with the answer's citations. An empty list means it checks out.

    A number repeated from the question (a threshold, say) needs no field ids.
    """
    ids = sorted({i for n in answer.numbers for i in n.field_ids})
    rows = {
        field_id: (table, row_id, value)
        for field_id, table, row_id, value in conn.execute(
            "SELECT field_id, target_table, target_row_id, extracted_value"
            f" FROM {PROVENANCE[role]} WHERE field_id = ANY(%s)",
            [ids],
        )
    }
    own = [n for n in answer.numbers if n.field_ids or n.text not in question]
    problems = [p for n in own if (p := check_number(rows, n))]
    problems += [f"{n.text}: not in the answer text" for n in answer.numbers
                 if n.text not in answer.answer]  # fmt: skip
    quoted = [row[0] for row in conn.execute(
        f"SELECT DISTINCT extracted_value FROM {PROVENANCE[role]}"
        " WHERE extracted_value ~ '[A-Za-z]' AND strpos(%s, extracted_value) > 0",
        [answer.answer],
    )]  # fmt: skip
    problems += [
        f"{t}: in the answer but not cited" for t in uncited_numbers(answer, quoted, question)
    ]
    return problems


def cited_fields(conn: psycopg.Connection, answer: Answer, role: str) -> dict[int, dict]:
    """field_id -> everything the viewer shows about it, read as the answering role sees it."""
    ids = sorted({i for n in answer.numbers for i in n.field_ids})
    rows = conn.execute(
        "SELECT p.field_id, d.file_path, p.page, p.x0, p.y0, p.x1, p.y1, p.source_text,"
        " p.extracted_value, p.confidence, p.target_table, p.target_column, p.document_id"
        f" FROM {PROVENANCE[role]} p JOIN trail.documents d USING (document_id)"
        " WHERE p.field_id = ANY(%s)",
        [ids],
    ).fetchall()
    keys = ["field_id", "file", "page", "x0", "y0", "x1", "y1", "source_text", "value",
            "confidence", "table", "column", "document_id"]  # fmt: skip
    fields = {}
    for row in rows:
        f = dict(zip(keys, row, strict=True))
        for k in ("x0", "y0", "x1", "y1", "confidence"):
            f[k] = None if f[k] is None else float(f[k])
        f["file"] = Path(f["file"]).as_posix()
        fields[f["field_id"]] = f
    return fields


def printed_number(text: str | None) -> float | None:
    """The first number in printed text: 'Rs 868,330.14' -> 868330.14, '18%' -> 18."""
    found = re.search(r"\d[\d,]*(?:\.\d+)?", text or "")
    return as_number(found.group()) if found else None


def text_in_box(words, page: int, box: tuple) -> str:
    """The words on the page whose centres sit inside the box (1 point of slack)."""
    x0, y0, x1, y1 = box
    return " ".join(
        w.text for w in words
        if w.page == page and x0 - 1 <= (w.x0 + w.x1) / 2 <= x1 + 1
        and y0 - 1 <= (w.top + w.bottom) / 2 <= y1 + 1
    )  # fmt: skip


def check_boxes(conn: psycopg.Connection, answer: Answer, role: str) -> list[str]:
    """Open each cited field's PDF and read what is printed inside its box.

    The box must show the value the paper trail says was read there: the same number for
    numeric values, the same printed text otherwise.
    """
    problems, read = [], {}
    for f in cited_fields(conn, answer, role).values():
        where = f"field {f['field_id']} ({f['file']} p{f['page']})"
        if f["page"] is None or f["x0"] is None:
            problems.append(f"{where}: no box")
            continue
        if f["file"] not in read:
            read[f["file"]] = read_words(Path(f["file"])).words
        found = text_in_box(read[f["file"]], f["page"], (f["x0"], f["y0"], f["x1"], f["y1"]))
        if as_number(f["value"]) is not None:
            same = printed_number(found) == as_number(f["value"])
        else:
            same = (
                found.replace(" ", "").lower() == (f["source_text"] or "").replace(" ", "").lower()
            )
        if not same:
            problems.append(f"{where}: box reads {found!r}, trail says {f['value']!r}")
    return problems
