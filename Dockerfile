# syntax=docker/dockerfile:1
# ============================================================
# Aether AI — single-container build
# ============================================================
# Stage 1 builds the React app; stage 2 runs FastAPI, which
# serves both the JSON API (/api/*) and the built frontend.
# One container = one URL, no CORS, fits a free 512 MB host.
#
#   docker build -t aether-ai .
#   docker run -p 8000:8000 -e SECRET_KEY=... -e GEMINI_API_KEY=... aether-ai
# ============================================================

# ── Stage 1: build the frontend ─────────────────────────────
FROM node:22-alpine AS frontend
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# ── Stage 2: API + static files ─────────────────────────────
FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    ENVIRONMENT=production \
    STATIC_DIR=/app/frontend/dist \
    PORT=8000

WORKDIR /app/backend

# Dependencies first so code edits don't invalidate this layer
COPY backend/requirements.txt ./
RUN pip install -r requirements.txt

COPY backend/ ./
COPY --from=frontend /build/dist /app/frontend/dist

# Run as an unprivileged user
RUN useradd --create-home --uid 10001 app && chown -R app:app /app
USER app

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import os,urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\",\"8000\")}/api/health', timeout=4)" || exit 1

# Hosts like Render inject $PORT; --proxy-headers keeps client IPs
# correct behind their load balancer (used by the rate limiter).
CMD ["sh", "-c", "exec uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'"]
