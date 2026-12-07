"""The paper-trail viewer: one self-contained HTML page per answer.

Every cited number in the answer is a button. Clicking it shows each field it rests on:
the PDF page as an image with the field's box drawn on it, the printed text, the value
read, and how confident the read was. Page images are embedded, so the file can be sent
to someone as is.
"""

import base64
import html
import io
import json
import re
from pathlib import Path

import psycopg
import pypdfium2 as pdfium

from paper_trail.agent import Answer
from paper_trail.citations import cited_fields
from paper_trail.doubt import Doubt, headline

SCALE = 1.5  # page image pixels per PDF point


def page_image(path: Path, page: int) -> dict:
    """One page as an embedded JPEG, with its size in PDF points."""
    pdf = pdfium.PdfDocument(str(path))
    p = pdf[page - 1]
    width, height = p.get_size()
    buffer = io.BytesIO()
    p.render(scale=SCALE).to_pil().convert("RGB").save(buffer, "JPEG", quality=70)
    pdf.close()
    data = base64.b64encode(buffer.getvalue()).decode()
    return {"src": f"data:image/jpeg;base64,{data}", "w": width, "h": height}


def marked_answer(answer: Answer) -> str:
    """The answer text, HTML-escaped, with each cited number turned into a button."""
    text, out, start, spots = answer.answer, [], 0, []
    for i, n in enumerate(answer.numbers):  # the same text twice is two numbers: next free spot
        at = text.find(n.text)
        while at != -1 and any(a < at + len(n.text) and at < b for a, b, _ in spots):
            at = text.find(n.text, at + 1)
        if at != -1:
            spots.append((at, at + len(n.text), i))
    for a, b, i in sorted(spots):
        out.append(html.escape(text[start:a]))
        out.append(f'<button class="num" data-i="{i}">{html.escape(text[a:b])}</button>')
        start = b
    out.append(html.escape(text[start:]))
    return "".join(out).replace("\n", "<br>")


def build(conn: psycopg.Connection, question: str, answer: Answer, role: str,
          problems: list[str], doubts: list[Doubt] = (), back: str = "") -> str:  # fmt: skip
    """back: a trusted HTML link put above the question (the web app's way back)."""
    fields = cited_fields(conn, answer, role)
    pages = {}
    for f in fields.values():
        key = f"{f['document_id']}:{f['page']}"
        if f["page"] is not None and key not in pages and Path(f["file"]).exists():
            pages[key] = page_image(Path(f["file"]), f["page"])
    data = {
        "numbers": [n.model_dump() for n in answer.numbers],
        "fields": {str(k): v for k, v in fields.items()},
        "pages": pages,
        # number index -> its range, shown when the number is clicked
        "doubts": {
            str(i): {
                "low": d.low,
                "high": d.high,
                "share": d.share,
                "reasons": d.reasons,
                "kind": d.kind,
            }
            for d in doubts
            for i, n in enumerate(answer.numbers)
            if n.text == d.text
        },
    }
    unsure = headline(list(doubts))
    ask_back = (
        f'<p class="back">Question back: {html.escape(answer.question_back)}</p>'
        if answer.question_back
        else ""
    )
    checks = (
        "<ul class='problems'>" + "".join(f"<li>{html.escape(p)}</li>" for p in problems) + "</ul>"
        if problems
        else "<p class='ok'>Every number checks out against the paper trail.</p>"
    )
    values = {
        "back": back,
        "question": html.escape(question),
        "doubt": f'<p class="doubt">{html.escape(unsure)}</p>' if unsure else "",
        "role": html.escape(role),
        "answer": marked_answer(answer) + ask_back,
        "checks": checks,
        # No "<" at all inside the script block, so no text can close it or open a tag.
        "data": json.dumps(data).replace("<", "\\u003c"),
    }
    # One pass: a "{{data}}" typed into a question or answer is left as plain text.
    return re.sub(r"\{\{(\w+)\}\}", lambda m: values[m.group(1)], TEMPLATE)


TEMPLATE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Paper trail</title>
<style>
:root { --bg:#fafaf9; --fg:#1c1917; --muted:#78716c; --card:#fff; --line:#e7e5e4;
        --accent:#b45309; --mark:rgba(234,88,12,.28); --ok:#15803d; --bad:#b91c1c; }
@media (prefers-color-scheme: dark) {
  :root { --bg:#1c1917; --fg:#f5f5f4; --muted:#a8a29e; --card:#292524; --line:#44403c;
          --accent:#f59e0b; --mark:rgba(245,158,11,.35); --ok:#4ade80; --bad:#f87171; } }
body { margin:0; background:var(--bg); color:var(--fg); font:15px/1.55 system-ui, sans-serif; }
main { max-width:1100px; margin:0 auto; padding:24px 16px; }
.q { color:var(--muted); margin:0 0 4px; } .role { font-size:12px; color:var(--muted); }
.answer { background:var(--card); border:1px solid var(--line); border-radius:10px;
          padding:16px 18px; margin:12px 0; }
.num { font:inherit; font-weight:600; color:var(--accent); background:none; border:0;
       border-bottom:2px dotted var(--accent); padding:0; cursor:pointer; }
.num.on { background:var(--mark); }
.doubt { border-left:4px solid var(--accent); background:var(--mark); padding:10px 14px;
         border-radius:6px; margin:12px 0 0; }
.back { font-style:italic; } .ok { color:var(--ok); } .problems { color:var(--bad); }
.field { background:var(--card); border:1px solid var(--line); border-radius:10px;
         padding:12px; margin:12px 0; }
.meta { font-size:13px; color:var(--muted); margin-bottom:8px; }
.page { position:relative; max-width:100%; }
.page img { width:100%; display:block; border:1px solid var(--line); }
.box { position:absolute; outline:3px solid var(--accent); background:var(--mark); }
</style></head><body><main>
{{back}}<p class="q">{{question}}</p><span class="role">answered as role: {{role}}</span>
{{doubt}}
<div class="answer">{{answer}}</div>
{{checks}}
<div id="trail"><p class="meta">Click a number to see where it came from.</p></div>
</main>
<script>
const data = {{data}};
const trail = document.getElementById("trail");
function esc(s) {
  const d = document.createElement("div"); d.textContent = s ?? ""; return d.innerHTML;
}
function show(i) {
  document.querySelectorAll(".num").forEach(b => b.classList.toggle("on", b.dataset.i == i));
  const n = data.numbers[i];
  let out = `<p class="meta">${esc(n.text)}: ${n.kind}, ${n.field_ids.length} field(s)</p>`;
  const d = data.doubts[i];
  if (d) {
    const fmt = v => v.toLocaleString();
    const range = d.kind == "other" ? "not worked out for a derived number"
      : d.low == null ? "unknown (read with low confidence)"
      : d.low == d.high ? "no other reading" : `${fmt(d.low)} to ${fmt(d.high)}`;
    out += `<p class="doubt">${Math.round(100 * d.share)}% rests on unchecked data.
      Could be: ${esc(range)}. ${esc(d.reasons.join("; "))}</p>`;
  }
  for (const id of n.field_ids) {
    const f = data.fields[id];
    if (!f) { out += `<div class="field">Field ${id}: not in the paper trail</div>`; continue; }
    const p = data.pages[`${f.document_id}:${f.page}`];
    out += `<div class="field"><div class="meta">${esc(f.file)}, page ${f.page ?? "?"} ·
      printed "${esc(f.source_text)}" · read as ${esc(f.value)} · confidence ${f.confidence ?? "?"}
      · ${esc(f.table)}.${esc(f.column)}</div>`;
    if (p && f.x0 != null) {
      const s = (v, total) => (100 * v / total).toFixed(3) + "%";
      out += `<div class="page"><img alt="page" src="${p.src}"><div class="box" style="
        left:${s(f.x0, p.w)}; top:${s(f.y0, p.h)}; width:${s(f.x1 - f.x0, p.w)};
        height:${s(f.y1 - f.y0, p.h)}"></div></div>`;
    }
    out += "</div>";
  }
  trail.innerHTML = out;
  trail.querySelector(".box")?.scrollIntoView({ block: "center", behavior: "smooth" });
}
document.querySelectorAll(".num")
  .forEach(b => b.addEventListener("click", () => show(b.dataset.i)));
</script></body></html>
"""
