# Non-root production container image for Debug Mate (FastAPI + LangGraph + ML)
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app/backend

WORKDIR /app

# Create unprivileged runtime user/group
RUN addgroup --system appgroup && adduser --system --ingroup appgroup appuser

# Install system dependencies required minimally by runtime binaries
RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq5 \
    && rm -rf /var/lib/apt/lists/*

# Install Python runtime dependencies (CPU-only PyTorch avoids 2+ GB CUDA layers in ECR)
COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip install --upgrade pip \
    && pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch \
    && pip install --no-cache-dir -r /app/backend/requirements.txt

# Copy application code, frontend assets, knowledge base, and ML artifacts
COPY backend /app/backend
COPY frontend /app/frontend
COPY data /app/data
COPY pyproject.toml /app/pyproject.toml

RUN mkdir -p /app/chroma_db /app/mlruns && chown -R appuser:appgroup /app

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=25s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=3)" || exit 1

CMD ["python", "-m", "uvicorn", "app.main:app", "--app-dir", "backend", "--host", "0.0.0.0", "--port", "8000"]
