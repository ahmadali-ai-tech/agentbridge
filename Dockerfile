FROM python:3.11-slim

WORKDIR /app

COPY . /app

# Create non-root user and ephemeral demo data dir; /app remains read-only to appuser
RUN useradd --create-home --shell /usr/sbin/nologin appuser \
    && mkdir -p /tmp/agentbridge-data \
    && chown -R appuser:appuser /tmp/agentbridge-data

USER appuser

ENV PYTHONUNBUFFERED=1 \
    PYTHONUTF8=1

EXPOSE 8080

CMD ["sh", "-c", "python src/cli.py --workspace /app --data-dir /tmp/agentbridge-data dashboard --host 0.0.0.0 --port ${PORT:-8080}"]
