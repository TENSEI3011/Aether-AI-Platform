"""
============================================================
Database Models — SQLAlchemy ORM models
============================================================
Defines the User and QueryLog tables.
============================================================
"""

from sqlalchemy import Column, Integer, String, Text, DateTime, ForeignKey, LargeBinary
from sqlalchemy.sql import func

from database.session import Base


class User(Base):
    """Registered user account."""
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(50), unique=True, nullable=False, index=True)
    email = Column(String(100), unique=True, nullable=False)
    hashed_password = Column(String(255), nullable=False)
    created_at = Column(DateTime, server_default=func.now())


class QueryLog(Base):
    """Log of every query executed by a user."""
    __tablename__ = "query_logs"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    natural_query = Column(Text, nullable=False)           # Original NL query
    generated_code = Column(Text, nullable=True)            # Pandas code from LLM
    is_valid = Column(Integer, default=1)                   # 1 = passed validation
    result_summary = Column(Text, nullable=True)            # JSON string of result
    created_at = Column(DateTime, server_default=func.now())


class Dataset(Base):
    """Persisted metadata for every uploaded dataset."""
    __tablename__ = "datasets"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    filename = Column(String(255), nullable=False)           # Original filename
    filepath = Column(Text, nullable=False)                  # Storage key (legacy: path on disk)
    schema_json = Column(Text, nullable=True)                # JSON-encoded schema dict
    schema_summary = Column(Text, nullable=True)             # Human-readable schema summary
    profile_json = Column(Text, nullable=True)               # JSON-encoded data profile
    created_at = Column(DateTime, server_default=func.now())


class DatasetFile(Base):
    """
    Raw bytes of an uploaded dataset.

    Stored in the database (not on local disk) so uploads survive
    restarts on hosts with an ephemeral filesystem (Render, Docker).
    Kept in its own table so listing datasets never loads file blobs.
    """
    __tablename__ = "dataset_files"

    dataset_id = Column(Integer, ForeignKey("datasets.id", ondelete="CASCADE"), primary_key=True)
    data = Column(LargeBinary, nullable=False)
