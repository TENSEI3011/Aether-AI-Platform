"""
============================================================
Datasets API — Upload, validate, inspect and manage datasets
============================================================
Endpoints:
  POST   /api/datasets/upload              → Upload and validate a file
  GET    /api/datasets/                    → List the user's datasets
  GET    /api/datasets/samples             → List bundled demo datasets
  POST   /api/datasets/samples/{key}       → Add a demo dataset to the account
  GET    /api/datasets/{id}/schema         → Get extracted schema
  GET    /api/datasets/{id}/profile        → Get data profile
  GET    /api/datasets/{id}/suggestions    → Example questions for the dataset
  DELETE /api/datasets/{id}                → Delete a dataset

Files are stored in the database (not on local disk) so they
survive restarts on hosts with an ephemeral filesystem.
============================================================
"""

import json

from fastapi import APIRouter, UploadFile, File, Depends, HTTPException
from sqlalchemy.orm import Session

from auth.jwt_handler import get_current_user
from database.session import get_db
from database.models import User, Dataset
from core.config import settings
from services.data_validator import validate_file_format
from services.dataset_store import (
    create_dataset,
    create_sample_dataset,
    dataset_summary,
    delete_dataset,
    get_owned_dataset,
    list_samples,
    suggested_questions,
)
from api.rate_limit import upload_limiter
from utils.helpers import to_json_safe

router = APIRouter()

_CHUNK = 1024 * 1024  # 1 MB


# ── Backwards-compatible helpers (used by api/queries.py) ─

def _dataset_to_store_dict(ds: Dataset) -> dict:
    """Convert a Dataset ORM row to the dict shape used by queries."""
    return {
        "filepath":       ds.filepath,
        "filename":       ds.filename,
        "schema":         json.loads(ds.schema_json) if ds.schema_json else {},
        "schema_summary": ds.schema_summary or "",
        "profile":        json.loads(ds.profile_json) if ds.profile_json else {},
        "user_id":        ds.user_id,
    }


def get_dataset_store(db: Session = None, user_id: int = None):
    """
    Legacy accessor: dict of dataset_id → metadata.
    Prefer services.dataset_store.get_owned_dataset for single lookups.
    """
    if db is None:
        return {}
    query = db.query(Dataset)
    if user_id is not None:
        query = query.filter(Dataset.user_id == user_id)
    return {str(ds.id): _dataset_to_store_dict(ds) for ds in query.all()}


def _get_dataset_or_404(dataset_id: str, user_id: int, db: Session) -> Dataset:
    """Fetch a dataset, raising 404 if not found and 403 if not owned by user."""
    return get_owned_dataset(db, dataset_id, user_id)


# ── Endpoints ─────────────────────────────────────────────

@router.post("/upload", dependencies=[Depends(upload_limiter)])
async def upload_dataset(
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Upload a CSV or Excel file.
    Validates format and size, creates data profile, extracts schema,
    and persists the file + metadata to the database.
    """
    if not file.filename or not validate_file_format(file.filename):
        raise HTTPException(
            status_code=400,
            detail="Unsupported file format. Please upload CSV or Excel (.xlsx/.xls).",
        )

    # ── Read in chunks so an oversized upload is rejected early ──
    limit = settings.MAX_FILE_SIZE_MB * 1024 * 1024
    chunks, size = [], 0
    while True:
        chunk = await file.read(_CHUNK)
        if not chunk:
            break
        size += len(chunk)
        if size > limit:
            raise HTTPException(status_code=400, detail=f"File exceeds {settings.MAX_FILE_SIZE_MB}MB limit")
        chunks.append(chunk)
    contents = b"".join(chunks)
    if not contents:
        raise HTTPException(status_code=400, detail="The uploaded file is empty.")

    ds, profile, schema = create_dataset(db, current_user, file.filename, contents)

    return to_json_safe({
        "dataset_id": str(ds.id),
        "filename":   ds.filename,
        "profile":    profile,
        "schema":     schema,
        "suggestions": suggested_questions(ds),
        "message":    "Dataset uploaded and validated successfully",
    })


@router.get("/")
def list_datasets(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """List all datasets belonging to the authenticated user (newest first)."""
    rows = (
        db.query(Dataset)
        .filter(Dataset.user_id == current_user.id)
        .order_by(Dataset.id.desc())
        .all()
    )
    return [dataset_summary(ds) for ds in rows]


@router.get("/samples")
def get_samples(current_user: User = Depends(get_current_user)):
    """List the bundled demo datasets."""
    return list_samples()


@router.post("/samples/{sample_key}", dependencies=[Depends(upload_limiter)])
def add_sample(
    sample_key: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Copy a demo dataset into the user's account."""
    ds = create_sample_dataset(db, current_user, sample_key)
    return {**dataset_summary(ds), "suggestions": suggested_questions(ds)}


@router.get("/{dataset_id}/schema")
def get_schema(
    dataset_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Get the extracted schema for a dataset (owner only)."""
    ds = get_owned_dataset(db, dataset_id, current_user.id)
    return to_json_safe(json.loads(ds.schema_json) if ds.schema_json else {})


@router.get("/{dataset_id}/profile")
def get_profile(
    dataset_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Get the data validation profile for a dataset (owner only)."""
    ds = get_owned_dataset(db, dataset_id, current_user.id)
    return to_json_safe(json.loads(ds.profile_json) if ds.profile_json else {})


@router.get("/{dataset_id}/suggestions")
def get_suggestions(
    dataset_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Example natural-language questions for a dataset."""
    ds = get_owned_dataset(db, dataset_id, current_user.id)
    return {"dataset_id": str(ds.id), "questions": suggested_questions(ds)}


@router.delete("/{dataset_id}")
def remove_dataset(
    dataset_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Delete a dataset and its stored file (owner only)."""
    ds = get_owned_dataset(db, dataset_id, current_user.id)
    delete_dataset(db, ds)
    return {"message": "Dataset deleted", "dataset_id": dataset_id}
