# paper-trail: context and work plan (v2)

Updated Dec 2, 2026. For Affan to hand to Claude Code. Claude Code must read CLAUDE.md first.

## One-line pitch

A finance agent for Pakistani distributors: it reads supplier invoices, matches them against purchase orders and goods receipts, and answers questions where **every number links back to the exact spot in the source PDF** and the agent **says when it is unsure**.

## Why this, and what is new

Invoice extraction + a SQL chatbot already exists many times on GitHub, LinkedIn and YouTube (and as paid "three-way match" products). So the basic pipeline is NOT the selling point. These five things are, built in this order:

1. **Number-level paper trail.** Click any number in an answer and see the exact box on the exact page of the source PDF, highlighted. Chain: answer -> SQL -> row -> field -> document, page, box.
2. **Answers that admit doubt.** Extraction confidence and review status flow into answers. Example: "Rs 4.12M, but 3 invoices behind this are still in review, so the real number is between Rs 3.98M and Rs 4.19M."
3. **Error-spread evals.** Measure how often extraction mistakes turn into wrong business answers, not just each part on its own.
4. **Customer #2 onboarding.** Onboard a second, different company (a small US distributor) and measure how much changed. Proves a repeatable pattern, which FDE job posts ask for.
5. **Evals that block bad PRs.** CI runs a small eval on every PR and fails it if accuracy drops. Plus an alert when a new invoice layout makes accuracy fall.

**Pakistan focus** makes it stand out and is real: FBR made electronic sales tax invoices mandatory for all sales tax registered businesses in 2025, so supplier invoices now come in two kinds (new FBR e-invoices and older manual sales tax invoices). Real mess, real rules.

## Scope (read this before adding anything)

In scope:
- Pakistani invoices **in English only**. Urdu or mixed Urdu-English is OUT for now.
- Documents: supplier sales tax invoices, purchase orders (POs), goods receipt notes (GRNs).
- One main job: **three-way match** (invoice vs PO vs GRN) + tax rule checks, and questions about the result.
- Synthetic data only.

Out of scope (do not build unless Affan asks):
- Urdu, OCR tuning beyond one standard tool, handwriting.
- Real FBR API integration or real QR verification. We only check format.
- Payments, ERP write-back, email intake, multi-currency beyond PKR and USD.
- A fancy UI. Plain and working beats pretty.
- Any framework or service not listed in CLAUDE.md.

## The customers

**Customer #1: Ravi Distribution (Pvt) Ltd, Lahore** (fictional). Buys from ~40 suppliers. Finance team gets hundreds of supplier invoices a month as PDFs and scans, in many layouts. They type them in by hand, miss overcharges, and pay invoices that were never fully delivered.

**Customer #2: Harbor Supply Co., Ohio, USA** (fictional, phase 7 only). Different schema, US-style invoices, no Pakistani tax rules. Used to prove the pattern carries over.

## Pakistani invoice details to model

Two invoice kinds, mixed together:

**A. FBR electronic sales tax invoice (newer).** Includes (per Sales Tax Rules 2006, Chapter XIV, as amended by SRO 69(I)/2025):
- FBR invoice number, format `XXXXXX-DDMMYYHHMMSS-0001`, plus a QR code
- Seller and buyer name, NTN, STRN
- Item description, HS code, unit, quantity
- Value excluding tax, sales tax rate, sales tax amount
- Further tax, extra tax, sales tax withheld at source, FED in sales tax mode, discount (when they apply)
- Invoice reference number

**B. Manual / older sales tax invoice.** Serial number, date, seller name and address, NTN and/or STRN, buyer details, items, value excl. tax, tax, total. Layouts vary a lot.

Rules to check (keep all rates and formats in one config file with source and date; Claude Code must confirm current rates before using them, never hardcode from memory):
- STRN format (13 digits) and NTN format.
- **If a supplier has no STRN on the invoice, it must not charge sales tax** (FBR rule). Flag if it does.
- An NTN alone does not replace an STRN.
- FBR invoice number matches the format and its date part matches the invoice date.
- Line math: qty x price = value; value + taxes - discount = total.
- Three-way match: invoice qty <= GRN qty received; invoice price within tolerance of PO price; PO exists and is open; no duplicate invoice.

## Architecture

```
PDFs -> S3 -> extraction worker
             1. text + word boxes (pdfplumber; OCR words for scans)
             2. Claude extracts fields as pydantic schema, each field with:
                value, confidence, the exact text it came from
             3. locate that text in the word boxes -> page + box per field
             4. rule checks + three-way match
             5. confident -> load (staging -> core); else -> review queue

Question -> analyst agent (Claude Agent SDK) -> safe-warehouse-mcp (read-only)
         -> answer + SQL + field IDs -> viewer highlights each source box
         -> doubt range from confidence + review status

Every run -> trace table (input, output, model, tokens, cost, latency, error)
```

Key table for the paper trail: `field_provenance(field_id, document_id, page, x0, y0, x1, y1, source_text, extracted_value, confidence, target_table, target_row_id, target_column)`.

## Repo decision

New repo `paper-trail`. Keep `safe-warehouse-mcp` separate and use it as a dependency. MCP changes go as separate PRs on that repo.

## Phases

Each phase = one or more small PRs. Affan reviews and merges. Claude Code never merges.

Pace assumed: ~6 to 8 hrs/week next to DEA study. **Cut line:** phases 0 to 6 are the must-have (about 9 to 10 weeks). Phases 7 and 8 are stretch. Phases 9 and 10 still happen, even if 7 and 8 are skipped.

### Phase 0: repo setup
- Skeleton: `src/paper_trail/`, `tests/`, `evals/`, `docs/`, `data/`, `config/`.
- uv, ruff, pytest, docker-compose Postgres 16, `.env.example`, GitHub Actions (lint + tests).
- Copy in CLAUDE.md and `.claude/settings.json`.
- **Done when:** fresh clone passes `uv run pytest`, CI green on first PR.

### Phase 1: Pakistani synthetic data
- Warehouse schema: suppliers, products, purchase_orders, po_lines, grns, grn_lines, invoices, invoice_lines, `staging_*`, `documents`, `field_provenance`, `review_queue`.
- Seed with mess: same supplier spelled 3 ways ("Al-Noor Traders", "Al Noor Trading Co.", "ALNOOR TRADERS"), missing STRNs, PO numbers typed differently, partial deliveries.
- PDF generator in English: at least 3 FBR e-invoice layouts + 3 manual layouts, plus PO and GRN templates. "Scanned" versions with noise and slight rotation.
- Planted problems with labels: overcharge vs PO, billed more than received, duplicate invoice, tax charged without STRN, bad FBR number, wrong totals.
- **Ground truth for every field includes its page and box** (we draw the PDF, so we know where every value is).
- **Done when:** one command makes 200 documents + ground truth + seeded DB, same seed gives same output.

### Phase 2: extraction, checks, three-way match
- Pydantic schemas for invoice, PO, GRN.
- Extraction returns value + confidence + source text per field; locate source text in word boxes; write `field_provenance`.
- All rules above as plain functions with unit tests.
- Routing to load or review queue with a reason. Idempotent load.
- **Done when:** each rule has tests, and 20 documents run end to end locally.

### Phase 3: extraction evals
- `evals/extraction/`: field accuracy vs ground truth, **box accuracy** (does the found box overlap the true box), and planted-problem catch rate.
- Break down by layout, FBR vs manual, clean vs scanned. Report cost and time per document.
- Baseline, then at least 2 fixes, each with before/after in `evals/extraction/RESULTS.md`.
- **Done when:** RESULTS.md has baseline, each change, final numbers, and what did not work.

### Phase 4: analyst agent + paper trail (novelty 1)
- Agent via Claude Agent SDK, connected to safe-warehouse-mcp only.
- Every number in an answer carries its field IDs. Simple viewer page: click a number, see the PDF page with the box highlighted.
- Roles: `finance` (everything) and `procurement` (no payment or tax liability data). Enforce in the DB role or MCP layer, not the prompt.
- Agent asks back when a question is unclear.
- **Done when:** 10 hand-picked questions work, and every number in them opens the right box.

### Phase 5: answers that admit doubt (novelty 2)
- For each answer, compute how much rests on low-confidence or in-review data, and give a range.
- Rule: if more than a set share of the answer depends on unsure data, the agent says so first.
- **Done when:** tests show the range is correct on planted cases, and the agent states doubt when it should.

### Phase 6: agent evals + error-spread evals (novelty 3)
- `evals/agent/cases.jsonl`: 50+ questions. Lookups, three-way match questions ("Which suppliers billed more than we received last month?"), tax questions ("Which invoices charged tax without an STRN?"), unclear questions (expected: ask back), role-blocked questions (expected: refuse).
- Score numbers with tolerance; LLM judge only where needed, checked against 10 hand-graded cases.
- **Error-spread test:** inject known extraction errors at set rates (1%, 5%, 10%), re-run the agent eval, chart how answer accuracy drops and whether the doubt ranges caught it.
- **Done when:** one command runs it, RESULTS.md has 2+ recorded improvements and the error-spread chart.

--- cut line: must-have above, stretch below ---

### Phase 7 (stretch): customer #2 onboarding (novelty 4)
- Harbor Supply Co.: different column names, US invoice layouts, no PK tax rules.
- Goal: onboard with config + a schema mapping file, not code edits. Log time taken and lines changed.
- **Done when:** customer #2 runs through extraction, match and agent evals, and `docs/onboarding-customer-2.md` records what had to change.

### Phase 8 (stretch): eval gate + layout alert (novelty 5)
- CI runs a small fixed eval sample (cheap, cached where possible) and fails the PR if accuracy drops more than a set amount.
- Alert when the review-queue rate for one supplier jumps (sign of a new layout).
- **Done when:** a PR that breaks the prompt fails CI, and a planted new layout triggers the alert.

### Phase 9: UI, AWS deploy, monitoring, real users
- Claude Code plugin (`.claude-plugin/`): Claude is the analyst, reading the warehouse through safe-warehouse-mcp and checking every answer with paper-trail's MCP server (`check_answer`, `open_paper_trail`) and the `answer-with-citations` skill. The repo is its own marketplace; submit to the Anthropic plugin directory once it is stable.
- Plain web page: upload PDF, review queue (fix a field, approve), ask the agent, paper-trail viewer.
- AWS: S3 upload triggers extraction, Postgres (RDS or cheap host), app on one small container host. Choice + monthly cost in an ADR. Budget alert first.
- Trace table + one view: failures, cost per day, slowest runs, top review reasons.
- Get 3 to 5 outside people to use it (for example someone who works in accounts at a Pakistani business).
- **Done when:** public URL works and 3+ outside people used it.

### Phase 10: write-ups (do not skip)
- `docs/discovery.md`: Ravi Distribution's problem, users, success measures.
- `docs/adr/`: at least 2 decision records, 3 options each.
- `docs/postmortem.md`: one real failure from testing.
- `docs/case-study.md`: 1 to 2 pages with eval numbers, the error-spread chart, what broke, what is next.
- README: 30-second pitch, architecture picture, the 5 novelty points with proof, demo GIF, how to run.
- **Done when:** a recruiter understands it from the README in 2 minutes.

## First prompt for Claude Code

> Read CLAUDE.md and PLAN.md fully. Then do Phase 0 only. Before writing code, list your assumptions and a short plan with a check for each step, and wait for my OK. When done, push a branch and open a PR. Do not merge.

## Things Affan does himself

- Create the empty `paper-trail` repo.
- Branch protection on `main` (require PR, block force push).
- Optional: `/plugin marketplace add forrestchang/andrej-karpathy-skills` then `/plugin install andrej-karpathy-skills@karpathy-skills`.
- AWS Budgets alert before phase 9.
- Read every PR before merging; ask Claude Code to explain anything unclear.
- Ask a contact in accounts to look at a few generated invoices early (phase 1) and say if they look real.

## Sources

- FBR e-invoice required fields: Sales Tax Rules 2006, Chapter XIV (SRO 69(I)/2025): https://download1.fbr.gov.pk/Docs/2025571554338577ChapterXIV.pdf
- STRN rule (no STRN, no sales tax): https://fbr.gov.pk/pr/fbr-appeals-the-people-to-file-complaints-aga/132126/2019
- E-invoicing mandatory for all registered persons: https://www.dawn.com/news/1928180/fbr-makes-e-invoicing-mandatory-from-aug-1
- Anthropic FDE posting (repeatable deployment patterns, MCP, evals): https://www.anthropic.com/careers/jobs/4985877008
- Existing similar projects checked: github.com/darinvi/fibank_task, github.com/mj-deving/invoice-parse-agent, github.com/harshman7/insight-agent-idp
