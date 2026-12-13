"""
============================================================
Forecaster — Time-Series Prediction
============================================================
ML Concept: Time-Series Forecasting (Facebook Prophet)
Library:    prophet (install: pip install prophet)

Prophet is an additive regression model that decomposes
a time series into: trend + seasonality + holidays + error.
Uses curve fitting under the hood (Stan/PyStan MCMC).

Falls back to a simple linear trend if Prophet is unavailable.
============================================================
"""

from __future__ import annotations
import warnings
import pandas as pd
import numpy as np
from typing import Dict, Any, List, Optional

from services.feature_utils import is_id_like

# ── Try Prophet ───────────────────────────────────────────
try:
    # pyrefly: ignore [missing-import]
    from prophet import Prophet
    import logging
    logging.getLogger("prophet").setLevel(logging.WARNING)  # suppress verbose logs
    _PROPHET_AVAILABLE = True
except ImportError:
    _PROPHET_AVAILABLE = False

import logging
logger = logging.getLogger(__name__)

if not _PROPHET_AVAILABLE:
    logger.warning("Forecaster: prophet not installed — using linear trend fallback")


# ─────────────────────────────────────────────────────────
# Public API
# ─────────────────────────────────────────────────────────

# Columns whose values add up over time (forecast the period total);
# everything else (temperature, AQI, price, rating) is averaged per period.
# Ordered by preference: when auto-detecting the value column, money-like
# measures win over counts (revenue is a better default than units).
_ADDITIVE_HINTS = (
    "revenue", "sales", "amount", "total", "profit", "spend", "cost",
    "orders", "bookings", "visits", "clicks", "volume",
    "units", "quantity", "qty", "count",
)
# pandas offset aliases for each user-facing frequency
_FREQ_ALIASES = {"D": "D", "W": "W", "M": "MS"}


def _trim_partial_periods(series: pd.Series, first: pd.Timestamp, last: pd.Timestamp, freq: str) -> pd.Series:
    """
    Drop a first/last week or month that the data only partly covers (data
    starting on a Sunday, or ending mid-month). Summing a 2-day "week" next to
    7-day weeks creates an artificial dip that distorts the fitted trend.
    """
    if freq not in ("W", "M") or len(series) <= 6:
        return series
    period = "W-SUN" if freq == "W" else "M"
    first_p, last_p = first.to_period(period), last.to_period(period)
    if first.normalize() > first_p.start_time:
        series = series.iloc[1:]
    if last.normalize() < last_p.end_time.normalize():
        series = series.iloc[:-1]
    return series


def _choose_aggregation(value_col: str, agg: str) -> str:
    if agg in ("sum", "mean"):
        return agg
    name = value_col.lower()
    return "sum" if any(h in name for h in _ADDITIVE_HINTS) else "mean"


def forecast_series(
    df: pd.DataFrame,
    date_col: str,
    value_col: str,
    periods: int = 30,
    freq: str = "D",
    agg: str = "auto",
) -> Dict[str, Any]:
    """
    Generate a time-series forecast for the given date and value columns.

    Rows are first aggregated to one value per period (transactional data
    often has many rows per day), so the model always sees a proper series.

    Parameters:
        df:        Input DataFrame
        date_col:  Name of the datetime column
        value_col: Name of the numeric column to forecast
        periods:   Number of future time steps to predict
        freq:      Frequency: 'D'=daily, 'W'=weekly, 'M'=monthly
        agg:       'sum' | 'mean' | 'auto' (sum for additive measures)

    Returns:
        {
            "historical": list of {ds, y} (one point per period),
            "forecast":   list of {ds, yhat, yhat_lower, yhat_upper},
            "trend": "up" | "down" | "flat",
            "method": "prophet" | "linear_trend",
            "aggregation": "sum" | "mean",
        }
    """
    freq = freq if freq in _FREQ_ALIASES else "D"
    periods = max(1, min(int(periods), 365))
    how = _choose_aggregation(value_col, agg)

    # ── Prepare data ──────────────────────────────────────
    try:
        if date_col not in df.columns or value_col not in df.columns:
            return _error_response(f"Column not found: {date_col!r} or {value_col!r}")
        df_copy = df[[date_col, value_col]].copy()
        df_copy[date_col] = pd.to_datetime(df_copy[date_col], errors="coerce")
        df_copy[value_col] = pd.to_numeric(df_copy[value_col], errors="coerce")
        df_copy = df_copy.dropna()
        df_copy = df_copy.rename(columns={date_col: "ds", value_col: "y"})

        # One value per period; empty periods become NaN (min_count=1) and are dropped
        resampled = df_copy.set_index("ds")["y"].resample(_FREQ_ALIASES[freq])
        series = resampled.sum(min_count=1) if how == "sum" else resampled.mean()
        series = _trim_partial_periods(series.dropna(), df_copy["ds"].min(), df_copy["ds"].max(), freq)
        df_copy = series.reset_index()
        df_copy.columns = ["ds", "y"]
        df_copy = df_copy.sort_values("ds").reset_index(drop=True)
    except Exception as e:
        return _error_response(f"Data preparation failed: {e}")

    if len(df_copy) < 5:
        return _error_response(
            "Need at least 5 time periods for forecasting "
            f"(found {len(df_copy)} at '{freq}' frequency — try a finer frequency)."
        )

    # ── Run forecasting ───────────────────────────────────
    if _PROPHET_AVAILABLE:
        result = _prophet_forecast(df_copy, periods, freq)
    else:
        result = _linear_trend_forecast(df_copy, periods, freq)
    if "error" not in result:
        result["aggregation"] = how
        # A series that has never been negative (revenue, counts, AQI) cannot
        # go below zero: clip the projection and its confidence band.
        if float(df_copy["y"].min()) >= 0:
            for point in result.get("forecast", []):
                for key in ("yhat", "yhat_lower", "yhat_upper"):
                    if key in point and point[key] is not None and point[key] < 0:
                        point[key] = 0.0
    return result


def detect_datetime_and_numeric(df: pd.DataFrame) -> Optional[Dict[str, str]]:
    """
    Auto-detect the best (date_col, value_col) pair for forecasting.
    Returns None if no suitable pair is found.
    """
    datetime_cols = []
    numeric_cols = []

    for col in df.columns:
        if pd.api.types.is_datetime64_any_dtype(df[col]):
            datetime_cols.append(col)
        elif pd.api.types.is_numeric_dtype(df[col]):
            numeric_cols.append(col)
        else:
            try:
                sample = df[col].dropna().head(20)
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", UserWarning)
                    parsed = pd.to_datetime(sample, errors="coerce")
                # Only classify as datetime if >50% of values parse successfully
                if parsed.notna().sum() / max(len(sample), 1) > 0.5:
                    datetime_cols.append(col)
            except Exception:
                pass

    candidates = [c for c in numeric_cols if not is_id_like(df, c)] or numeric_cols
    if not (datetime_cols and candidates):
        return None

    def _rank(col: str) -> int:
        name = str(col).lower()
        for i, hint in enumerate(_ADDITIVE_HINTS):
            if hint in name:
                return i
        return len(_ADDITIVE_HINTS)

    # Stable sort keeps the dataset's column order among equally ranked columns
    return {"date_col": datetime_cols[0], "value_col": sorted(candidates, key=_rank)[0]}


# ─────────────────────────────────────────────────────────
# Forecasting implementations
# ─────────────────────────────────────────────────────────

def _prophet_forecast(
    df: pd.DataFrame,
    periods: int,
    freq: str,
) -> Dict[str, Any]:
    """Use Facebook Prophet for forecasting."""
    try:
        model = Prophet(
            yearly_seasonality="auto",
            weekly_seasonality="auto",
            daily_seasonality=False,
            interval_width=0.8,  # 80% confidence interval
        )
        model.fit(df)

        future = model.make_future_dataframe(periods=periods, freq=_FREQ_ALIASES.get(freq, "D"))
        forecast = model.predict(future)

        # ── Historical portion ────────────────────────────
        historical = [
            {"ds": str(row["ds"].date()), "y": round(float(row["y"]), 4)}
            for _, row in df.iterrows()
        ]

        # ── Forecast (future only) ────────────────────────
        future_only = forecast[forecast["ds"] > df["ds"].max()]
        forecast_data = [
            {
                "ds": str(row["ds"].date()),
                "yhat": round(float(row["yhat"]), 4),
                "yhat_lower": round(float(row["yhat_lower"]), 4),
                "yhat_upper": round(float(row["yhat_upper"]), 4),
            }
            for _, row in future_only.iterrows()
        ]

        # ── Trend direction ───────────────────────────────
        trend_vals = forecast["trend"].values
        trend = _classify_trend(trend_vals)

        return {
            "historical": historical,
            "forecast": forecast_data,
            "trend": trend,
            "method": "prophet",
            "periods": periods,
            "frequency": freq,
        }

    except Exception as e:
        logger.warning("Forecaster: Prophet failed: %s — using linear fallback", e)
        return _linear_trend_forecast(df, periods, freq)


def _linear_trend_forecast(
    df: pd.DataFrame,
    periods: int,
    freq: str,
) -> Dict[str, Any]:
    """Simple linear regression trend fallback.

    FIX: Confidence interval is now based on the actual residual
    standard deviation from the linear fit (±1.96σ = 95% CI)
    instead of the hardcoded ±10% band which is inaccurate for
    volatile datasets.
    """
    try:
        # x = period number since the first observation (gaps keep their spacing)
        alias = _FREQ_ALIASES.get(freq, "D")
        full_range = pd.date_range(df["ds"].min(), df["ds"].max(), freq=alias)
        position = {ts: i for i, ts in enumerate(full_range)}
        x = np.array([position.get(ts, np.nan) for ts in df["ds"]], dtype=float)
        if np.isnan(x).any():  # irregular timestamps → fall back to day offsets
            step_days = {"D": 1.0, "W": 7.0, "M": 30.44}[freq if freq in ("D", "W", "M") else "D"]
            x = ((df["ds"] - df["ds"].min()).dt.total_seconds() / 86400.0 / step_days).to_numpy()
        y = df["y"].values.astype(float)
        coeffs = np.polyfit(x, y, 1)  # slope + intercept
        slope, intercept = coeffs

        # ── Compute residual std for real confidence interval ──
        y_pred = slope * x + intercept
        residuals = y - y_pred
        residual_std = float(np.std(residuals))
        z_95 = 1.96  # 95% confidence interval
        margin = z_95 * residual_std

        historical = [
            {"ds": str(row["ds"].date()), "y": round(float(row["y"]), 4)}
            for _, row in df.iterrows()
        ]

        last_ds = df["ds"].max()
        future_dates = pd.date_range(last_ds, periods=periods + 1, freq=alias)[1:]
        last_x = float(np.nanmax(x))

        forecast_data = []
        for i, future_ds in enumerate(future_dates, start=1):
            future_x = last_x + i
            yhat = float(slope * future_x + intercept)
            # Widen interval slightly as we go further into the future
            future_margin = margin * (1 + i / (periods * 2))
            forecast_data.append({
                "ds":         str(future_ds.date()),
                "yhat":       round(yhat, 4),
                "yhat_lower": round(yhat - future_margin, 4),
                "yhat_upper": round(yhat + future_margin, 4),
            })

        trend = "up" if slope > 0 else ("down" if slope < 0 else "flat")

        return {
            "historical": historical,
            "forecast":   forecast_data,
            "trend":      trend,
            "method":     "linear_trend",
            "periods":    periods,
            "frequency":  freq,
        }
    except Exception as e:
        return _error_response(f"Linear trend failed: {e}")


def _classify_trend(values: np.ndarray) -> str:
    """Classify overall trend direction from trend values."""
    if len(values) < 2:
        return "flat"
    delta = values[-1] - values[0]
    pct_change = delta / (abs(values[0]) + 1e-9)
    if pct_change > 0.05:
        return "up"
    elif pct_change < -0.05:
        return "down"
    return "flat"


def _error_response(msg: str) -> Dict[str, Any]:
    return {
        "historical": [],
        "forecast": [],
        "trend": "unknown",
        "method": "none",
        "error": msg,
    }
