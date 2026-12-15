"""
============================================================
Generative AI Analysis Platform — FastAPI Entry Point
============================================================
This is the main application file. It:
  1. Creates the FastAPI app instance
  2. Configures CORS, compression and security headers
  3. Mounts all API routers
  4. Creates database tables on startup
  5. Serves the built React frontend (single-container deploy)
============================================================
"""

import os
import logging
import warnings
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv

# Load .env into OS environment FIRST — before any module calls os.getenv()
load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))

from fastapi import FastAPI, Request  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from fastapi.middleware.gzip import GZipMiddleware  # noqa: E402
from fastapi.responses import FileResponse, JSONResponse  # noqa: E402
from sqlalchemy import text  # noqa: E402

from core.config import settings  # noqa: E402

logging.basicConfig(
    level=getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("aether")

# Type inference probes text columns with pd.to_datetime; pandas warns
# "Could not infer format" for each non-date column. Expected — not log-worthy.
warnings.filterwarnings("ignore", message="Could not infer format", category=UserWarning)

from database.session import engine, Base, SessionLocal  # noqa: E402
from api.datasets import router as datasets_router  # noqa: E402
from api.queries import router as queries_router  # noqa: E402
from api.voice import router as voice_router  # noqa: E402
from auth.router import router as auth_router  # noqa: E402

# ── Create database tables on import ──────────────────────
# Tables are additive (new tables are created, existing ones untouched).
from database import models  # noqa: F401,E402 — registers models with Base
Base.metadata.create_all(bind=engine)

APP_VERSION = "2.0.0"


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Startup housekeeping: remove expired guest accounts."""
    try:
        from services.dataset_store import purge_expired_guests
        with SessionLocal() as db:
            removed = purge_expired_guests(db)
            if removed:
                logger.info("Removed %d expired guest account(s)", removed)
    except Exception as e:  # never block startup on housekeeping
        logger.warning("Guest cleanup skipped: %s", e)
    yield


# ── FastAPI Application ───────────────────────────────────
app = FastAPI(
    title="Aether AI — Generative AI Analysis Platform",
    description="Natural-language data analysis for non-technical business users",
    version=APP_VERSION,
    lifespan=lifespan,
)

# ── Middleware ────────────────────────────────────────────
app.add_middleware(GZipMiddleware, minimum_size=1024)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


from services.errors import ServiceError  # noqa: E402


@app.exception_handler(ServiceError)
async def service_error_handler(_: Request, exc: ServiceError):
    """Translate domain errors raised by services into JSON HTTP errors."""
    return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), geolocation=(), microphone=(self)")
    return response


# ── Mount Routers ─────────────────────────────────────────
app.include_router(auth_router,     prefix="/api/auth",     tags=["Authentication"])
app.include_router(datasets_router, prefix="/api/datasets", tags=["Datasets"])
app.include_router(queries_router,  prefix="/api/queries",  tags=["Queries"])
app.include_router(voice_router,    prefix="/api/voice",    tags=["Voice"])


@app.get("/api/health", tags=["Root"])
def health():
    """Liveness + database connectivity check (used by the host's health checks)."""
    db_ok = True
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as e:
        logger.error("Health check: database unreachable: %s", e)
        db_ok = False
    from llm.llm_engine import llm_engine
    status = llm_engine.get_status()
    body = {
        "status": "ok" if db_ok else "degraded",
        "version": APP_VERSION,
        "database": "ok" if db_ok else "unreachable",
        "ai_engine": status["engine"],
        "ai_model": status["model"],
    }
    return JSONResponse(body, status_code=200 if db_ok else 503)


# Older deployments point the host's health check at /health
app.add_api_route("/health", health, methods=["GET"], include_in_schema=False)


@app.get("/api/ping", tags=["Root"])
def ping():
    """Cheap liveness check: never touches the database or the AI providers.

    The host's health check and the keep-awake schedule call this, so frequent
    checks don't keep the (auto-suspending) database awake.
    """
    return {"status": "ok"}


@app.get("/api/llm-status", tags=["Root"])
def llm_status():
    """
    Returns the current AI engine status: active engine/model, per-model
    health, today's AI usage vs. budget and response-cache stats.
    """
    from llm.llm_engine import llm_engine
    return llm_engine.get_status()


# ── Frontend (single-container deployment) ────────────────
_static_dir = Path(settings.STATIC_DIR).resolve() if settings.STATIC_DIR else None
_serve_frontend = bool(_static_dir and (_static_dir / "index.html").is_file())

if _serve_frontend:
    logger.info("Serving frontend from %s", _static_dir)

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa(full_path: str):
        """Serve built assets, falling back to index.html for client-side routes."""
        if full_path.startswith("api/"):
            return JSONResponse({"detail": "Not Found"}, status_code=404)
        candidate = (_static_dir / full_path).resolve()
        if full_path and candidate.is_file() and _static_dir in candidate.parents:
            headers = {}
            if full_path.startswith("assets/"):  # content-hashed by Vite
                headers["Cache-Control"] = "public, max-age=31536000, immutable"
            return FileResponse(candidate, headers=headers)
        return FileResponse(_static_dir / "index.html", headers={"Cache-Control": "no-cache"})
else:
    @app.get("/", tags=["Root"])
    def root():
        """Health-check endpoint (API-only mode)."""
        return {"status": "ok", "message": "Generative AI Analysis Platform is running", "docs": "/docs"}
