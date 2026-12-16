FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Tesseract OCR engine (English) for reading scanned bills and photos.
RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Bake the embedding model (~67 MB) into the image: no download at startup,
# works offline, and every container uses the same model version.
ENV MODEL_CACHE_DIR=/opt/models
RUN python -c "from fastembed import TextEmbedding; TextEmbedding('BAAI/bge-small-en-v1.5', cache_dir='/opt/models')"

COPY . .

RUN useradd --create-home appuser && chown -R appuser /opt/models
USER appuser

EXPOSE 8000

# Apply database migrations, then start the API.
# --proxy-headers: trust X-Forwarded-For/-Proto from nginx in front of us, so
# logs show the real client and "https" is known. In Kubernetes the backend is
# only reachable from inside the cluster, so trusting any forwarder is safe.
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips='*'"]
