# The web app, for any container host (Render, Cloud Run). The 200 synthetic PDFs are not in
# git, so the build makes them: seed 42 gives the same files as `paper-trail generate`, and the
# database stores each document's path relative to data/generated.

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
COPY config ./config
RUN .venv/bin/paper-trail generate --seed 42 --no-db

FROM python:3.12-slim
WORKDIR /app
COPY --from=build /app /app
# Cloud Run sends traffic to $PORT (8080 by default).
ENV PORT=8080 PATH="/app/.venv/bin:$PATH"
CMD ["sh", "-c", "exec uvicorn paper_trail.web:app --host 0.0.0.0 --port $PORT --proxy-headers"]
