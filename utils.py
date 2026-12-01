"""Shared constants + small helpers (Claude call, JSON parsing, safe printing)."""

import json
import os
import re

import pandas as pd

# You can change the model without editing code:  set CLAUDE_MODEL=your-model-name
MODEL = os.environ.get("CLAUDE_MODEL", "claude-sonnet-5-5")

# Text values that really mean "missing"
NULL_TOKENS = ["", "na", "n/a", "nan", "null", "none", "-", "--", "?", "missing"]
MAX_DROP_FRAC = 0.05

# The ONLY actions the planner may choose and the executor may run.
# The LLM never executes code - it only picks from this list.
ALLOWED_ACTIONS = {
    "standardize_nulls",
    "strip_whitespace",
    "standardize_case",
    "convert_numeric",
    "convert_datetime",
    "drop_duplicates",
    "fill_missing",
    "drop_rows_missing",
    "drop_column",
    "clip_outliers",
}


def text_columns(df):
    """Columns that hold text. Works on pandas 2.x ('object') and 3.x ('str')."""
    return [
        c for c in df.columns
        if not pd.api.types.is_numeric_dtype(df[c])
        and not pd.api.types.is_datetime64_any_dtype(df[c])
    ]


def safe_print(msg):
    """print() that never crashes on Windows consoles that cannot show emojis."""
    try:
        print(msg)
    except UnicodeEncodeError:
        print(str(msg).encode("ascii", "replace").decode())


def call_llm(api_key, system, user, max_tokens=1500, logger=None):
    """Ask Claude. Returns text, or None on ANY problem (no key, no internet, bad key...)
    so every agent can fall back to rule-based logic and the app never crashes."""
    if not api_key:
        return None
    try:
        import anthropic

        client = anthropic.Anthropic(api_key=api_key)
        resp = client.messages.create(
            model=MODEL,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": user}],
        )
        return "".join(b.text for b in resp.content if b.type == "text")
    except Exception as e:  # noqa: BLE001
        if logger:
            logger("⚠️ LLM call failed, using fallback: " + str(e)[:200])
        return None


def parse_json(text):
    """Extract JSON from an LLM reply (handles ```json fences and extra words)."""
    if not text:
        return None
    text = re.sub(r"```(?:json)?", "", text).strip("` \n")
    try:
        return json.loads(text)
    except Exception:  # noqa: BLE001
        m = re.search(r"(\[.*\]|\{.*\})", text, re.S)
        if m:
            try:
                return json.loads(m.group(1))
            except Exception:  # noqa: BLE001
                return None
    return None
