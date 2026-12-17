FROM postgres:16-bookworm AS pgtools

FROM python:3.12-slim-bookworm

# pg_dump must be at least as new as the source server. Copy the client from Postgres 16.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libpq5 \
    && rm -rf /var/lib/apt/lists/*
COPY --from=pgtools /usr/lib/postgresql/16/bin/pg_dump /usr/local/bin/pg_dump
COPY --from=pgtools /usr/lib/postgresql/16/lib/ /usr/lib/postgresql/16/lib/
ENV LD_LIBRARY_PATH=/usr/lib/postgresql/16/lib

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY engine ./engine
COPY api ./api

# OpenShift runs containers as an arbitrary uid in group 0.
RUN mkdir -p /tmp/artifacts \
    && chgrp -R 0 /app /tmp/artifacts \
    && chmod -R g=u /app /tmp/artifacts

USER 1001

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app \
    PORT=8000

EXPOSE 8000

CMD ["sh", "-c", "uvicorn api.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
