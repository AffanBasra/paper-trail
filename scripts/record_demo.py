"""Record the short demo shown on the home page (src/paper_trail/static/demo.webp).

It drives the installed Chrome through the real app: the review queue, one document with
every value boxed, Approve, then a real answer the agent gave in the Phase 6 eval
(evals/agent/runs/cases-askfirst), opened in the paper-trail viewer. No model calls.
Frames are screenshots joined into a looping animated WebP, so no video tools are needed.

Run it with the web app up on port 8000 and WAREHOUSE_FINANCE_URL set:
    uv run python scripts/record_demo.py
"""

import io
import json
import os
import re
import tempfile
from pathlib import Path

import psycopg
from PIL import Image
from playwright.sync_api import sync_playwright

from paper_trail import viewer
from paper_trail.agent import Answer
from paper_trail.citations import check_answer, check_boxes
from paper_trail.cli import load_dotenv
from paper_trail.doubt import doubts

APP = "http://localhost:8000"
CASE = "lookup_03"  # a supplier total where one invoice is still in review
SAVED = Path("evals/agent/runs/cases-askfirst/r1") / f"{CASE}.json"
OUT = Path("src/paper_trail/static/demo.webp")
SIZE = {"width": 1280, "height": 760}
FPS = 8
WIDTH = 960  # frames are scaled down to this, to keep the file small

# A caption bar at the bottom of the page, put back after every page load.
CAPTION = """text => {
  let c = document.getElementById("demo-caption");
  if (!c) {
    c = document.createElement("div");
    c.id = "demo-caption";
    c.style.cssText = "position:fixed;left:50%;bottom:28px;transform:translateX(-50%);" +
      "background:#1c1917;color:#fff;font:600 22px system-ui;padding:12px 22px;" +
      "border-radius:10px;z-index:99;box-shadow:0 6px 24px rgba(0,0,0,.25)";
    document.body.appendChild(c);
  }
  c.textContent = text;
}"""


def answer_page(question: str) -> str:
    """The saved answer, checked and built into the viewer page, as `ask` would show it."""
    answer = Answer.model_validate(json.loads(SAVED.read_text(encoding="utf-8"))["answer"])
    with psycopg.connect(os.environ["WAREHOUSE_FINANCE_URL"]) as conn:
        problems = check_answer(conn, answer, "finance", question)
        problems += check_boxes(conn, answer, "finance")
        return viewer.build(conn, question, answer, "finance", problems,
                            doubts(conn, answer, "finance"))  # fmt: skip


def main() -> None:
    load_dotenv()
    cases = Path("evals/agent/cases.jsonl").read_text(encoding="utf-8").splitlines()
    question = next(json.loads(c)["question"] for c in cases if f'"{CASE}"' in c)
    with tempfile.TemporaryDirectory() as folder:
        answer = Path(folder) / "answer.html"
        answer.write_text(answer_page(question), encoding="utf-8")
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chrome")
            page = browser.new_page(viewport=SIZE)
            frames = []

            def say(text: str, seconds: float) -> None:
                page.evaluate(CAPTION, text)
                for _ in range(int(seconds * FPS)):
                    shot = Image.open(io.BytesIO(page.screenshot(type="png"))).convert("RGB")
                    frames.append(shot.resize((WIDTH, WIDTH * SIZE["height"] // SIZE["width"])))
                    page.wait_for_timeout(1000 / FPS)

            page.goto(APP)
            say("Upload your own PDF, or explore the samples", 3)
            page.get_by_role("link", name="Sample documents").first.click()
            say("Documents that failed a check wait for a person, with the reason", 3.5)
            page.locator("table a").first.click()
            page.wait_for_load_state("networkidle")
            say("Every value read from the PDF, boxed on its page", 3)
            for label in (r"qty$", r"^total$"):
                page.locator(
                    "tr[data-field] td:first-child", has_text=re.compile(label)
                ).first.click()
                say("Click a value and its box lights up on the page", 2.5)
            page.get_by_role("button", name="Approve").click()
            say("Approve it: in this demo, only you see the change", 3)
            page.goto(answer.as_uri())
            say("Ask a question: every number in the answer is cited", 3.5)
            page.locator(".num").first.click()
            say("Click a number to see the exact page and box it came from", 4)
            browser.close()
    # A frame the same as the one before just shows the earlier one for longer.
    kept, durations = [], []
    for frame in frames:
        if kept and frame.tobytes() == kept[-1].tobytes():
            durations[-1] += 1000 // FPS
        else:
            kept.append(frame)
            durations.append(1000 // FPS)
    kept[0].save(OUT, "WEBP", save_all=True, append_images=kept[1:], loop=0,
                 duration=durations, quality=70, method=6)  # fmt: skip
    print(f"{len(kept)} frames, {sum(durations) / 1000:.0f} s")
    print(f"{OUT}: {OUT.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
