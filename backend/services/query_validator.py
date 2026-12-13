"""
============================================================
Query Validator — Deterministic validation of LLM-generated
Pandas code before execution
============================================================
Defence in depth — code must pass ALL layers:
  1. Syntax validation (compile check)
  2. Pattern blocklist on the code with string literals masked
     (so a column named "Open" or "Import" is not a false positive)
  3. AST allowlist (the real security boundary):
       • only simple statements (expressions / assignments)
       • only known names: df, pd, np, safe builtins and names
         the snippet itself defines
       • no private/dunder attributes, no frame/code introspection
       • no file / network / pickle IO (to_csv, read_*, tofile, ...)
       • pd.* and np.* restricted to an allowlist of functions
  4. Schema consistency check (warnings only)
============================================================
"""

import ast
import re
from typing import Dict, Any, Tuple, List, Set


# ── Whitelisted Pandas operations (read-only) ────────────
# Used by the schema check to skip method names in string literals.
ALLOWED_OPERATIONS = {
    # DataFrame methods
    "head", "tail", "describe", "info", "shape", "columns",
    "dtypes", "value_counts", "unique", "nunique",
    "groupby", "agg", "aggregate", "mean", "median", "sum",
    "count", "min", "max", "std", "var", "corr",
    "sort_values", "sort_index", "nlargest", "nsmallest",
    "filter", "query", "loc", "iloc", "isin",
    "isna", "isnull", "notna", "notnull", "fillna", "dropna",
    "pivot_table", "crosstab", "merge",
    "apply", "map", "replace",
    "astype", "to_datetime", "to_numeric",
    "reset_index", "set_index",
    "rename", "copy",
    "str", "dt",  # Accessor properties
    "between", "clip",
    "abs", "round",
    "select_dtypes",
    "sample",
    "tolist", "to_dict", "to_json",
}

# ── Blocked keywords — destructive / dangerous ───────────
# Applied to the code with string literals removed.
BLOCKED_PATTERNS = [
    r"\bimport\b",
    r"(?:^|\n)\s*from\s+\w+\s+import\s",  # Only Python import syntax, not column names like 'from_date'
    r"\b__\w+__\b",          # Dunder methods
    r"\bexec\b",
    r"\beval\b",
    r"\bcompile\b",
    r"\bglobals\b",
    r"\blocals\b",
    r"\bopen\b",
    r"\bos\.\b",
    r"\bsys\.\b",
    r"\bsubprocess\b",
    r"\bshutil\b",
    r"\bdrop\b",             # DataFrame.drop
    r"\bto_csv\b",           # Write operations
    r"\bto_excel\b",
    r"\bto_sql\b",
    r"\bto_parquet\b",
    r"\bto_clipboard\b",
    r"\bdel\b",
    r"\bDELETE\b",
    r"\bUPDATE\b",
    r"\bDROP\b",
    r"\bINSERT\b",
    r"\bALTER\b",
]

# ── AST allowlists ───────────────────────────────────────
MAX_CODE_LENGTH = 3000

SAFE_BUILTIN_NAMES = {
    "len", "min", "max", "sum", "abs", "round", "sorted", "reversed",
    "list", "dict", "tuple", "set", "str", "int", "float", "bool",
    "enumerate", "zip", "any", "all", "map", "filter", "isinstance",
    "True", "False", "None",
}

SAFE_GLOBAL_NAMES = {"df", "pd", "np"}

# Functions / constants reachable as pd.<name>
PD_ALLOWED_ATTRS = {
    "DataFrame", "Series", "Index", "Timestamp", "Timedelta", "Period",
    "Categorical", "Grouper", "NamedAgg", "IndexSlice", "NA", "NaT",
    "to_datetime", "to_numeric", "to_timedelta", "date_range", "period_range",
    "cut", "qcut", "concat", "merge", "merge_asof", "crosstab", "pivot_table",
    "pivot", "melt", "get_dummies", "unique", "isna", "isnull", "notna",
    "notnull", "factorize", "wide_to_long",
}

# Functions / constants reachable as np.<name>
NP_ALLOWED_ATTRS = {
    "nan", "inf", "pi", "e", "newaxis",
    "where", "select", "choose", "clip", "abs", "absolute", "sign", "round",
    "floor", "ceil", "trunc", "sqrt", "exp", "log", "log10", "log2", "log1p",
    "power", "maximum", "minimum", "mean", "median", "average", "sum", "prod",
    "std", "var", "min", "max", "argmin", "argmax", "percentile", "quantile",
    "nanmean", "nanmedian", "nansum", "nanstd", "nanmin", "nanmax",
    "cumsum", "cumprod", "diff", "sort", "argsort", "unique", "corrcoef",
    "histogram", "digitize", "isnan", "isfinite", "isinf", "array", "arange",
    "linspace", "int64", "int32", "float64", "float32", "bool_", "datetime64",
    "timedelta64", "logical_and", "logical_or", "logical_not", "isin",
}

# Attribute names that are never allowed, on any object.
BLOCKED_ATTRS = {
    # pandas expression engines (string-based code paths)
    "query", "eval",
    # string formatting can walk attributes: "{0.__class__}".format(x)
    "format", "format_map",
    # rendering / plotting with side effects
    "style", "plot", "hist", "boxplot",
    # numpy file IO / pickling
    "tofile", "dump", "dumps", "save", "savez", "savez_compressed", "savetxt",
    "load", "loadtxt", "fromfile", "genfromtxt", "memmap",
    # generic introspection that leads back to globals/builtins
    "mro", "f_globals", "f_locals", "f_builtins", "f_back", "f_code", "ctypes",
}

# Methods that accept a *string name* of a method to call, e.g.
# df.apply('to_csv', 'x.csv') or df.agg({'col': 'to_pickle'}).
STRING_DISPATCH_METHODS = {
    "apply", "agg", "aggregate", "transform", "map", "applymap", "pipe",
    "NamedAgg", "pivot_table", "crosstab", "resample", "rolling", "expanding",
}
STRING_DISPATCH_KEYWORDS = {"func", "aggfunc"}
# Attribute prefixes for frame / code / generator internals
BLOCKED_ATTR_PREFIXES = ("_", "read_", "gi_", "cr_", "ag_", "tb_", "co_", "func_", "f_")

# to_* methods that only convert in memory (all others write or render)
SAFE_TO_METHODS = {
    "to_dict", "to_list", "to_frame", "to_period", "to_timestamp", "to_numpy",
    "to_datetime", "to_numeric", "to_timedelta", "to_pydatetime", "to_series",
    "to_flat_index", "to_records", "to_offset",
}

ALLOWED_STATEMENTS = (ast.Expr, ast.Assign, ast.AugAssign, ast.AnnAssign, ast.If, ast.Pass)
FORBIDDEN_NODES = (
    ast.Import, ast.ImportFrom, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef,
    ast.Return, ast.Delete, ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith,
    ast.Raise, ast.Try, ast.Assert, ast.Global, ast.Nonlocal, ast.Await, ast.Yield,
    ast.YieldFrom,
)
_DUNDER_STRING = re.compile(r"__\w+__")


def validate_syntax(code: str) -> Tuple[bool, str]:
    """
    Check that the generated code is valid Python syntax.
    Returns (is_valid, error_message).
    """
    if not code:
        return False, "No code was generated by the LLM"
    try:
        ast.parse(code)
        return True, ""
    except SyntaxError as e:
        return False, f"Syntax error at line {e.lineno}: {e.msg}"
    except (TypeError, ValueError):
        return False, "Code generation returned an invalid type (expected string)"


def _mask_string_literals(code: str) -> str:
    """Replace the contents of string literals with a neutral placeholder."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return code
    spans = []
    lines = code.splitlines(keepends=True)
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line))
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes)):
            if getattr(node, "end_lineno", None) is None:
                continue
            start = offsets[node.lineno - 1] + node.col_offset
            end = offsets[node.end_lineno - 1] + node.end_col_offset
            spans.append((start, end))
    if not spans:
        return code
    out, cursor = [], 0
    for start, end in sorted(spans):
        if start < cursor:
            continue
        out.append(code[cursor:start])
        out.append("'s'")
        cursor = end
    out.append(code[cursor:])
    return "".join(out)


def check_blocked_patterns(code: str) -> Tuple[bool, List[str]]:
    """
    Scan code for blocked/destructive patterns.
    String literals are masked first, so data values and column names
    such as 'Open', 'Import' or 'Update' never trigger a false positive.
    Returns (is_safe, list_of_violations).
    """
    scanned = _mask_string_literals(code)
    violations = []
    for pattern in BLOCKED_PATTERNS:
        if re.search(pattern, scanned, re.IGNORECASE):
            violations.append(f"Blocked pattern detected: {pattern}")
    return len(violations) == 0, violations


# ─────────────────────────────────────────────────────────
# AST allowlist
# ─────────────────────────────────────────────────────────

def _collect_bound_names(tree: ast.AST) -> Set[str]:
    """Names the snippet defines itself (assignments, lambda args, comprehensions)."""
    bound: Set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            bound.add(node.id)
        elif isinstance(node, ast.arg):
            bound.add(node.arg)
    return bound


def _is_blocked_member_name(name: str) -> bool:
    return (
        name in BLOCKED_ATTRS
        or name.startswith(BLOCKED_ATTR_PREFIXES)
        or (name.startswith("to_") and name not in SAFE_TO_METHODS)
    )


def _function_name_strings(node: ast.AST) -> List[str]:
    """
    Strings that pandas may treat as method names: positional args,
    list/tuple items and dict *values* (dict keys are column names).
    """
    found: List[str] = []
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        found.append(node.value)
    elif isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        for elt in node.elts:
            found.extend(_function_name_strings(elt))
    elif isinstance(node, ast.Dict):
        for value in node.values:
            found.extend(_function_name_strings(value))
    return found


def _check_string_dispatch(node: ast.Call) -> List[str]:
    func = node.func
    method = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
    candidates: List[ast.AST] = []
    if method in STRING_DISPATCH_METHODS:
        candidates.extend(node.args)
        candidates.extend(kw.value for kw in node.keywords)
    else:
        candidates.extend(kw.value for kw in node.keywords if kw.arg in STRING_DISPATCH_KEYWORDS)

    errors = []
    for candidate in candidates:
        for name in _function_name_strings(candidate):
            if _is_blocked_member_name(name):
                errors.append(f"Calling '{name}' by name is not allowed")
    return errors


def _check_attribute(node: ast.Attribute) -> List[str]:
    name = node.attr
    errors = []
    if name in BLOCKED_ATTRS or name.startswith(BLOCKED_ATTR_PREFIXES):
        errors.append(f"Attribute '{name}' is not allowed")
    elif name.startswith("to_") and name not in SAFE_TO_METHODS:
        errors.append(f"Attribute '{name}' is not allowed (only read-only operations)")

    if isinstance(node.value, ast.Name):
        if node.value.id == "pd" and name not in PD_ALLOWED_ATTRS:
            errors.append(f"pd.{name} is not allowed")
        elif node.value.id == "np" and name not in NP_ALLOWED_ATTRS:
            errors.append(f"np.{name} is not allowed")
    return errors


def check_ast_safety(code: str) -> Tuple[bool, List[str]]:
    """
    Walk the AST and reject anything outside the read-only Pandas subset.
    Returns (is_safe, list_of_violations).
    """
    if len(code) > MAX_CODE_LENGTH:
        return False, [f"Generated code is too long ({len(code)} > {MAX_CODE_LENGTH} chars)"]
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        return False, [f"Syntax error at line {e.lineno}: {e.msg}"]

    errors: List[str] = []
    allowed_names = SAFE_GLOBAL_NAMES | SAFE_BUILTIN_NAMES | _collect_bound_names(tree)

    for stmt in tree.body:
        if not isinstance(stmt, ALLOWED_STATEMENTS):
            errors.append(f"Statement type '{type(stmt).__name__}' is not allowed")

    for node in ast.walk(tree):
        if isinstance(node, FORBIDDEN_NODES):
            errors.append(f"'{type(node).__name__}' is not allowed")

        elif isinstance(node, ast.Name):
            if isinstance(node.ctx, ast.Load) and node.id not in allowed_names:
                errors.append(f"Unknown or forbidden name '{node.id}'")
            if node.id.startswith("_"):
                errors.append(f"Private name '{node.id}' is not allowed")

        elif isinstance(node, ast.Attribute):
            errors.extend(_check_attribute(node))
            if isinstance(node.ctx, (ast.Store, ast.Del)):
                errors.append("Assigning to attributes is not allowed")

        elif isinstance(node, ast.Call):
            errors.extend(_check_string_dispatch(node))

        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if _DUNDER_STRING.search(node.value):
                errors.append("Strings referencing dunder names are not allowed")

        elif isinstance(node, ast.BinOp):
            # Guard against memory bombs: 10**12, 'x' * 10**9, [0] * 10**9
            if isinstance(node.op, ast.Pow) and isinstance(node.right, ast.Constant):
                if isinstance(node.right.value, (int, float)) and node.right.value > 10:
                    errors.append("Exponent too large")
            if isinstance(node.op, ast.Mult):
                sides = (node.left, node.right)
                has_seq = any(
                    isinstance(s, (ast.List, ast.Tuple))
                    or (isinstance(s, ast.Constant) and isinstance(s.value, (str, bytes)))
                    for s in sides
                )
                if has_seq:
                    for s in sides:
                        if isinstance(s, ast.Constant) and isinstance(s.value, int) and s.value > 10_000:
                            errors.append("Sequence repetition too large")
                        elif not isinstance(s, ast.Constant) and not isinstance(s, (ast.List, ast.Tuple)):
                            errors.append("Sequence repetition must use a constant count")

    # De-duplicate while keeping order
    seen, unique_errors = set(), []
    for e in errors:
        if e not in seen:
            seen.add(e)
            unique_errors.append(e)
    return len(unique_errors) == 0, unique_errors


def validate_schema_consistency(code: str, column_names: List[str]) -> Tuple[bool, List[str]]:
    """
    Check that any string literals in the code that look like
    column references actually exist in the dataset schema.
    This is a heuristic — it extracts quoted strings and checks
    against known column names.
    """
    # Extended exclusion set — common Pandas kwargs and agg names that are
    # NOT column references and should never produce a warning
    _PANDAS_KEYWORDS = {
        "sum", "mean", "count", "min", "max", "std", "median", "first", "last",
        "records", "index", "values", "split", "table", "tight",  # orient args
        "coerce", "ignore", "raise",                               # errors args
        "inner", "outer", "left", "right", "cross",               # merge how
        "any", "all",                                              # dropna how
        "iso", "epoch",                                            # date_format
        "auto", "D", "W", "M", "Y", "H",                         # freq strings
        "ffill", "bfill", "pad",                                  # fill methods
        "spearman", "pearson", "kendall",                          # corr methods
        "dense", "min", "max", "average", "first",               # rank methods
        "numeric_only", "nunique", "size", "proportion",          # misc
        "number", "object", "category", "datetime", "bool",       # select_dtypes
    }
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return True, []

    known = set(column_names)
    # Columns created inside the snippet (df['new'] = ..., agg(total=...))
    created = _created_column_names(tree)
    warnings = []
    for literal in _column_reference_strings(tree):
        if (
            literal not in known
            and literal not in created
            and literal not in ALLOWED_OPERATIONS
            and literal not in _PANDAS_KEYWORDS
            and 0 < len(literal) < 50
        ):
            warnings.append(f"String '{literal}' is not a known column name")

    # Warnings are informational, not blocking
    return True, list(dict.fromkeys(warnings))


# Calls whose positional string arguments are column names
_COLUMN_ARG_METHODS = {
    "groupby", "sort_values", "set_index", "pivot_table", "pivot",
    "drop_duplicates", "nlargest", "nsmallest", "value_counts",
}
# Keyword arguments whose string values are column names
_COLUMN_KEYWORDS = {"by", "columns", "subset", "index", "values", "on", "id_vars", "value_vars"}


def _strings_in(node: ast.AST) -> List[str]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, (ast.List, ast.Tuple)):
        return [s for elt in node.elts for s in _strings_in(elt)]
    return []


def _column_reference_strings(tree: ast.AST) -> List[str]:
    """Strings used in column positions: df['col'], df[['a','b']], groupby('col'), by='col'."""
    refs: List[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Load):
            refs.extend(_strings_in(node.slice))
        elif isinstance(node, ast.Call):
            method = node.func.attr if isinstance(node.func, ast.Attribute) else None
            if method in _COLUMN_ARG_METHODS:
                for arg in node.args:
                    refs.extend(_strings_in(arg))
            for kw in node.keywords:
                if kw.arg in _COLUMN_KEYWORDS and not isinstance(kw.value, ast.Dict):
                    refs.extend(_strings_in(kw.value))
    return refs


def _created_column_names(tree: ast.AST) -> Set[str]:
    created: Set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Store):
            created.update(_strings_in(node.slice))
        elif isinstance(node, ast.Call):
            created.update(kw.arg for kw in node.keywords if kw.arg)
            for kw in node.keywords:
                if kw.arg in ("columns", "name") and isinstance(kw.value, ast.Dict):
                    created.update(
                        v.value for v in kw.value.values
                        if isinstance(v, ast.Constant) and isinstance(v.value, str)
                    )
                elif kw.arg == "name":
                    created.update(_strings_in(kw.value))
    return created


def validate_query(code: str, column_names: List[str] = None) -> Dict[str, Any]:
    """
    Run the full validation pipeline on a generated Pandas code string.
    Returns a validation report dict.
    """
    report = {
        "is_valid": True,
        "errors": [],
        "warnings": [],
    }

    # 1. Syntax validation
    syntax_ok, syntax_error = validate_syntax(code)
    if not syntax_ok:
        report["is_valid"] = False
        report["errors"].append(syntax_error)
        return report  # No point continuing if syntax is broken

    # 2. Blocked pattern check (string literals masked)
    safe, violations = check_blocked_patterns(code)
    if not safe:
        report["is_valid"] = False
        report["errors"].extend(violations)

    # 3. AST allowlist — the real security boundary
    ast_ok, ast_errors = check_ast_safety(code)
    if not ast_ok:
        report["is_valid"] = False
        report["errors"].extend(ast_errors)

    # 4. Schema consistency (if column names provided)
    if column_names:
        _, schema_warnings = validate_schema_consistency(code, column_names)
        report["warnings"].extend(schema_warnings)

    return report
