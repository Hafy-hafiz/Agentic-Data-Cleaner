"""STEP 1 - CSV UPLOAD (+ data profiling).

load_csv()      : reads a CSV safely (any encoding, ; or tab separators, BOM, size limit).
ProfilingAgent  : inspects the data and returns a JSON-friendly profile for the planner.
"""

import io
import os
import warnings

import pandas as pd

from utils import NULL_TOKENS

MAX_MB = 50
# optional currency symbol, commas, decimals, optional %
NUMERIC_PATTERN = r"^\s*[$€£₹]?\s*-?[\d,]*\.?\d+\s*%?\s*$"


# ----------------------------------------------------------------------------
# Loader
# ----------------------------------------------------------------------------
def _read_bytes(source):
    if isinstance(source, (str, os.PathLike)):
        with open(source, "rb") as f:
            return f.read()
    if hasattr(source, "seek"):
        source.seek(0)
    return source.read()


def _parse(raw, **kwargs):
    # utf-8-sig removes the invisible BOM that Excel adds; latin-1 never fails.
    try:
        return pd.read_csv(io.BytesIO(raw), encoding="utf-8-sig", **kwargs)
    except UnicodeDecodeError:
        return pd.read_csv(io.BytesIO(raw), encoding="latin-1", **kwargs)


def load_csv(source, max_mb=MAX_MB):
    """source = file path OR a file-like object (e.g. Streamlit's uploaded file).
    Returns a DataFrame; raises ValueError with a friendly message on problems."""
    raw = _read_bytes(source)
    size_mb = len(raw) / (1024 * 1024)
    if size_mb > max_mb:
        raise ValueError("File is %.1f MB; the limit is %d MB." % (size_mb, max_mb))
    if not raw.strip():
        raise ValueError("The CSV file is empty.")

    try:
        df = _parse(raw)
        # one column + a different delimiter in the header -> re-read with auto-detect
        if df.shape[1] == 1:
            first_line = raw[:3000].decode("utf-8", "ignore").splitlines()[0]
            if any(d in first_line for d in (";", "\t", "|")):
                df = _parse(raw, sep=None, engine="python")
    except pd.errors.EmptyDataError:
        raise ValueError("The CSV file is empty.")
    except pd.errors.ParserError as e:
        raise ValueError("Could not parse the CSV: %s" % e)

    if df.empty:
        raise ValueError("The CSV has no data rows.")

    # tidy column names and make them unique
    df.columns = [str(c).strip() for c in df.columns]
    seen, new_cols = {}, []
    for c in df.columns:
        if c in seen:
            seen[c] += 1
            new_cols.append("%s_%d" % (c, seen[c]))
        else:
            seen[c] = 0
            new_cols.append(c)
    df.columns = new_cols
    return df


# ----------------------------------------------------------------------------
# Profiling agent
# ----------------------------------------------------------------------------
class ProfilingAgent:
    name = "Profiling Agent"

    def run(self, df):
        profile = {
            "rows": int(len(df)),
            "columns": int(df.shape[1]),
            "duplicate_rows": int(df.duplicated().sum()),
            "total_missing": int(df.isna().sum().sum()),
            "cols": {},
        }
        for c in df.columns:
            s = df[c]
            info = {
                "dtype": str(s.dtype),
                "missing": int(s.isna().sum()),
                "missing_pct": round(float(s.isna().mean() * 100), 1),
                "unique": int(s.nunique()),
            }
            if pd.api.types.is_numeric_dtype(s):
                info["kind"] = "numeric"
                clean = s.dropna()
                if len(clean):
                    q1, q3 = clean.quantile(0.25), clean.quantile(0.75)
                    iqr = q3 - q1
                    out = ((clean < q1 - 1.5 * iqr) | (clean > q3 + 1.5 * iqr)).sum()
                    info.update(
                        min=float(clean.min()),
                        max=float(clean.max()),
                        mean=round(float(clean.mean()), 3),
                        outliers=int(out),
                    )
            elif pd.api.types.is_datetime64_any_dtype(s):
                info["kind"] = "datetime"
            else:
                info["kind"] = "text"
                txt = s.dropna().astype(str)
                info["sample"] = txt.unique()[:5].tolist()
                info["has_whitespace"] = bool((txt != txt.str.strip()).any())
                info["has_null_tokens"] = bool(
                    txt.str.strip().str.lower().isin(NULL_TOKENS).any()
                )
                if len(txt):
                    num_share = txt.str.match(NUMERIC_PATTERN).mean()
                    info["numeric_like"] = bool(num_share > 0.8)
                    date_share = 0.0
                    if not info["numeric_like"]:
                        with warnings.catch_warnings():
                            warnings.simplefilter("ignore")
                            date_share = pd.to_datetime(
                                txt, errors="coerce", dayfirst=True
                            ).notna().mean()
                    info["date_like"] = bool(date_share > 0.8)
                    info["case_variants"] = bool(
                        txt.str.strip().nunique() > txt.str.strip().str.lower().nunique()
                    )
            profile["cols"][c] = info
        return profile
