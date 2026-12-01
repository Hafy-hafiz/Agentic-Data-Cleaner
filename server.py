"""FASTAPI SERVER - replaces app.py (Streamlit) and mcp_server.py (MCP).

USER -> POST /api/sessions (upload) -> POST .../plan -> HUMAN APPROVAL (React)
     -> POST .../run (execute -> validate -> re-clean -> insights -> report
                      -> dashboard -> Power BI kit) -> GET .../result + downloads

Run (dev):   python -m uvicorn server:app --reload --port 8000
Run (prod):  build the frontend (npm run build) and the same command serves it at /
Docs:        http://localhost:8000/docs

The API key is never stored: send it per request in the X-Anthropic-Key header
(or set ANTHROPIC_API_KEY on the server). No key = rule-based agents (offline).
"""

import json
import os
import threading
import time
import uuid
from pathlib import Path
from typing import List, Optional

from fastapi import FastAPI, File, Form, Header, HTTPException, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from csv_uploader import load_csv
from combined_dashboard_agent import CombinedDashboardAgent
from supervisor import Supervisor

app = FastAPI(title="Agentic CSV Cleaner API", version="1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=os.environ.get(
        "CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(","),
    allow_methods=["*"], allow_headers=["*"],
)

# ----------------------------------------------------------------------------
# In-memory sessions (one per uploaded file). Swap for Redis/disk if you scale out.
# ----------------------------------------------------------------------------
SESSION_TTL = 2 * 60 * 60
MAX_SESSIONS = 50
_sessions = {}
_lock = threading.Lock()


def _new_session(df, file_name):
    now = time.time()
    with _lock:
        for k in [k for k, v in _sessions.items() if now - v["touched"] > SESSION_TTL]:
            _sessions.pop(k, None)
        while len(_sessions) >= MAX_SESSIONS:
            _sessions.pop(min(_sessions, key=lambda k: _sessions[k]["touched"]))
        sid = uuid.uuid4().hex
        _sessions[sid] = {"df": df, "file_name": file_name, "logs": [], "profile": None,
                          "plan": None, "result": None, "dash": None, "kit": None,
                          "touched": now}
    return sid


def _get(sid):
    s = _sessions.get(sid)
    if s is None:
        raise HTTPException(404, "Session not found or expired. Upload the file again.")
    s["touched"] = time.time()
    return s


def _key(header_value):
    return (header_value or os.environ.get("ANTHROPIC_API_KEY", "")).strip()


def _plain(obj):
    """Make anything (numpy numbers, Timestamps...) JSON-safe."""
    return json.loads(json.dumps(obj, default=str))


def _preview(df, n):
    return {"columns": [str(c) for c in df.columns],
            "rows": json.loads(df.head(n).to_json(
                orient="values", date_format="iso", date_unit="s"))}


# ----------------------------------------------------------------------------
# Schemas
# ----------------------------------------------------------------------------
class PlanRequest(BaseModel):
    max_retries: int = Field(3, ge=1, le=5)


class RunRequest(BaseModel):
    approved_ids: List[int]
    max_retries: int = Field(3, ge=1, le=5)


# ----------------------------------------------------------------------------
# Routes
# ----------------------------------------------------------------------------
@app.get("/api/health")
def health():
    return {"status": "ok", "llm_key_on_server": bool(os.environ.get("ANTHROPIC_API_KEY"))}


@app.post("/api/sessions")
def upload(file: UploadFile = File(...)):
    """Stage 1: upload a CSV."""
    try:
        df = load_csv(file.file)
    except ValueError as e:
        raise HTTPException(400, str(e))
    sid = _new_session(df, file.filename or "data.csv")
    return {"session_id": sid, "file_name": file.filename,
            "rows": len(df), "columns": df.shape[1], "preview": _preview(df, 20)}


@app.post("/api/sessions/{sid}/plan")
def plan(sid: str, body: PlanRequest = PlanRequest(),
         x_anthropic_key: Optional[str] = Header(None)):
    """Stage 2: profile + plan. The client then shows the plan for human approval."""
    s = _get(sid)
    sup = Supervisor(api_key=_key(x_anthropic_key), max_retries=body.max_retries,
                     logger=s["logs"].append)
    s["profile"], s["plan"] = sup.phase1_plan(s["df"])
    return _plain({"profile": s["profile"], "plan": s["plan"], "logs": s["logs"]})


@app.post("/api/sessions/{sid}/run")
def run(sid: str, body: RunRequest, x_anthropic_key: Optional[str] = Header(None)):
    """Stage 3: execute ONLY the approved step ids, validate, build dashboard + kit."""
    s = _get(sid)
    if s["plan"] is None:
        raise HTTPException(409, "Call /plan first.")
    key = _key(x_anthropic_key)
    sup = Supervisor(api_key=key, max_retries=body.max_retries, logger=s["logs"].append)
    ids = set(body.approved_ids)
    approved = [st for st in s["plan"] if st["id"] in ids]
    sup.log("👤 Human approved %d/%d steps" % (len(approved), len(s["plan"])))

    res = sup.phase2_execute(s["df"], approved)
    kit = CombinedDashboardAgent().run(s["df"], res["cleaned"], res, key, logger=sup.log)
    dash = kit  # one dict holds charts, html and the Power BI kit
    s["result"], s["dash"], s["kit"] = res, dash, kit
    return _result_payload(s)


@app.get("/api/sessions/{sid}/result")
def result(sid: str):
    s = _get(sid)
    if s["result"] is None:
        raise HTTPException(409, "Nothing has been run yet.")
    return _result_payload(s)


def _result_payload(s):
    before, res = s["df"], s["result"]
    after, kit, dash = res["cleaned"], s["kit"], s["dash"]

    def pair(b, a):
        return {"before": int(b), "after": int(a)}

    charts = [{"title": t, "message": m, "figure": json.loads(fig.to_json())}
              for t, m, fig in dash["figures"]]
    return _plain({
        "validation": res["validation"],
        "metrics": {
            "rows": pair(len(before), len(after)),
            "columns": pair(before.shape[1], after.shape[1]),
            "missing": pair(before.isna().sum().sum(), after.isna().sum().sum()),
            "duplicates": pair(before.duplicated().sum(), after.duplicated().sum()),
        },
        "insights": res["insights"],
        "report": res["report"],
        "log": res["log"],
        "cleaned": _preview(after, 200),
        "original": _preview(before, 200),
        "charts": charts,
        "has_plotly": bool(charts),
        "kit": {k: kit[k] for k in ("blueprint", "measures", "m", "queries",
                                    "theme", "prompt")},
        "logs": s["logs"],
    })


@app.get("/api/sessions/{sid}/download/{kind}")
def download(sid: str, kind: str):
    """kind = cleaned_csv | report | kit | dashboard"""
    s = _get(sid)
    if s["result"] is None:
        raise HTTPException(409, "Nothing has been run yet.")
    res = s["result"]
    if kind == "cleaned_csv":
        body = res["cleaned"].to_csv(index=False).encode("utf-8")
        name, mime = "cleaned_%s" % s["file_name"], "text/csv"
    elif kind == "report":
        body, name, mime = res["report"].encode("utf-8"), "cleaning_report.md", "text/markdown"
    elif kind == "kit":
        body, name, mime = s["kit"]["zip"], "powerbi_dashboard_kit.zip", "application/zip"
    elif kind == "dashboard":
        if not s["dash"]["html"]:
            raise HTTPException(404, "Install plotly on the server to get the HTML dashboard.")
        body, name, mime = s["dash"]["html"].encode("utf-8"), "dashboard.html", "text/html"
    else:
        raise HTTPException(404, "Unknown download kind.")
    return Response(body, media_type=mime,
                    headers={"Content-Disposition": 'attachment; filename="%s"' % name})


@app.delete("/api/sessions/{sid}")
def delete(sid: str):
    with _lock:
        _sessions.pop(sid, None)
    return {"deleted": True}


@app.post("/api/clean")
def clean_once(file: UploadFile = File(...), approved_step_ids: Optional[str] = Form(None),
               x_anthropic_key: Optional[str] = Header(None)):
    """One-shot call for scripts (the old MCP clean_csv tool): upload -> cleaned CSV.
    approved_step_ids = '1,2,5' (omit = run every planned step)."""
    try:
        df = load_csv(file.file)
    except ValueError as e:
        raise HTTPException(400, str(e))
    sup = Supervisor(api_key=_key(x_anthropic_key), logger=lambda _m: None)
    _, steps = sup.phase1_plan(df)
    if approved_step_ids:
        ids = {int(i) for i in approved_step_ids.split(",") if i.strip().isdigit()}
        steps = [st for st in steps if st["id"] in ids]
    res = sup.phase2_execute(df, steps)
    return Response(
        res["cleaned"].to_csv(index=False).encode("utf-8"), media_type="text/csv",
        headers={"X-Validation-Passed": str(res["validation"]["passed"]).lower(),
                 "Content-Disposition": 'attachment; filename="cleaned_%s"' % file.filename})


# ----------------------------------------------------------------------------
# Serve the built React app (after `npm run build` in ../frontend)
# ----------------------------------------------------------------------------
DIST = Path(__file__).resolve().parent.parent / "frontend" / "dist"
if DIST.is_dir():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        f = DIST / path
        return FileResponse(f if path and f.is_file() else DIST / "index.html")