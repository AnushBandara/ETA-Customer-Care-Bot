# Debian trixie ships postgresql-client 17, the same major version as the server.
FROM python:3.12-slim-trixie

COPY --from=ghcr.io/astral-sh/uv:0.11.21 /uv /usr/local/bin/uv

RUN apt-get update \
    && apt-get install -y --no-install-recommends postgresql-client age \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONPATH=/app \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app

COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev --no-install-project

COPY app ./app
COPY alembic.ini ./
COPY migrations ./migrations
# First messages and sensitive terms (plan B2), and the Page wording map for evaluation (S17).
COPY seed ./seed
COPY eval/page_keys.yaml eval/also_right.yaml ./eval/

RUN useradd --system --uid 1000 --no-create-home app
USER app
