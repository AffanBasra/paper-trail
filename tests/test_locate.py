import json

from paper_trail.locate import find, locate_fields
from paper_trail.pages import PdfWords, Word, read_words


def iou(a, b):
    x0, y0 = max(a[0], b[0]), max(a[1], b[1])
    x1, y1 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0, x1 - x0) * max(0, y1 - y0)
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union else 0.0


def box_hit_rate(generated, truths):
    """Share of ground-truth fields whose located box overlaps the true box (IoU > 0.5)."""
    good = total = 0
    for t in truths:
        pdf = read_words(generated / t["file"])
        placed = locate_fields(t["fields"], pdf)
        for key, f in t["fields"].items():
            total += 1
            good += key in placed and iou(placed[key].box, f["box"]) > 0.5
    return good / total


def all_truths(generated):
    return [json.loads(p.read_text()) for p in sorted((generated / "ground_truth").glob("*.json"))]


def test_clean_pdfs_boxes_found_for_at_least_95_percent_of_fields(generated):
    clean = [t for t in all_truths(generated) if not t["scanned"]]
    assert len(clean) > 100
    assert box_hit_rate(generated, clean) >= 0.95


def test_scanned_pdfs_are_read_with_ocr_and_boxes_found(generated):
    scanned = [t for t in all_truths(generated) if t["scanned"] and t["doc_type"] == "invoice"][:3]
    assert read_words(generated / scanned[0]["file"]).scanned
    assert box_hit_rate(generated, scanned) >= 0.85


def test_short_numbers_on_a_scan_are_not_read_upside_down(generated):
    """grn_062 prints a received quantity of 99; OCR's direction check used to make it 66."""
    truth = json.loads((generated / "ground_truth" / "grn_062.json").read_text())
    words = {w.text for w in read_words(generated / truth["file"]).words}
    qtys = [f["text"] for k, f in truth["fields"].items() if k.endswith(".qty")]
    assert "99" in qtys and set(qtys) <= words


def word(text, x0, top, line=0):
    return Word(text, 1, x0, top, x0 + 6 * len(text), top + 9, line)


def test_multi_word_value_is_one_box():
    words = [word("Ravi", 40, 100), word("Distribution", 70, 100), word("(Pvt)", 145, 100)]
    (hit,) = find("Ravi Distribution", words)
    assert hit.box == (40, 100, 142, 109)


def test_value_glued_to_its_label_gets_a_cut_box():
    (hit,) = find("1084271-0", [word("NTN:1084271-0", 40, 100)])
    assert 60 < hit.box[0] < 70 and hit.box[2] == 118


def test_ocr_misread_still_found():
    assert find("16,317.00", [word("16,3l7.00", 300, 200)])


def test_repeated_text_goes_to_the_right_line():
    """'18%' is on both rows; each line's rate must land on its own row."""
    words = [
        word("Soap", 40, 100, 0),
        word("18%", 400, 100, 0),
        word("Tea", 40, 114, 1),
        word("18%", 400, 114, 1),
    ]
    fields = {
        "lines[1].description": {"text": "Soap"},
        "lines[1].sales_tax_rate": {"text": "18%"},
        "lines[2].description": {"text": "Tea"},
        "lines[2].sales_tax_rate": {"text": "18%"},
    }
    placed = locate_fields(fields, PdfWords(words, 1, False, {1: 0.0}))
    assert placed["lines[1].sales_tax_rate"].box[1] == 100
    assert placed["lines[2].sales_tax_rate"].box[1] == 114


def test_page_text_keeps_side_by_side_blocks_apart():
    words = [
        word("Buyer:", 40, 100, 0),
        word("Barkat", 300, 100, 0),
        word("Store", 340, 100, 0),
        word("Ravi", 40, 112, 1),
        word("Shop", 300, 112, 1),
    ]
    lines = PdfWords(words, 1, False).text().splitlines()
    assert lines[1].strip().startswith("Buyer:") and lines[1].index("Barkat") > 40
    assert lines[2].index("Shop") == lines[1].index("Barkat")  # same column, same indent
    assert "Barkat Store" in lines[1]  # words close together stay one phrase


def test_ocr_cells_are_put_back_into_rows():
    """OCR returns cells out of order; on a page tilted down to the right, row 1's
    number sits a little lower than its description but still belongs to row 1."""
    from paper_trail.pages import into_rows

    tilt = 0.01  # radians: 1 point lower per 100 points across
    cells = [
        word("Tea", 40, 114 + 0.4, 5),
        word("Soap", 40, 100 + 0.4, 9),
        word("12", 400, 114 + 4.0, 2),
        word("55", 400, 100 + 4.0, 7),
    ]
    rows = into_rows(cells, tilt)
    assert [(w.text, w.line) for w in rows] == [("Soap", 0), ("55", 0), ("Tea", 1), ("12", 1)]


def test_a_description_wrapped_in_its_cell_still_anchors_its_row():
    # Read in order: "Conveyor Belt", then the row's other cells, then "Heavy-Duty" below.
    row = [("Conveyor", 10, 100), ("Belt", 60, 100), ("20", 200, 100), ("5,000.00", 260, 100),
           ("18%", 330, 100), ("Heavy-Duty", 10, 112),
           ("Other", 10, 140), ("item", 50, 140), ("18%", 330, 140)]  # fmt: skip
    words = [Word(t, 1, x, y, x + 40, y + 9, i) for i, (t, x, y) in enumerate(row)]
    fields = {
        "lines[0].description": {"text": "Conveyor Belt Heavy-Duty"},
        "lines[0].qty": {"text": "20"},
        "lines[0].sales_tax_rate": {"text": "18%"},
    }
    placed = locate_fields(fields, PdfWords(words, 1, False, {1: 0.0}))
    assert placed["lines[0].description"].box[1] == 100
    assert placed["lines[0].sales_tax_rate"].box[1] == 100  # this row's 18%, not the next one's
    assert "lines[0].qty" in placed


def test_a_total_split_by_its_label_is_found_by_its_number_not_a_near_miss():
    # Read in order: "PKR Tax 236,000.00"; "PKR 200,000.00" elsewhere is close but wrong.
    row = [("PKR", 10, 50), ("200,000.00", 50, 50), ("PKR", 10, 90), ("Tax", 10, 102),
           ("236,000.00", 50, 102)]  # fmt: skip
    words = [Word(t, 1, x, y, x + 40, y + 9, i) for i, (t, x, y) in enumerate(row)]
    assert [h.box[1] for h in find("PKR 236,000.00", words)] == [102]
