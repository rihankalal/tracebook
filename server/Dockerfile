FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HF_HOME=/opt/hf-cache

# The default embedding backend (sentence-transformers, all-MiniLM-L6-v2) needs PyTorch. The
# CPU-only wheel keeps the image about 1.5 GB smaller than the default CUDA build. Build with
# --build-arg INSTALL_EMBEDDINGS=false and set EMBEDDING_BACKEND=hashing for a small image.
ARG INSTALL_EMBEDDINGS=true
ARG EMBEDDING_MODEL=sentence-transformers/all-MiniLM-L6-v2

WORKDIR /app

COPY pyproject.toml alembic.ini ./
COPY app ./app
RUN if [ "$INSTALL_EMBEDDINGS" = "true" ]; then \
      pip install --extra-index-url https://download.pytorch.org/whl/cpu ".[embeddings]" && \
      python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('$EMBEDDING_MODEL')"; \
    else \
      pip install . ; \
    fi
# Seed script: python -m scripts.seed (run from /app).
COPY scripts ./scripts

RUN useradd --create-home tracebook && mkdir -p "$HF_HOME" && chown -R tracebook "$HF_HOME"
USER tracebook

EXPOSE 8000

HEALTHCHECK --interval=10s --timeout=3s --start-period=10s --retries=5 \
  CMD python -c "import urllib.request, sys; sys.exit(0 if urllib.request.urlopen('http://localhost:8000/api/v1/health', timeout=2).status == 200 else 1)"

# Apply migrations, then serve.
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port 8000"]
