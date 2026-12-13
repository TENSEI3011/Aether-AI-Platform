"""
============================================================
Dataset Store — persistence + loading of user datasets
============================================================
• Raw file bytes live in the database (dataset_files table),
  so uploads survive restarts on hosts with ephemeral disks.
• Parsed + cleaned DataFrames are kept in a small in-memory
  LRU cache: parsing/cleaning a CSV on every query is the most
  expensive step of the pipeline on a small instance.
• Bundled sample datasets power the one-click demo.
============================================================
"""

import json
import os
import threading
from collections import OrderedDict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, Any, List, Optional

import pandas as pd
from sqlalchemy.orm import Session

from core.config import settings
from database.models import Dataset, DatasetFile, QueryLog, User
from services.data_validator import (
    create_data_profile,
    load_dataframe,
    load_dataframe_from_bytes,
)
from services.errors import (
    AccessDeniedError, GoneError, InvalidInputError, NotFoundError, ServerConfigError, ServiceError,
)
from services.schema_extractor import extract_schema, generate_schema_summary

SAMPLE_DIR = Path(__file__).resolve().parent.parent / "sample_data"
GUEST_PREFIX = "guest_"

SAMPLE_DATASETS: Dict[str, Dict[str, Any]] = {
    "retail_sales": {
        "filename": "retail_sales.csv",
        "title": "Retail Sales (2023–2024)",
        "description": "3,200 orders across regions, channels and product categories — "
                       "great for trends, forecasting and anomaly detection.",
        "questions": [
            "What is the total revenue by region?",
            "Show monthly revenue trend",
            "Top 5 products by profit",
            "Average discount by customer segment",
            "Which channel has the highest average order value?",
        ],
    },
    "employee_analytics": {
        "filename": "employee_analytics.csv",
        "title": "Employee Analytics (HR)",
        "description": "800 employees with salary, performance, satisfaction and attrition — "
                       "ideal for clustering and comparisons.",
        "questions": [
            "Average salary by department",
            "How many employees left the company per department?",
            "Show employees in Bangalore with performance above 4.5",
            "Compare satisfaction score by job level",
            "What percentage of employees work remotely?",
        ],
    },
    "city_air_quality": {
        "filename": "city_air_quality.csv",
        "title": "Air Quality — Indian Cities (2024)",
        "description": "Daily PM2.5, PM10, NO₂ and AQI for six Indian cities — "
                       "seasonal smog, monsoon dips and pollution spikes.",
        "questions": [
            "Average AQI by city",
            "Which city had the most Severe AQI days?",
            "Show monthly average pm2_5 for Delhi",
            "Correlation between temperature and aqi",
            "Days where aqi is above 400",
        ],
    },
}

# ── DataFrame cache ───────────────────────────────────────
_CACHE_MAX = 6
_df_cache: "OrderedDict[int, pd.DataFrame]" = OrderedDict()
_cache_lock = threading.Lock()


def _cache_get(dataset_id: int) -> Optional[pd.DataFrame]:
    with _cache_lock:
        df = _df_cache.get(dataset_id)
        if df is not None:
            _df_cache.move_to_end(dataset_id)
        return df


def _cache_put(dataset_id: int, df: pd.DataFrame) -> None:
    with _cache_lock:
        _df_cache[dataset_id] = df
        _df_cache.move_to_end(dataset_id)
        while len(_df_cache) > _CACHE_MAX:
            _df_cache.popitem(last=False)


def evict_from_cache(dataset_id: int) -> None:
    """Drop a dataset's cached DataFrame (after delete or re-upload)."""
    with _cache_lock:
        _df_cache.pop(dataset_id, None)


# ── Lookup & loading ──────────────────────────────────────

def get_owned_dataset(db: Session, dataset_id: Any, user_id: int) -> Dataset:
    """Fetch a dataset, raising 404 if missing and 403 if owned by someone else."""
    try:
        ds_id = int(str(dataset_id).strip())
    except (TypeError, ValueError):
        raise NotFoundError("Dataset not found")
    ds = db.get(Dataset, ds_id)
    if not ds:
        raise NotFoundError("Dataset not found. Please upload a dataset first.")
    if ds.user_id != user_id:
        raise AccessDeniedError("Access denied: dataset belongs to another user")
    return ds


def load_dataset_df(db: Session, ds: Dataset) -> pd.DataFrame:
    """
    Return the cleaned DataFrame for a dataset (cached).
    The cached frame is shared: callers must not mutate it in place.
    """
    cached = _cache_get(ds.id)
    if cached is not None:
        return cached

    file_row = db.get(DatasetFile, ds.id)
    try:
        if file_row is not None:
            df = load_dataframe_from_bytes(file_row.data, ds.filename)
        elif ds.filepath and os.path.exists(ds.filepath):
            df = load_dataframe(ds.filepath)  # legacy rows stored on local disk
        else:
            raise GoneError("The file for this dataset is no longer available. Please upload it again.")
    except ServiceError:
        raise
    except Exception as e:
        raise InvalidInputError(f"Failed to read dataset: {e}")

    _cache_put(ds.id, df)
    return df


def dataset_summary(ds: Dataset) -> Dict[str, Any]:
    """Small JSON-safe description used by list endpoints."""
    rows = cols = None
    try:
        profile = json.loads(ds.profile_json) if ds.profile_json else {}
        rows, cols = profile.get("rows"), profile.get("columns")
    except (TypeError, ValueError):
        pass
    return {
        "dataset_id": str(ds.id),
        "filename": ds.filename,
        "rows": rows,
        "columns": cols,
        "created_at": ds.created_at.isoformat() if ds.created_at else None,
    }


# ── Create / delete ───────────────────────────────────────

def _safe_filename(filename: str) -> str:
    """Strip any path components and unsafe characters from a client filename."""
    name = os.path.basename((filename or "").replace("\\", "/")).strip()
    name = "".join(ch for ch in name if ch.isalnum() or ch in "._- ()")
    return name[:200] or "dataset.csv"


def create_dataset(db: Session, user: User, filename: str, data: bytes) -> tuple[Dataset, Dict[str, Any], Dict[str, Any]]:
    """
    Parse, profile and persist a dataset.
    Returns (dataset_row, profile, schema). Raises InvalidInputError on bad input.
    """
    count = db.query(Dataset).filter(Dataset.user_id == user.id).count()
    if count >= settings.MAX_DATASETS_PER_USER:
        raise InvalidInputError(
            f"Dataset limit reached ({settings.MAX_DATASETS_PER_USER}). Remove an old dataset first."
        )

    safe_name = _safe_filename(filename)
    try:
        df = load_dataframe_from_bytes(data, safe_name)
    except Exception as e:
        raise InvalidInputError(f"Failed to read file: {e}")

    profile = create_data_profile(df)
    schema = extract_schema(df)
    schema_summary = generate_schema_summary(schema)

    ds = Dataset(
        user_id=user.id,
        filename=safe_name,
        filepath=f"db://{user.id}/{datetime.utcnow():%Y%m%d%H%M%S}/{safe_name}",
        schema_json=json.dumps(schema, default=str),
        schema_summary=schema_summary,
        profile_json=json.dumps(profile, default=str),
    )
    db.add(ds)
    db.flush()  # assigns ds.id
    db.add(DatasetFile(dataset_id=ds.id, data=data))
    db.commit()
    db.refresh(ds)

    _cache_put(ds.id, df)
    return ds, profile, schema


def create_sample_dataset(db: Session, user: User, sample_key: str) -> Dataset:
    """Copy one of the bundled demo datasets into a user's account."""
    sample = SAMPLE_DATASETS.get(sample_key)
    if not sample:
        raise NotFoundError("Unknown sample dataset")
    path = SAMPLE_DIR / sample["filename"]
    if not path.exists():
        raise ServerConfigError("Sample data files are missing on the server")
    ds, _, _ = create_dataset(db, user, sample["filename"], path.read_bytes())
    return ds


def delete_dataset(db: Session, ds: Dataset) -> None:
    """Delete a dataset row, its stored file and any cached DataFrame."""
    db.query(DatasetFile).filter(DatasetFile.dataset_id == ds.id).delete(synchronize_session=False)
    db.delete(ds)
    db.commit()
    evict_from_cache(ds.id)


def list_samples() -> List[Dict[str, Any]]:
    """Public metadata for the bundled demo datasets."""
    return [
        {"key": key, "title": s["title"], "description": s["description"], "questions": s["questions"]}
        for key, s in SAMPLE_DATASETS.items()
    ]


def suggested_questions(ds: Dataset) -> List[str]:
    """Example questions for a dataset: curated for samples, schema-based otherwise."""
    for sample in SAMPLE_DATASETS.values():
        if ds.filename == sample["filename"]:
            return sample["questions"]

    try:
        schema = json.loads(ds.schema_json) if ds.schema_json else {}
    except ValueError:
        schema = {}
    cols = schema.get("columns", [])
    numeric = [c["name"] for c in cols if c.get("semantic_type") == "numeric"]
    categorical = [c["name"] for c in cols if c.get("semantic_type") == "categorical"]
    dates = [c["name"] for c in cols if c.get("semantic_type") == "datetime"]

    questions = ["Give me a summary of the data"]
    if numeric and categorical:
        questions.append(f"Average {numeric[0]} by {categorical[0]}")
        questions.append(f"Top 5 {categorical[0]} by total {numeric[0]}")
    if dates and numeric:
        questions.append(f"Show monthly {numeric[0]} trend")
    if categorical:
        questions.append(f"How many rows per {categorical[0]}?")
    if len(numeric) >= 2:
        questions.append(f"Correlation between {numeric[0]} and {numeric[1]}")
    questions.append("Are there any missing values?")
    return questions[:6]


# ── Guest accounts ────────────────────────────────────────

def purge_expired_guests(db: Session) -> int:
    """Delete demo accounts (and their data) older than GUEST_TTL_HOURS."""
    cutoff = datetime.utcnow() - timedelta(hours=settings.GUEST_TTL_HOURS)
    guests = (
        db.query(User)
        .filter(User.username.like(f"{GUEST_PREFIX}%"), User.created_at < cutoff)
        .all()
    )
    for guest in guests:
        ds_ids = [row.id for row in db.query(Dataset.id).filter(Dataset.user_id == guest.id)]
        if ds_ids:
            db.query(DatasetFile).filter(DatasetFile.dataset_id.in_(ds_ids)).delete(synchronize_session=False)
            db.query(Dataset).filter(Dataset.id.in_(ds_ids)).delete(synchronize_session=False)
            for ds_id in ds_ids:
                evict_from_cache(ds_id)
        db.query(QueryLog).filter(QueryLog.user_id == guest.id).delete(synchronize_session=False)
        db.delete(guest)
    if guests:
        db.commit()
    return len(guests)
