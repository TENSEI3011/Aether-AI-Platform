"""
============================================================
Query Executor — Executes validated Pandas code safely
============================================================
Key safety measures:
  1. Operates on an IN-MEMORY COPY of the DataFrame
  2. Re-checks the code against the AST allowlist (defence in depth)
  3. Runs with a restricted set of builtins — no open, __import__,
     getattr, eval, exec, ...
  4. Returns structured, JSON-safe results (NaN/inf → null)

ENHANCED:
  ✅ Multi-line code support — LLMs frequently generate
     multi-statement code (e.g. intermediate variables).
     ast introspection captures the last expression or
     assignment automatically without breaking on either.
  ✅ Index-preserving output — results such as df.describe()
     keep their row labels as a column.
============================================================
"""

import ast
import builtins
import json
import math
from typing import Dict, Any

import numpy as np
import pandas as pd

from services.query_validator import check_ast_safety, SAFE_BUILTIN_NAMES

MAX_RESULT_ROWS = 500

# Only these builtins exist inside the sandbox
_SAFE_BUILTINS = {
    name: getattr(builtins, name)
    for name in SAFE_BUILTIN_NAMES
    if hasattr(builtins, name)
}


def _is_single_expression(code: str) -> bool:
    """Return True if code is a single evaluable expression."""
    try:
        ast.parse(code, mode="eval")
        return True
    except SyntaxError:
        return False


def _get_last_result(code: str, exec_namespace: dict):
    """
    Execute multi-line code and return the value of the last statement.

    Strategy:
      - If last statement is an Expr (bare expression), evaluate it directly.
      - If last statement is an Assign, return the value of the assigned name.
      - Otherwise return None (result captured from namespace).
    """
    tree = ast.parse(code)
    if not tree.body:
        return None

    last_stmt = tree.body[-1]

    if isinstance(last_stmt, ast.Expr):
        # Run everything except the last line, then evaluate it
        body = ast.Module(body=tree.body[:-1], type_ignores=[])
        exec(compile(body, "<query>", "exec"), exec_namespace)
        return eval(
            compile(ast.Expression(body=last_stmt.value), "<query>", "eval"),
            exec_namespace,
        )

    if isinstance(last_stmt, ast.Assign):
        # Last line is an assignment — run all code then return the assigned var
        exec(compile(tree, "<query>", "exec"), exec_namespace)
        targets = last_stmt.targets
        if targets and isinstance(targets[0], ast.Name):
            return exec_namespace.get(targets[0].id)
        return None

    # Fallback: run all code, look for common result variable names
    exec(compile(tree, "<query>", "exec"), exec_namespace)
    for name in ("result", "output", "df_result", "out"):
        if name in exec_namespace:
            return exec_namespace[name]
    return None


def _json_scalar(value):
    """Convert numpy / pandas scalars to JSON-safe Python values."""
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return None
    if isinstance(value, (pd.Timestamp, pd.Timedelta, pd.Period)):
        return str(value)
    if value is pd.NaT or value is pd.NA:
        return None
    return value


def _jsonable_column(series: pd.Series) -> pd.Series:
    """Periods (to_period('M')) and intervals (pd.cut) become readable labels: '2024-01', '(18, 32]'."""
    if isinstance(series.dtype, (pd.PeriodDtype, pd.IntervalDtype)):
        return series.astype(str)
    if series.dtype == object or isinstance(series.dtype, pd.CategoricalDtype):
        labelled = series.astype(object).map(
            lambda v: str(v) if isinstance(v, (pd.Period, pd.Interval)) else v)
        if not labelled.equals(series.astype(object)):
            return labelled
    return series


def _frame_to_payload(frame: pd.DataFrame, total_rows: int) -> Dict[str, Any]:
    """Serialise a DataFrame into the API result shape."""
    frame = frame.copy()

    # Flatten MultiIndex columns: ('salary', 'mean') → 'salary_mean'
    if isinstance(frame.columns, pd.MultiIndex):
        frame.columns = [
            "_".join(str(part) for part in col if str(part) != "")
            for col in frame.columns
        ]

    # Keep meaningful row labels (describe(), groupby without reset_index);
    # drop plain integer positions (e.g. the index of a filtered frame).
    idx = frame.index
    has_labels = (
        isinstance(idx, pd.MultiIndex)
        or any(n is not None for n in idx.names)
        or not pd.api.types.is_integer_dtype(idx)
    )
    if has_labels:
        try:
            frame = frame.reset_index()
        except ValueError:
            frame = frame.reset_index(drop=True)

    frame.columns = [str(c) for c in frame.columns]
    # De-duplicate column names (JSON object keys must be unique)
    seen: Dict[str, int] = {}
    unique_cols = []
    for col in frame.columns:
        if col in seen:
            seen[col] += 1
            unique_cols.append(f"{col}_{seen[col]}")
        else:
            seen[col] = 0
            unique_cols.append(col)
    frame.columns = unique_cols

    truncated = frame.head(MAX_RESULT_ROWS).copy()
    for col in truncated.columns:
        truncated[col] = _jsonable_column(truncated[col])
    return {
        "success": True,
        "data": json.loads(truncated.to_json(orient="records", date_format="iso")),
        "columns": list(truncated.columns),
        "row_count": int(total_rows),
        "error": None,
    }


def execute_query(df: pd.DataFrame, code: str) -> Dict[str, Any]:
    """
    Execute a validated Pandas code string on a COPY of the DataFrame.

    Handles both single-expression and multi-line code from the LLM.
    Returns a structured result dict.

    Parameters:
        df: The original DataFrame (will NOT be mutated)
        code: Validated Pandas code string

    Returns:
        {
            "success": bool,
            "data": list of dicts (table rows),
            "columns": list of column names,
            "row_count": int,
            "error": str or None
        }
    """
    safe, violations = check_ast_safety(code or "")
    if not safe:
        return {
            "success": False,
            "data": [],
            "columns": [],
            "row_count": 0,
            "error": "Code rejected by safety check: " + "; ".join(violations),
        }

    try:
        df_copy = df.copy()
        exec_namespace = {
            "df": df_copy,
            "pd": pd,
            "np": np,
            "__builtins__": dict(_SAFE_BUILTINS),
        }

        # ── Execute ───────────────────────────────────────────────
        if _is_single_expression(code):
            # Fast path: single expression
            result = eval(compile(code, "<query>", "eval"), exec_namespace)
        else:
            # Multi-line path: exec + capture last result
            result = _get_last_result(code, exec_namespace)

        # ── Format result ─────────────────────────────────────────
        if isinstance(result, pd.DataFrame):
            return _frame_to_payload(result, len(result))

        if isinstance(result, pd.Series):
            name = str(result.name) if result.name is not None else "value"
            frame = result.to_frame(name=name)
            frame.index = frame.index.set_names(
                [n if n is not None and str(n) != name else "index" for n in frame.index.names]
            )
            frame = frame.reset_index()
            payload = _frame_to_payload(frame, len(result))
            # Keep the historical contract: 2-column series results use "value"
            if len(payload["columns"]) == 2 and payload["columns"][1] != "value":
                old = payload["columns"][1]
                payload["columns"][1] = "value"
                for row in payload["data"]:
                    row["value"] = row.pop(old, None)
            return payload

        if isinstance(result, (pd.Index, np.ndarray, list, tuple, set)):
            values = list(result)
            frame = pd.DataFrame({"value": values})
            return _frame_to_payload(frame, len(values))

        if isinstance(result, dict):
            frame = pd.DataFrame({"key": [str(k) for k in result], "value": list(result.values())})
            return _frame_to_payload(frame, len(frame))

        if result is None:
            return {
                "success": False,
                "data": [],
                "columns": [],
                "row_count": 0,
                "error": "Code executed but produced no output. Make sure the last line is an expression that returns a value.",
            }

        scalar = _json_scalar(result)
        if isinstance(scalar, (int, float, bool)) or scalar is None:
            value = scalar
        else:
            value = str(scalar)
        return {
            "success":   True,
            "data":      [{"value": value}],
            "columns":   ["value"],
            "row_count": 1,
            "error":     None,
        }

    except Exception as e:
        return {
            "success": False,
            "data": [],
            "columns": [],
            "row_count": 0,
            "error": f"{type(e).__name__}: {e}",
        }
