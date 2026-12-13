"""
============================================================
Core Configuration — Settings loaded from environment / .env
============================================================
Uses pydantic-settings to parse environment variables.
All configurable values are centralised here.

Local development reads ../.env; hosted deployments (Render,
Docker) inject the same variables through the environment.
============================================================
"""

import secrets
import logging
from typing import List

from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)

_INSECURE_SECRET = "change-me-in-production"


class Settings(BaseSettings):
    """Application-wide settings sourced from environment variables."""

    model_config = SettingsConfigDict(
        env_file="../.env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ── Runtime ────────────────────────────────────────────
    ENVIRONMENT: str = "development"          # "development" | "production"
    LOG_LEVEL: str = "INFO"

    # ── JWT Authentication ─────────────────────────────────
    SECRET_KEY: str = _INSECURE_SECRET
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60
    BCRYPT_ROUNDS: int = 12

    # ── Database ───────────────────────────────────────────
    # SQLite for local dev; a PostgreSQL URL (e.g. Neon) in production.
    DATABASE_URL: str = "sqlite:///./database.db"

    # ── LLM ────────────────────────────────────────────────
    LLM_MODEL_PATH: str = "microsoft/Phi-3-mini-4k-instruct"
    LLM_DEVICE: str = "cpu"
    GEMINI_API_KEY: str = ""
    # Primary model. Flash-Lite has the most generous free-tier quota.
    GEMINI_MODEL: str = "gemini-3.5-flash-lite"
    # Tried in order when the primary model is unavailable or rate-limited.
    # Free-tier quotas are per model, so failover also stretches the daily budget.
    GEMINI_FALLBACK_MODELS: str = "gemini-3.6-flash,gemini-flash-latest,gemini-2.5-flash-lite"
    # Daily request budget per model (protects the free tier; resets at midnight).
    GEMINI_DAILY_LIMIT: int = 450
    # Set to false to save quota: insights then come from statistics only.
    AI_INSIGHTS_ENABLED: bool = True

    # ── Voice ──────────────────────────────────────────────
    WHISPER_MODEL: str = "base"
    MAX_AUDIO_SIZE_MB: int = 10

    # ── Server ─────────────────────────────────────────────
    BACKEND_HOST: str = "0.0.0.0"
    BACKEND_PORT: int = 8000
    FRONTEND_URL: str = "http://localhost:5173"
    # Extra comma-separated CORS origins (only needed when the frontend
    # is hosted on a different domain than the API).
    CORS_ORIGINS: str = ""
    # Directory of the built React app. When set and present, FastAPI
    # serves the frontend too (single-container deployment).
    STATIC_DIR: str = ""

    # ── File Upload ────────────────────────────────────────
    UPLOAD_DIR: str = "../datasets"            # legacy: files are now stored in the DB
    MAX_FILE_SIZE_MB: int = 50
    MAX_DATASETS_PER_USER: int = 25

    # ── Demo / Guest mode ──────────────────────────────────
    DEMO_MODE_ENABLED: bool = True
    GUEST_TTL_HOURS: int = 24

    # ── Rate limiting (requests per minute, per client) ────
    RATE_LIMIT_ENABLED: bool = True
    RATE_LIMIT_AUTH_PER_MIN: int = 10
    RATE_LIMIT_QUERY_PER_MIN: int = 20
    RATE_LIMIT_UPLOAD_PER_MIN: int = 10
    RATE_LIMIT_DEMO_PER_HOUR: int = 10

    # ── Derived helpers ────────────────────────────────────
    @property
    def is_production(self) -> bool:
        return self.ENVIRONMENT.lower() in ("production", "prod")

    @property
    def database_url(self) -> str:
        """
        Normalise the DB URL for SQLAlchemy + psycopg 3.
        Providers (Neon, Render, Heroku) hand out postgres:// or
        postgresql:// URLs; SQLAlchemy needs an explicit driver.
        """
        url = self.DATABASE_URL.strip()
        if url.startswith("postgres://"):
            url = "postgresql://" + url[len("postgres://"):]
        if url.startswith("postgresql://"):
            url = "postgresql+psycopg://" + url[len("postgresql://"):]
        if url.startswith("postgresql+psycopg2://"):
            url = "postgresql+psycopg://" + url[len("postgresql+psycopg2://"):]
        return url

    @property
    def gemini_models(self) -> List[str]:
        """Primary model followed by de-duplicated fallbacks."""
        models: List[str] = []
        for name in [self.GEMINI_MODEL, *self.GEMINI_FALLBACK_MODELS.split(",")]:
            name = name.strip()
            if name and name not in models:
                models.append(name)
        return models

    @property
    def cors_origins(self) -> List[str]:
        origins = {self.FRONTEND_URL.strip(), "http://localhost:5173", "http://127.0.0.1:5173"}
        origins.update(o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip())
        return sorted(o for o in origins if o)


def _load_settings() -> Settings:
    s = Settings()
    if s.SECRET_KEY in ("", _INSECURE_SECRET, "change-me-generate-with-secrets-token-hex-32"):
        if s.is_production:
            raise RuntimeError(
                "SECRET_KEY must be set to a strong random value in production. "
                "Generate one with: python -c \"import secrets; print(secrets.token_hex(32))\""
            )
        # Development convenience: random per-process key (tokens reset on restart).
        s.SECRET_KEY = secrets.token_hex(32)
        logger.warning("SECRET_KEY not set — using a random development key.")
    return s


# Singleton settings instance used across the application
settings = _load_settings()
