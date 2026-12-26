# syntax=docker/dockerfile:1.7

# Build context is the repository root (.) so both hermes and backend packages install cleanly.
FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends curl git build-essential && rm -rf /var/lib/apt/lists/*

# Install Hermes and Backend packages
COPY hermes/pyproject.toml ./hermes/pyproject.toml
COPY hermes/hermes ./hermes/hermes
COPY backend/pyproject.toml ./backend/pyproject.toml
COPY backend/app ./backend/app
COPY backend/alembic.ini ./backend/alembic.ini
COPY backend/alembic ./backend/alembic

RUN python -m pip install --upgrade pip && \
    pip install ./hermes ./backend

RUN groupadd --system --gid 1001 ibex && \
    useradd --system --uid 1001 --gid ibex --create-home ibex && \
    chown -R ibex:ibex /app

USER ibex

WORKDIR /app/backend

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=5 \
    CMD ["curl", "-fsS", "http://127.0.0.1:8000/health"]

CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port 8000"]
