FROM python:3.12-slim AS base

COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app
COPY pyproject.toml ./

FROM base AS dev
RUN uv sync --no-install-project
COPY app ./app
COPY tests ./tests
CMD ["uv", "run", "--no-sync", "pytest", "-q"]

FROM base AS runtime
RUN uv sync --no-dev --no-install-project
COPY app ./app

RUN useradd --create-home --uid 1000 appuser \
    && mkdir -p /data \
    && chown -R appuser:appuser /app /data

USER appuser
VOLUME ["/data"]

CMD ["python", "-m", "app.main"]
