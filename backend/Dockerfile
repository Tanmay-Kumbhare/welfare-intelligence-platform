# Production Dockerfile for VidyaSetu Backend (FastAPI + pgvector RAG + RapidOCR)
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HF_HUB_DISABLE_XET=1 \
    PORT=8000

WORKDIR /app

# System libraries required by OpenCV / RapidOCR, PyMuPDF, and Tesseract OCR
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    libgl1 \
    libglib2.0-0 \
    tesseract-ocr \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

EXPOSE 8000

# Keep schema changes as an explicit deployment step. Running Alembic in every
# web container can race during a multi-instance rollout and makes rollback
# behavior opaque. Run `alembic upgrade head` once against the target database
# before deploying this image, then let each container serve the API.
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
