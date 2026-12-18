# Multi-stage production Dockerfile for SchemaPulse FastAPI Control Plane
FROM python:3.12-slim AS builder

WORKDIR /app

# Install uv for fast, reproducible lockfile-backed dependency installation
COPY --from=ghcr.io/astral-sh/uv:0.6.6 /uv /usr/local/bin/uv

COPY pyproject.toml README.md LICENSE ./
COPY src ./src

# Install dependencies and package into an isolated virtual environment
RUN uv venv /opt/venv \
    && . /opt/venv/bin/activate \
    && uv pip install --no-cache .

FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH" \
    SCHEMAPULSE_HOST=0.0.0.0 \
    SCHEMAPULSE_PORT=8000

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl libpq5 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd -m -u 10001 schemapulse

WORKDIR /app

COPY --from=builder /opt/venv /opt/venv
COPY src ./src
COPY pyproject.toml README.md LICENSE ./

RUN mkdir -p /app/logs /app/data/seed /app/data/local_objects \
    && chown -R schemapulse:schemapulse /app

USER schemapulse

EXPOSE 8000

HEALTHCHECK --interval=20s --timeout=5s --start-period=15s --retries=3 \
    CMD curl -sf http://127.0.0.1:8000/health || exit 1

CMD ["uvicorn", "schemapulse.api.app:app", "--host", "0.0.0.0", "--port", "8000"]
