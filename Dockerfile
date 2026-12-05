# AskFirst on Cloud Run. Built by `gcloud run deploy --source .` (see infra/deploy.ps1).
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    ASKFIRST_MODEL=live \
    ASKFIRST_STORE=firestore \
    ASKFIRST_AUDIT=bigquery

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
WORKDIR /srv
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --extra cloud --no-install-project
COPY app ./app
COPY web ./web
COPY policies ./policies
COPY data ./data
COPY askfirst.toml ./
RUN uv sync --frozen --no-dev --extra cloud

RUN useradd --uid 10001 --no-create-home appuser
USER appuser
CMD ["sh", "-c", "exec /srv/.venv/bin/uvicorn app.server:app --host 0.0.0.0 --port ${PORT:-8080} --ws-ping-interval 20 --ws-ping-timeout 30"]
