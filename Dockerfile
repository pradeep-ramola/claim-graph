# ClaimGraph API. Secrets are never baked in: pass them at run time (docker compose reads .env).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONIOENCODING=utf-8 \
    CLAIMGRAPH_DB=/data/claimgraph.sqlite3 \
    CLAIMGRAPH_CACHE_DB=/data/cache.sqlite3

WORKDIR /app
COPY pyproject.toml README.md ./
COPY claimgraph ./claimgraph
COPY evaluation ./evaluation
RUN pip install --no-cache-dir . \
    && useradd --create-home --uid 10001 claimgraph \
    && mkdir -p /data && chown claimgraph /data

USER claimgraph
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)"
CMD ["uvicorn", "claimgraph.api:app", "--host", "0.0.0.0", "--port", "8000"]
