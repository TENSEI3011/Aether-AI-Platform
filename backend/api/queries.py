"""
============================================================
Queries API — Natural language query pipeline
============================================================
Endpoints:
  POST   /api/queries/ask        → Process a natural language query
  GET    /api/queries/history    → Get query history
  DELETE /api/queries/history    → Clear query history
  POST   /api/queries/anomalies  → Run anomaly detection
  POST   /api/queries/cluster    → Run K-Means clustering
  POST   /api/queries/forecast   → Run time-series forecasting
  DELETE /api/queries/memory     → Clear conversation memory

Pipeline:
  NL Query → Semantic Enrich → LLM (generate code) → Validate
  → Execute (with self-correction retry) → Select Viz
  → Generate Insights → Log → Return

ENHANCEMENTS:
  ✅ Self-Correction Retry Loop  (up to MAX_RETRIES attempts)
  ✅ Conversation Memory session (keyed by dataset_id + user_id)
  ✅ Semantic column enrichment   (via llm_engine)
  ✅ Anomaly Detection endpoint   (Isolation Forest)
  ✅ Clustering endpoint          (K-Means)
  ✅ Forecasting endpoint         (Prophet / linear trend)
  ✅ Per-client rate limiting     (protects the free LLM quota)
============================================================
"""

import json
import logging
import time
from typing import Optional, List

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from auth.jwt_handler import get_current_user
from database.session import get_db
from database.models import User, QueryLog
from services.query_validator import validate_query
from services.query_executor import execute_query
from services.viz_selector import select_visualization
from services.insight_generator import generate_insights
from services.query_logger import log_query, get_user_history
from services.dataset_store import get_owned_dataset, load_dataset_df
from api.rate_limit import query_limiter
from llm.llm_engine import llm_engine
from utils.helpers import to_json_safe

logger = logging.getLogger(__name__)

# ── ML services (optional dependencies) ───────────────────
try:
    from services.anomaly_detector import detect_anomalies
    _ANOMALY_AVAILABLE = True
except ImportError:
    _ANOMALY_AVAILABLE = False

try:
    from services.clustering import cluster_dataframe
    _CLUSTER_AVAILABLE = True
except ImportError:
    _CLUSTER_AVAILABLE = False

try:
    from services.forecaster import forecast_series, detect_datetime_and_numeric
    _FORECAST_AVAILABLE = True
except ImportError:
    _FORECAST_AVAILABLE = False

router = APIRouter()

# ── Constants ─────────────────────────────────────────────
MAX_RETRIES = 3   # Self-correction retry attempts


# ── Request/Response schemas ──────────────────────────────

class QueryRequest(BaseModel):
    dataset_id: str
    query: str = Field(..., max_length=500)                  # Natural language query
    graph_type: Optional[str] = "auto"  # Chart override: auto, bar, line, pie, table
    session_id: Optional[str] = None    # For conversation memory (defaults to dataset_id)


class AnomalyRequest(BaseModel):
    dataset_id: str
    contamination: float = Field(0.05, ge=0.01, le=0.5)      # Expected anomaly proportion
    numeric_cols: Optional[List[str]] = None


class ClusterRequest(BaseModel):
    dataset_id: str
    numeric_cols: Optional[List[str]] = None
    max_k: int = Field(8, ge=2, le=15)
    label_col: Optional[str] = None    # Categorical col to describe clusters


class ForecastRequest(BaseModel):
    dataset_id: str
    date_col: Optional[str] = None     # Auto-detected if None
    value_col: Optional[str] = None    # Auto-detected if None
    periods: int = Field(30, ge=1, le=365)
    freq: str = "D"                    # D=daily, W=weekly, M=monthly
    agg: str = "auto"                  # sum | mean | auto


class QueryHistoryItem(BaseModel):
    id: int
    natural_query: str
    generated_code: str | None
    is_valid: int
    result_summary: str | None
    created_at: str | None


# ── Endpoints ─────────────────────────────────────────────

@router.post("/ask", dependencies=[Depends(query_limiter)])
def ask_query(
    req: QueryRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Full query pipeline with self-correction retry loop.

    Steps:
    1. Load dataset (ownership checked, cached DataFrame)
    2. Generate Pandas code via LLM (with conversation memory + semantic enrichment)
    3. Validate code (AST allowlist)
    4. Execute on in-memory copy (retry with self-correction on failure)
    5. Select visualization type
    6. Generate insights
    7. Log to database
    """
    started = time.perf_counter()
    if not req.query.strip():
        raise HTTPException(status_code=400, detail="Please type a question.")

    # ── 1. Load dataset (with ownership check) ───────────
    ds = get_owned_dataset(db, req.dataset_id, current_user.id)
    df = load_dataset_df(db, ds)
    schema = json.loads(ds.schema_json) if ds.schema_json else {"columns": []}
    schema_summary = ds.schema_summary or ""
    column_names = [col["name"] for col in schema.get("columns", [])]

    # ── Determine session ID for conversation memory ───────
    session_id = req.session_id or f"{current_user.id}_{req.dataset_id}"

    # ── 2–4. Generate → Validate → Execute (with retry) ──
    generated_code = None
    explanation = None
    engine = None
    provider = None
    validation = None
    exec_result = None
    attempt = 0
    last_error = None

    while attempt < MAX_RETRIES:
        attempt += 1

        # ── 2. Generate code via LLM ──────────────────────
        if attempt == 1:
            llm_result = llm_engine.generate_code(
                req.query,
                schema_summary,
                column_names=column_names,
                session_id=session_id,
            )
        else:
            logger.info("QueryPipeline: Retry %d/%d — correcting code after: %s",
                        attempt, MAX_RETRIES, (last_error or "")[:200])
            llm_result = llm_engine.generate_code_with_correction(
                req.query,
                schema_summary,
                error_message=last_error,
                previous_code=generated_code,
                column_names=column_names,
                session_id=session_id,
            )

        generated_code = llm_result["code"]
        explanation = llm_result["explanation"]
        engine = llm_result.get("engine")
        provider = llm_result.get("provider")

        # ── 3. Validate ───────────────────────────────────
        validation = validate_query(generated_code, column_names)
        if not validation["is_valid"]:
            last_error = "; ".join(validation["errors"])
            exec_result = None
            if attempt == MAX_RETRIES:
                break
            continue

        # ── 4. Execute ────────────────────────────────────
        exec_result = execute_query(df, generated_code)
        if not exec_result["success"]:
            last_error = exec_result["error"]
            if attempt == MAX_RETRIES:
                break
            continue

        # ── Success — break out of retry loop ─────────────
        break

    # ── Handle all-retries-failed ─────────────────────────
    if not validation or not validation["is_valid"]:
        log_query(
            db=db, user_id=current_user.id,
            natural_query=req.query, generated_code=generated_code,
            is_valid=False,
            result_summary=json.dumps({"errors": validation["errors"] if validation else [last_error]}),
        )
        return {
            "success": False,
            "errors": validation["errors"] if validation else [last_error],
            "warnings": validation["warnings"] if validation else [],
            "generated_code": generated_code,
            "engine": engine,
            "retries": attempt,
        }

    if not exec_result or not exec_result["success"]:
        log_query(
            db=db, user_id=current_user.id,
            natural_query=req.query, generated_code=generated_code,
            is_valid=True,
            result_summary=json.dumps({"error": last_error}),
        )
        return {
            "success": False,
            "errors": [last_error],
            "generated_code": generated_code,
            "engine": engine,
            "retries": attempt,
        }

    # ── 5. Select visualization ───────────────────────────
    viz = select_visualization(
        data=exec_result["data"],
        columns=exec_result["columns"],
        row_count=exec_result["row_count"],
        graph_type=req.graph_type,
    )

    # ── 6. Generate insights ──────────────────────────────
    insights = generate_insights(
        data=exec_result["data"],
        columns=exec_result["columns"],
        natural_query=req.query,
        total_rows=exec_result["row_count"],
    )

    # ── 7. Log the successful query ───────────────────────
    summary_text = insights.get("summary", "")[:200] if isinstance(insights.get("summary"), str) else ""
    log_query(
        db=db, user_id=current_user.id,
        natural_query=req.query, generated_code=generated_code,
        is_valid=True, result_summary=json.dumps(summary_text),
    )

    # ── Return result ─────────────────────────────────────
    return to_json_safe({
        "success": True,
        "query": req.query,
        "dataset_id": str(ds.id),
        "generated_code": generated_code,
        "explanation": explanation,
        "engine": engine,
        "provider": provider,         # "groq", "gemini" or None (rule engine)
        "validation_warnings": validation["warnings"],
        "retries": attempt,           # How many attempts it took (self-correction)
        "elapsed_ms": int((time.perf_counter() - started) * 1000),
        "result": {
            "data": exec_result["data"],
            "columns": exec_result["columns"],
            "row_count": exec_result["row_count"],
        },
        "visualization": viz,
        "insights": insights,
        "session_id": session_id,     # Return so frontend can persist it
    })


@router.delete("/memory")
def clear_memory(
    dataset_id: str,
    current_user: User = Depends(get_current_user),
):
    """Clear the conversation memory for a session (start fresh)."""
    session_id = f"{current_user.id}_{dataset_id}"
    llm_engine.clear_memory(session_id)
    return {"message": f"Memory cleared for session: {session_id}"}


@router.post("/anomalies", dependencies=[Depends(query_limiter)])
def run_anomaly_detection(
    req: AnomalyRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Detect anomalies in the dataset using Isolation Forest.
    ML Concept: Unsupervised anomaly detection.
    """
    if not _ANOMALY_AVAILABLE:
        raise HTTPException(status_code=501, detail="Anomaly detection unavailable. Install scikit-learn.")

    ds = get_owned_dataset(db, req.dataset_id, current_user.id)
    df = load_dataset_df(db, ds)
    result = detect_anomalies(df, req.contamination, req.numeric_cols)

    return to_json_safe({
        "success": True,
        "dataset_id": req.dataset_id,
        "anomaly_result": result,
    })


@router.post("/cluster", dependencies=[Depends(query_limiter)])
def run_clustering(
    req: ClusterRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Run K-Means clustering with automatic K selection (Elbow Method).
    ML Concept: Unsupervised learning — K-Means clustering.
    """
    if not _CLUSTER_AVAILABLE:
        raise HTTPException(status_code=501, detail="Clustering unavailable. Install scikit-learn.")

    ds = get_owned_dataset(db, req.dataset_id, current_user.id)
    df = load_dataset_df(db, ds)
    result = cluster_dataframe(df, req.numeric_cols, req.max_k, req.label_col)

    return to_json_safe({
        "success": True,
        "dataset_id": req.dataset_id,
        "cluster_result": result,
    })


@router.post("/forecast", dependencies=[Depends(query_limiter)])
def run_forecast(
    req: ForecastRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Generate time-series forecast using Prophet (or linear trend fallback).
    ML Concept: Time-series forecasting.
    """
    if not _FORECAST_AVAILABLE:
        raise HTTPException(status_code=501, detail="Forecasting unavailable. Install prophet.")

    ds = get_owned_dataset(db, req.dataset_id, current_user.id)
    df = load_dataset_df(db, ds)

    # ── Auto-detect date and value columns if not specified ──
    date_col = req.date_col or None
    value_col = req.value_col or None

    if not date_col or not value_col:
        auto = detect_datetime_and_numeric(df)
        if not auto:
            raise HTTPException(
                status_code=400,
                detail="Could not auto-detect a date column and a numeric column. "
                       "Please choose them explicitly.",
            )
        date_col = date_col or auto["date_col"]
        value_col = value_col or auto["value_col"]

    for col in (date_col, value_col):
        if col not in df.columns:
            raise HTTPException(status_code=400, detail=f"Column '{col}' does not exist in this dataset.")

    result = forecast_series(df, date_col, value_col, req.periods, req.freq, req.agg)

    return to_json_safe({
        "success": "error" not in result,
        "dataset_id": req.dataset_id,
        "date_col": date_col,
        "value_col": value_col,
        "forecast_result": result,
    })


@router.get("/history")
def query_history(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Get the authenticated user's query history."""
    entries = get_user_history(db, user_id=current_user.id)
    return [
        {
            "id": e.id,
            "natural_query": e.natural_query,
            "generated_code": e.generated_code,
            "is_valid": e.is_valid,
            "result_summary": e.result_summary,
            "created_at": e.created_at.isoformat() if e.created_at else None,
        }
        for e in entries
    ]


@router.delete("/history")
def clear_history(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Delete the authenticated user's query history."""
    deleted = db.query(QueryLog).filter(QueryLog.user_id == current_user.id).delete()
    db.commit()
    return {"message": "History cleared", "deleted": deleted}
