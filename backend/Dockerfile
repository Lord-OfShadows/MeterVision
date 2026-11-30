# MeterVision backend (FastAPI + EasyOCR + PyTorch, CPU).
#
#   docker build -t metervision-backend backend/
#   docker run --env-file backend/.env -p 8000:8000 metervision-backend
#
# Secrets are NOT baked into the image: pass them with --env-file / -e.
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    # EasyOCR keeps its detector/recogniser weights here
    EASYOCR_MODULE_PATH=/home/app/.EasyOCR

# OpenCV / Pillow runtime libraries
RUN apt-get update \
 && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 curl \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
# CPU-only PyTorch wheels (the default PyPI wheels bundle CUDA, several GB).
RUN pip install --extra-index-url https://download.pytorch.org/whl/cpu -r requirements.txt

RUN useradd --create-home --uid 10001 app
COPY --chown=app:app app ./app
COPY --chown=app:app models ./models

USER app

# Optional: bake the EasyOCR weights into the image so containers never
# download them at startup (needs network access during the build):
#   docker build --build-arg PREFETCH_EASYOCR=1 ...
ARG PREFETCH_EASYOCR=0
RUN if [ "$PREFETCH_EASYOCR" = "1" ]; then \
      python -c "import easyocr; easyocr.Reader(['en'], gpu=False)"; \
    fi

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=120s --retries=3 \
  CMD curl -fsS http://127.0.0.1:8000/health || exit 1

# One worker per container: each worker loads its own EasyOCR + torch model
# (~1 GB RAM). Scale with more containers rather than more workers.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
