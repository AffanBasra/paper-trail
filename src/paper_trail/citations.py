"""Check an agent's answer against the paper trail.

Works on the Answer object alone, so it does not care which model or agent loop wrote it.
For each number: are its field_ids real, visible to the role that answered, and do their
extracted values give the number? And is any number in the text left without a citation?
"""

import re

import psycopg

from paper_trail.agent import Answer

# Provenance as each role sees it: a procurement answer may not rest on a hidden tax field.
PROVENANCE = {"finance": "trail.field_provenance", "procurement": "procurement.field_provenance"}

# A number standing on its own: not part of an id, date or code like SI-8873 or 2026-09-16.
NUMBER = re.compile(r"(?<![\w\-/.,])\d+(?:,\d{3})*(?:\.\d+)?(?![\w\-/]|[.,]\d)")
YEAR = re.compile(r"(19|20)\d\d")


def as_number(text: str | None) -> float | None:
    try:
        return float(str(text).replace(",", ""))
    except ValueError:
        return None


def uncited_numbers(answer: Answer, quoted: list[str] = ()) -> list[str]:
    """Numbers written in the answer text that no cited number covers.

    quoted: text copied from documents (an item "Hand Wash 250ml x 24", an invoice number);
    numbers inside it are part of a name, not numbers to cite. Bare years are fine too.
    """
    text = answer.answer
    for part in sorted([n.text for n in answer.numbers] + list(quoted), key=len, reverse=True):
        text = text.replace(part, " ")
    return [m for m in NUMBER.findall(text) if not YEAR.fullmatch(m)]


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
        if number.kind == "value" and len(values) != 1:
            return f"{number.text}: kind 'value' must cite one field, cites {len(values)}"
        if abs(sum(values) - number.value) > 0.01 * len(values):
            return f"{number.text}: cited fields give {sum(values):,.2f}"
    return None


def check_answer(conn: psycopg.Connection, answer: Answer, role: str) -> list[str]:
    """Every problem with the answer's citations. An empty list means it checks out."""
    ids = sorted({i for n in answer.numbers for i in n.field_ids})
    rows = {
        field_id: (table, row_id, value)
        for field_id, table, row_id, value in conn.execute(
            "SELECT field_id, target_table, target_row_id, extracted_value"
            f" FROM {PROVENANCE[role]} WHERE field_id = ANY(%s)",
            [ids],
        )
    }
    problems = [p for n in answer.numbers if (p := check_number(rows, n))]
    problems += [f"{n.text}: not in the answer text" for n in answer.numbers
                 if n.text not in answer.answer]  # fmt: skip
    quoted = [row[0] for row in conn.execute(
        f"SELECT DISTINCT extracted_value FROM {PROVENANCE[role]}"
        " WHERE extracted_value ~ '[A-Za-z]' AND strpos(%s, extracted_value) > 0",
        [answer.answer],
    )]  # fmt: skip
    problems += [f"{t}: in the answer but not cited" for t in uncited_numbers(answer, quoted)]
    return problems
