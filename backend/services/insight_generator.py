"""
============================================================
Insight Generator — AI-powered textual insights
============================================================
PRIMARY:  Google Gemini generates natural language insights
FALLBACK: Statistical analysis (max/min/trend highlights)

Upgraded to use Gemini when GEMINI_API_KEY is available.
============================================================
"""

import logging
import numpy as np
import pandas as pd
from typing import Dict, Any, List

logger = logging.getLogger(__name__)

from core.config import settings


def generate_insights(
    data: List[Dict],
    columns: List[str],
    natural_query: str = "",
) -> Dict[str, Any]:
    """
    Analyse the query result and produce textual insights.

    Uses Gemini AI when GEMINI_API_KEY is set.
    Falls back to statistical analysis otherwise.

    Returns:
        {
            "summary": str,
            "highlights": list of str,
            "row_count": int,
            "engine": str   ("gemini" or "statistical")
        }
    """
    if not data or not columns:
        return {
            "summary": "No data available to generate insights.",
            "highlights": [],
            "row_count": 0,
            "engine": "none",
        }

    # ── Reuse the singleton LLMEngine (shared quota, cache and model failover) ──
    from llm.llm_engine import llm_engine

    # ── Also build the statistical highlights (always computed) ──
    statistical = _statistical_insights(data, columns)

    if llm_engine.use_gemini and settings.AI_INSIGHTS_ENABLED:
        try:
            prompt = _build_insight_prompt(natural_query, data, columns)
            ai_summary = llm_engine.generate_text(prompt, temperature=0.3, max_output_tokens=1024)
            if ai_summary:
                return {
                    "summary": ai_summary,
                    "highlights": statistical["highlights"],  # keep stats too
                    "row_count": len(data),
                    "engine": "gemini",
                }
        except Exception as e:
            logger.warning("InsightGenerator: Gemini error: %s — using statistical fallback", e)

    # ── Statistical fallback ──────────────────────────────
    return {**statistical, "engine": "statistical"}


# ─────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────

def _build_insight_prompt(natural_query: str, data: List[Dict], columns: List[str]) -> str:
    """Build a concise Gemini prompt using column statistics (not raw rows).

    Using aggregated stats instead of raw rows gives Gemini richer signal
    in fewer tokens: the model can cite real numbers without wading through
    potentially noisy individual records.
    """
    df = pd.DataFrame(data)
    stats_lines = []

    for col in columns:
        if col not in df.columns:
            continue
        series = df[col].dropna()
        if series.empty:
            continue
        if pd.api.types.is_numeric_dtype(series):
            stats_lines.append(
                f"  {col} (numeric): min={series.min():.2f}, max={series.max():.2f}, "
                f"mean={series.mean():.2f}, std={series.std():.2f}"
            )
        else:
            top = series.value_counts().head(3)
            top_str = ", ".join(f"'{v}' ({c}x)" for v, c in top.items())
            stats_lines.append(f"  {col} (categorical): top values — {top_str}")

    stats_block = "\n".join(stats_lines) if stats_lines else "(no stats available)"

    return f"""You are a concise data analyst. A user asked: "{natural_query or 'Analyse this data'}"

The query result has {len(data)} rows and {len(columns)} columns.
Column statistics (use these exact numbers in your response):
{stats_block}

Write EXACTLY 3 bullet points (each starting with •). Each bullet must:
  1. Cite at least one specific number from the statistics above
  2. Be under 35 words
  3. Be directly relevant to the user's question

Format:
• [Key finding with a specific number]
• [Trend or comparison with a specific number]
• [Actionable insight or recommendation]

Do not include any other text before or after the 3 bullets."""


def _fmt(value: Any) -> str:
    """Human-friendly number: 692950.0 -> '692,950', 0.07099 -> '0.071', 4.15 -> '4.15'."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return str(value)
    if v != v:  # NaN
        return "n/a"
    if abs(v) >= 1000:
        return f"{v:,.0f}"
    if v == int(v):
        return f"{int(v)}"
    if abs(v) >= 1:
        return f"{v:,.2f}"
    return f"{v:.3g}"


def _as_dates(series: pd.Series) -> pd.Series:
    """Parse labels such as '2024-01' or '2024-01-31' as dates (NaT where not a date)."""
    if pd.api.types.is_datetime64_any_dtype(series):
        return series
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return pd.to_datetime(series.astype(str).str.slice(0, 10), errors="coerce")


def _label(col: str, value: Any) -> str:
    """Display a group label; true/false labels read as 'remote = True'."""
    if isinstance(value, (bool, np.bool_)):
        return f"{col} = {value}"
    return str(value)


def _trend_sentence(col: str, trend: str) -> str:
    article = "an" if trend == "upward" else "a"
    return f"'{col}' shows {article} {trend} trend"


def _trend_phrase(series: pd.Series) -> str:
    """'upward' / 'downward' / '' comparing the first and last third of a series."""
    if len(series) < 3:
        return ""
    third = max(len(series) // 3, 1)
    first, last = series.head(third).mean(), series.tail(third).mean()
    if first == 0:
        return ""
    if last > first * 1.1:
        return "upward"
    if last < first * 0.9:
        return "downward"
    return ""


def _statistical_insights(data: List[Dict], columns: List[str]) -> Dict[str, Any]:
    """
    Rule-based insights used when Gemini is unavailable (and as extra highlights).
    Recognises three result shapes:
      * grouped    one label per row + numbers  -> leader, laggard, spread
      * time series date-like labels + numbers  -> growth and peak
      * rows / single values                     -> per-column ranges and trends
    """
    df = pd.DataFrame(data)
    row_count = len(df)
    highlights: List[str] = []
    summary = f"The result contains {row_count} row(s) and {len(columns)} column(s)."

    numeric_cols = [c for c in df.select_dtypes(include=["number"]).columns
                    if not pd.api.types.is_bool_dtype(df[c])]
    label_cols = [c for c in df.columns if c not in numeric_cols]

    # ── Single value: "df['revenue'].sum()" ─────────────────
    if row_count == 1 and len(numeric_cols) == 1 and not label_cols:
        value = df[numeric_cols[0]].iloc[0]
        return {
            "summary": f"The answer is {_fmt(value)}.",
            "highlights": [f"'{numeric_cols[0]}' = {_fmt(value)}"],
            "row_count": 1,
        }

    label = label_cols[0] if len(label_cols) == 1 else None
    is_grouped = bool(label and numeric_cols and row_count >= 2 and df[label].is_unique)
    dates = _as_dates(df[label]) if is_grouped else None
    is_time = bool(is_grouped and row_count >= 3 and dates.notna().mean() >= 0.8)

    if is_time:
        # ── Time series: growth from first to last period, peak period ──
        order = dates.argsort(kind="stable")
        ts = df.iloc[order].reset_index(drop=True)
        for col in numeric_cols[:3]:
            series = ts[col].dropna()
            if series.empty:
                continue
            peak = ts.loc[series.idxmax()]
            trend = _trend_phrase(series)
            start_v, end_v = series.iloc[0], series.iloc[-1]
            change = f" ({(end_v - start_v) / abs(start_v) * 100:+.1f}% from first to last period)" if start_v else ""
            highlights.append(f"'{col}' peaked at {_fmt(peak[col])} in {_label(label, peak[label])}")
            if trend:
                highlights.append(_trend_sentence(col, trend) + change)
            else:
                highlights.append(f"'{col}' is broadly flat{change}")
        first_col = numeric_cols[0]
        summary = (f"{row_count} periods from {ts[label].iloc[0]} to {ts[label].iloc[-1]}; "
                   f"'{first_col}' peaked at {_fmt(ts[first_col].max())}.")

    elif is_grouped:
        # ── Grouped result: who leads, who lags, how far apart ──
        for col in numeric_cols[:3]:
            series = df[col].dropna()
            if series.empty:
                continue
            top, bottom = df.loc[series.idxmax()], df.loc[series.idxmin()]
            mean = series.mean()
            highlights.append(f"Highest '{col}': {_label(label, top[label])} ({_fmt(top[col])})")
            if row_count > 1:
                highlights.append(f"Lowest '{col}': {_label(label, bottom[label])} ({_fmt(bottom[col])})")
            if mean and row_count > 2:
                highlights.append(
                    f"{_label(label, top[label])} is {(top[col] - mean) / abs(mean) * 100:.1f}% above the average "
                    f"'{col}' of {_fmt(mean)} across {row_count} '{label}' values")
        col = numeric_cols[0]
        series = df[col]
        top, bottom = df.loc[series.idxmax()], df.loc[series.idxmin()]
        if row_count == 1:
            summary = f"{_label(label, top[label])}: {_fmt(top[col])} '{col}'."
        else:
            summary = (f"{_label(label, top[label])} has the highest '{col}' ({_fmt(top[col])}) and "
                       f"{_label(label, bottom[label])} "
                       f"the lowest ({_fmt(bottom[col])}) across {row_count} '{label}' values.")

    else:
        # ── Rows: per-column ranges, trends and dominant categories ──
        for col in numeric_cols[:4]:
            series = df[col].dropna()
            if series.empty:
                continue
            highlights.append(f"'{col}': max = {_fmt(series.max())}, min = {_fmt(series.min())}, "
                              f"average = {_fmt(series.mean())}")
            # Row order is only meaningful as a sequence when there are no labels
            trend = _trend_phrase(series) if not label_cols else ""
            if trend:
                highlights.append(_trend_sentence(col, trend))
        for col in label_cols[:2]:
            counts = df[col].astype(str).value_counts()
            if not counts.empty and counts.iloc[0] > 1:
                highlights.append(f"Most frequent '{col}': '{counts.index[0]}' "
                                  f"({int(counts.iloc[0])} of {row_count} rows)")
        if numeric_cols:
            summary += f" Numeric columns analysed: {', '.join(map(str, numeric_cols[:4]))}."

    return {
        "summary": summary,
        "highlights": highlights,
        "row_count": row_count,
    }
