"""STEP 6 + 7 - VALIDATION AGENT, INSIGHTS AGENT and REPORT AGENT in one file.

ValidationAgent : checks the cleaned data, builds a repair plan when it fails.
InsightsAgent   : short insights about the cleaned data (LLM, with plain fallback).
ReportAgent     : assembles the final markdown report.
"""

import json

import pandas as pd

from utils import call_llm, text_columns


# ----------------------------------------------------------------------------
# VALIDATION
# ----------------------------------------------------------------------------
class ValidationAgent:
    name = "Validation Agent"

    def run(self, original, cleaned, steps):
        """Returns {"passed": bool, "issues": [{"check","column","detail"}, ...]}"""
        issues = []
        if cleaned.empty:
            issues.append({"check": "non_empty", "column": None,
                           "detail": "Dataset is empty"})
            return {"passed": False, "issues": issues}

        if len(cleaned) < 0.5 * len(original):
            issues.append({"check": "row_retention", "column": None,
                           "detail": "Lost %d of %d rows (>50%%)" % (
                               len(original) - len(cleaned), len(original))})
        dups = int(cleaned.duplicated().sum())
        if dups:
            issues.append({"check": "duplicates", "column": None,
                           "detail": "%d duplicate rows remain" % dups})

        for c in cleaned.columns:
            n = int(cleaned[c].isna().sum())
            if n:
                issues.append({"check": "missing", "column": c,
                               "detail": "%d missing values remain" % n})

        for s in steps:
            c = s.get("column")
            if c in cleaned.columns:
                if s["action"] == "convert_numeric" and \
                        not pd.api.types.is_numeric_dtype(cleaned[c]):
                    issues.append({"check": "dtype", "column": c,
                                   "detail": "Should be numeric"})
                if s["action"] == "convert_datetime" and \
                        not pd.api.types.is_datetime64_any_dtype(cleaned[c]):
                    issues.append({"check": "dtype", "column": c,
                                   "detail": "Should be datetime"})
        return {"passed": not issues, "issues": issues}

    @staticmethod
    def repair_plan(cleaned, issues):
        """The 'Failed -> Re-clean' branch: turn issues into extra cleaning steps."""
        steps = []
        for i in issues:
            c = i.get("column")
            if i["check"] == "duplicates":
                steps.append({"action": "drop_duplicates", "column": None, "params": {},
                              "reason": "Repair: duplicates remain"})
            elif i["check"] == "missing" and c in cleaned.columns:
                if pd.api.types.is_numeric_dtype(cleaned[c]):
                    m = "median"
                elif pd.api.types.is_datetime64_any_dtype(cleaned[c]):
                    m = "ffill"
                else:
                    m = "mode"
                steps.append({"action": "fill_missing", "column": c,
                              "params": {"method": m},
                              "reason": "Repair: leftover missing"})
        for k, s in enumerate(steps):
            s["id"] = 100 + k
        return steps


# ----------------------------------------------------------------------------
# INSIGHTS
# ----------------------------------------------------------------------------
class InsightsAgent:
    name = "Insights Agent"

    def run(self, before, after, api_key="", logger=None):
        num = after.select_dtypes("number")
        facts = {
            "rows_before": len(before),
            "rows_after": len(after),
            "missing_before": int(before.isna().sum().sum()),
            "missing_after": int(after.isna().sum().sum()),
            "numeric_summary": json.loads(num.describe().round(2).to_json())
            if len(num.columns) else {},
            "top_categories": {
                c: after[c].value_counts().head(3).to_dict()
                for c in text_columns(after)[:5]
            },
        }
        pairs = []
        corr = num.corr()
        for i, a in enumerate(corr.columns):
            for b in corr.columns[i + 1:]:
                if pd.notna(corr.loc[a, b]):
                    pairs.append((a, b, round(float(corr.loc[a, b]), 2)))
        facts["top_correlations"] = sorted(pairs, key=lambda x: -abs(x[2]))[:3]

        text = call_llm(
            api_key,
            "You are a data analyst. Write 5-7 concise markdown bullet insights from "
            "these facts about a cleaned dataset: data-quality improvement, notable "
            "distributions, correlations, and 2 suggested next steps. "
            "Do not invent numbers.",
            json.dumps(facts, default=str),
            logger=logger,
        )
        if text:
            return text

        lines = [
            "- Rows: %d → %d" % (facts["rows_before"], facts["rows_after"]),
            "- Missing cells: %d → %d" % (facts["missing_before"], facts["missing_after"]),
        ]
        for a, b, r in facts["top_correlations"]:
            lines.append("- Correlation between **%s** and **%s**: %s" % (a, b, r))
        for c, vc in facts["top_categories"].items():
            lines.append("- Top values in **%s**: %s" % (c, vc))
        lines.append("- Next steps: explore feature engineering and train a baseline model.")
        return "\n".join(lines)


# ----------------------------------------------------------------------------
# REPORT
# ----------------------------------------------------------------------------
class ReportAgent:
    name = "Report Agent"

    @staticmethod
    def build(before, after, log, validation, insights, attempts):
        md = [
            "# Data Cleaning Report", "",
            "## Summary",
            "- Rows: %d → %d" % (len(before), len(after)),
            "- Columns: %d → %d" % (before.shape[1], after.shape[1]),
            "- Missing cells: %d → %d" % (int(before.isna().sum().sum()),
                                          int(after.isna().sum().sum())),
            "- Duplicate rows: %d → %d" % (int(before.duplicated().sum()),
                                           int(after.duplicated().sum())),
            "- Re-clean attempts: %d" % attempts,
            "- Validation: %s" % ("PASSED" if validation["passed"] else "FAILED"), "",
            "## Steps applied",
            *["- " + x for x in log], "",
            "## Insights", insights,
        ]
        if not validation["passed"]:
            md += ["", "## Remaining issues"]
            md += ["- %s (%s): %s" % (i["check"], i["column"], i["detail"])
                   for i in validation["issues"]]
        return "\n".join(md)
