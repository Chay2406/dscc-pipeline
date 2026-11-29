# Build from the repo root:  docker build -f api/Dockerfile -t churn-api:1.0.0 .
# ---------- stage 1: install dependencies ----------
FROM python:3.12-slim AS build
WORKDIR /build
COPY api/requirements.txt .
RUN pip install --no-cache-dir --no-compile --prefix=/install -r requirements.txt \
 && find /install -depth -type d \( -name tests -o -name __pycache__ \) -exec rm -rf {} +

# ---------- stage 2: small runtime image ----------
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 MODEL_VERSION=1.0.0
RUN useradd --create-home --uid 10001 appuser
WORKDIR /app
COPY --from=build /install /usr/local
COPY api/app ./app
COPY model/model-1.0.0.joblib ./model/model-1.0.0.joblib
USER appuser
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health', timeout=2)"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]