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

## 1. Fix 1: source text without its label

**Problem.** In a first live run, about one in ten boxes was wrong although the value was right.
The model copied the printed label into `source_text` (`NTN: 4417823-6`, `Inv Serial # KH-4531`),
so the locator boxed label and value together: 2-3x too wide, IoU 0.25-0.41.

**Change.** One rule in the extraction prompt (`extract.SYSTEM`): source text is only the value,
never its label, with two examples. Nothing else changed.

**Measured** on the same 12 documents (4 full PO, GRN, invoice chains), claude-haiku-5-5
through the `claude-cli` provider, 2026-12-03. Match scoring off (database was down).

Before:

| Group | Docs | Errors | Field accuracy % | Box accuracy % | Invented | $/doc | s/doc |
|---|---|---|---|---|---|---|---|
| all | 12 | 0 | 86.4 | 90.6 | 3 | 0.00118 | 8.86 |
| clean | 10 | 0 | 96.3 | 87.7 | 0 | 0.00091 | 7.14 |
| scanned | 2 | 0 | 65.1 | 100.0 | 3 | 0.00257 | 17.47 |

After:

| Group | Docs | Errors | Field accuracy % | Box accuracy % | Invented | $/doc | s/doc |
|---|---|---|---|---|---|---|---|
| all | 12 | 0 | 85.9 | 100.0 | 3 | 0.00115 | 8.56 |
| clean | 10 | 0 | 95.6 | 100.0 | 0 | 0.00092 | 7.19 |
| scanned | 2 | 0 | 65.1 | 100.0 | 3 | 0.00229 | 15.43 |

**Result.** Box accuracy 90.6% to 100.0%: every bad box was this problem. Field accuracy is
unchanged (one value apart, within run-to-run noise), as expected.

**Seen but not fixed here** (next fixes, each measured on its own):
- Seller and buyer swapped on 2 of 4 invoices (one clean, one scanned): the supplier came
  back as Ravi Distribution, which is the buyer.
- On one scan, line item values shifted down by one row and a fifth line was invented.

## 2. Baseline: claude-haiku-5-5 (with Fix 1)

All 200 documents, seed 42, `claude-cli` provider, run by Affan on 2026-12-03. Fix 1 was
already in, so this is the starting point for every later fix.

| Group | Docs | Errors | Field accuracy % | Box accuracy % | Invented | $/doc | s/doc |
|---|---|---|---|---|---|---|---|
| all | 200 | 0 | 95.3 | 98.3 | 21 | 0.00113 | 9.05 |
| clean | 151 | 0 | 96.6 | 99.3 | 11 | 0.00109 | 8.67 |
| kind:fbr | 30 | 0 | 97.3 | 97.5 | 0 | 0.00171 | 11.38 |
| kind:manual | 42 | 0 | 90.9 | 99.0 | 21 | 0.00186 | 13.07 |
| layout:fbr_a | 13 | 0 | 99.2 | 98.4 | 0 | 0.00153 | 9.92 |
| layout:fbr_b | 2 | 0 | 95.2 | 100.0 | 0 | 0.00156 | 10.22 |
| layout:fbr_c | 15 | 0 | 96.0 | 96.5 | 0 | 0.00188 | 12.81 |
| layout:grn | 64 | 0 | 96.4 | 97.4 | 0 | 0.00064 | 7.27 |
| layout:manual_a | 7 | 0 | 91.0 | 99.4 | 7 | 0.0018 | 12.17 |
| layout:manual_b | 5 | 0 | 100.0 | 99.4 | 0 | 0.00172 | 11.14 |
| layout:manual_c | 30 | 0 | 88.9 | 98.8 | 14 | 0.0019 | 13.61 |
| layout:po | 64 | 0 | 98.3 | 98.9 | 0 | 0.00088 | 7.11 |
| scanned | 49 | 0 | 92.1 | 95.5 | 10 | 0.00128 | 10.24 |

| Planted problem | Caught |
|---|---|
| bad_fbr_number | 5/5 |
| billed_more_than_received | 6/6 |
| duplicate_invoice | 6/8 |
| overcharge | 6/6 |
| tax_without_strn | 1/6 |
| wrong_total | 6/6 |

False alarms: 5/37 clean invoices flagged by a rule or the match

**Where it goes wrong** (from the saved answers, re-scored for free):
- **Seller and buyer swapped on 27 of 72 invoices (37%).** The supplier comes back as Ravi
  Distribution, the buyer. This one error causes 4 of the 5 missed `tax_without_strn` (the
  buyer's STRN is read as the seller's, so an unregistered seller looks registered; that is
  also 11 of the 21 invented values), 1 missed duplicate and 1 false alarm.
- **Line items on scans**: rows shifted or invented on a few scans, giving most of the other
  false alarms (overcharge / billed more than received on lines that are fine).
- Descriptions and units split differently from the printed item (`Sugar` + `50kg Bag` for
  `Sugar 50kg` + `Bag`): about 40 values, harmless to matching so far.

## 3. Fix 2: keep side-by-side blocks apart in the page text

**Problem.** Seller and buyer were swapped on 27 of 72 invoices. The cause was our page text,
not the model: when the seller's block and the buyer's block sit side by side, the two
columns were joined into one line, e.g. `Buyer: Barkat General Store` where "Buyer:" is the
left column's label and "Barkat General Store" is the seller on the right. Real invoices put
seller and buyer side by side all the time.

**Change.** `pages.PdfWords.text()`: a wide gap between words on one line (> 15 points)
starts a new block, which is moved to the character column matching its position on the
page, so the two sides stay visibly apart. No prompt change.

**Measured** on all 200 documents against the baseline (section 2), same model and provider,
2026-12-03, three-way match scoring on.

| Run / group | Field accuracy % | Box accuracy % | Invented | Errors | s/doc |
|---|---|---|---|---|---|
| baseline, all | 95.3 | 98.3 | 21 | 0 | 9.05 |
| **fix 2**, all | 98.3 | 98.4 | 6 | 1 | 7.57 |
| baseline, clean | 96.6 | 99.3 | 11 | 0 | 8.67 |
| **fix 2**, clean | 100.0 | 99.4 | 2 | 0 | 7.27 |
| baseline, scanned | 92.1 | 95.5 | 10 | 0 | 10.24 |
| **fix 2**, scanned | 94.1 | 95.8 | 4 | 1 | 8.51 |
| baseline, kind:manual | 90.9 | 99.0 | 21 | 0 | 13.07 |
| **fix 2**, kind:manual | 97.8 | 99.2 | 6 | 0 | 10.63 |
| baseline, layout:manual_c | 88.9 | 98.8 | 14 | 0 | 13.61 |
| **fix 2**, layout:manual_c | 99.1 | 99.1 | 2 | 0 | 10.66 |

| Planted problem | Baseline | Fix 2 |
|---|---|---|
| bad_fbr_number | 5/5 | 5/5 |
| billed_more_than_received | 6/6 | 6/6 |
| duplicate_invoice | 6/8 | 8/8 |
| overcharge | 6/6 | 6/6 |
| tax_without_strn | 1/6 | 6/6 |
| wrong_total | 6/6 | 6/6 |

False alarms: baseline 5/37, fix 2 4/37 clean invoices.

**Result.** Seller/buyer swaps 27 to 0. Field accuracy 95.3% to 98.3%, clean PDFs 100%.
Every planted problem is now caught (37/37, was 30/37). Cost per document slightly down
(the model no longer has to untangle the merged lines).

**Left over:**
- 1 error: one `claude -p` call (grn_019) hung past the 10 minute timeout. Scored as all wrong.
- 4 false alarms: 2 scans with shifted line items (Fix 3), and 2 clean fbr_c invoices from
  the same supplier flagged `billed_more_than_received` (not yet looked at).

## 4. Fix 3: rebuild printed rows on scanned pages

**Problem.** On scans, line items were read into the wrong rows: one row's quantity and
prices reported against the next row's item, sometimes with an extra invented line. On
scanned GRNs this shifted received quantities, which made clean invoices look over-billed
(all 4 false alarms left after Fix 2). The cause was again our page text: RapidOCR returns
each table cell as its own text line, not in reading order, so a row's numbers came out
under the next row's description.

**Change.** `pages.into_rows()`: on OCR pages, words whose centres sit at the same height
(after undoing the page tilt) form one row, ordered left to right. Building this exposed a
second bug: **scan tilt was always measured as 0**, because OCR word boxes are always level.
Tilt now comes from OCR's text-line boxes, which follow the page (-1.5 to +1.5 degrees, as
generated). The box locator's row matching uses the same tilt, so it now works as intended.

Checked free first: box locating on all 49 scans with ground-truth text went 96.6% to 96.8%
(a first version without the tilt fix dropped to 92.8%, which is how the tilt bug was found).

**Measured** on all 200 documents against Fix 2 (section 3), same model and provider,
2026-12-03, three-way match scoring on.

| Run / group | Field accuracy % | Box accuracy % | Invented | Errors | s/doc |
|---|---|---|---|---|---|
| fix 2, all | 98.3 | 98.4 | 6 | 1 | 7.57 |
| **fix 3**, all | 99.5 | 99.0 | 4 | 0 | 7.16 |
| fix 2, clean | 100.0 | 99.4 | 2 | 0 | 7.27 |
| **fix 3**, clean | 100.0 | 99.4 | 0 | 0 | 6.88 |
| fix 2, scanned | 94.1 | 95.8 | 4 | 1 | 8.51 |
| **fix 3**, scanned | 98.2 | 98.0 | 4 | 0 | 8.03 |
| fix 2, layout:grn | 95.9 | 97.6 | 0 | 1 | 5.79 |
| **fix 3**, layout:grn | 98.5 | 97.6 | 0 | 0 | 5.19 |

Planted problems caught: 37/37 (unchanged). False alarms: fix 2 4/37, fix 3 2/37 clean invoices.

**Result.** Scanned documents 94.1% to 98.2% field accuracy; all documents 98.3% to 99.5%.
Scanned GRNs no longer shift quantities. False alarms halved.

**Left over:** both remaining false alarms are OCR misreads on blurry scans, not row order:
"Toothpaste 150g x 36" read as "To x sg s36", and a received quantity 99 read as 66. A higher
OCR resolution or sending the page image to the model are the next things to try.

## 5. Fix 4: stop OCR reading short numbers upside down

**Problem.** The two false alarms left after Fix 3 were OCR misreads on scans: a received
quantity printed as 99 came out as 66 (grn_062), and "Toothpaste 150g x 36" as "To x sg s36"
(inv_013). The scan itself is sharp (99 is plain to read), and a higher OCR resolution
fixed the toothpaste row but not the 99. The pattern gave it away: 99 → 66, 90 → 06
(grn_021), 64 → 49 (inv_dup_007) are the same digits turned 180°. RapidOCR runs a small
per-line direction check that flips text lines it thinks are upside down, and on short
crops like a two-digit quantity it guesses wrong.

**Change.** `pages.ocr_page` calls RapidOCR with `use_cls=False` (one line). Pages here are
upright scans tilted by a degree or two, never rotated 180°, so the check only did harm.

Checked free first: printed values found exactly in the OCR text of the 49 scans went from
98.30% to 98.67% (1038 to 1042 of 1056), and OCR got slightly faster. A new test reads
grn_062 and fails without the change.

**Measured** on all 200 documents against Fix 3 (section 4), same model and provider,
2026-12-03, three-way match scoring on. Only scans were re-extracted: clean PDFs never go
through OCR, so their page text is identical and their Fix 3 answers were reused.

| Run / group | Field accuracy % | Box accuracy % | Invented | Errors | s/doc |
|---|---|---|---|---|---|
| fix 3, all | 99.5 | 99.0 | 4 | 0 | 7.16 |
| **fix 4**, all | 99.6 | 99.0 | 0 | 0 | 7.20 |
| fix 3, scanned | 98.2 | 98.0 | 4 | 0 | 8.03 |
| **fix 4**, scanned | 98.6 | 98.1 | 0 | 0 | 8.18 |
| fix 3, layout:grn | 98.5 | 97.6 | 0 | 0 | 5.19 |
| **fix 4**, layout:grn | 98.8 | 97.6 | 0 | 0 | 5.24 |

Planted problems caught: 37/37 (unchanged). False alarms: fix 3 2/37, **fix 4 0/37**.

**Result.** No false alarms and no invented values on any of the 200 documents. Every number
(quantities, prices, totals, tax, IDs, dates) is now read correctly.

**Left over (15 values, none affect the checks):** 14 item descriptions on scans where OCR
reads the printed "x" in "50g x 24" as "×", or "1"/"I" as "l" ("lodised Salt", "lkg"); the
three-way match pairs lines by similarity, so these still match. And one clean invoice where
the model dropped the "PO" from "PO 2026/25"; the match finds the PO by its digits anyway.
