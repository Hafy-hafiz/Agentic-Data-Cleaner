"""STEP 3 + 5 - CLEANING PLANNER AGENT and CLEANING EXECUTOR in one file.

CleaningPlannerAgent : decides WHAT to do (LLM -> JSON plan, rule-based fallback).
CleaningExecutor     : does it, using safe whitelisted pandas code only.
"""

import json
import warnings

import numpy as np
import pandas as pd

from utils import (ALLOWED_ACTIONS, MAX_DROP_FRAC, NULL_TOKENS, call_llm,
                   parse_json, text_columns)


# ----------------------------------------------------------------------------
# PLANNER
# ----------------------------------------------------------------------------
class CleaningPlannerAgent:
    name = "Cleaning Planner Agent"

    SYSTEM = (
        "You are a data-cleaning planner. Given a dataset profile, return ONLY a JSON "
        'list of steps. Each step: {"action": str, "column": str|null, "params": {}, '
        '"reason": str}. Allowed actions: '
        "standardize_nulls(column=null), strip_whitespace(column), "
        "standardize_case(column, params.case in lower|upper|title), convert_numeric(column), "
        "convert_datetime(column), drop_duplicates(column=null), "
        "fill_missing(column, params.method in median|mean|mode|constant|ffill|interpolate|group_median|zero, params.value), "
        "drop_rows_missing(column or null), drop_column(column), clip_outliers(column). "
        "Order: nulls, whitespace, type conversion, case, duplicates, missing, outliers. "
        "Be conservative; never invent columns."
    )

    def run(self, profile, api_key="", logger=None):
        """Returns (plan, used_llm). Each step gets an integer 'id'."""
        user = "PROFILE:\n" + json.dumps(profile, default=str)
        steps = parse_json(call_llm(api_key, self.SYSTEM, user, logger=logger))
        steps = self._sanitize(steps, profile) if isinstance(steps, list) else []
        used_llm = bool(steps)
        if not steps:
            steps = self._rule_based(profile)
        for i, s in enumerate(steps):
            s["id"] = i + 1
        return steps, used_llm

    @staticmethod
    def _sanitize(steps, profile):
        """Throw away anything the LLM invented: unknown actions or unknown columns."""
        ok = []
        for s in steps:
            if not isinstance(s, dict) or s.get("action") not in ALLOWED_ACTIONS:
                continue
            col = s.get("column")
            if col is not None and col not in profile["cols"]:
                continue
            params = s.get("params") if isinstance(s.get("params"), dict) else {}
            ok.append({"action": s["action"], "column": col,
                       "params": params, "reason": str(s.get("reason", ""))})
        return ok

    @staticmethod
    def fill_steps(p, skip=()):
        """Fill steps for columns that have missing values AFTER the prep steps ran."""
        out = []
        for c, i in p["cols"].items():
            if i["missing"] == 0 or any((a, c) in skip for a in
                    ("fill_missing", "drop_column", "drop_rows_missing")):
                continue
            if i["missing_pct"] > 60:
                out.append({"action": "drop_column", "column": c, "params": {},
                            "reason": "%s%% missing after cleaning" % i["missing_pct"]})
            elif i["kind"] == "numeric":
                out.append({"action": "fill_missing", "column": c,
                            "params": {"method": "median"},
                            "reason": "NaNs created by null/type cleaning"})
            elif i["kind"] == "datetime":
                out.append({"action": "fill_missing", "column": c,
                            "params": {"method": "ffill"},
                            "reason": "Unparseable dates - forward fill instead of dropping rows"})
            else:
                out.append({"action": "fill_missing", "column": c,
                            "params": {"method": "mode"},
                            "reason": "Categorical: most frequent value"})
        return out

    @staticmethod
    def _rule_based(p):
        steps = []

        def add(action, col=None, params=None, reason=""):
            steps.append({"action": action, "column": col,
                          "params": params or {}, "reason": reason})

        cols = p["cols"]
        is_text = lambda i: i["kind"] == "text"  # noqa: E731

        if any(is_text(i) and i.get("has_null_tokens") for i in cols.values()):
            add("standardize_nulls", None,
                reason="Convert 'N/A', 'null', '-' etc. to real missing values")
        for c, i in cols.items():
            if is_text(i) and i.get("has_whitespace"):
                add("strip_whitespace", c, reason="Leading/trailing spaces found")
        for c, i in cols.items():
            if is_text(i) and i.get("numeric_like"):
                add("convert_numeric", c, reason="Looks numeric but stored as text")
            elif is_text(i) and i.get("date_like"):
                add("convert_datetime", c, reason="Looks like dates stored as text")
        for c, i in cols.items():
            if (is_text(i) and i.get("case_variants")
                    and not i.get("numeric_like") and not i.get("date_like")):
                add("standardize_case", c, {"case": "lower"},
                    "Same values with different casing")
        if p["duplicate_rows"] > 0:
            add("drop_duplicates", None, reason="%d duplicate rows" % p["duplicate_rows"])
        for c, i in cols.items():
            if i["missing_pct"] > 60:
                add("drop_column", c, reason="%s%% missing - too sparse" % i["missing_pct"])
            elif i["missing"] > 0:
                if i["kind"] == "numeric" or i.get("numeric_like"):
                    add("fill_missing", c, {"method": "median"},
                        "Numeric: median is robust to outliers")
                elif i["kind"] == "datetime" or i.get("date_like"):
                    add("fill_missing", c, {"method": "ffill"},
                        "Forward fill dates instead of dropping rows")
                else:
                    add("fill_missing", c, {"method": "mode"},
                        "Categorical: most frequent value")
        for c, i in cols.items():
            if i["kind"] == "numeric" and i.get("outliers", 0) > 0:
                add("clip_outliers", c, reason="%d outliers (IQR rule)" % i["outliers"])
        return steps


# ----------------------------------------------------------------------------
# EXECUTOR
# ----------------------------------------------------------------------------
class CleaningExecutor:
    name = "Cleaning Executor"

    def run(self, df, steps):
        """Returns (cleaned_df, log_lines). A failing step is logged and skipped."""
        df = df.copy()
        log = []
        for s in steps:
            before = (len(df), df.shape[1])
            try:
                df = self._apply(df, s)
                log.append("✅ #%s %s(%s) rows %d→%d, cols %d→%d" % (
                    s["id"], s["action"], s.get("column"),
                    before[0], len(df), before[1], df.shape[1]))
            except Exception as e:  # noqa: BLE001
                log.append("❌ #%s %s(%s) failed: %s" % (
                    s.get("id"), s.get("action"), s.get("column"), e))
        return df, log

    @staticmethod
    def _apply(df, s):
        a, c, p = s["action"], s.get("column"), s.get("params") or {}
        if a not in ALLOWED_ACTIONS:
            raise ValueError("action not allowed")
        if c is not None and c not in df.columns:
            raise KeyError("column '%s' no longer exists" % c)

        if a == "standardize_nulls":
            for col in text_columns(df):
                mask = df[col].astype(str).str.strip().str.lower().isin(NULL_TOKENS)
                mask = mask & df[col].notna()
                df.loc[mask, col] = np.nan

        elif a == "strip_whitespace":
            df[c] = df[c].where(df[c].isna(), df[c].astype(str).str.strip())
            df[c] = df[c].replace("", np.nan)

        elif a == "standardize_case":
            fn = {"lower": str.lower, "upper": str.upper,
                  "title": str.title}.get(p.get("case", "lower"), str.lower)
            df[c] = df[c].map(lambda v: fn(v) if isinstance(v, str) else v)

        elif a == "convert_numeric":
            cleaned = df[c].where(
                df[c].isna(),
                df[c].astype(str).str.replace(r"[^\d.\-]", "", regex=True))
            df[c] = pd.to_numeric(cleaned, errors="coerce")

        elif a == "convert_datetime":
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                try:
                    df[c] = pd.to_datetime(df[c], errors="coerce",
                                           dayfirst=True, format="mixed")
                except (TypeError, ValueError):  # very old pandas: no format="mixed"
                    df[c] = pd.to_datetime(df[c], errors="coerce", dayfirst=True)

        elif a == "drop_duplicates":
            new = df.drop_duplicates().reset_index(drop=True)
            if len(df) - len(new) > MAX_DROP_FRAC * len(df):
                raise ValueError("would remove %d rows - skipped" % (len(df) - len(new)))
            df = new

        elif a == "fill_missing":
            m, s_ = p.get("method", "median"), df[c]
            is_num = pd.api.types.is_numeric_dtype(s_)
            is_dt = pd.api.types.is_datetime64_any_dtype(s_)
            if is_dt or m == "ffill":
                df[c] = s_.ffill().bfill()
            elif is_num and m in ("median", "mean"):
                df[c] = s_.fillna(s_.median() if m == "median" else s_.mean())
            elif is_num and m == "interpolate":
                df[c] = s_.interpolate(limit_direction="both")
            elif is_num and m == "group_median" and p.get("by") in df.columns:
                df[c] = s_.fillna(df.groupby(p["by"])[c].transform("median")) \
                          .fillna(s_.median())
            elif is_num and m == "zero":
                df[c] = s_.fillna(0)
            elif m == "constant":
                df[c] = s_.fillna(p.get("value", "Unknown"))
            else:  # mode (also the fallback)
                mode = s_.mode()
                df[c] = s_.fillna(mode.iloc[0] if len(mode) else "Unknown")

        elif a == "drop_rows_missing":
            new = df.dropna(subset=[c] if c else None).reset_index(drop=True)
            if len(df) - len(new) > MAX_DROP_FRAC * len(df):
                raise ValueError("would drop %d rows - skipped, use fill_missing"
                                 % (len(df) - len(new)))
            df = new

        elif a == "drop_column":
            df = df.drop(columns=[c])

        elif a == "clip_outliers":
            if not pd.api.types.is_numeric_dtype(df[c]):
                raise TypeError("column is not numeric")
            q1, q3 = df[c].quantile(0.25), df[c].quantile(0.75)
            iqr = q3 - q1
            df[c] = df[c].clip(q1 - 1.5 * iqr, q3 + 1.5 * iqr)

        return df
