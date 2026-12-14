"""
============================================================
LLM Prompt Templates — Structured prompts for code generation
============================================================
These templates provide context and instructions to the LLM
so it generates valid, safe Pandas code.

ENHANCED:
  ✅ Conversation history injection (ICL / multi-turn context)
  ✅ Semantic column hints at top of prompt
  ✅ Few-shot examples (12 one-line question→code pairs)
     — LLMs are dramatically more accurate with examples,
       especially for groupby, filtering, and aggregations.
  ✅ Numeric range context in schema (from schema_extractor)
  ✅ Dedicated self-correction prompt (build_correction_prompt)
============================================================
"""


# ── Few-shot examples covering the most common query patterns ──
# LLMs are highly sensitive to example quality and coverage, so every
# pattern is here once, in one line each to keep the prompt small (free
# API tiers limit tokens per minute). Each example passes the validator.
_FEW_SHOT_EXAMPLES = """
EXAMPLES (question -> code):
average salary by department -> df.groupby('department')['salary'].mean().reset_index()
employees with salary over 80000 -> df[df['salary'] > 80000]
number of orders in each region -> df.groupby('region').size().reset_index(name='count')
top 5 products by revenue -> df.groupby('product')['revenue'].sum().reset_index().nlargest(5, 'revenue')
which region has the highest average sales -> df.groupby('region')['sales'].mean().reset_index().nlargest(1, 'sales')
total sales per month -> df.groupby(df['date'].dt.to_period('M').astype(str))['sales'].sum().reset_index()
percentage of orders by category -> (df['category'].value_counts(normalize=True) * 100).round(2).reset_index(name='percentage')
mean, max and count of sales by region -> df.groupby('region')['sales'].agg(['mean', 'max', 'count']).reset_index()
correlation between age and income -> df[['age', 'income']].dropna().corr()
only Indian cities (no country column) -> df[df['city'].isin(['Mumbai', 'Delhi', 'Bangalore', 'Chennai', 'Kolkata', 'Hyderabad', 'Pune', 'Ahmedabad', 'Jaipur', 'Lucknow', 'Surat', 'Nagpur', 'Indore', 'Bhopal', 'Patna'])]
only rows from India (country column exists) -> df[df['country'].str.lower() == 'india']
cities containing 'pur' -> df[df['city'].str.contains('pur', case=False, na=False)]
""".strip()


def build_analysis_prompt(
    natural_query: str,
    schema_summary: str,
    conversation_history: str = "",
) -> str:
    """
    Build a prompt that instructs the LLM to generate
    a single Pandas expression for the user's question.

    The fixed instructions and examples come first and the per-request
    parts (schema, history, question) last, so providers can reuse the
    cached prefix between requests.

    Parameters:
        natural_query:        The user's current question
        schema_summary:       Schema context (with optional semantic hints)
        conversation_history: Prior Q&A turns for multi-turn ICL context
    """
    history_block = f"\n{conversation_history.strip()}\n" if conversation_history else ""

    return f"""You are a data analysis assistant. You write ONE Python pandas expression that answers the user's question.

RULES:
1. Output exactly one pandas expression: no imports, assignments, print, loops, markdown fences or explanation.
2. The DataFrame is `df`; `pd` (pandas) and `np` (numpy) are available. Read-only operations only (no drop, to_csv, etc.).
3. Use only columns from the schema, spelled exactly. Use the listed top values for category filters and the numeric ranges for thresholds.
4. Filter with boolean indexing. Never use .query(), .eval(), getattr, private attributes (_name) or file IO (read_*, to_*, open).
5. Return a DataFrame, Series or scalar. Keep group labels with .reset_index(); turn periods into text with .astype(str).
6. Never sum or average ID columns. "How many" means counting rows.
7. Geography: filter a country column if one exists; otherwise use .isin() on the city column with well-known cities of that country.
8. A follow-up question ("now only for X") applies the change to the most recent query in the conversation history and keeps its output form (rows stay rows, groups stay groups).

{_FEW_SHOT_EXAMPLES}

DATASET SCHEMA:
{schema_summary.strip()}
{history_block}
USER QUESTION: {natural_query}

Pandas expression:
"""


def build_correction_prompt(
    natural_query: str,
    schema_summary: str,
    failed_code: str,
    error_message: str,
) -> str:
    """
    Self-correction prompt: ask the LLM to fix its own failed code.
    ML Concept: Agentic LLM loop — error as feedback signal.

    FIXED: This is now called directly (not via build_analysis_prompt)
    so the model actually sees the failed code + error message.
    """
    return f"""You are a data analysis assistant. Your previous Pandas code failed. Fix it.

ORIGINAL QUESTION: {natural_query}

FAILED CODE:
{failed_code}

ERROR MESSAGE:
{error_message}

DATASET SCHEMA:
{schema_summary}

RULES:
1. Generate EXACTLY ONE corrected Pandas expression
2. The DataFrame is called `df`; `pd` and `np` are available
3. Use ONLY read-only Pandas operations
4. Reference only columns that exist in the schema — exact spelling
5. Address the specific error shown above
6. NEVER use .query(), .eval(), imports, file IO, getattr or private attributes
7. Output ONLY the code — no explanation, no markdown fences

Write the CORRECTED Pandas expression:
"""


def build_explanation_prompt(code: str, result_summary: str) -> str:
    """
    Build a prompt that instructs the LLM to explain
    the analysis result in plain English.
    """
    return f"""Explain the following data analysis result in simple, non-technical language.
Keep it to 2-3 sentences.

CODE: {code}
RESULT: {result_summary}

Explanation:
"""
