"""COMBINED DASHBOARD AGENT  (replaces dashboard_agent.py + powerbi_agent.py + powerbi_export.py)

One call builds everything a dashboard needs from the cleaned data:

    kit = CombinedDashboardAgent().run(before, after, res, api_key, logger)

  1. CHART PLAN   LLM (optional) or rules pick charts from a fixed whitelist
  2. PREVIEW      fixed Plotly code draws them  -> kit["figures"], kit["html"]
  3. POWER BI KIT DAX measures, Power Query (M), blueprint, theme, MCP prompt, data CSVs
                  -> kit["measures"], kit["m"], kit["queries"], kit["blueprint"],
                     kit["theme"], kit["prompt"], kit["zip"]

`res` is the Supervisor.phase2_execute() result (needs "insights", "validation", "log").
Nothing here executes code from an LLM: the LLM only chooses the chart plan.
"""

import html as _html
import io
import json
import re
import zipfile

import pandas as pd

try:                                  # plotly is OPTIONAL (only for the preview)
    import plotly.express as px
    import plotly.graph_objects as go
    HAS_PLOTLY = True
except ImportError:                   # pragma: no cover
    HAS_PLOTLY = False

from utils import call_llm, parse_json

CHART_TYPES = {"trend", "bar_top", "histogram", "scatter", "corr_heatmap", "box"}
MAX_CHARTS = 8
FACT = "cleaned_data"
DATE_TABLE = "DimDate"


# =============================================================================
# PART A - data tables for the zip (was powerbi_export.py)
# =============================================================================
def build_powerbi_zip(before, after, res):
    """Returns the bytes of a zip with dashboard-ready CSV tables."""
    files = {}

    def add(df, name):
        files[name + ".csv"] = df.to_csv(index=False, encoding="utf-8-sig")

    add(after, "cleaned_data")
    add(pd.DataFrame({
        "metric": ["Rows", "Columns", "Missing cells", "Duplicate rows"],
        "before": [len(before), before.shape[1], int(before.isna().sum().sum()),
                   int(before.duplicated().sum())],
        "after": [len(after), after.shape[1], int(after.isna().sum().sum()),
                  int(after.duplicated().sum())],
    }), "kpi_summary")

    b = before.reindex(columns=after.columns)
    add(pd.DataFrame({"column": after.columns, "dtype": after.dtypes.astype(str).values,
                      "missing_before": b.isna().sum().values,
                      "missing_after": after.isna().sum().values,
                      "unique": after.nunique().values}), "column_quality")

    num = after.select_dtypes("number")
    if num.shape[1]:
        add(num.describe().T.reset_index().rename(columns={"index": "column"}),
            "numeric_summary")
        corr = num.corr().stack().reset_index()
        corr.columns = ["col_a", "col_b", "correlation"]
        add(corr[corr.col_a < corr.col_b], "correlations")

    add(pd.DataFrame({"step": res["log"]}), "cleaning_log")
    add(pd.DataFrame(res["validation"]["issues"],
                     columns=["check", "column", "detail"]), "validation_issues")
    add(pd.DataFrame({"insight": [l.lstrip("- ").strip()
                                  for l in res["insights"].splitlines() if l.strip()]}),
        "insights")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in files.items():
            z.writestr(name, text.encode("utf-8"))
    return buf.getvalue()

# =============================================================================
# PART B - chart plan + Plotly preview + HTML (was dashboard_agent.py)
# =============================================================================
class DashboardAgent:
    name = "Dashboard Agent"

    SYSTEM = (
        "You are a BI dashboard designer. Given a column summary of a cleaned dataset, "
        "return ONLY a JSON list of 4-8 charts that communicate the most important "
        'insights. Each chart: {"type": str, "x": str|null, "y": str|null, '
        '"agg": "sum|mean|count", "title": str, "message": str}. '
        "Allowed types: trend(x=datetime col, y=numeric col, agg), "
        "bar_top(x=category col, y=numeric col or null, agg), histogram(x=numeric col), "
        "scatter(x=numeric, y=numeric), corr_heatmap(no columns), "
        "box(x=category col, y=numeric col). "
        "title = a plain-language takeaway (not just a column name). "
        "message = one sentence on why it matters. Use ONLY the given column names."
    )

    # ------------------------------------------------------------------ run
    def run(self, before, after, insights="", validation=None, api_key="", logger=None):
        spec, used_llm = self.plan(after, api_key, logger)

        figures = []
        if not HAS_PLOTLY:
            if logger:
                logger("ℹ️ plotly not installed - chart preview skipped (spec still built)")
            return {"spec": spec, "figures": [], "html": ""}
        for s in spec:
            try:
                fig = self._draw(after, s)
                if fig is not None:
                    figures.append((s["title"], s.get("message", ""), fig))
            except Exception as e:  # noqa: BLE001 - one bad chart never kills the dashboard
                if logger:
                    logger("⚠️ chart '%s' skipped: %s" % (s.get("title"), str(e)[:120]))
        figures.append(self._quality_chart(before, after))

        if logger:
            logger("📊 %s: %d charts (%s)" % (
                self.name, len(figures), "LLM" if used_llm else "rule-based"))
        page = self._html(before, after, insights, validation, figures)
        return {"spec": spec, "figures": figures, "html": page}

    def plan(self, after, api_key="", logger=None):
        """Chart spec only (no plotly needed). Returns (spec, used_llm)."""
        summary = self._summarize(after)
        spec = []
        if api_key:
            raw = parse_json(call_llm(api_key, self.SYSTEM,
                                      json.dumps(summary, default=str), logger=logger))
            spec = self._sanitize(raw, summary) if isinstance(raw, list) else []
        used_llm = bool(spec)
        if not spec:
            spec = self._rule_based(after, summary)
        return spec[:MAX_CHARTS], used_llm

    # ------------------------------------------------------------- summary
    @staticmethod
    def _summarize(df):
        cols = {}
        for c in df.columns:
            s = df[c]
            if pd.api.types.is_datetime64_any_dtype(s):
                cols[c] = {"kind": "datetime"}
            elif pd.api.types.is_numeric_dtype(s):
                if (pd.api.types.is_integer_dtype(s) and s.nunique() == len(s)
                        and len(s) > 20):                       # looks like an ID
                    cols[c] = {"kind": "id"}
                else:
                    cols[c] = {"kind": "numeric", "mean": round(float(s.mean()), 2),
                               "min": float(s.min()), "max": float(s.max())}
            elif s.nunique() <= 40:
                cols[c] = {"kind": "category", "unique": int(s.nunique()),
                           "top": s.value_counts().head(3).index.astype(str).tolist()}
            else:
                cols[c] = {"kind": "other"}
        return {"rows": int(len(df)), "cols": cols}

    @staticmethod
    def _sanitize(raw, summary):
        cols, ok = summary["cols"], []
        need = {"trend": ("datetime", "numeric"), "bar_top": ("category", None),
                "histogram": ("numeric", None), "scatter": ("numeric", "numeric"),
                "corr_heatmap": (None, None), "box": ("category", "numeric")}
        for s in raw:
            if not isinstance(s, dict) or s.get("type") not in CHART_TYPES:
                continue
            kx, ky = need[s["type"]]
            x, y = s.get("x"), s.get("y")
            if kx and cols.get(x, {}).get("kind") != kx:
                continue
            if ky and cols.get(y, {}).get("kind") != ky:
                continue
            if s["type"] == "bar_top" and y is not None and \
                    cols.get(y, {}).get("kind") != "numeric":
                y = None
            agg = s.get("agg") if s.get("agg") in ("sum", "mean", "count") else "sum"
            ok.append({"type": s["type"], "x": x, "y": y, "agg": agg,
                       "title": str(s.get("title", ""))[:120] or "Chart",
                       "message": str(s.get("message", ""))[:240]})
        return ok

    @staticmethod
    def _rule_based(df, summary):
        cols = summary["cols"]
        nums = [c for c, i in cols.items() if i["kind"] == "numeric"]
        cats = [c for c, i in cols.items() if i["kind"] == "category"]
        dates = [c for c, i in cols.items() if i["kind"] == "datetime"]
        spec = []
        if dates and nums:
            spec.append({"type": "trend", "x": dates[0], "y": nums[0], "agg": "sum",
                         "title": "How %s changes over time" % nums[0],
                         "message": "Spot growth, decline and seasonality in %s." % nums[0]})
        for c in cats[:2]:
            y = nums[0] if nums else None
            spec.append({"type": "bar_top", "x": c, "y": y, "agg": "sum" if y else "count",
                         "title": "Top %s by %s" % (c, y or "record count"),
                         "message": "Which %s values drive the most volume." % c})
        for c in nums[:3]:
            spec.append({"type": "histogram", "x": c, "y": None, "agg": "count",
                         "title": "Distribution of %s" % c,
                         "message": "Shape and spread of %s after cleaning." % c})
        if len(nums) >= 2:
            corr = df[nums].corr().abs().stack().reset_index()
            corr.columns = ["a", "b", "r"]
            corr = corr[corr.a < corr.b].sort_values("r", ascending=False)
            if len(corr):
                a, b = corr.iloc[0]["a"], corr.iloc[0]["b"]
                spec.append({"type": "scatter", "x": a, "y": b, "agg": "count",
                             "title": "%s vs %s (strongest relationship)" % (a, b),
                             "message": "The most strongly related pair of numeric columns."})
        if len(nums) >= 3:
            spec.append({"type": "corr_heatmap", "x": None, "y": None, "agg": "count",
                         "title": "Correlation between numeric columns",
                         "message": "Dark cells = strong relationships."})
        if cats and nums:
            spec.append({"type": "box", "x": cats[0], "y": nums[0], "agg": "count",
                         "title": "%s spread by %s" % (nums[0], cats[0]),
                         "message": "Compare typical values and outliers per group."})
        return spec

    # ---------------------------------------------------------------- draw
    @staticmethod
    def _draw(df, s):
        t, x, y, agg = s["type"], s.get("x"), s.get("y"), s.get("agg", "sum")
        if t == "trend":
            d = df[[x, y]].dropna().set_index(x)[y]
            span = (d.index.max() - d.index.min()).days
            rule = "MS" if span > 90 else "D"
            g = getattr(d.resample(rule), "mean" if agg == "mean" else "sum")().reset_index()
            return px.line(g, x=x, y=y, markers=True)
        if t == "bar_top":
            if y:
                g = getattr(df.groupby(x)[y], "mean" if agg == "mean" else "sum")()
            else:
                g = df[x].value_counts()
            g = g.sort_values(ascending=False).head(10).reset_index()
            g.columns = [x, y or "count"]
            return px.bar(g, x=x, y=g.columns[1])
        if t == "histogram":
            return px.histogram(df, x=x, nbins=30)
        if t == "scatter":
            d = df.sample(min(len(df), 5000), random_state=0)
            return px.scatter(d, x=x, y=y, opacity=0.5)
        if t == "corr_heatmap":
            corr = df.select_dtypes("number").corr().round(2)
            return px.imshow(corr, text_auto=True, color_continuous_scale="RdBu_r",
                             zmin=-1, zmax=1)
        if t == "box":
            top = df[x].value_counts().head(10).index
            return px.box(df[df[x].isin(top)], x=x, y=y)
        return None

    @staticmethod
    def _quality_chart(before, after):
        b = before.reindex(columns=after.columns)
        cols = list(after.columns)
        fig = go.Figure([
            go.Bar(name="Missing before", x=cols, y=b.isna().sum().values),
            go.Bar(name="Missing after", x=cols, y=after.isna().sum().values),
        ])
        fig.update_layout(barmode="group")
        return ("Data quality: missing values before vs after cleaning",
                "Every bar in 'after' should be at or near zero.", fig)

    # ---------------------------------------------------------------- html
    @staticmethod
    def _md(text):
        out = []
        for line in str(text).splitlines():
            line = line.strip().lstrip("-*• ").strip()
            if not line:
                continue
            line = _html.escape(line)
            line = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", line)
            out.append("<li>%s</li>" % line)
        return "<ul>%s</ul>" % "".join(out)

    def _html(self, before, after, insights, validation, figures):
        miss_b, miss_a = int(before.isna().sum().sum()), int(after.isna().sum().sum())
        dup_b, dup_a = int(before.duplicated().sum()), int(after.duplicated().sum())
        status = "PASSED" if (validation or {}).get("passed", True) else "ISSUES"
        kpis = [("Rows", "%d → %d" % (len(before), len(after))),
                ("Columns", "%d → %d" % (before.shape[1], after.shape[1])),
                ("Missing cells", "%d → %d" % (miss_b, miss_a)),
                ("Duplicate rows", "%d → %d" % (dup_b, dup_a)),
                ("Validation", status)]
        cards = "".join('<div class="kpi"><div class="l">%s</div><div class="v">%s</div></div>'
                        % (_html.escape(k), _html.escape(v)) for k, v in kpis)
        blocks = []
        for n, (title, msg, fig) in enumerate(figures):
            fig.update_layout(margin=dict(l=20, r=20, t=10, b=20), height=360,
                              template="plotly_white")
            div = fig.to_html(full_html=False, include_plotlyjs=True if n == 0 else False)
            blocks.append('<div class="card"><h3>%s</h3><p>%s</p>%s</div>' % (
                _html.escape(title), _html.escape(msg), div))
        return """<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Data Cleaning Dashboard</title><style>
body{font-family:Segoe UI,Arial,sans-serif;background:#f4f6f8;margin:0;padding:24px;color:#1b2430}
h1{margin:0 0 16px}.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px}
.kpi{background:#fff;border-radius:10px;padding:14px;box-shadow:0 1px 3px #0001}
.kpi .l{font-size:12px;color:#6b7785}.kpi .v{font-size:22px;font-weight:600;margin-top:4px}
.ins{background:#fff;border-radius:10px;padding:8px 20px;margin:16px 0;box-shadow:0 1px 3px #0001}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(480px,1fr));gap:16px}
.card{background:#fff;border-radius:10px;padding:14px 16px;box-shadow:0 1px 3px #0001}
.card h3{margin:0 0 4px;font-size:16px}.card p{margin:0 0 6px;color:#6b7785;font-size:13px}
</style></head><body><h1>📊 Data Cleaning Dashboard</h1>
<div class="kpis">%s</div>
<div class="ins"><h3>Key insights</h3>%s</div>
<div class="grid">%s</div></body></html>""" % (cards, self._md(insights), "".join(blocks))

# =============================================================================
# PART C - Power BI kit: DAX, Power Query, blueprint, theme (was powerbi_agent.py)
# =============================================================================
def _col(table, c):
    return "%s[%s]" % (table, str(c).replace("]", "]]"))


def _m(text):
    return str(text).replace('"', '""')


def _mname(c):
    return str(c).replace("[", "(").replace("]", ")")


class PowerBIAgent:
    name = "Power BI Agent"

    # ---------------------------------------------------------------- run
    def run(self, before, after, res, spec, logger=None):
        self.after = after
        self.nums = [c for c in after.columns
                     if pd.api.types.is_numeric_dtype(after[c])
                     and not pd.api.types.is_bool_dtype(after[c])
                     and not (pd.api.types.is_integer_dtype(after[c])
                              and after[c].nunique() == len(after) and len(after) > 20)]
        self.dates = [c for c in after.columns
                      if pd.api.types.is_datetime64_any_dtype(after[c])]
        self.cats = [c for c in after.columns
                     if c not in self.nums and c not in self.dates
                     and not pd.api.types.is_numeric_dtype(after[c])
                     and after[c].nunique() <= 40]

        measures = self._measures()
        out = {
            "measures": self._measures_text(measures),
            "queries": self._queries(measures),
            "m": self._m_script(res),
            "blueprint": self._blueprint(spec, measures),
            "theme": self._theme(),
            "prompt": self._mcp_prompt(),
        }
        out["zip"] = self._zip(before, after, res, out)
        if logger:
            logger("📈 %s: %d DAX measures, %d pages" % (
                self.name, len(measures), out["blueprint"].count("\n## Page")))
        return out

    # ------------------------------------------------------------ measures
    def _measures(self):
        """list of (name, dax, format, folder)"""
        F, M = FACT, []
        add = lambda n, d, f="", fo="": M.append((n, d, f, fo))  # noqa: E731

        add("Row Count", "COUNTROWS(%s)" % F, "#,0", "Core")
        for c in self.nums[:4]:
            add("Total %s" % _mname(c), "SUM(%s)" % _col(F, c), "#,0.##", "Core")
            add("Average %s" % _mname(c), "AVERAGE(%s)" % _col(F, c), "#,0.##", "Core")
            add("Median %s" % _mname(c), "MEDIAN(%s)" % _col(F, c), "#,0.##", "Core")
            add("%s Share %%" % _mname(c),
                "DIVIDE([Total %s], CALCULATE([Total %s], ALL(%s)))" % (
                    _mname(c), _mname(c), F), "0.0%", "Core")

        main = self.nums[0] if self.nums else None
        if main and self.dates:
            t = "Total %s" % _mname(main)
            add("%s PM" % t, "CALCULATE([%s], DATEADD(%s[Date], -1, MONTH))" % (
                t, DATE_TABLE), "#,0.##", "Time intelligence")
            add("%s MoM %%" % t, "DIVIDE([%s] - [%s PM], [%s PM])" % (t, t, t),
                "0.0%", "Time intelligence")
            add("%s YTD" % t, "TOTALYTD([%s], %s[Date])" % (t, DATE_TABLE),
                "#,0.##", "Time intelligence")
            add("%s YoY %%" % t,
                "DIVIDE([%s] - CALCULATE([%s], SAMEPERIODLASTYEAR(%s[Date])), "
                "CALCULATE([%s], SAMEPERIODLASTYEAR(%s[Date])))" % (
                    t, t, DATE_TABLE, t, DATE_TABLE), "0.0%", "Time intelligence")

        for c in self.cats[:2]:
            measure = "[Total %s]" % _mname(main) if main else "[Row Count]"
            add("Top %s" % _mname(c),
                "VAR t = TOPN(1, ALL(%s), %s)\nRETURN CONCATENATEX(t, %s, \", \")" % (
                    _col(F, c), measure, _col(F, c)), "", "Highlights")

        k = "kpi_summary"
        pick = lambda m, side: ('CALCULATE(SUM(%s[%s]), %s[metric] = "%s")'  # noqa: E731
                                % (k, side, k, m))
        add("Rows Before", pick("Rows", "before"), "#,0", "Data quality")
        add("Rows After", pick("Rows", "after"), "#,0", "Data quality")
        add("Missing Cells Before", pick("Missing cells", "before"), "#,0", "Data quality")
        add("Missing Cells After", pick("Missing cells", "after"), "#,0", "Data quality")
        add("Duplicates Before", pick("Duplicate rows", "before"), "#,0", "Data quality")
        add("Duplicates After", pick("Duplicate rows", "after"), "#,0", "Data quality")
        add("Row Retention %", "DIVIDE([Rows After], [Rows Before])", "0.0%", "Data quality")
        add("Missing Reduced %",
            "DIVIDE([Missing Cells Before] - [Missing Cells After], [Missing Cells Before])",
            "0.0%", "Data quality")
        add("Validation Status",
            'IF(COUNTROWS(validation_issues) = 0, "PASSED", '
            '"ISSUES: " & COUNTROWS(validation_issues))', "", "Data quality")
        add("Steps Applied", "COUNTROWS(cleaning_log)", "#,0", "Data quality")
        add("Insight Text", "CONCATENATEX(insights, insights[insight], UNICHAR(10))",
            "", "Data quality")
        return M

    def _measures_text(self, measures):
        lines = [
            "// POWER BI MEASURES - generated by the Power BI Agent",
            "// Paste each one with: Home > New measure   (or let Claude + the Power BI",
            "// Modeling MCP server create them - see claude_mcp_prompt.md).",
            "// Home table for all measures: %s" % FACT, ""]
        if self.dates:
            d = _col(FACT, self.dates[0])
            lines += [
                "// ===== DATE TABLE (create via Modeling > New table) =====",
                "// Then: Model view -> relate %s[Date] (one) to %s (many),"
                % (DATE_TABLE, d),
                "// and Table tools -> Mark as date table. Sort [Month] by [Month No].",
                "%s =" % DATE_TABLE,
                "ADDCOLUMNS(",
                "    CALENDAR(DATE(YEAR(MIN(%s)), 1, 1), DATE(YEAR(MAX(%s)), 12, 31))," % (d, d),
                '    "Year", YEAR([Date]),',
                '    "Month No", MONTH([Date]),',
                '    "Month", FORMAT([Date], "MMM"),',
                '    "Year-Month", FORMAT([Date], "yyyy-MM")',
                ")", ""]
        folder = None
        for name, dax, fmt, fo in measures:
            if fo != folder:
                lines += ["// ===== %s =====" % fo]
                folder = fo
            if fmt:
                lines.append("// format: %s" % fmt)
            body = dax.replace("\n", "\n    ")
            lines.append("%s =\n    %s\n" % (name, body) if "\n" in dax
                         else "%s = %s\n" % (name, dax))
        return "\n".join(lines)

    def _queries(self, measures):
        names = [n for n, _, _, fo in measures if fo in ("Core", "Data quality")][:12]
        row = ", ".join('"%s", [%s]' % (n, n) for n in names)
        out = ["// Run in Power BI Desktop > DAX query view (after creating the measures)",
               "EVALUATE", "ROW(%s)" % row, ""]
        main = self.nums[0] if self.nums else None
        for c in self.cats[:2]:
            m = "Total %s" % _mname(main) if main else "Row Count"
            out += ["EVALUATE", "TOPN(10,",
                    '    SUMMARIZECOLUMNS(%s, "Value", [%s]),' % (_col(FACT, c), m),
                    "    [Value], DESC)", ""]
        out += ["EVALUATE validation_issues", "", "EVALUATE kpi_summary"]
        return "\n".join(out)

    # ------------------------------------------------------- Power Query M
    def _m_type(self, s):
        if pd.api.types.is_bool_dtype(s):
            return "type logical"
        if pd.api.types.is_datetime64_any_dtype(s):
            return "type date"
        if pd.api.types.is_integer_dtype(s):
            return "Int64.Type"
        if pd.api.types.is_numeric_dtype(s):
            return "type number"
        return "type text"

    def _m_query(self, name, types):
        t = ", ".join('{"%s", %s}' % (_m(c), ty) for c, ty in types)
        return ('// ---- Query: %s ----\n'
                'let\n'
                '    Source = Csv.Document(File.Contents(DataFolder & "\\%s.csv"),\n'
                '        [Delimiter = ",", Encoding = 65001, QuoteStyle = QuoteStyle.Csv]),\n'
                '    Headers = Table.PromoteHeaders(Source, [PromoteAllScalars = true]),\n'
                '    Typed = Table.TransformColumnTypes(Headers, {%s}, "en-US")\n'
                'in\n    Typed\n') % (name, name, t)

    def _m_script(self, res):
        a = self.after
        q = [
            "// POWER QUERY (M) - generated by the Power BI Agent",
            "// 1) Home > Transform data > New Source > Blank Query > Advanced Editor",
            "//    Create a TEXT parameter first: Manage Parameters > New, name = DataFolder,",
            '//    value = the folder where you unzipped data\\  e.g. C:\\Users\\you\\data',
            "// 2) For each block below: New Source > Blank Query > Advanced Editor,",
            "//    paste the block, and rename the query to the name in the header.",
            "// Date columns are loaded as Date (day level) so DimDate can relate to them.", "",
            self._m_query(FACT, [(c, self._m_type(a[c])) for c in a.columns]),
            self._m_query("kpi_summary", [("metric", "type text"), ("before", "Int64.Type"),
                                          ("after", "Int64.Type")]),
            self._m_query("column_quality", [
                ("column", "type text"), ("dtype", "type text"),
                ("missing_before", "Int64.Type"), ("missing_after", "Int64.Type"),
                ("unique", "Int64.Type")]),
            self._m_query("cleaning_log", [("step", "type text")]),
            self._m_query("validation_issues", [("check", "type text"),
                                                ("column", "type text"),
                                                ("detail", "type text")]),
            self._m_query("insights", [("insight", "type text")]),
        ]
        if len(a.select_dtypes("number").columns) >= 1:
            q.append(self._m_query("correlations", [("col_a", "type text"),
                                                    ("col_b", "type text"),
                                                    ("correlation", "type number")]))
        return "\n".join(q)

    # ----------------------------------------------------------- blueprint
    def _visual(self, s, n):
        t, x, y, agg = s["type"], s.get("x"), s.get("y"), s.get("agg", "sum")
        meas = lambda c: "[%s %s]" % ("Average" if agg == "mean" else "Total", _mname(c))  # noqa: E731
        if t == "trend":
            return ("Line chart", "Axis: %s[Date] (Year-Month) ; Values: %s"
                    % (DATE_TABLE, meas(y)), "Add [Total %s MoM %%] as a card or tooltip." % _mname(y))
        if t == "bar_top":
            m = meas(y) if y else "[Row Count]"
            return ("Clustered bar chart", "Axis: %s ; Values: %s" % (_col(FACT, x), m),
                    "Filter pane: Top N = 10 by the value.")
        if t == "histogram":
            return ("Clustered column chart (binned)",
                    "Axis: %s (right-click > New group > Bin) ; Values: Count of %s"
                    % (_col(FACT, x), _col(FACT, x)),
                    "Power BI has no native histogram; bins give the same result.")
        if t == "scatter":
            return ("Scatter chart", "X: %s ; Y: %s ; Details: %s"
                    % (_col(FACT, x), _col(FACT, y),
                       _col(FACT, self.cats[0]) if self.cats else "an ID column"),
                    "Aggregate per category so points are readable.")
        if t == "corr_heatmap":
            return ("Matrix", "Rows: correlations[col_a] ; Columns: correlations[col_b] ; "
                    "Values: correlations[correlation] (Sum)",
                    "Format > Cell elements > Background color > Gradient (red-white-blue).")
        if t == "box":
            return ("Clustered column chart (or 'Box and Whisker' from AppSource)",
                    "Axis: %s ; Values: %s" % (_col(FACT, x), meas(y)),
                    "Use Median/Average to compare groups.")
        return ("Table", "", "")

    def _blueprint(self, spec, measures):
        main = self.nums[0] if self.nums else None
        slicer = _col(FACT, self.cats[0]) if self.cats else None
        md = ["# Power BI dashboard blueprint", "",
              "Generated from your cleaned data. Build order: load data → create measures →"
              " add DimDate → build pages below → apply `theme.json`.", ""]

        md += ["## Page 1 - Executive overview", "",
               "| # | Visual | Fields | Takeaway |", "|---|---|---|---|",
               "| 1 | Card | [Row Count] | How much data the dashboard covers |",
               "| 2 | Card | [Row Retention %] | Confirms cleaning did not delete your rows |",
               "| 3 | Card | [Missing Cells After] (compare [Missing Cells Before]) | Data quality result |",
               "| 4 | Card | [Validation Status] | Pass/fail of the validation agent |",
               "| 5 | Clustered bar | kpi_summary[metric] / [before], [after] | Before vs after cleaning |",
               "| 6 | Card (wrap text) | [Insight Text] | Key insights in plain language |"]
        if main:
            md.append("| 7 | Card | [Total %s] with [Total %s MoM %%] as tooltip | Headline business number |"
                      % (_mname(main), _mname(main)) if self.dates else
                      "| 7 | Card | [Total %s] | Headline business number |" % _mname(main))
        md.append("")

        chunks = [spec[i:i + 4] for i in range(0, len(spec), 4)]
        titles = ["Trends and categories", "Distributions and relationships"]
        for pi, chunk in enumerate(chunks):
            md += ["## Page %d - %s" % (pi + 2, titles[pi] if pi < 2 else "More insights"), ""]
            if slicer:
                md.append("Add a **Slicer** on %s (View > Sync slicers to keep it on all pages).\n" % slicer)
            md += ["| # | Visual | Fields | Title to use | Note |", "|---|---|---|---|---|"]
            for n, s in enumerate(chunk, 1):
                vis, fields, note = self._visual(s, n)
                md.append("| %d | %s | %s | %s | %s %s |" % (
                    n, vis, fields, s["title"], s.get("message", ""), note))
            md.append("")

        md += ["## Last page - Data quality and audit trail", "",
               "| # | Visual | Fields |", "|---|---|---|",
               "| 1 | Clustered bar | column_quality[column] / [missing_before], [missing_after] |",
               "| 2 | Table | validation_issues[check], [column], [detail] |",
               "| 3 | Table | cleaning_log[step] |", "",
               "## Setup checklist", "",
               "1. **Transform data**: create parameter `DataFolder`, paste each query from `load_data.pq`.",
               "2. **Close & Apply**, then add the measures from `measures.dax` (Home > New measure).",
               "3. Create `DimDate` (if the file has it), relate to the date column, mark as date table.",
               "4. Run `queries.dax` in **DAX query view** to test every measure.",
               "5. **View > Themes > Browse for themes** > pick `theme.json`.",
               "6. Build the pages above, then **File > Save as** `.pbix` and edit freely.", ""]
        return "\n".join(md)

    # --------------------------------------------------------------- misc
    @staticmethod
    def _theme():
        return ('{\n  "name": "Data Cleaning",\n'
                '  "dataColors": ["#2563EB", "#F59E0B", "#10B981", "#EF4444", '
                '"#8B5CF6", "#06B6D4", "#64748B", "#EC4899"],\n'
                '  "background": "#FFFFFF",\n  "foreground": "#1B2430",\n'
                '  "tableAccent": "#2563EB"\n}\n')

    @staticmethod
    def _mcp_prompt():
        return """# Prompt for Claude + Power BI Modeling MCP server

Prerequisite: Microsoft's Power BI Modeling MCP server is installed and connected to
Claude Desktop / Claude Code / VS Code (see github.com/microsoft/powerbi-modeling-mcp).
Open your .pbix in Power BI Desktop AFTER loading the tables from load_data.pq.

Paste this to Claude:

> Connect to my open Power BI Desktop file. The tables cleaned_data, kpi_summary,
> column_quality, cleaning_log, validation_issues, insights (and correlations) are loaded.
> 1. Read measures.dax. If it has a DimDate table, create it, relate DimDate[Date] to the
>    date column of cleaned_data (one-to-many) and mark it as the date table.
> 2. Create every measure in measures.dax on the table cleaned_data, using the
>    display-folder and format given in the comments.
> 3. Run each query from queries.dax and tell me which fail and why. Fix failing measures.
> 4. Do NOT change my data. List everything you created at the end.

Note: this server edits the MODEL (tables, relationships, DAX). It cannot create report
pages or visuals - build those from blueprint.md.
"""

    def _zip(self, before, after, res, out):
        buf = io.BytesIO()
        data = zipfile.ZipFile(io.BytesIO(build_powerbi_zip(before, after, res)))
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for n in data.namelist():
                z.writestr("data/" + n, data.read(n))
            z.writestr("load_data.pq", out["m"])
            z.writestr("measures.dax", out["measures"])
            z.writestr("queries.dax", out["queries"])
            z.writestr("blueprint.md", out["blueprint"])
            z.writestr("theme.json", out["theme"])
            z.writestr("claude_mcp_prompt.md", out["prompt"])
        return buf.getvalue()

# =============================================================================
# PART D - the ONE agent the rest of the app calls
# =============================================================================
class CombinedDashboardAgent:
    name = "Combined Dashboard Agent"

    def run(self, before, after, res, api_key="", logger=None):
        """Returns one dict:
        spec, figures, html            (chart plan + Plotly preview + HTML page)
        measures, queries, m, blueprint, theme, prompt, zip   (Power BI kit)
        """
        dash = DashboardAgent().run(before, after, res.get("insights", ""),
                                    res.get("validation"), api_key, logger=logger)
        kit = PowerBIAgent().run(before, after, res, dash["spec"], logger=logger)
        if logger:
            logger("🧩 %s: %d charts + Power BI kit ready" % (
                self.name, len(dash["figures"])))
        return {**dash, **kit}