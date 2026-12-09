# The web app, for Cloud Run (or any container host). Build from the repo root after
# `uv run paper-trail generate`, so the synthetic PDFs in data/generated go into the image:
# the database stores each document's path relative to this folder.

# Build stage: git is needed only to fetch safe-warehouse-mcp, so it stays here.
FROM python:3.12-slim AS build
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
# Dependencies first, so a code change does not reinstall them.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev

FROM python:3.12-slim
WORKDIR /app
COPY --from=build /app /app
COPY config ./config
COPY data/generated/seed_42 ./data/generated/seed_42
# Cloud Run sends traffic to $PORT (8080 by default).
ENV PORT=8080 PATH="/app/.venv/bin:$PATH"
CMD ["sh", "-c", "exec uvicorn paper_trail.web:app --host 0.0.0.0 --port $PORT --proxy-headers"]
