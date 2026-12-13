"""
============================================================
Feature Utilities — choosing meaningful numeric columns
============================================================
Row identifiers (order_id, a 1..N counter, ...) are numeric
but carry no signal: including them makes clustering split
rows by insertion order and makes anomaly detection flag the
first/last rows. The ML services use these helpers to pick
model features when the caller does not name columns.
============================================================
"""

from typing import List

import pandas as pd


def is_id_like(df: pd.DataFrame, col: str) -> bool:
    """Return True when a column looks like a row identifier rather than a measure."""
    name = str(col).strip().lower()
    if name in ("id", "index", "row", "row_id", "rownum", "row_number") or name.startswith("unnamed:"):
        return True
    if name.endswith(("_id", " id", "-id")) or name.startswith(("id_", "id ")):
        return True
    series = df[col].dropna()
    if not pd.api.types.is_integer_dtype(series) or len(series) <= 20:
        return False
    # A unique, strictly ordered integer column is almost always a counter
    return bool(series.is_unique and (series.is_monotonic_increasing or series.is_monotonic_decreasing))


def numeric_feature_columns(df: pd.DataFrame) -> List[str]:
    """
    Numeric, non-boolean columns that are usable as model features:
    ID-like and constant columns are dropped. Falls back to every
    numeric column if filtering would leave nothing.
    """
    numeric = [
        c for c in df.select_dtypes(include=["number"]).columns
        if not pd.api.types.is_bool_dtype(df[c])
    ]
    useful = [
        c for c in numeric
        if not is_id_like(df, c) and df[c].nunique(dropna=True) > 1
    ]
    return useful or numeric
