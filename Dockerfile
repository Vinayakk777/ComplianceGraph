FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MODEL_CACHE_DIR=/data/models

WORKDIR /app

# fastembed/onnxruntime needs OpenMP at runtime; slim images omit it.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

EXPOSE 8000

CMD ["sh", "-c", "python scripts/migrate.py && python -m app.ingest --manifest ${INGEST_MANIFEST:-corpus/manifest.csv} && uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
