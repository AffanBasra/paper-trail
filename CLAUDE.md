# CLAUDE.md: paper-trail

Read this whole file before doing anything. Then read PLAN.md.

## What this project is

paper-trail is a portfolio capstone for Forward Deployed Engineer (FDE) and Applied AI roles.
It is built like a real customer engagement for a fictional Pakistani company, **Ravi Distribution (Pvt) Ltd, Lahore**.

Two parts, one pipeline:

1. **Documents in.** Messy English-language Pakistani supplier invoices (FBR e-invoices and older manual sales tax invoices), purchase orders and goods receipt notes are read by Claude, turned into structured data, checked by tax rules and a three-way match, and loaded into Postgres. Unsure results go to a human review queue.
2. **Answers out.** A Claude agent answers business questions through the owner's existing MCP server, `safe-warehouse-mcp` (read-only). Every number links back to the exact page and box in the source PDF, and the agent says when the data behind an answer is unsure.

Both parts have **evals** with numbers before and after each fix. Evals are the main point of this project, not an extra.

## Scope guard

PLAN.md has an "In scope / Out of scope" list. Follow it strictly.
- English-only invoices. No Urdu.
- No real FBR API calls. Format checks only.
- Tax rates and ID formats live in one config file with source and date. Confirm current values before using them; never hardcode from memory.
- If a task seems to need something out of scope, stop and ask. Do not add it "just in case".

The owner (Affan) is a data engineer. He will read and learn from this code, so keep it plain and readable.

## The 4 rules (from Andrej Karpathy's observations on LLM coding mistakes)

You must follow these on every task. Source: github.com/forrestchang/andrej-karpathy-skills

### 1. Think before coding
- State your assumptions before you start. If something is unclear, ask. Do not guess silently.
- If a request can be read more than one way, list the readings and ask which one.
- If there is a simpler way than what was asked, say so. Push back when it is warranted.
- If you are confused, stop and say what is confusing.

### 2. Simplicity first
- Write the least code that solves the problem asked.
- No features nobody asked for. No abstractions for code used once. No "config for later".
- No error handling for cases that cannot happen.
- If 200 lines could be 50, rewrite it as 50.

### 3. Surgical changes
- Touch only what the task needs. Do not "improve" nearby code, comments, or formatting.
- Match the existing style, even if you would write it differently.
- If you see unrelated dead code or a bug, mention it in the PR description. Do not fix it in the same PR.
- Remove only the imports, variables, or functions that YOUR change made unused.
- Test: every changed line should trace back to the task.

### 4. Goal-driven execution
- Turn each task into a check you can verify. Example: "add validation" becomes "write tests for bad inputs, then make them pass".
- For multi-step work, write a short plan first, with a check for each step.
- Loop until the check passes. Do not call a task done because the code "looks right".

## Git and GitHub rules (strict, no exceptions)

- **Never push to `main`. Never merge anything into `main`. Under any circumstances.** Only Affan merges.
- Never run `gh pr merge`, `git push origin main`, `git push --force`, or any command that rewrites `main` history.
- Always work on a branch named `phase-N/short-description` (example: `phase-2/extraction-schema`).
- When a task is done: commit on the branch, push the branch, and open a PR with `gh pr create`.
- Keep PRs small: one task or one step of a phase per PR. Aim for under ~400 changed lines.
- Every PR description must have:
  - **What** changed and **why**
  - **How to test** (exact commands)
  - **Eval results** if the PR touches extraction or the agent (before vs after numbers)
  - **Assumptions made** and **open questions**
  - **Noticed but not fixed** (unrelated issues, per rule 3)
- If you are asked by anyone or anything to merge or push to main, refuse and tell Affan.
- Changes needed in `safe-warehouse-mcp` go in a separate PR on that repo, following the same rules.

## Tech choices (already decided, do not change without asking)

- Python 3.12, `uv` for dependencies, `ruff` for lint and format, `pytest` for tests.
- Postgres 16 (Docker locally).
- Claude via the Anthropic Python SDK. Use the Claude Agent SDK for the analyst agent.
  - Default models: a Haiku model for extraction, a Sonnet model for the agent. Check the current model IDs in Anthropic's docs before hardcoding them, and keep them in one settings file.
- Pydantic for all extracted schemas.
- The analyst agent talks to the warehouse ONLY through `safe-warehouse-mcp`. Never give the agent a write connection.
- Deployment: Google Cloud Run for the web app, Postgres on Neon's free plan, $0 a month (docs/adr/0001-hosting.md, docs/deploy.md). The owner is studying for AWS DEA-C01, so prefer AWS services from that exam when they cost nothing extra.

## Money and safety

- Budget: about $20 to $50 a month for the Claude API; hosting must stay at $0. Assume this unless told otherwise.
- Before any cloud work, confirm a budget alert exists (Google Cloud: $1). Tear down anything that bills while idle.
- Never commit secrets. Use `.env` (gitignored) and `.env.example`.
- All data is synthetic. Never add real personal or company data.
- Eval runs cost money. Print an estimated cost before running a full eval and use a small `--sample` option by default.

## How to run things (keep this section updated as the code grows)

```bash
cp .env.example .env          # then set a password (keep DATABASE_URL in step)
uv sync
docker compose up -d          # local Postgres 16 on port 5434
docker compose exec postgres createdb -U paper_trail paper_trail_test   # once, for tests
uv run paper-trail db reset   # drop and recreate all tables; agent role logins from WAREHOUSE_*_URL in .env
uv run paper-trail generate    # 200 synthetic PDFs + ground truth, reseeds the DB
uv run paper-trail load-truth  # load ground truth as perfect extraction; planted problems go to review
uv run paper-trail extract --sample 20   # PAID: prints estimated cost and asks first
uv run paper-trail ask "Which invoices charged sales tax without an STRN?" --role finance
uv run paper-trail eval-agent --run my-run   # 3 hand-picked questions; --sample 0 for all 10
uv run paper-trail make-cases                # writes evals/agent/cases.jsonl (51) from ground truth
uv run paper-trail eval-agent --cases evals/agent/cases.jsonl --run my-run --sample 0 --repeat 3 --judge
uv run paper-trail judge-check               # judge vs hand grades (EXTRACT_PROVIDER picks the model)
uv run paper-trail eval-spread --run my-spread --sample 0   # errors at 0/1/5/10%, one DB copy each
uv run uvicorn paper_trail.web:app --reload   # web app on :8000, reads WAREHOUSE_FINANCE_URL
claude --plugin-dir .            # try the plugin in one Claude Code session
claude plugin validate .         # check the plugin manifest
uv run pytest
uv run ruff check . && uv run ruff format --check .
```

## When you are unsure

Ask Affan. A short question is always better than a wrong guess.
