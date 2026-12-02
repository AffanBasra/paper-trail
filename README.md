# paper-trail

A finance agent for Pakistani distributors. It reads supplier invoices, matches them against
purchase orders and goods receipts, and answers questions where every number links back to the
exact spot in the source PDF.

Work in progress. See [PLAN.md](PLAN.md) for the plan.

## Run locally

Needs [uv](https://docs.astral.sh/uv/) and Docker.

```bash
cp .env.example .env          # then set a password
uv sync
docker compose up -d          # local Postgres 16
uv run pytest
uv run ruff check . && uv run ruff format --check .
```
