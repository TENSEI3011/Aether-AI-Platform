"""
============================================================
LLM Engine — Generates Pandas code from natural language
============================================================
PRIMARY:  Google Gemini (model configurable, default Flash-Lite)
          with automatic multi-model failover
FALLBACK: Rule-based keyword engine (no API key / quota exhausted)

ENHANCEMENTS:
  ✅ Multi-model failover — if a model is retired (404), rate
     limited (429) or out of daily quota, the next model in
     GEMINI_FALLBACK_MODELS is tried automatically.
  ✅ Quota guard — per-model daily budget + cooldowns that honour
     the API's retry delay, so the free tier is never hammered.
  ✅ Conversation Memory (Multi-turn ICL) — last N Q&A pairs
     are injected into the prompt for context-aware queries.
  ✅ Semantic Column Matching — uses MiniLM embeddings (when
     installed) to find the closest column name.
  ✅ Self-Correction Retry — on code failure, the error is
     fed back to Gemini to get a corrected version.
  ✅ Response cache — identical questions don't spend quota.

IMPORTANT:
  - The LLM ONLY generates code strings
  - It NEVER executes code
  - All output passes through the validation layer
============================================================
"""

import os
import re
import time
import hashlib
import logging
import threading
from datetime import date
from typing import Dict, Any, List, Optional, Tuple
from collections import deque, OrderedDict

logger = logging.getLogger(__name__)

# ── Response cache (saves API calls for duplicate queries) ────
_RESPONSE_CACHE: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
_CACHE_MAX_SIZE = 200

# ── Daily usage per model: {"YYYY-MM-DD": {model: count}} ────
_daily_usage: Dict[str, Dict[str, int]] = {}
_usage_lock = threading.Lock()

# -- google.genai SDK --
try:
    from google import genai
    from google.genai import types as genai_types
    _GEMINI_SDK_AVAILABLE = True
except ImportError:
    _GEMINI_SDK_AVAILABLE = False

# -- Semantic matching (optional, enhances column resolution) --
try:
    from services.semantic_matcher import enrich_schema_with_semantic_matches
    _SEMANTIC_AVAILABLE = True
except ImportError:
    _SEMANTIC_AVAILABLE = False

from core.config import settings


class LLMUnavailableError(RuntimeError):
    """Raised when no Gemini model can serve the request right now."""


# ── Conversation History Entry ────────────────────────────
class ConversationTurn:
    """Represents one round of Q&A in a conversation."""
    def __init__(self, query: str, code: str, explanation: str):
        self.query = query
        self.code = code
        self.explanation = explanation

    def to_prompt_str(self) -> str:
        """Serialize this turn to a human-readable string for LLM prompt injection."""
        return f"User asked: \"{self.query}\"\nGenerated: {self.code}"


def _plural_forms(word: str) -> str:
    """Regex for a word and its simple plurals: city -> city|cities, region -> region|regions."""
    forms = [re.escape(word) + "(?:s|es)?"]
    if len(word) > 2 and word.endswith("y"):
        forms.append(re.escape(word[:-1]) + "ies")
    return "(?:" + "|".join(forms) + ")"


# Nouns that mean "count the rows" in "which city has the most employees / days"
_COUNT_NOUNS = re.compile(
    r"\b(?:most|fewest|least|highest number of|lowest number of)\b(?:\s+[\w-]+){0,2}?\s+"
    r"(?:days|times|rows|records|entries|employees|people|staff|customers|users|cases|members|students|patients)\b")

_PERIODS = {"daily": "D", "weekly": "W", "monthly": "M", "yearly": "Y", "annual": "Y", "annually": "Y"}


def _looks_like_id(col: str) -> bool:
    """Identifier columns (employee_id, id, order id) are never useful groupings."""
    name = col.lower()
    return name == "id" or name.endswith(("_id", " id", "-id")) or name.startswith(("id_", "id "))


# Measures that are naturally summed when ranking groups; others are averaged
_ADDITIVE_MEASURES = ("revenue", "sales", "amount", "total", "profit", "cost", "spend",
                      "units", "quantity", "qty", "count", "orders", "volume", "visits")


def _words(*forms: str) -> re.Pattern:
    """Whole-word matcher, e.g. _words('sum', 'total') matches 'total' but not 'summary'."""
    return re.compile(r"\b(?:" + "|".join(forms) + r")\b")


# Keyword groups for the rule-based fallback (whole words only)
_KW = {
    "missing":     _words("missing", "null", "nulls", "nan", "na", "empty", "blank"),
    "unique":      _words("unique", "distinct"),
    "how_many":    _words("how many", "number of", "count", "counts", "count of"),
    "correlation": _words("correlation", "correlations", "correlate", "correlated", "relationship"),
    "describe":    _words("describe", "summary", "summarize", "summarise", "statistics", "stats", "overview"),
    "average":     _words("average", "averages", "mean", "avg"),
    "sum":         _words("sum", "total", "totals"),
    "group":       _words("by", "per", "each", "group", "grouped", "across", "for every"),
    "frequent":    _words("most common", "most frequent", "most popular", "popular", "frequency", "frequencies"),
    "max":         _words("max", "maximum", "highest", "top", "largest", "biggest", "best", "most"),
    "min":         _words("min", "minimum", "lowest", "bottom", "smallest", "worst", "least", "fewest"),
    "anomaly":     _words("anomaly", "anomalies", "anomalous", "outlier", "outliers", "unusual"),
    "trend":       _words("forecast", "predict", "prediction", "future", "trend", "trends",
                          "over time", "timeline", "time series", "monthly", "daily", "weekly", "yearly"),
    "cluster":     _words("cluster", "clusters", "clustering", "segment", "segments"),
    "distribution": _words("distribution", "spread", "breakdown", "share", "percentage", "proportion"),
    "percentage":  _words("percentage", "percent", "proportion", "share"),
    "compare":     _words("compare", "comparison", "versus", "vs"),
    "show":        _words("show", "display", "list", "view", "see", "give", "filter", "only",
                          "where", "rows", "records", "preview", "sample"),
}

_COMPARATORS = [
    (re.compile(r"(?:>=|at least|no less than)\s*(-?\d[\d,]*\.?\d*)"), ">="),
    (re.compile(r"(?:<=|at most|no more than)\s*(-?\d[\d,]*\.?\d*)"), "<="),
    (re.compile(r"(?:>|greater than|more than|above|over|exceeds?|higher than)\s*(-?\d[\d,]*\.?\d*)"), ">"),
    (re.compile(r"(?:<|less than|fewer than|below|under|lower than)\s*(-?\d[\d,]*\.?\d*)"), "<"),
    (re.compile(r"(?:==|=|equals?|equal to|is exactly)\s*(-?\d[\d,]*\.?\d*)"), "=="),
]

# Maps a geography keyword → (country name, known cities)
_GEO_FILTERS = [
    (_words("indian", "india"), ("India", [
        "Mumbai", "Delhi", "Bangalore", "Chennai", "Kolkata", "Hyderabad", "Pune",
        "Ahmedabad", "Jaipur", "Lucknow", "Surat", "Kanpur", "Nagpur", "Visakhapatnam",
        "Bhopal", "Patna", "Vadodara", "Indore", "Coimbatore", "Kochi", "Guwahati",
        "Chandigarh", "Srinagar", "Mysore", "Agra", "Nashik", "Varanasi", "Rajkot",
        "Amritsar", "Vijayawada"])),
    (re.compile(r"\b(?:american|usa|united states)\b|\bus (?:cities|city|states?)\b"), ("United States", [
        "New York", "Los Angeles", "Chicago", "Houston", "Phoenix", "Philadelphia",
        "San Antonio", "San Diego", "Dallas", "San Jose", "Austin", "Jacksonville"])),
    (_words("chinese", "china"), ("China", [
        "Shanghai", "Beijing", "Guangzhou", "Shenzhen", "Chengdu", "Tianjin", "Wuhan",
        "Chongqing", "Nanjing", "Xi'an"])),
    (_words("japanese", "japan"), ("Japan", [
        "Tokyo", "Osaka", "Yokohama", "Nagoya", "Sapporo", "Kobe", "Kyoto", "Fukuoka",
        "Kawasaki", "Saitama"])),
    (_words("brazilian", "brazil"), ("Brazil", [
        "São Paulo", "Rio de Janeiro", "Belo Horizonte", "Brasília", "Fortaleza",
        "Salvador", "Manaus", "Curitiba"])),
]
_GEO_COLUMN_HINTS = ("city", "country", "location", "place", "town", "nation")


def _extract_code(raw: str) -> str:
    """Pull the code out of a model response (handles ``` fences and labels)."""
    raw = (raw or "").strip()
    fenced = re.search(r"```(?:python|py)?\s*\n?(.*?)```", raw, re.DOTALL)
    code = fenced.group(1) if fenced else raw
    code = re.sub(r"^\s*(?:code|answer|python)\s*:\s*", "", code.strip(), flags=re.IGNORECASE)
    return code.strip().strip("`").strip()


class LLMEngine:
    """
    LLM integration for natural-language → Pandas code generation.

    Uses Google Gemini when GEMINI_API_KEY is set, trying each model in
    settings.gemini_models until one succeeds. Falls back to a rule-based
    keyword engine when no key is set or every model is unavailable.
    """

    def __init__(self, memory_size: int = 5):
        self.api_key = (os.getenv("GEMINI_API_KEY") or "").strip()

        self.use_gemini = _GEMINI_SDK_AVAILABLE and bool(self.api_key)
        self.is_stub = not self.use_gemini
        self.models: List[str] = settings.gemini_models
        self.key_invalid = False
        self.last_model_used: Optional[str] = None
        self.last_error: Optional[str] = None

        # Per-model health: retired models and rate-limit cooldowns
        self._retired_models: set = set()
        self._cooldown_until: Dict[str, float] = {}

        # ── Conversation Memory ───────────────────────────
        self._memory: Dict[str, deque] = {}
        self._memory_size = memory_size

        if self.use_gemini:
            try:
                http_options = genai_types.HttpOptions(timeout=30_000)  # milliseconds
                self.client = genai.Client(api_key=self.api_key, http_options=http_options)
            except Exception:  # older SDKs without HttpOptions
                self.client = genai.Client(api_key=self.api_key)
            logger.info("LLMEngine: Gemini active | models: %s", ", ".join(self.models))
            if not self.api_key.startswith("AIza"):
                logger.warning(
                    "LLMEngine: GEMINI_API_KEY does not look like a Gemini API key "
                    "(keys from https://aistudio.google.com/apikey start with 'AIza'); "
                    "Google may reject it and the rule-based engine will be used.")
            if _SEMANTIC_AVAILABLE:
                logger.info("LLMEngine: Semantic column matching enabled")
        else:
            self.client = None
            if not _GEMINI_SDK_AVAILABLE:
                logger.warning("LLMEngine: google-genai not installed — using keyword engine")
            else:
                logger.warning("LLMEngine: GEMINI_API_KEY not set — using keyword engine")

    # ---------------------------------------------------------
    # Quota helpers
    # ---------------------------------------------------------

    @staticmethod
    def _usage_today() -> Dict[str, int]:
        return _daily_usage.setdefault(str(date.today()), {})

    def _quota_used(self, model: str) -> int:
        return self._usage_today().get(model, 0)

    def _quota_used_today(self) -> int:
        """Total Gemini calls made today across all models."""
        return sum(self._usage_today().values())

    def _increment_quota(self, model: str) -> None:
        with _usage_lock:
            today = str(date.today())
            # Drop stale days so the dict never grows unbounded
            for day in [d for d in _daily_usage if d != today]:
                del _daily_usage[day]
            usage = _daily_usage.setdefault(today, {})
            usage[model] = usage.get(model, 0) + 1

    def _model_available(self, model: str) -> bool:
        return (
            model not in self._retired_models
            and self._cooldown_until.get(model, 0) <= time.time()
            and self._quota_used(model) < settings.GEMINI_DAILY_LIMIT
        )

    def _gemini_ready(self) -> bool:
        return self.use_gemini and not self.key_invalid and any(
            self._model_available(m) for m in self.models
        )

    # ---------------------------------------------------------
    # Cache helpers
    # ---------------------------------------------------------

    @staticmethod
    def _cache_key(*parts: str) -> str:
        return hashlib.sha256("|".join(parts).encode()).hexdigest()

    @staticmethod
    def _get_cached(cache_key: str) -> Optional[Dict[str, Any]]:
        hit = _RESPONSE_CACHE.get(cache_key)
        if hit:
            _RESPONSE_CACHE.move_to_end(cache_key)
            logger.info("LLMEngine: Cache HIT — skipping API call (quota preserved)")
            cached = dict(hit)
            cached["engine"] = f"{hit['engine']} (cached)"
            return cached
        return None

    @staticmethod
    def _store_cache(cache_key: str, result: Dict[str, Any]) -> None:
        _RESPONSE_CACHE[cache_key] = dict(result)
        _RESPONSE_CACHE.move_to_end(cache_key)
        while len(_RESPONSE_CACHE) > _CACHE_MAX_SIZE:
            _RESPONSE_CACHE.popitem(last=False)

    # ---------------------------------------------------------
    # Gemini transport with failover
    # ---------------------------------------------------------

    def _handle_api_error(self, model: str, error: Exception) -> str:
        """Classify an API error, update model health, return a short reason."""
        code = getattr(error, "code", None)
        message = str(error)
        lowered = message.lower()

        if code == 404 or "not found" in lowered or "is not supported" in lowered:
            self._retired_models.add(model)
            return "model not available"
        if code == 429 or "resource_exhausted" in lowered or "quota" in lowered:
            retry = re.search(r"retry(?:Delay|_delay)?['\"]?\s*[:=]\s*['\"]?(\d+(?:\.\d+)?)s", message, re.I)
            if "perday" in lowered.replace("_", "").replace(" ", ""):
                delay = 3600.0
            elif retry:
                delay = float(retry.group(1)) + 1
            else:
                delay = 60.0
            self._cooldown_until[model] = time.time() + delay
            return f"rate limited (retry in {int(delay)}s)"
        if code in (401, 403) or "api key not valid" in lowered or "api_key_invalid" in lowered \
                or "permission" in lowered:
            self.key_invalid = True
            return "API key rejected - create a new key at https://aistudio.google.com/apikey"
        if code is not None and code >= 500:
            self._cooldown_until[model] = time.time() + 15
            return "server error"
        return f"error: {message[:120]}"

    def _call_gemini(self, prompt: Any, temperature: float, max_output_tokens: int) -> Tuple[str, str]:
        """
        Send a prompt to the first healthy model.
        Returns (response_text, model_name); raises LLMUnavailableError.
        """
        if not self.use_gemini or self.key_invalid:
            raise LLMUnavailableError("Gemini is not configured")

        reasons = []
        for model in self.models:
            if not self._model_available(model):
                continue
            try:
                self._increment_quota(model)
                response = self.client.models.generate_content(
                    model=model,
                    contents=prompt,
                    config=genai_types.GenerateContentConfig(
                        temperature=temperature,
                        # Thinking tokens count towards this limit on newer
                        # models, so leave generous headroom.
                        max_output_tokens=max_output_tokens,
                        top_p=0.9,
                    ),
                )
                text = (getattr(response, "text", None) or "").strip()
                if not text:
                    raise ValueError("empty response")
                self.last_model_used = model
                self.last_error = None
                return text, model
            except Exception as e:  # noqa: BLE001 — any failure → try next model
                reason = self._handle_api_error(model, e) if not isinstance(e, ValueError) else str(e)
                logger.warning("LLMEngine: %s failed (%s)", model, reason)
                reasons.append(f"{model}: {reason}")
                if self.key_invalid:
                    break

        if not reasons:
            reasons.append("daily AI quota reached")
        self.last_error = "; ".join(reasons)
        raise LLMUnavailableError(self.last_error)

    def generate_text(self, prompt: Any, temperature: float = 0.3, max_output_tokens: int = 1024) -> Optional[str]:
        """Free-form generation (insights, audio transcription). Returns None when unavailable."""
        try:
            text, _ = self._call_gemini(prompt, temperature, max_output_tokens)
            return text
        except LLMUnavailableError:
            return None

    # ---------------------------------------------------------
    # Public API
    # ---------------------------------------------------------

    def generate_code(
        self,
        natural_query: str,
        schema_summary: str,
        column_names: Optional[List[str]] = None,
        session_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Convert a natural language query into Pandas code.

        Returns:
            {
                "code": str,         # Generated Pandas code
                "confidence": float, # 0.0-1.0
                "explanation": str,  # Human-readable explanation
                "engine": str        # model name or "keyword-stub"
            }
        """
        # ── Semantic schema enrichment ────────────────────
        enriched_schema = schema_summary
        if _SEMANTIC_AVAILABLE and column_names:
            try:
                enriched_schema = enrich_schema_with_semantic_matches(
                    natural_query, schema_summary, column_names
                )
            except Exception as e:
                logger.warning("LLMEngine: Semantic enrichment failed: %s", e)

        if self.use_gemini and not self.key_invalid:
            history = self._history_context(session_id)
            ck = self._cache_key(natural_query.strip().lower(), enriched_schema, history)
            result = self._get_cached(ck)
            if result is None:
                try:
                    result = self._gemini_generate(natural_query, enriched_schema, history)
                    self._store_cache(ck, result)
                except LLMUnavailableError as e:
                    # The cause (quota, bad key, outage) is for the operator, not
                    # visitors: it is logged and exposed via /api/llm-status.
                    logger.warning("LLMEngine: falling back to rule engine: %s", e)
                    result = self._stub_generate(natural_query, enriched_schema)
                    result["engine"] = "keyword-stub (fallback)"
                    result["explanation"] = (
                        f"{result['explanation']} (answered by the built-in rule engine "
                        f"while the AI model is unavailable)"
                    )
        else:
            result = self._stub_generate(natural_query, enriched_schema)

        # ── Store successful generation in memory ─────────
        if result.get("code") and session_id:
            self._add_to_memory(
                session_id,
                natural_query,
                result["code"],
                result.get("explanation", ""),
            )

        return result

    def generate_code_with_correction(
        self,
        natural_query: str,
        schema_summary: str,
        error_message: str,
        previous_code: str,
        column_names: Optional[List[str]] = None,
        session_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Self-Correction: ask the LLM to fix its previous failed code.
        ML Concept: Agentic LLM Loop — feed the error back as context.
        """
        if self.use_gemini and not self.key_invalid:
            from llm.prompt_templates import build_correction_prompt
            correction_prompt = build_correction_prompt(
                natural_query=natural_query,
                schema_summary=schema_summary,
                failed_code=previous_code,
                error_message=error_message,
            )
            try:
                raw, model = self._call_gemini(correction_prompt, temperature=0.05, max_output_tokens=2048)
                code = _extract_code(raw)
                if code and "df" in code:
                    return {
                        "code": code,
                        "confidence": 0.90,
                        "explanation": f"Self-corrected after error: {error_message[:100]}",
                        "engine": f"{model} (self-corrected)",
                    }
            except LLMUnavailableError as e:
                logger.warning("LLMEngine: Correction unavailable: %s", e)
        result = self._stub_generate(natural_query, schema_summary)
        result["engine"] = "keyword-stub (fallback)"
        return result

    def get_memory(self, session_id: str) -> List[ConversationTurn]:
        """Return stored conversation history for a session."""
        return list(self._memory.get(session_id, []))

    def clear_memory(self, session_id: str) -> None:
        """Clear conversation history for a session."""
        if session_id in self._memory:
            del self._memory[session_id]
            logger.info("LLMEngine: Memory cleared for session: %s", session_id)

    # ---------------------------------------------------------
    # Gemini Path (Real AI)
    # ---------------------------------------------------------

    def _history_context(self, session_id: Optional[str]) -> str:
        if not session_id or session_id not in self._memory:
            return ""
        turns = list(self._memory[session_id])
        if not turns:
            return ""
        lines = [f"[Turn {i + 1}] {t.to_prompt_str()}" for i, t in enumerate(turns)]
        return (
            "CONVERSATION HISTORY (use this for context on follow-up questions):\n"
            + "\n".join(lines)
            + "\n\n"
        )

    def _gemini_generate(self, natural_query: str, schema_summary: str, history_context: str) -> Dict[str, Any]:
        """Call Gemini to generate Pandas code. Raises LLMUnavailableError."""
        from llm.prompt_templates import build_analysis_prompt

        prompt = build_analysis_prompt(
            natural_query,
            schema_summary,
            conversation_history=history_context,
        )
        raw, model = self._call_gemini(prompt, temperature=0.1, max_output_tokens=2048)
        code = _extract_code(raw)
        if not code or "df" not in code:
            raise LLMUnavailableError(f"{model} returned no usable code")
        return {
            "code": code,
            "confidence": 0.92,
            "explanation": f"Generated by {model} for: {natural_query!r}",
            "engine": model,
        }

    # ---------------------------------------------------------
    # Status (for the UI and /api/llm-status)
    # ---------------------------------------------------------

    def get_status(self) -> Dict[str, Any]:
        """Return current engine status including quota and cache stats."""
        now = time.time()
        models = []
        for m in self.models:
            if m in self._retired_models:
                state = "unavailable"
            elif self._cooldown_until.get(m, 0) > now:
                state = "cooling down"
            elif self._quota_used(m) >= settings.GEMINI_DAILY_LIMIT:
                state = "daily budget used"
            else:
                state = "ready"
            models.append({"model": m, "status": state, "used_today": self._quota_used(m)})

        ready = self._gemini_ready()
        active = next((m["model"] for m in models if m["status"] == "ready"), None)
        limit_total = settings.GEMINI_DAILY_LIMIT * len(self.models)
        return {
            "engine": "gemini" if ready else "keyword-stub",
            "model": (self.last_model_used or active) if ready else "N/A",
            "api_key_set": bool(self.api_key),
            "api_key_valid": not self.key_invalid,
            "models": models,
            "quota_used_today": self._quota_used_today(),
            "quota_limit": limit_total,
            "quota_remaining": max(0, limit_total - self._quota_used_today()),
            "cache_size": len(_RESPONSE_CACHE),
            "cache_max": _CACHE_MAX_SIZE,
            "last_error": self.last_error,
        }

    # ---------------------------------------------------------
    # Memory Management
    # ---------------------------------------------------------

    def _add_to_memory(self, session_id: str, query: str, code: str, explanation: str) -> None:
        """Add a Q&A turn to the conversation memory."""
        if session_id not in self._memory:
            self._memory[session_id] = deque(maxlen=self._memory_size)
        self._memory[session_id].append(ConversationTurn(query, code, explanation))

    # ---------------------------------------------------------
    # Rule-based fallback (keyword matching)
    # ---------------------------------------------------------

    def _stub_generate(self, query: str, schema: str) -> Dict[str, Any]:
        """
        Fallback: whole-word keyword matching + schema-aware column extraction.
        Active when no Gemini key is set or every model is unavailable.
        """
        q = re.sub(r"\s+", " ", query.lower().strip())

        columns = self._extract_columns_from_schema(schema)
        numeric_cols = columns.get("numeric", [])
        categorical_cols = columns.get("categorical", [])
        datetime_cols = columns.get("datetime", [])
        boolean_cols = columns.get("boolean", [])
        top_values = self._extract_top_values(schema)

        groupable = [c for c in categorical_cols if not _looks_like_id(c)] or categorical_cols
        id_cols = [c for c in categorical_cols if c not in groupable]

        mentioned_numeric = self._find_mentioned_column(q, numeric_cols)
        # "employees" means rows, not the employee_id column: ID columns count
        # as mentioned only when named explicitly ("employee_id", "employee id").
        mentioned_categorical = self._find_mentioned_column(q, groupable) or next(
            (c for c in id_cols
             if re.search(rf"\b(?:{re.escape(c.lower())}|{re.escape(c.lower().replace('_', ' '))}s?)\b", q)),
            None)
        mentioned_flag = self._find_mentioned_flag(q, boolean_cols)

        num = mentioned_numeric or (numeric_cols[0] if numeric_cols else None)
        cat = mentioned_categorical or (groupable[0] if groupable else None)
        dt = datetime_cols[0] if datetime_cols else None
        wants_group = bool(_KW["group"].search(q)) and bool(cat)

        n_match = re.search(
            r"\b(?:top|first|bottom|last|lowest|highest|which|what|the|show|list|find|name|give me)\s+(\d{1,3})\b", q)
        top_n = min(int(n_match.group(1)), 500) if n_match else 10
        if not n_match and re.search(r"\bwhich \w+ (?:has|had|is|was|gets|got|made|makes)\b", q):
            top_n = 1  # "which region has the highest revenue" -> a single winner

        # Ranking groups: "which 5 cities have the highest average aqi"
        rank_dir = None
        if not _KW["frequent"].search(q):
            if _KW["max"].search(q):
                rank_dir = "nlargest"
            elif _KW["min"].search(q):
                rank_dir = "nsmallest"

        code: Optional[str] = None
        explanation: Optional[str] = None

        # ── 1. Explicit "first N rows" ────────────────────
        row_match = re.search(r"\b(?:first|top)\s+(\d{1,4})\s+(?:rows?|records?|entries|lines)\b", q)
        if row_match:
            n = min(int(row_match.group(1)), 500)
            return self._stub_result(f"df.head({n})", f"First {n} rows of the dataset")

        # ── 2. Geography filter (only when a city/country column exists) ──
        geo_cols = [c for c in categorical_cols if any(h in c.lower() for h in _GEO_COLUMN_HINTS)]
        if geo_cols:
            for pattern, (country, cities) in _GEO_FILTERS:
                if pattern.search(q):
                    country_col = next((c for c in geo_cols if "country" in c.lower() or "nation" in c.lower()), None)
                    if country_col:
                        code = f"df[df[{country_col!r}].str.lower() == {country.lower()!r}]"
                        explanation = f"Rows where {country_col} is {country}"
                    else:
                        city_col = geo_cols[0]
                        code = f"df[df[{city_col!r}].isin({cities!r})]"
                        explanation = f"Rows for known {country} cities"
                    return self._stub_result(code, explanation)

        # ── 3. Row filters: "sales above 500", "region North" ──
        filter_code, filter_expl = self._detect_filter(q, mentioned_numeric, top_values)

        # Time-bucketed code groups by a Series built from df[...]; pandas
        # aligns it on the index, so a row filter can still be prefixed.
        filter_safe = False
        period_word = next((w for w in _PERIODS if re.search(rf"\b{w}\b", q)), None)
        count_mode = bool(rank_dir and mentioned_categorical and
                          (mentioned_numeric is None or _COUNT_NOUNS.search(q)))

        # ── 4. Intent matching ────────────────────────────
        if _KW["missing"].search(q):
            code = "df.isnull().sum().reset_index().rename(columns={'index': 'column', 0: 'missing_count'})"
            explanation = "Missing value count per column"

        elif _KW["unique"].search(q):
            target = mentioned_categorical or cat
            if _KW["how_many"].search(q):
                code = f"df[{target!r}].nunique()" if target else "df.nunique()"
                explanation = f"Number of distinct values in '{target}'" if target else "Distinct values per column"
            elif target:
                code = f"df[{target!r}].unique().tolist()"
                explanation = f"Unique values in '{target}'"
            else:
                code = "df.nunique()"
                explanation = "Unique count per column"

        elif _KW["correlation"].search(q):
            code = "df.corr(numeric_only=True)"
            explanation = "Correlation matrix of numeric columns"

        elif _KW["anomaly"].search(q):
            if num:
                code = f"df[((df[{num!r}] - df[{num!r}].mean()) / df[{num!r}].std()).abs() > 2]"
                explanation = f"Rows where '{num}' is more than 2 standard deviations from the mean"
            else:
                code = "df.describe()"
                explanation = "Descriptive statistics for anomaly overview"

        elif mentioned_flag and (_KW["percentage"].search(q) or re.search(r"\brate\b", q)):
            if wants_group or mentioned_categorical:
                code = f"(df.groupby({cat!r})[{mentioned_flag!r}].mean() * 100).round(2).reset_index()"
                explanation = f"Percentage of rows where '{mentioned_flag}' is true, per '{cat}'"
            else:
                code = (f"(df[{mentioned_flag!r}].value_counts(normalize=True) * 100).round(2)"
                        f".reset_index().rename(columns={{'proportion': 'percentage'}})")
                explanation = f"Share of rows where '{mentioned_flag}' is true vs false"

        elif mentioned_flag and _KW["how_many"].search(q):
            if wants_group or mentioned_categorical:
                code = f"df.groupby({cat!r})[{mentioned_flag!r}].sum().reset_index()"
                explanation = f"Number of rows where '{mentioned_flag}' is true, per '{cat}'"
            else:
                code = f"df[{mentioned_flag!r}].sum()"
                explanation = f"Number of rows where '{mentioned_flag}' is true"

        elif count_mode:
            if rank_dir == "nlargest":
                code = f"df[{mentioned_categorical!r}].value_counts().head({top_n}).reset_index()"
            else:
                code = f"df[{mentioned_categorical!r}].value_counts().nsmallest({top_n}).reset_index()"
            explanation = f"'{mentioned_categorical}' values ranked by number of rows"

        elif period_word and dt and num and (mentioned_numeric or _KW["trend"].search(q)):
            agg = "mean" if _KW["average"].search(q) else "sum"
            freq = _PERIODS[period_word]
            code = (f"df.groupby(pd.to_datetime(df[{dt!r}], errors='coerce')"
                    f".dt.to_period({freq!r}).astype(str))[{num!r}].{agg}().reset_index()")
            explanation = f"{period_word.capitalize()} {'average' if agg == 'mean' else 'total'} of '{num}'"
            filter_safe = True

        elif rank_dir and mentioned_numeric and mentioned_categorical and not _KW["how_many"].search(q):
            if _KW["average"].search(q):
                agg = "mean"
            elif _KW["sum"].search(q) or any(h in mentioned_numeric.lower() for h in _ADDITIVE_MEASURES):
                agg = "sum"
            else:
                agg = "mean"
            code = (f"df.groupby({mentioned_categorical!r})[{mentioned_numeric!r}].{agg}()"
                    f".reset_index().{rank_dir}({top_n}, {mentioned_numeric!r})")
            label = "Top" if rank_dir == "nlargest" else "Bottom"
            kind = "average" if agg == "mean" else "total"
            explanation = f"{label} {top_n} '{mentioned_categorical}' by {kind} '{mentioned_numeric}'"

        elif _KW["average"].search(q):
            if wants_group and num:
                code = f"df.groupby({cat!r})[{num!r}].mean().reset_index()"
                explanation = f"Average '{num}' by '{cat}'"
            elif num:
                code = f"df[{num!r}].mean()"
                explanation = f"Overall average of '{num}'"

        elif _KW["sum"].search(q):
            if wants_group and num:
                code = f"df.groupby({cat!r})[{num!r}].sum().reset_index()"
                explanation = f"Total '{num}' by '{cat}'"
            elif num:
                code = f"df[{num!r}].sum()"
                explanation = f"Total of '{num}'"

        elif _KW["describe"].search(q):
            code = "df.describe()"
            explanation = "Descriptive statistics for all numeric columns"

        elif _KW["percentage"].search(q) and cat:
            code = (f"(df[{cat!r}].value_counts(normalize=True) * 100).round(2)"
                    f".reset_index().rename(columns={{'proportion': 'percentage'}})")
            explanation = f"Percentage share of each '{cat}'"

        elif _KW["how_many"].search(q):
            if wants_group or mentioned_categorical:
                code = f"df[{cat!r}].value_counts().reset_index()"
                explanation = f"Count of rows for each '{cat}'"
            elif filter_code:
                code = f"len({filter_code})"
                explanation = f"Number of rows where {filter_expl}"
                filter_code = None
            else:
                code = "len(df)"
                explanation = "Total row count"

        elif _KW["frequent"].search(q) and cat:
            code = f"df[{cat!r}].value_counts().head({top_n}).reset_index()"
            explanation = f"Most common values of '{cat}'"

        elif _KW["max"].search(q):
            if wants_group and num:
                code = f"df.groupby({cat!r})[{num!r}].sum().reset_index().nlargest({top_n}, {num!r})"
                explanation = f"Top {top_n} '{cat}' by total '{num}'"
            elif num:
                code = f"df.nlargest({top_n}, {num!r})"
                explanation = f"Top {top_n} rows by '{num}'"

        elif _KW["min"].search(q):
            if wants_group and num:
                code = f"df.groupby({cat!r})[{num!r}].sum().reset_index().nsmallest({top_n}, {num!r})"
                explanation = f"Bottom {top_n} '{cat}' by total '{num}'"
            elif num:
                code = f"df.nsmallest({top_n}, {num!r})"
                explanation = f"Bottom {top_n} rows by '{num}'"

        elif _KW["trend"].search(q):
            if dt and num:
                code = (f"df.groupby(pd.to_datetime(df[{dt!r}], errors='coerce')"
                        f".dt.to_period('M').astype(str))[{num!r}].sum().reset_index()")
                explanation = f"Monthly trend of '{num}' (use the Forecast page for predictions)"
                filter_safe = True
            elif num and cat:
                code = f"df.groupby({cat!r})[{num!r}].mean().reset_index()"
                explanation = f"'{num}' across '{cat}'"

        elif _KW["cluster"].search(q):
            if num and cat:
                code = f"df.groupby({cat!r})[{num!r}].agg(['mean', 'count']).reset_index()"
                explanation = "Grouped statistics (use the Clustering page for K-Means)"
            elif num:
                code = f"df[{num!r}].describe()"
                explanation = f"Statistics for '{num}'"

        elif _KW["distribution"].search(q):
            if mentioned_numeric and not mentioned_categorical:
                code = f"df[{num!r}].describe()"
                explanation = f"Distribution of '{num}'"
            elif cat:
                code = f"df[{cat!r}].value_counts().reset_index()"
                explanation = f"Distribution of '{cat}'"

        elif _KW["compare"].search(q):
            if cat and num:
                code = f"df.groupby({cat!r})[{num!r}].mean().reset_index()"
                explanation = f"Comparison of average '{num}' across '{cat}'"

        # ── 5. Apply a detected row filter ────────────────
        if filter_code:
            if code is None or code.startswith(("df.head", "df.describe")):
                code, explanation = filter_code, f"Rows where {filter_expl}"
            elif code.startswith(("df.", "df[")) and (filter_safe or len(re.findall(r"\bdf\b", code)) == 1):
                # Apply the aggregation to the filtered rows
                code = filter_code + code[2:]
                explanation = f"{explanation} (where {filter_expl})"

        # ── 6. Fallbacks ──────────────────────────────────
        if code is None and mentioned_flag and not (mentioned_numeric or mentioned_categorical):
            code = f"df[df[{mentioned_flag!r}] == True]"
            explanation = f"Rows where '{mentioned_flag}' is true"

        if code is None:
            if mentioned_numeric and mentioned_categorical:
                code = f"df.groupby({mentioned_categorical!r})[{mentioned_numeric!r}].mean().reset_index()"
                explanation = f"Average '{mentioned_numeric}' by '{mentioned_categorical}'"
            elif mentioned_categorical:
                code = f"df[{mentioned_categorical!r}].value_counts().reset_index()"
                explanation = f"Distribution of '{mentioned_categorical}'"
            elif mentioned_numeric:
                code = f"df[{mentioned_numeric!r}].describe()"
                explanation = f"Statistics for '{mentioned_numeric}'"
            elif _KW["show"].search(q) or not numeric_cols:
                code = "df.head(20)"
                explanation = "First 20 rows of the dataset"
            else:
                code = "df.describe()"
                explanation = "Descriptive statistics"

        return self._stub_result(code, explanation)

    @staticmethod
    def _stub_result(code: str, explanation: str) -> Dict[str, Any]:
        return {
            "code": code,
            "confidence": 0.75,
            "explanation": explanation,
            "engine": "keyword-stub",
        }

    def _detect_filter(
        self,
        q: str,
        mentioned_numeric: Optional[str],
        top_values: Dict[str, List[str]],
    ) -> Tuple[Optional[str], Optional[str]]:
        """Detect row filters in the question; a numeric comparison and a category value are combined."""
        conditions: List[Tuple[str, str]] = []
        numeric_cond = self._numeric_condition(q, mentioned_numeric)
        if numeric_cond:
            conditions.append(numeric_cond)
        # Categorical value mentioned by name: "sales in the North region"
        for col, values in top_values.items():
            hit = next((v for v in sorted(values, key=len, reverse=True)
                        if len(v) >= 2 and re.search(rf"\b{re.escape(v.lower())}\b", q)), None)
            if hit:
                conditions.append((f"df[{col!r}] == {hit!r}", f"{col} is {hit}"))
                break
        if not conditions:
            return None, None
        if len(conditions) == 1:
            cond, expl = conditions[0]
            return f"df[{cond}]", expl
        return ("df[" + " & ".join(f"({c})" for c, _ in conditions) + "]",
                " and ".join(e for _, e in conditions))

    def _numeric_condition(self, q: str, mentioned_numeric: Optional[str]) -> Optional[Tuple[str, str]]:
        """Numeric comparison: "sales above 5000", "price < 20"."""
        if mentioned_numeric:
            for pattern, op in _COMPARATORS:
                m = pattern.search(q)
                if m:
                    raw = m.group(1).replace(",", "")
                    try:
                        value = float(raw)
                    except ValueError:
                        continue
                    value_repr = int(value) if value.is_integer() else value
                    return (
                        f"df[{mentioned_numeric!r}] {op} {value_repr}",
                        f"{mentioned_numeric} {op} {value_repr}",
                    )
        return None

    def _find_mentioned_flag(self, query: str, flag_cols: List[str]) -> Optional[str]:
        """Find a true/false column named in the query: 'remotely' -> remote, 'left' -> left_company."""
        for col in sorted(flag_cols, key=len, reverse=True):
            tokens = [t for t in re.split(r"[_\W]+", col.lower()) if len(t) >= 3 and t not in ("is", "has", "the")]
            if re.search(rf"\b{re.escape(col.lower().replace('_', ' '))}\b", query) or \
                    any(re.search(rf"\b{re.escape(t)}(?:s|es|ly|ed)?\b", query) for t in tokens[:1]):
                return col
        return None

    # ---------------------------------------------------------
    # Helpers
    # ---------------------------------------------------------

    def _find_mentioned_column(self, query: str, column_list: List[str]) -> Optional[str]:
        """Find a column named in the query (exact name first, then name tokens)."""
        if not column_list:
            return None
        sorted_cols = sorted(column_list, key=len, reverse=True)
        for col in sorted_cols:
            col_lower = col.lower()
            col_space = col_lower.replace("_", " ")
            if re.search(rf"\b{re.escape(col_lower)}\b", query) or re.search(rf"\b{_plural_forms(col_space)}\b", query):
                return col
        # Token match: "revenue" → "total_revenue_usd"
        for col in sorted_cols:
            tokens = [t for t in re.split(r"[_\W]+", col.lower()) if len(t) >= 3]
            if any(re.search(rf"\b{_plural_forms(t)}\b", query) for t in tokens):
                return col
        return None

    def _extract_columns_from_schema(self, schema: str) -> Dict[str, list]:
        columns = {"numeric": [], "categorical": [], "datetime": [], "boolean": []}
        for line in schema.split("\n"):
            line = line.strip()
            if not line.startswith("- "):
                continue
            content = line[2:]
            paren_idx = content.find(" (")
            if paren_idx == -1:
                paren_idx = content.find("(")
                if paren_idx == -1:
                    continue
            col_name = content[:paren_idx].strip()
            rest = content[paren_idx:].lstrip(" (")
            close_paren = rest.find(")")
            if close_paren == -1:
                continue
            col_type = rest[:close_paren].strip().lower()
            if col_type in columns:
                columns[col_type].append(col_name)
        return columns

    @staticmethod
    def _extract_top_values(schema: str) -> Dict[str, List[str]]:
        """Parse "- region (categorical): top values: ['North', 'South']" lines."""
        values: Dict[str, List[str]] = {}
        for line in schema.split("\n"):
            m = re.match(r"\s*-\s*(.+?)\s*\(categorical\):\s*top values:\s*\[(.*?)\]", line)
            if m:
                pairs = re.findall(r"'([^']+)'|\"([^\"]+)\"", m.group(2))
                values[m.group(1)] = [a or b for a, b in pairs]
        return values


# -- Module-level singleton --
llm_engine = LLMEngine()
