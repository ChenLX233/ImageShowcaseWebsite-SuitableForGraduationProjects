FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DATABASE_PATH=/app/data/database.db \
    UPLOAD_FOLDER=/app/static/uploads \
    THUMBNAIL_FOLDER=/app/static/thumbnails

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Run as a dedicated non-root user for isolation on shared VPS hosts.
RUN adduser --disabled-password --gecos "" appuser \
    && mkdir -p /app/data /app/static/uploads /app/static/thumbnails \
    && chown -R appuser:appuser /app

COPY --chown=appuser:appuser . .

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz')" || exit 1

CMD ["gunicorn", "--workers", "2", "--threads", "2", "--bind", "0.0.0.0:8000", "--timeout", "60", "app:app"]
