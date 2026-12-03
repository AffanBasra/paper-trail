"""Read every word on a PDF with its page and box.

Pages with a text layer are read with pdfplumber. Pages without one (scans) are
rendered and read with RapidOCR. Either way we get the same Word list in PDF
points with a top-left origin, plus each page's skew, so the rest of the code
does not care where a document came from.
"""

import math
from dataclasses import dataclass, field
from pathlib import Path
from statistics import median

import pdfplumber
import pypdfium2 as pdfium

OCR_DPI = 150
BLOCK_GAP = 15  # points: a wider gap between words on one line starts a new block
POINTS_PER_CHAR = 4.5  # page text: one character column per this many points across
_ocr_engine = None


@dataclass
class Word:
    text: str
    page: int  # 1-based
    x0: float
    top: float
    x1: float
    bottom: float
    line: int  # words with the same page and line number were read as one text line


@dataclass
class PdfWords:
    words: list[Word]
    page_count: int
    scanned: bool  # True if any page needed OCR
    skew: dict[int, float] = field(default_factory=dict)  # page -> radians, + = turned clockwise

    def text(self) -> str:
        """The page text, line by line, for the extraction prompt.

        A wide gap between two words on a line means a new block starts (seller on the
        left, buyer on the right). That block is moved to the character column matching
        its position on the page, so the two sides stay visibly apart instead of running
        together into one misleading line such as "Buyer: <seller's name>".
        """
        lines, last = [], None
        for w in self.words:
            same_line = last and w.page == last.page and w.line == last.line
            if same_line and w.x0 - last.x1 > BLOCK_GAP:
                column = max(int(w.x0 / POINTS_PER_CHAR), len(lines[-1]) + 3)
                lines[-1] = lines[-1].ljust(column) + w.text
            elif same_line:
                lines[-1] += " " + w.text
            else:
                if last is None or w.page != last.page:
                    lines.append(f"--- page {w.page} ---")
                lines.append(" " * int(w.x0 / POINTS_PER_CHAR) + w.text)
            last = w
        return "\n".join(lines)


def ocr_engine():
    global _ocr_engine
    if _ocr_engine is None:
        from rapidocr import RapidOCR

        _ocr_engine = RapidOCR()
    return _ocr_engine


def ocr_page(pdf_path: Path, page_index: int) -> tuple[list[Word], float]:
    """OCR one page. Returns its words and the page skew."""
    pdf = pdfium.PdfDocument(str(pdf_path))
    img = pdf[page_index].render(scale=OCR_DPI / 72).to_pil()
    pdf.close()  # Windows keeps the file locked until it is closed
    # No per-line direction check: it turns short numbers upside down (99 read as 66).
    result = ocr_engine()(img, return_word_box=True, use_cls=False)
    words, angles = [], []
    scale = 72 / OCR_DPI
    for line_no, line in enumerate(result.word_results or []):
        for text, _score, corners in line:
            xs, ys = [c[0] * scale for c in corners], [c[1] * scale for c in corners]
            words.append(Word(text, page_index + 1, min(xs), min(ys), max(xs), max(ys), line_no))
    # Tilt from the text-line boxes, which follow the page. (Word boxes are always level.)
    for (x_a, y_a), (x_b, y_b), *_ in result.boxes if result.boxes is not None else []:
        if x_b - x_a > 40:  # top edge of a line wide enough to show its slope
            angles.append(math.atan2(y_b - y_a, x_b - x_a))
    skew = median(angles) if angles else 0.0
    return into_rows(words, skew), skew


def into_rows(words: list[Word], skew: float) -> list[Word]:
    """Put OCR words back into printed rows, top to bottom and left to right.

    OCR finds each table cell as its own text line, and not in reading order, so a row's
    numbers can come out under the next row's description. Words whose centres sit at the
    same height (after undoing the page tilt) are one row.
    """

    def height(w: Word) -> float:  # vertical centre, as if the page were straight
        return (w.top + w.bottom) / 2 - math.tan(skew) * (w.x0 + w.x1) / 2

    rows: list[list[Word]] = []
    for w in sorted(words, key=height):
        tolerance = (w.bottom - w.top) / 2
        if rows and abs(height(w) - sum(map(height, rows[-1])) / len(rows[-1])) <= tolerance:
            rows[-1].append(w)
        else:
            rows.append([w])
    ordered = []
    for row_no, row in enumerate(rows):
        for w in sorted(row, key=lambda w: w.x0):
            w.line = row_no
            ordered.append(w)
    return ordered


def read_words(pdf_path: Path) -> PdfWords:
    words, skew, scanned = [], {}, False
    with pdfplumber.open(pdf_path) as pdf:
        page_count = len(pdf.pages)
        for i, page in enumerate(pdf.pages):
            found = page.extract_words()
            if found:
                line_no, last_top = 0, None
                for w in found:  # pdfplumber gives words top to bottom, left to right
                    if last_top is not None and abs(w["top"] - last_top) > 3:
                        line_no += 1
                    last_top = w["top"]
                    words.append(
                        Word(w["text"], i + 1, w["x0"], w["top"], w["x1"], w["bottom"], line_no)
                    )
                skew[i + 1] = 0.0
            else:
                page_words, skew[i + 1] = ocr_page(pdf_path, i)
                words += page_words
                scanned = True
    return PdfWords(words, page_count, scanned, skew)
