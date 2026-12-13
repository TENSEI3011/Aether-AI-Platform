"""
============================================================
Database Session — SQLAlchemy engine and session factory
============================================================
Provides a reusable `get_db` dependency for FastAPI routes.
Uses SQLite locally and PostgreSQL (e.g. Neon) in production —
switch by setting DATABASE_URL.
============================================================
"""

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base

from core.config import settings

_url = settings.database_url

if _url.startswith("sqlite"):
    # check_same_thread is a SQLite-only arg
    engine = create_engine(_url, connect_args={"check_same_thread": False})
else:
    # Serverless Postgres (Neon) closes idle connections: pre-ping and
    # recycle so a sleeping app never hands out a dead connection.
    engine = create_engine(
        _url,
        pool_pre_ping=True,
        pool_recycle=300,
        pool_size=5,
        max_overflow=5,
    )

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

# ── Declarative Base ──────────────────────────────────────
Base = declarative_base()


def get_db():
    """
    FastAPI dependency that yields a database session
    and ensures it is closed after the request.
    """
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
