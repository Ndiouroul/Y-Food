# Image unique Y-Food : web, worker, service comptable, worker comptable, relais Kafka et bootstrap.
# Build : docker build -f dockerfiles/Dockerfile.app -t y-food/app:dev .
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# postgresql-client : sauvegardes chiffrées (pg_dump) et tests de restauration (psql), appelés sans shell.
RUN apt-get update && apt-get install -y --no-install-recommends postgresql-client \
    && rm -rf /var/lib/apt/lists/*

COPY requirements/app.txt /tmp/app.txt
RUN pip install -r /tmp/app.txt && rm /tmp/app.txt

# Code en lecture seule (propriété de root) ; seul /app/storage est inscriptible par l'utilisateur applicatif.
COPY --chown=root:root app/yfood /app/yfood
COPY --chown=root:root app/templates /app/templates
COPY --chown=root:root app/static /app/static
COPY --chown=root:root app/wsgi.py /app/wsgi.py
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin yfood \
    && mkdir -p /app/storage /backups && chown yfood:yfood /app/storage /backups && chmod 750 /app/storage /backups

USER yfood

ENV PYTHONPATH=/app \
    STORAGE_PATH=/app/storage \
    FORWARDED_ALLOW_IPS=127.0.0.1

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/sante', timeout=4)" || exit 1

CMD ["sh", "-c", "exec gunicorn --worker-class gthread --workers 2 --threads 4 --timeout 120 --limit-request-line 8190 --forwarded-allow-ips \"$FORWARDED_ALLOW_IPS\" -b 0.0.0.0:8000 wsgi:app"]
