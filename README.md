# paper-trail

A finance agent for Pakistani distributors. It reads supplier invoices, matches them against
purchase orders and goods receipts, and answers questions where every number links back to the
exact spot in the source PDF.

Work in progress. See [PLAN.md](PLAN.md) for the plan.

## Run locally

Needs [uv](https://docs.astral.sh/uv/) and Docker.

```bash
cp .env.example .env          # then set a password (keep DATABASE_URL in step)
uv sync
docker compose up -d          # local Postgres 16 on port 5434
docker compose exec postgres createdb -U paper_trail paper_trail_test   # once, for tests
uv run paper-trail db reset   # drop and recreate all tables; agent role logins from WAREHOUSE_*_URL in .env
uv run paper-trail generate    # 200 synthetic PDFs + ground truth, reseeds the DB
uv run paper-trail load-truth  # load ground truth as perfect extraction (for testing)
uv run paper-trail extract --sample 20   # PAID: prints estimated cost and asks first
uv run paper-trail ask "Which invoices charged sales tax without an STRN?" --role finance
uv run paper-trail eval-agent --run my-run   # 3 hand-picked questions; --sample 0 for all 10
uv run pytest
uv run ruff check . && uv run ruff format --check .
```

## Use it from Claude Code (plugin)

The plugin makes Claude the analyst. It reads the warehouse through
[safe-warehouse-mcp](https://github.com/AffanBasra/safe-warehouse-mcp) as the read-only
finance role, checks every answer with paper-trail before showing it, and writes the page
where each number opens its PDF box. Set up the database first (Run locally, up to
`load-truth`), then in Claude Code:

```
/plugin install paper-trail --marketplace AffanBasra/paper-trail
```

It asks for the finance role's database URL and the paper-trail folder the PDFs were made
in. Then ask, for example: "Which invoices charged sales tax without an STRN?"
