"""Find where each extracted value is printed: page and box.

Claude tells us the exact text it read for each value ("source text"). We search
the page's words for that text. No template positions are used anywhere, so
this works on any layout, including real invoices we have never seen.

The hard part is text that is printed more than once ("18%" on every line, or a
one-line invoice whose line amount equals its subtotal). Line fields are placed
on the same row as that line's description; header fields take what is left.
"""

import math
import re
from dataclasses import dataclass
from difflib import SequenceMatcher

from paper_trail.pages import PdfWords, Word

MAX_WORDS = 12  # longest run of words one value can span
FUZZY_MIN = 0.8  # OCR misreads: accept a near match at or above this similarity
SAME_ROW = 7.0  # points: a line's values sit within this distance of its description


@dataclass(frozen=True)
class Hit:
    page: int
    box: tuple[float, float, float, float]  # x0, top, x1, bottom
    order: int  # position of the first word, in reading order


def norm(s: str) -> str:
    return re.sub(r"\s+", "", s).lower()


def span(words: list[Word], order: int) -> Hit:
    box = (
        min(w.x0 for w in words),
        min(w.top for w in words),
        max(w.x1 for w in words),
        max(w.bottom for w in words),
    )
    return Hit(words[0].page, tuple(round(v, 2) for v in box), order)


def runs(target: str, words: list[Word]) -> list[Hit]:
    """Every run of words that reads exactly `target` (already normalised)."""
    hits = []
    for i in range(len(words)):
        joined = ""
        for j in range(i, min(i + MAX_WORDS, len(words))):
            if words[j].page != words[i].page:
                break
            joined += norm(words[j].text)
            if joined == target:
                hits.append(span(words[i : j + 1], i))
                break
            if not target.startswith(joined):
                break
    return hits


def part_of(text: str, words: list[Word]) -> list[Hit]:
    """The longest leading or trailing part of `text` that is printed exactly, if it is at
    least half of it. In reading order a value can be split by other text: a description
    that wraps inside its table cell is followed by the row's other cells, and "PKR
    236,000.00" can have "Tax" from the label beside it in between."""
    parts, size = text.split(), len(norm(text))
    for n in range(len(parts) - 1, 0, -1):
        for piece in (" ".join(parts[:n]), " ".join(parts[-n:])):
            if len(norm(piece)) * 2 >= size and (hits := runs(norm(piece), words)):
                return hits
    return []


def find(text: str, words: list[Word]) -> list[Hit]:
    """Every place `text` is printed. Exact runs of words first, then inside a
    longer word (OCR sometimes glues a label to its value), then an exact part of it,
    then near matches."""
    target = norm(text)
    if not target:
        return []
    hits = runs(target, words)
    if hits:
        return hits

    for i, w in enumerate(words):  # value glued to other text: cut the box by character position
        word = norm(w.text)
        at = word.find(target)
        if at >= 0 and len(word) > len(target):
            width = (w.x1 - w.x0) / len(word)
            x0, x1 = w.x0 + at * width, w.x0 + (at + len(target)) * width
            hits.append(span([Word(target, w.page, x0, w.top, x1, w.bottom, w.line)], i))
    if hits:
        return hits
    if hits := part_of(text, words):
        return hits

    best, best_hits = FUZZY_MIN, []
    for i in range(len(words)):
        joined = ""
        for j in range(i, min(i + MAX_WORDS, len(words))):
            if words[j].page != words[i].page or len(joined) > len(target) + 2:
                break
            joined += norm(words[j].text)
            if abs(len(joined) - len(target)) <= 2:
                score = SequenceMatcher(None, joined, target).ratio()
                if score > best:
                    best, best_hits = score, [span(words[i : j + 1], i)]
                elif score == best:
                    best_hits.append(span(words[i : j + 1], i))
    return best_hits


def row_distance(a: Hit, b: Hit, skew: float) -> float:
    """Vertical distance between two boxes after undoing the page's tilt."""
    ax, ay = (a.box[0] + a.box[2]) / 2, (a.box[1] + a.box[3]) / 2
    bx, by = (b.box[0] + b.box[2]) / 2, (b.box[1] + b.box[3]) / 2
    return abs((by - ay) - math.tan(skew) * (bx - ax))


LINE_KEY = re.compile(r"^lines\[(\d+)\]\.(\w+)$")


def locate_fields(fields: dict, pdf: PdfWords) -> dict[str, Hit]:
    """{key: Hit} for every field whose printed text was found. Missing = not found."""
    hits = {key: find(f["text"], pdf.words) for key, f in fields.items() if f.get("text")}
    placed: dict[str, Hit] = {}
    used: set[Hit] = set()

    lines: dict[int, dict[str, str]] = {}
    for key in hits:
        if m := LINE_KEY.match(key):
            lines.setdefault(int(m.group(1)), {})[m.group(2)] = key
    last_anchor = None
    for n in sorted(lines):
        keys = lines[n]
        options = hits.get(keys.get("description", ""), [])
        later = [
            h for h in options if h not in used and (not last_anchor or h.order > last_anchor.order)
        ]
        anchor = (later or [h for h in options if h not in used] or [None])[0]
        if anchor is None:
            continue  # without its description we cannot tell which row is this line
        placed[keys["description"]] = anchor
        used.add(anchor)
        last_anchor = anchor
        skew = pdf.skew.get(anchor.page, 0.0)
        for name, key in keys.items():
            if name == "description":
                continue
            same_page = [h for h in hits[key] if h.page == anchor.page and h not in used]
            if not same_page:
                continue
            best = min(same_page, key=lambda h: row_distance(anchor, h, skew))
            if row_distance(anchor, best, skew) <= SAME_ROW:
                placed[key] = best
                used.add(best)

    for key, options in hits.items():
        if LINE_KEY.match(key):
            continue
        free = [h for h in options if h not in used]
        if free:
            placed[key] = free[0]
            used.add(free[0])
    return placed
