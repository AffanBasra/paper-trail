# Extraction eval results

How well a model reads Ravi's documents, measured against ground truth. Each change
gets a before/after row here. Numbers come from `paper-trail eval-extraction`.

**Metrics**
- **Field accuracy**: share of ground-truth values the model read correctly (case and spacing ignored).
- **Box accuracy**: of the correct values, share whose located box overlaps the true box (IoU > 0.5).
- **Invented**: values the model returned that are not on the document.
- **Caught**: planted problems that ended up flagged (tax rules + three-way match).
- **False alarms**: clean invoices flagged by a rule or the match.

**Run it**
```bash
uv run paper-trail eval-extraction --model truth --run selfcheck --sample 0   # free
uv run paper-trail eval-extraction --run baseline-haiku --sample 20           # paid, asks first
```
Answers are saved per document under `evals/extraction/runs/<run>/`, so re-scoring is free
and an interrupted run resumes where it stopped. Real documents: put PDFs and hand-written
labels in `data/real/` (gitignored) and pass `--folder data/real`.

## 0. Harness self-check (free)

A stand-in "model" answers from ground truth. Anything below 100% here is the eval's or the
box locator's fault, not the model's. Seed 42, all 200 documents, 2026-12-03.

| Group | Docs | Errors | Field accuracy % | Box accuracy % | Invented | $/doc | s/doc |
|---|---|---|---|---|---|---|---|
| all | 200 | 0 | 100.0 | 98.6 | 0 | 0.0 | 0.0 |
| clean | 151 | 0 | 100.0 | 99.4 | 0 | 0.0 | 0.0 |
| kind:fbr | 30 | 0 | 100.0 | 98.2 | 0 | 0.0 | 0.0 |
| kind:manual | 42 | 0 | 100.0 | 99.6 | 0 | 0.0 | 0.0 |
| layout:fbr_a | 13 | 0 | 100.0 | 98.4 | 0 | 0.0 | 0.0 |
| layout:fbr_b | 2 | 0 | 100.0 | 100.0 | 0 | 0.0 | 0.0 |
| layout:fbr_c | 15 | 0 | 100.0 | 97.9 | 0 | 0.0 | 0.0 |
| layout:grn | 64 | 0 | 100.0 | 97.2 | 0 | 0.0 | 0.0 |
| layout:manual_a | 7 | 0 | 100.0 | 98.4 | 0 | 0.0 | 0.0 |
| layout:manual_b | 5 | 0 | 100.0 | 99.4 | 0 | 0.0 | 0.0 |
| layout:manual_c | 30 | 0 | 100.0 | 100.0 | 0 | 0.0 | 0.0 |
| layout:po | 64 | 0 | 100.0 | 98.9 | 0 | 0.0 | 0.0 |
| scanned | 49 | 0 | 100.0 | 96.8 | 0 | 0.0 | 0.0 |

| Planted problem | Caught |
|---|---|
| bad_fbr_number | 5/5 |
| billed_more_than_received | 6/6 |
| duplicate_invoice | 8/8 |
| overcharge | 6/6 |
| tax_without_strn | 6/6 |
| wrong_total | 6/6 |

False alarms: 0/37 clean invoices flagged by a rule or the match

Box accuracy is below 100% because the locator works from page text alone. Most misses
are on scans, where OCR splits or merges words differently from the printed field.

## 1. Baseline: claude-haiku-5-5

_Pending: Affan runs `uv run paper-trail eval-extraction --run baseline-haiku --sample 20`
(about $0.02) and pastes the table here._
