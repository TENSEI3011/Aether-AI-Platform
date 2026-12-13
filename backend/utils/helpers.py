"""
============================================================
Utility Helpers — Shared utility functions
============================================================
"""

import math
import os
from datetime import datetime, date
from typing import Any


def to_json_safe(obj: Any) -> Any:
    """
    Recursively convert a payload into strict-JSON-safe Python values:
    NaN/inf → None, numpy scalars → Python, timestamps → ISO strings.
    (Starlette rejects NaN, so a single NaN in a profile would be a 500.)
    """
    if obj is None or isinstance(obj, (str, bool, int)):
        return obj
    if isinstance(obj, float):
        return None if (math.isnan(obj) or math.isinf(obj)) else obj
    if isinstance(obj, dict):
        return {str(k): to_json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [to_json_safe(v) for v in obj]
    if isinstance(obj, (datetime, date)):
        return obj.isoformat()
    # numpy / pandas scalars without importing them here
    item = getattr(obj, "item", None)
    if callable(item):
        try:
            return to_json_safe(item())
        except (TypeError, ValueError):
            pass
    if hasattr(obj, "isoformat"):
        try:
            return obj.isoformat()
        except (TypeError, ValueError):
            pass
    if str(obj) in ("NaT", "<NA>", "nan"):
        return None
    return str(obj)


def ensure_directory(path: str) -> str:
    """Create a directory if it doesn't exist. Returns the path."""
    os.makedirs(path, exist_ok=True)
    return path


def generate_filename(original: str, prefix: str = "") -> str:
    """
    Generate a unique filename using timestamp.
    Preserves original extension.
    """
    name, ext = os.path.splitext(original)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return f"{prefix}{timestamp}_{name}{ext}"


def truncate_text(text: str, max_length: int = 200) -> str:
    """Truncate text to max_length, adding ellipsis if trimmed."""
    if len(text) <= max_length:
        return text
    return text[:max_length] + "..."
