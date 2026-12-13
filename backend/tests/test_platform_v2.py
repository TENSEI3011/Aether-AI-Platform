"""
============================================================
Platform v2 tests — hosting readiness, sandbox hardening,
demo mode, DB-backed storage, LLM failover, rule engine
============================================================
"""

import io
import types

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from main import app
from database.session import Base, get_db
from services.query_validator import validate_query
from services.query_executor import execute_query
from services import dataset_store
from api.rate_limit import RateLimiter

# ── Isolated database for this module ─────────────────────
_engine = create_engine("sqlite:///./test_platform_v2.db", connect_args={"check_same_thread": False})
_Session = sessionmaker(bind=_engine, autoflush=False, autocommit=False)


def _override_get_db():
    db = _Session()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture(scope="module")
def client():
    Base.metadata.drop_all(bind=_engine)
    Base.metadata.create_all(bind=_engine)
    previous = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = _override_get_db
    yield TestClient(app)
    if previous is None:
        app.dependency_overrides.pop(get_db, None)
    else:
        app.dependency_overrides[get_db] = previous


_counter = 0


def _register(client, prefix="v2user"):
    global _counter
    _counter += 1
    payload = {"username": f"{prefix}{_counter}", "email": f"{prefix}{_counter}@test.dev", "password": "Secret123!"}
    r = client.post("/api/auth/register", json=payload)
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _upload(client, headers, content: bytes, filename="data.csv"):
    return client.post("/api/datasets/upload", headers=headers,
                       files={"file": (filename, io.BytesIO(content), "text/csv")})


# ═════════════════════════════════════════════════════════
# Sandbox hardening
# ═════════════════════════════════════════════════════════

ATTACKS = [
    "pd.read_csv('/etc/passwd')",
    "pd.read_fwf('/proc/self/environ')",
    "df.to_csv('x.csv')",
    "df.apply('to_csv', path_or_buf='x.csv')",
    "df.agg({'Open': 'to_pickle'})",
    "(x for x in []).gi_frame.f_globals",
    "'{0.__class__}'.format(df)",
    "getattr(df, 'to_csv')('x')",
    "df.query('Open > 1')",
    "pd.eval('1+1')",
    "df.values.tofile('x')",
    "__builtins__['eval']('1+1')",
    "type(df)",
    "np.load('x')",
    "pd.set_option('display.max_rows', 1)",
    "'a' * 10**10",
    "df.pipe(lambda d: d.to_pickle('x'))",
    "import os",
    "df.__class__.__mro__",
    "x = df\nx.foo = 1\nx",
]


@pytest.fixture
def market_df():
    return pd.DataFrame({
        "Open": [1.0, 2.0, 3.0, np.nan],
        "Import": [5, 6, 7, 8],
        "region": ["N", "S", "N", "E"],
    })


@pytest.mark.parametrize("code", ATTACKS)
def test_attack_rejected_by_validator_and_executor(code, market_df):
    assert validate_query(code, list(market_df.columns))["is_valid"] is False
    assert execute_query(market_df, code)["success"] is False


@pytest.mark.parametrize("code", [
    "df[df['Open'] > 1]",                       # column named like the open() builtin
    "df[df['Import'] > 5]",                     # column named like the import keyword
    "df.groupby('region').agg(total=('Open', 'sum')).reset_index()",
    "np.where(df['Open'] > 1, 'hi', 'lo')",
    "filtered = df[df['Open'] > 1]\nfiltered.nlargest(2, 'Open')",
])
def test_legitimate_queries_allowed(code, market_df):
    v = validate_query(code, list(market_df.columns))
    assert v["is_valid"], v["errors"]
    assert execute_query(market_df, code)["success"]


def test_filter_values_do_not_warn_as_columns(market_df):
    v = validate_query("df[df['region'].isin(['N', 'S'])]", list(market_df.columns))
    assert v["warnings"] == []


def test_describe_keeps_statistic_labels(market_df):
    result = execute_query(market_df, "df.describe()")
    assert result["columns"][0] == "index"
    assert result["data"][1]["index"] == "mean"


def test_scalar_nan_is_json_safe():
    result = execute_query(pd.DataFrame({"a": [np.nan]}), "df['a'].mean()")
    assert result["success"] and result["data"] == [{"value": None}]


# ═════════════════════════════════════════════════════════
# Uploads, storage and datasets API
# ═════════════════════════════════════════════════════════

CSV = b"region,sales\nNorth,10\nSouth,20\nNorth,30\nEast,5\nSouth,12\n"


def test_upload_filename_is_sanitised(client):
    headers = _register(client)
    r = _upload(client, headers, CSV, filename="../../etc/evil.csv")
    assert r.status_code == 200, r.text
    assert r.json()["filename"] == "evil.csv"


def test_dataset_survives_restart(client):
    """Files live in the DB: clearing the in-memory cache must not lose data."""
    headers = _register(client)
    did = _upload(client, headers, CSV).json()["dataset_id"]
    dataset_store.evict_from_cache(int(did))
    r = client.post("/api/queries/ask", headers=headers,
                    json={"dataset_id": did, "query": "total sales by region"})
    assert r.status_code == 200 and r.json()["success"], r.text


def test_list_and_delete_dataset(client):
    headers = _register(client)
    did = _upload(client, headers, CSV).json()["dataset_id"]
    listed = client.get("/api/datasets/", headers=headers).json()
    assert listed[0]["dataset_id"] == did and listed[0]["rows"] == 5

    other = _register(client)
    assert client.delete(f"/api/datasets/{did}", headers=other).status_code == 403
    assert client.delete(f"/api/datasets/{did}", headers=headers).status_code == 200
    assert client.get(f"/api/datasets/{did}/schema", headers=headers).status_code == 404


def test_non_numeric_dataset_id_is_404(client):
    headers = _register(client)
    assert client.get("/api/datasets/abc/schema", headers=headers).status_code == 404


def test_profile_with_nan_statistics_is_valid_json(client):
    headers = _register(client)
    r = _upload(client, headers, b"name,score,empty\nalice,1,\n")
    assert r.status_code == 200, r.text


def test_legacy_encodings_and_separators(client):
    headers = _register(client)
    latin = "city;temp\nSão Paulo;25\nZürich;12\n".encode("cp1252")
    r = _upload(client, headers, latin)
    assert r.status_code == 200, r.text
    assert r.json()["profile"]["columns"] == 2


def test_samples_and_suggestions(client):
    headers = _register(client)
    samples = client.get("/api/datasets/samples", headers=headers).json()
    assert {s["key"] for s in samples} >= {"retail_sales", "employee_analytics", "city_air_quality"}
    added = client.post("/api/datasets/samples/employee_analytics", headers=headers).json()
    assert added["rows"] == 800 and added["suggestions"]
    sugg = client.get(f"/api/datasets/{added['dataset_id']}/suggestions", headers=headers).json()
    assert len(sugg["questions"]) >= 3


# ═════════════════════════════════════════════════════════
# Demo mode & auth hardening
# ═════════════════════════════════════════════════════════

def test_demo_login_creates_guest_with_dataset(client):
    r = client.post("/api/auth/demo")
    assert r.status_code == 200, r.text
    body = r.json()
    headers = {"Authorization": f"Bearer {body['access_token']}"}
    me = client.get("/api/auth/me", headers=headers).json()
    assert me["is_guest"] is True and me["username"].startswith("guest_")

    q = client.post("/api/queries/ask", headers=headers,
                    json={"dataset_id": body["dataset_id"], "query": "total revenue by region"})
    assert q.json()["success"], q.text

    # Guests have no password: password login must fail cleanly
    bad = client.post("/api/auth/login", json={"username": me["username"], "password": "!"})
    assert bad.status_code == 401


@pytest.mark.parametrize("username", ["has space", "guest_hacker", "ab", "x" * 51])
def test_register_rejects_bad_usernames(client, username):
    r = client.post("/api/auth/register",
                    json={"username": username, "email": "u@test.dev", "password": "Secret123!"})
    assert r.status_code == 422


def test_register_rejects_overlong_password(client):
    r = client.post("/api/auth/register",
                    json={"username": "longpw", "email": "longpw@test.dev", "password": "é" * 40})
    assert r.status_code == 422


def test_health_endpoint(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["database"] == "ok"


def test_rate_limiter_blocks_after_limit():
    limiter = RateLimiter("unit", limit=2, window_seconds=60)
    assert limiter.hit("k") == 0
    assert limiter.hit("k") == 0
    assert limiter.hit("k") > 0
    assert limiter.hit("other") == 0  # keys are independent


# ═════════════════════════════════════════════════════════
# Forecasting on transactional data
# ═════════════════════════════════════════════════════════

def test_forecast_aggregates_multiple_rows_per_day():
    from services.forecaster import forecast_series, detect_datetime_and_numeric
    dates = pd.to_datetime(["2024-01-01"] * 3 + ["2024-01-02"] * 2 + [f"2024-01-0{d}" for d in range(3, 10)])
    df = pd.DataFrame({"order_id": range(len(dates)), "day": dates, "revenue": 10.0})
    assert detect_datetime_and_numeric(df)["value_col"] == "revenue"  # skips order_id
    result = forecast_series(df, "day", "revenue", periods=3, freq="D")
    assert result["aggregation"] == "sum"
    assert result["historical"][0] == {"ds": "2024-01-01", "y": 30.0}
    assert len(result["historical"]) == 9
    assert [p["ds"] for p in result["forecast"]] == ["2024-01-10", "2024-01-11", "2024-01-12"]


# ═════════════════════════════════════════════════════════
# LLM engine: failover and rule-based fallback
# ═════════════════════════════════════════════════════════

class _FakeAPIError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _engine_with_fake_client(responses):
    from llm.llm_engine import LLMEngine
    engine = LLMEngine()
    engine.use_gemini = True
    engine.is_stub = False
    engine.models = ["model-a", "model-b"]
    calls = []

    def generate_content(model, contents, config):
        calls.append(model)
        outcome = responses[model]
        if isinstance(outcome, Exception):
            raise outcome
        return types.SimpleNamespace(text=outcome)

    engine.client = types.SimpleNamespace(models=types.SimpleNamespace(generate_content=generate_content))
    return engine, calls


SCHEMA = (
    "Dataset has 5 rows and 2 columns.\nColumns:\n"
    "  - region (categorical): top values: ['North', 'South'], 0 nulls, 2 unique\n"
    "  - sales (numeric): range 1-30, mean 10, 0 nulls, 5 unique. Sample: [1, 2, 3]\n"
)


def test_failover_skips_retired_model():
    engine, calls = _engine_with_fake_client({
        "model-a": _FakeAPIError(404, "models/model-a is not found"),
        "model-b": "```python\ndf.groupby('region')['sales'].sum().reset_index()\n```",
    })
    result = engine.generate_code("total sales by region", SCHEMA)
    assert result["engine"] == "model-b"
    assert result["code"].startswith("df.groupby")
    engine.generate_code("average sales", SCHEMA)
    assert calls.count("model-a") == 1  # retired after the first 404


def test_rate_limited_models_fall_back_to_rule_engine():
    engine, _ = _engine_with_fake_client({
        "model-a": _FakeAPIError(429, "RESOURCE_EXHAUSTED retryDelay: '30s'"),
        "model-b": _FakeAPIError(429, "RESOURCE_EXHAUSTED quota exceeded"),
    })
    result = engine.generate_code("average sales by region", SCHEMA)
    assert result["engine"].startswith("keyword-stub")
    assert result["code"] == "df.groupby('region')['sales'].mean().reset_index()"
    status = engine.get_status()
    assert {m["status"] for m in status["models"]} == {"cooling down"}


def test_rule_engine_whole_word_matching():
    from llm.llm_engine import LLMEngine
    engine = LLMEngine()
    schema = SCHEMA + "  - city (categorical): top values: ['Mumbai', 'Austin'], 0 nulls, 2 unique\n"
    # 'status'/'business' contain 'us' — must not trigger the US-cities filter
    assert "isin" not in engine._stub_generate("show the status of business usage", schema)["code"]
    # 'names' contains 'na' — must not trigger the missing-values branch
    assert "isnull" not in engine._stub_generate("show names", schema)["code"]
    # 'summary' contains 'sum' — must describe, not sum
    assert engine._stub_generate("summary of the data", schema)["code"] == "df.describe()"
    assert engine._stub_generate("show sales above 20", schema)["code"] == "df[df['sales'] > 20]"


# ── ML feature selection ───────────────────────────────────────────────────

def _orders_frame(n=60):
    rng = np.random.default_rng(7)
    return pd.DataFrame({
        "order_id": np.arange(1000, 1000 + n),
        "order_date": pd.date_range("2024-01-01", periods=n, freq="D"),
        "units": rng.integers(1, 9, n),
        "revenue": rng.normal(250, 40, n).round(2),
        "store": ["A", "B", "C"] * (n // 3),
        "flag": [1] * n,
    })


def test_feature_columns_skip_ids_and_constants():
    from services.feature_utils import numeric_feature_columns, is_id_like
    df = _orders_frame()
    assert numeric_feature_columns(df) == ["units", "revenue"]
    # An unnamed 1..N counter is also treated as an identifier
    counter = pd.DataFrame({"n": range(1, 101), "x": np.random.default_rng(1).normal(size=100)})
    assert is_id_like(counter, "n") and not is_id_like(counter, "x")
    # Never return nothing: fall back to every numeric column
    only_ids = pd.DataFrame({"customer_id": range(30)})
    assert numeric_feature_columns(only_ids) == ["customer_id"]


def test_clustering_and_anomalies_ignore_id_columns():
    from services.clustering import cluster_dataframe
    from services.anomaly_detector import detect_anomalies
    df = _orders_frame(90)
    clusters = cluster_dataframe(df, None, 4)
    assert "order_id" not in clusters["cluster_centers"][0]
    anomalies = detect_anomalies(df, 0.05)
    assert "order_id" not in anomalies["column_stats"]


def test_forecast_autodetect_prefers_money_over_counts():
    from services.forecaster import detect_datetime_and_numeric
    assert detect_datetime_and_numeric(_orders_frame()) == {"date_col": "order_date", "value_col": "revenue"}


# ── Rule-based engine on the demo datasets (used when Gemini is unavailable) ──

_STUB_CASES = [
    ("retail_sales", "Which channel has the highest average revenue?",
     "df.groupby('channel')['revenue'].mean().reset_index().nlargest(1, 'revenue')"),
    ("retail_sales", "which product has the most orders",
     "df['product'].value_counts().head(1).reset_index()"),
    ("employee_analytics", "How many employees left the company per department?",
     "df.groupby('department')['left_company'].sum().reset_index()"),
    ("employee_analytics", "Show employees in Bangalore with performance above 4.5",
     "df[(df['performance_score'] > 4.5) & (df['city'] == 'Bangalore')]"),
    ("employee_analytics", "What percentage of employees work remotely?",
     "(df['remote'].value_counts(normalize=True) * 100).round(2).reset_index()"
     ".rename(columns={'proportion': 'percentage'})"),
    ("employee_analytics", "which city has the most employees",
     "df['city'].value_counts().head(1).reset_index()"),
    ("city_air_quality", "Which 5 cities have the highest average AQI?",
     "df.groupby('city')['aqi'].mean().reset_index().nlargest(5, 'aqi')"),
    ("city_air_quality", "Which city had the most Severe AQI days?",
     "df[df['aqi_category'] == 'Severe']['city'].value_counts().head(1).reset_index()"),
    ("city_air_quality", "Show monthly average pm2_5 for Delhi",
     "df[df['city'] == 'Delhi'].groupby(pd.to_datetime(df['date'], errors='coerce')"
     ".dt.to_period('M').astype(str))['pm2_5'].mean().reset_index()"),
]


@pytest.mark.parametrize("dataset,question,expected", _STUB_CASES)
def test_rule_engine_answers_demo_questions(dataset, question, expected):
    from pathlib import Path
    from llm.llm_engine import LLMEngine
    from services.data_validator import load_dataframe
    from services.schema_extractor import extract_schema, generate_schema_summary
    path = Path(__file__).resolve().parents[1] / "sample_data" / f"{dataset}.csv"
    df = load_dataframe(str(path))
    code = LLMEngine()._stub_generate(question, generate_schema_summary(extract_schema(df)))["code"]
    assert code == expected
    assert validate_query(code, list(df.columns))["is_valid"]
    assert execute_query(df, code)["success"]


def test_every_demo_suggestion_runs_on_rule_engine():
    from pathlib import Path
    from llm.llm_engine import LLMEngine
    from services.data_validator import load_dataframe
    from services.schema_extractor import extract_schema, generate_schema_summary
    engine = LLMEngine()
    for key, meta in dataset_store.SAMPLE_DATASETS.items():
        df = load_dataframe(str(Path(__file__).resolve().parents[1] / "sample_data" / f"{key}.csv"))
        schema = generate_schema_summary(extract_schema(df))
        for question in meta["questions"]:
            code = engine._stub_generate(question, schema)["code"]
            result = execute_query(df, code)
            assert result["success"], (key, question, code, result.get("error"))
            assert "employee_id" not in code and "order_id" not in code, (question, code)


def test_forecast_never_projects_negative_values_for_non_negative_series():
    from services.forecaster import forecast_series
    rng = np.random.default_rng(3)
    # Spiky, non-negative daily sales: a wide band would dip below zero
    df = pd.DataFrame({
        "day": pd.date_range("2024-01-01", periods=120, freq="D"),
        "sales": np.where(rng.random(120) < 0.1, 5000, 50) + rng.integers(0, 20, 120),
    })
    result = forecast_series(df, "day", "sales", periods=14, freq="D")
    assert result["forecast"], result
    assert min(p["yhat_lower"] for p in result["forecast"]) >= 0


def test_insights_name_leader_and_laggard_for_grouped_results():
    from services.insight_generator import _statistical_insights
    data = [{"region": "East", "revenue": 692950.0}, {"region": "West", "revenue": 551711.16},
            {"region": "North", "revenue": 664803.58}]
    result = _statistical_insights(data, ["region", "revenue"])
    assert result["summary"].startswith("East has the highest 'revenue' (692,950)")
    assert any("West" in h for h in result["highlights"])
    assert not any("Most frequent" in h for h in result["highlights"])


def test_forecast_drops_partial_first_and_last_weeks():
    from services.forecaster import forecast_series
    # 2024-01-07 is a Sunday (a 1-day first week); 2024-03-05 is a Tuesday (a 2-day last week)
    days = pd.date_range("2024-01-07", "2024-03-05", freq="D")
    df = pd.DataFrame({"day": days, "sales": 100.0})
    hist = forecast_series(df, "day", "sales", periods=2, freq="W", agg="sum")["historical"]
    assert hist[0]["ds"] == "2024-01-14" and hist[-1]["ds"] == "2024-03-03"
    assert {p["y"] for p in hist} == {700.0}   # only full 7-day weeks remain
