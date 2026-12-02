import hashlib
import json

import pytest

from paper_trail.synth.generate import generate, seed_master_data
from paper_trail.synth.scan import rotate_box
from paper_trail.synth.scenario import build_scenario


def folder_hash(folder):
    h = hashlib.sha256()
    for path in sorted(p for p in folder.rglob("*") if p.is_file()):
        h.update(path.relative_to(folder).as_posix().encode())
        h.update(path.read_bytes())
    return h.hexdigest()


@pytest.fixture(scope="module")
def generated(tmp_path_factory):
    out = tmp_path_factory.mktemp("gen")
    generate(out, seed=42)
    return out


def test_two_hundred_documents_each_with_ground_truth(generated):
    pdfs = sorted(p.stem for p in (generated / "docs").glob("*.pdf"))
    truths = sorted(p.stem for p in (generated / "ground_truth").glob("*.json"))
    assert len(pdfs) == 200
    assert pdfs == truths


def test_same_seed_gives_identical_files(generated, tmp_path):
    generate(tmp_path, seed=42)
    assert folder_hash(tmp_path) == folder_hash(generated)


def test_ground_truth_has_boxes_problems_and_links(generated):
    truths = [json.loads(p.read_text()) for p in (generated / "ground_truth").glob("*.json")]
    scanned = [t for t in truths if t["scanned"]]
    assert 40 <= len(scanned) <= 90
    assert any(t["problems"] for t in truths)
    for t in truths:
        for f in t["fields"].values():
            x0, top, x1, bottom = f["box"]
            assert 0 <= x0 < x1 <= 595.3 and 0 <= top < bottom <= 841.9
        if t["doc_type"] == "invoice":
            assert t["links"]["po_number"].startswith("PO-2026-")


def ocr_words(pdf_path, dpi=150):
    """(text, centre_x, centre_y) of each OCR word, in PDF points."""
    import pypdfium2 as pdfium
    from rapidocr import RapidOCR

    pdf = pdfium.PdfDocument(str(pdf_path))
    img = pdf[0].render(scale=dpi / 72).to_pil()
    pdf.close()
    result = RapidOCR()(img, return_word_box=True)
    words = []
    for line in result.word_results:
        for text, _score, corners in line:
            xs, ys = [c[0] for c in corners], [c[1] for c in corners]
            words.append((text, sum(xs) / 4 * 72 / dpi, sum(ys) / 4 * 72 / dpi))
    return words


def test_scanned_boxes_still_point_at_their_values(generated):
    """After rotation and noise, OCR words inside each moved box spell its value."""
    scanned = [
        json.loads(p.read_text())
        for p in sorted((generated / "ground_truth").glob("inv_*.json"))
        if json.loads(p.read_text())["scanned"]
    ][:2]
    for truth in scanned:
        words = ocr_words(generated / truth["file"])
        hits = 0
        for f in truth["fields"].values():
            x0, top, x1, bottom = f["box"]
            inside = [
                w for w, cx, cy in words if x0 - 2 <= cx <= x1 + 2 and top - 2 <= cy <= bottom + 2
            ]
            hits += "".join(inside).replace(" ", "") == f["text"].replace(" ", "")
        # OCR misreads a few characters on noisy scans; the boxes themselves must be right.
        assert hits / len(truth["fields"]) >= 0.85, truth["doc_name"]


def test_rotate_box_by_zero_changes_nothing():
    assert rotate_box([100, 200, 150, 210], 0) == [100, 200, 150, 210]


def test_rotate_box_grows_to_hold_the_turned_box():
    x0, top, x1, bottom = rotate_box([100, 200, 300, 210], 1.5)
    assert x1 - x0 > 199 and bottom - top > 10  # wider bounding box after turning


def test_master_data_is_seeded(conn):
    seed_master_data(conn, build_scenario(42))
    (n_suppliers,) = conn.execute("SELECT count(*) FROM core.suppliers").fetchone()
    (al_noor,) = conn.execute(
        "SELECT s.name FROM core.supplier_aliases a JOIN core.suppliers s USING (supplier_id)"
        " WHERE a.alias = 'ALNOOR TRADERS'"
    ).fetchone()
    assert n_suppliers == 40
    assert al_noor == "Al-Noor Traders"
