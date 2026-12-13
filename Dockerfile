FROM python:3.14-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    JOBSCOUT_DATA_DIR=/app/data TELEGRAM_STATE_DIR=/app/data/telegram \
    TELEGRAM_CREDENTIALS_FILE=/run/secrets/telegram_credentials
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
RUN groupadd --gid 10001 app && useradd --uid 10001 --gid app --no-create-home app \
    && mkdir -p /app/data/telegram && chown -R app:app /app
COPY *.py ./
COPY web/ ./web/
USER 10001:10001
EXPOSE 8000
CMD ["python", "web_app.py", "--host", "0.0.0.0"]

FROM base AS test
USER root
COPY requirements-dev.txt ./
RUN pip install --no-cache-dir -r requirements-dev.txt
RUN apt-get update && apt-get install -y --no-install-recommends nodejs && rm -rf /var/lib/apt/lists/*
COPY tests/ ./tests/
USER 10001:10001
CMD ["sh", "-c", "python -m unittest discover -s tests -q && node tests/test_i18n.cjs && node tests/test_validation.cjs"]

FROM base AS runtime
