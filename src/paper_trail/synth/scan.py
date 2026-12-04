"""Turn a clean PDF into a fake "scanned" one.

Real supplier invoices often arrive as photocopies or phone scans: slightly
rotated, grey, noisy and blurry, with no text layer. We imitate that, and move
the ground-truth boxes by the same rotation so they still point at the values.
"""

import math
import random
from io import BytesIO
from pathlib import Path

import numpy as np
import pypdfium2 as pdfium
from PIL import Image, ImageFilter

from paper_trail.synth.render import PAGE_H, PAGE_W

DPI = 150
MAX_ANGLE = 1.5  # degrees


def rotate_box(box, angle_deg: float) -> list[float]:
    """Where a box ends up after the page turns `angle_deg` counter-clockwise.

    Coordinates are PDF points with the origin at the top left (y grows down),
    rotating around the page centre, the same way Pillow's Image.rotate does.
    Returns the smallest upright box that holds the rotated box.
    """
    a = math.radians(angle_deg)
    cx, cy = PAGE_W / 2, PAGE_H / 2
    x0, top, x1, bottom = box
    xs, ys = [], []
    for x, y in [(x0, top), (x1, top), (x0, bottom), (x1, bottom)]:
        dx, dy = x - cx, y - cy
        xs.append(cx + dx * math.cos(a) + dy * math.sin(a))
        ys.append(cy - dx * math.sin(a) + dy * math.cos(a))
    return [round(min(xs), 2), round(min(ys), 2), round(max(xs), 2), round(max(ys), 2)]


def make_scanned(clean_pdf: Path, out_pdf: Path, fields: dict, rng: random.Random) -> dict:
    """Write a scanned-looking copy of a one-page PDF. Returns the moved fields."""
    angle = rng.uniform(-MAX_ANGLE, MAX_ANGLE)
    pdf = pdfium.PdfDocument(str(clean_pdf))
    img = pdf[0].render(scale=DPI / 72, grayscale=True).to_pil().convert("L")
    pdf.close()  # Windows keeps the file locked until it is closed
    img = img.rotate(angle, resample=Image.Resampling.BICUBIC, fillcolor=255)

    pixels = np.asarray(img, dtype=np.float32)
    noise = np.random.default_rng(rng.randrange(2**32)).normal(0, 12, pixels.shape)
    img = Image.fromarray(np.clip(pixels + noise, 0, 255).astype(np.uint8))
    img = img.filter(ImageFilter.GaussianBlur(radius=0.6))

    # JPEG-compress like a cheap scanner, then wrap the image in a PDF page.
    jpeg = BytesIO()
    img.save(jpeg, "JPEG", quality=60)
    # Fixed dates: Pillow would otherwise stamp "now" and break same-seed-same-bytes.
    fixed = "D:20260101000000Z"
    Image.open(jpeg).save(out_pdf, "PDF", resolution=DPI, creationDate=fixed, modDate=fixed)

    moved = {}
    for key, f in fields.items():
        moved[key] = {**f, "box": rotate_box(f["box"], angle)}
    return moved
