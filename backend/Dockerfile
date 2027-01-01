FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SOCIAL_DX_ENVIRONMENT=production \
    SOCIAL_DX_HOST=0.0.0.0 \
    SOCIAL_DX_PORT=8000 \
    SOCIAL_DX_DOWNLOAD_DIR=/app/downloads \
    SOCIAL_DX_DATABASE_PATH=/app/data/social_dx.db

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg ca-certificates \
    && rm -rf /var/lib/apt/lists/*

RUN useradd --create-home --uid 10001 socialdx
WORKDIR /app

COPY pyproject.toml requirements.txt README.md* ./
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir .

COPY app ./app

RUN mkdir -p /app/downloads /app/data \
    && chown -R socialdx:socialdx /app

USER socialdx
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health')" || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
