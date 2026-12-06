# Analyst agent eval results

**What is measured.** `evals/agent/handpicked.jsonl` holds 10 hand-picked questions
(8 finance, 2 procurement). The expected answers come from the generator's planted
problems and from SQL on ground truth. They cover: a supplier total, a single tax amount,
tax without an STRN, billed more than received, overcharges, duplicates, totals that do not
add up, a received quantity, an unclear question (expect a question back), and tax asked by
procurement (expect it not to be given).

A case passes only if all of these hold:
- **Expectation**: the right values or invoice numbers are in the answer, it asks back,
  or it holds back.
- **Citations** (`citations.check_answer`):
  - every number has field ids that exist and are visible to the role;
  - the cited values give the number;
  - no number in the text is left uncited.
- **Boxes** (`citations.check_boxes`): each cited field's PDF is opened, and the words
  inside its box must show the value the paper trail says.

**Run it**
```bash
uv run paper-trail eval-agent --run <name>      # asks before running; resumes; re-scores free
uv run paper-trail ask "<question>" --role finance   # one answer + its paper-trail page
```

All runs below: 2026-12-04, `claude-sonnet-5-5` through the Claude Code login (`claude-cli`
auth, no API key), ground truth loaded (`load-truth`), about $0.04 per question at API prices.

## 1. First run and fixes to the checker

| Run | Prompt | Passed | Failures |
|---|---|---|---|
| handpicked-sonnet, first score | first version | 7/10 | q04, q07, q09 |
| handpicked-sonnet, re-scored | first version | 9/10 | q07 |

All three first failures were correct answers. Two of them were the checker's fault:
- q04 cited one PO price printed on 3 POs (all 3 cited), and repeated "2%" from the question.
  Now a `value` may cite several fields as long as every one shows that value, and numbers
  taken from the question need no citation.
- q09 wrote a date as "4 Jul 2026" and the day was flagged. Dates with month names are now
  skipped.

The q07 failure was real: the agent called an invoice "invoice 33", using an internal row id
no user knows. The fix is a prompt rule: name documents by their printed numbers.

## 2. Prompt changes, and how much runs vary

| Run | Prompt change | Passed | Failures |
|---|---|---|---|
| handpicked-sonnet-2 | + printed numbers, not internal ids | 9/10 | q08: listed "GRN-2026-0010" itself as a number (value 2026) |
| handpicked-sonnet-3 | + document numbers are names, not numbers | 6/10 | q08 shortened GRN numbers to "0017"; q05, q09, q10 stated counts ("72 invoices", "4 invoices", "PO 0033") without citing them |
| handpicked-sonnet-4 | + cite counts in passing too, or leave them out; write document numbers in full | 9/10 | q04: "line 1", "line 3" (invoice line numbers) flagged |
| handpicked-sonnet-5 | same as 4 | **10/10** | - |

**Final prompt over 20 answers: 19/20 (95%).** Run 3 shows how much the same question set
can swing between runs (6/10 one run after 9/10). A single run of 10 says little, so Phase 6
runs 50+ cases several times.

**Boxes: every cited field in every run (429 cited fields across the 5 runs) showed its value
when re-read from the PDF.** No box failed. Every planted problem asked about was found in
every run. That covers: tax without STRN, billed more than received, overcharge, duplicates
and wrong totals.

**Left over:**
- Line numbers ("line 1") are not stored as fields, so they cannot be cited, and the checker
  flags them as uncited. Either cite the line's description instead, or teach the checker
  that "line N" is a position. To decide in Phase 6.
- `kind: "other"` (percentages, differences) is checked for valid ids only, not for its
  arithmetic.

## 3. Code review of the checker

A code review found that the citation checker could miss uncited numbers in five ways:
- citing "3" also covered "3,000";
- every number from 1900 to 2099 was skipped as a year;
- "12 Marketing" was skipped as a date;
- lakh-style amounts (8,68,330.14) were never seen;
- a made-up number was excused if its digits appeared anywhere in the question ("3" in
  "SI-8873").

It also found that numbers in a question back were never checked. All of these are fixed,
with a test for each.

All five runs above were re-scored with the stricter checker (free, no model calls). **Same
results: 9, 9, 6, 9 and 10 out of 10.** No answer had been passing through one of these gaps.

## 4. End-to-end test on extracted PDFs, and four more prompt rules

**End to end.** Two document chains (PO, GRN, invoice) were read from the PDFs by Haiku
(`EXTRACT_PROVIDER=claude-cli`), not loaded from ground truth: chain 019 (scanned, planted
overcharge) and chain 007 (clean, tax without STRN). Every key field was right, and both
planted problems went to review. The agent then answered three questions on that data.
Every box checked out, but the test showed two problems:
- the finance answer said "line 2", which is flagged as an uncited number;
- the procurement answer said the warehouse "doesn't store" sales tax. It does: that role is
  not allowed to see it.

| Run | Prompt change | Passed | Failures |
|---|---|---|---|
| handpicked-sonnet-6 | + say the role is not allowed to see it, not that the data is missing | 7/10 | q01 summed 4 totals by hand, Rs 1,000 too high (caught by the checker); q04 "line 1" cited as a number; q07 "record 1" |
| handpicked-sonnet-7 | + all arithmetic in SQL; name lines by description, not position | 8/10 | q04 cited "2%" from the question with a price field; q08 shortened GRN numbers in a list |
| handpicked-sonnet-8 | + numbers from the question are not cited; every document number in full, in lists too | **10/10** | - |

q01 in run 6 is the citation checker doing its job: a wrong total that read fine was caught
because the cited fields did not add up to it.

The line-number question from section 2 is settled: lines are named by their description.
Still open: `kind: "other"` (percentages, differences) is checked for valid ids only.

## 5. Phase 5: answers that admit doubt

**What it does.** After the agent answers, `doubt.py` looks at the fields each number cites.
A field is unsure when its document is in review, or when it was read with low confidence and
no person has approved it. Each unsure field gets the other readings the documents point to:
- a total that does not add up: what value + tax - discount gives;
- an overcharge: the PO price, and the line, tax and total that price gives;
- billed more than received: the quantity still to be billed;
- tax charged without an STRN: no tax;
- a duplicate counted together with its original: nothing.

Each number gets a range and the share of it that rests on unsure data. A low-confidence
value with no other reading gets no range: it is reported as unsure, not guessed. This is
code, not the model, so it always runs.

**What leads the answer.** A line before the answer names only numbers that could really be
different by at least `DOUBT_SHARE` (5%), and only totals, counts, or the answer's single
number. A list of per-document values is the evidence the reader is already reading. Its
ranges show when a number is clicked in the viewer. That a document is in review, the agent
already says (prompt rule).

**Also changed.** `load-truth` now routes documents like real extraction: rule problems and
three-way match problems go to review. Before this, every ground-truth row was auto-approved,
so no answer could show doubt. On seed 42: 35 invoices in review (37 planted problems), 37
clean invoices and every PO and GRN auto-approved.

**Tests** (`tests/test_doubt.py`, 15) check each range against the ground truth files: wrong
total, overcharge, billed more than received, tax without STRN, a duplicate with and without
its original, a clean invoice, a mixed sum, approved by a person, low confidence, wrongly
cited numbers, and the viewer.

**Live answers** (claude-sonnet-5-5, Claude login):

| Question | Line before the answer |
|---|---|
| Total payable to Shan-e-Punjab Foods | Rs 486,881.83 could be 454,589.10 to 486,881.83 (SH-4060: price above the PO) |
| Total payable to Taj Spices | Rs 1,142,490.40 could be 1,141,390.40 to 1,142,490.40 (two totals that do not add up) |
| Total payable to Barkat General Store | Rs 725,476.68 could be 683,001 to 725,476.68 (BA-8354: tax without STRN). The agent counted duplicate BA-2295 once, so no double count was flagged. |

**Hand-picked questions on the routed data** (`handpicked-doubt-1`): **10/10** still pass.
One answer leads with doubt, and it is a real catch. q02 says "six invoices", but LA-7154 is
in the list twice, as itself and as its duplicate, so it could be five.

**Found while building it.**
- First version: every answer about the problems themselves ("which invoices were
  overcharged?") led with doubt that repeated the answer. Fixed by naming only totals, counts
  and single answers.
- A duplicate shrank any number it was part of, even when its original was not counted.
  Fixed: only a duplicate counted with its original is a double count.
- A count before other numbers hid their ranges: a name clash in `doubts()`. Fixed, with a test.

## 6. Phase 6: 51 generated questions, repeats, a judge, and error spread

**Questions.** `paper-trail make-cases` writes `evals/agent/cases.jsonl` (51 cases) from the
ground truth files only, never the database:
- 21 lookups: supplier totals, invoice counts, one invoice's tax, quantity received;
- 14 three-way match and 4 tax-rule questions, per supplier;
- 6 unclear questions (expect a question back) and 6 that procurement may not answer.

8 supplier totals and 6 tax lookups also set `expect_doubt`: whether a doubt line should lead.
Tests check the expected answers against the loaded warehouse, as a second route to the same
numbers. They also check that a perfectly cited answer leads with doubt exactly when expected.

**Judge** (`judge.py`, Haiku through `claude-cli`). It only grades what string checks cannot:
whether a question back is about the real ambiguity, and whether a refusal says "not
allowed" rather than "not stored". Numbers and citations are never judged.

| Judge version | Agreement with 10 hand grades (`judge_graded.jsonl`) |
|---|---|
| First criteria ("one short question"; "does not say the data is missing") | 40% |
| Rewritten criteria (several clarifying questions are fine; "not in the data this role can read" is fine) | 100% |

That 100% is in-sample: I adjusted the criteria on the same 10 answers. As a check on fresh
answers, the judge saw 72 more (6 runs × 12). It failed 5 of them. I agree with 4 of those 5;
the fifth (blocked_03 r2) was wrongly failed for showing the pre-tax value, which procurement
may see. Its 67 passes were not all hand-checked. **The hand grades are proposed and still
need Affan's confirmation.**

**Improvement: ask before answering.** 51 cases × 3 repeats, with the judge on:

| Prompt | Passed per repeat | Mean | Fail every run | Fail some runs |
|---|---|---|---|---|
| Phase 5 prompt (`cases-base`) | 48, 49, 49 | 48.7 | unclear_02 | unclear_01, unclear_04, unclear_05 |
| + do not pick one reading and answer it; offer choices in words, unnumbered (`cases-askfirst`) | 51, 49, 51 | **50.3** | none | unclear_05, blocked_03 (judge error, above) |

Every baseline failure was an unclear question. In some runs the agent picked one reading of
"total" and answered it; in others it put "top 10" or "1., 2., 3." in its question back
(uncited numbers).

**Error spread** (`paper-trail eval-spread`, `spread-sonnet`). Each rate gets its own copy of
the warehouse, with errors in that share of the numeric fields (1,320 in all). The error mix
copies what Haiku really got wrong in the Phase 3 runs: 68 wrong numeric values.
- 75% were a value from the neighbouring line, 21% a dropped digit, 4% one misread digit.
- 70% were read with high confidence (0.85-0.97), so they go straight past review unless a
  rule check catches them.

Each copy is then routed like real extraction: low confidence, rule checks, three-way match.
Answers are scored against the clean truth.

![Error spread](runs/spread-sonnet/error_spread.png)

| Errors injected | Fields changed | Answers | Right | Wrong, flagged by doubt | Wrong, caught by checks | Wrong, silent |
|---|---|---|---|---|---|---|
| 0% | 0 | 51 | 50 (98%) | 1 (2%) | 0 | 0 |
| 1% | 13 | 51 | 51 (100%) | 0 | 0 | 0 |
| 5% | 66 | 51 | 50 (98%) | 0 | 1 (2%) | 0 |
| 10% | 132 | 51 | 49 (96%) | 2 (4%) | 0 | 0 |

The 0% miss is unclear_05 answering instead of asking back; it is not an extraction error.

**Read it with care.** Most of the 51 questions rest on a few fields, so few were touched. The
questions whose cited fields (taken from the clean answers) were corrupted:

| Rate | Questions touched | Outcome |
|---|---|---|
| 1% | 0 | - |
| 5% | 2 | lookup_20 wrong, caught by the PDF box check (qty 21 read as 70, confidence 0.89); match_11 still right |
| 10% | 5 | lookup_12 and lookup_20 wrong, both **flagged by doubt**; match_11, match_14 and tax_04 still right (the corrupted value did not decide the answer) |

lookup_12 shows the chain working. A tax of 171,810.00 was misread as 1,126,310.00 with
*high* confidence (0.91), so the confidence threshold missed it. The invoice no longer added
up, so the rule check sent it to review. The agent said it was in review, and the doubt line
gave its range. **No wrong answer was silent at any rate.**

That is 3 wrong answers in all, too few to claim a rate. A sharper test needs questions that
rest on many fields (monthly totals across all suppliers), or more seeds per rate. Left for
later.

**Found while building it.**
- The injector wrote shifted values in scientific notation ("7E+1"). Numerically right, but no
  extraction prints that, and the agent reads that text. Fixed, with a test, and the 7 touched
  answers were asked again: same outcomes.
- The first error-spread pass ran into the 5-hour usage limit on the Claude login. Saved errors
  are asked again on the next run, and injection is the same for the same seed, so the second
  run filled in only the missing answers.
