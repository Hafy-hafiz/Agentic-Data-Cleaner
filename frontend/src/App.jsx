import { useEffect, useRef, useState } from "react";
import Plotly from "plotly.js-dist-min";
import ReactMarkdown from "react-markdown";

const base = "/api";

async function call(path, { key, json, form, method } = {}) {
  const headers = {};
  if (key) headers["X-Anthropic-Key"] = key;
  if (json) headers["Content-Type"] = "application/json";
  const res = await fetch(base + path, {
    method: method || (json || form ? "POST" : "GET"),
    headers,
    body: json ? JSON.stringify(json) : form,
  });
  if (!res.ok) {
    let msg = res.statusText;
    try { msg = (await res.json()).detail || msg; } catch { /* ignore */ }
    throw new Error(msg);
  }
  return res.json();
}

const Table = ({ data }) => (
  <div className="tbl">
    <table>
      <thead><tr>{data.columns.map((c) => <th key={c}>{c}</th>)}</tr></thead>
      <tbody>
        {data.rows.map((r, i) => (
          <tr key={i}>{r.map((v, j) => <td key={j}>{v === null ? "—" : String(v)}</td>)}</tr>
        ))}
      </tbody>
    </table>
  </div>
);

function Chart({ figure }) {
  const ref = useRef(null);
  useEffect(() => {
    const el = ref.current;
    Plotly.react(el, figure.data, figure.layout, { responsive: true });
    return () => Plotly.purge(el);
  }, [figure]);
  return <div ref={ref} style={{ width: "100%", minHeight: 360 }} />;
}

const asText = (v) => (typeof v === "string" ? v : JSON.stringify(v, null, 2));

export default function App() {
  const [key, setKey] = useState("");
  const [retries, setRetries] = useState(3);
  const [stage, setStage] = useState(1); // 1 upload, 2 approve, 3 results
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [over, setOver] = useState(false);
  const [session, setSession] = useState(null);
  const [plan, setPlan] = useState([]);
  const [approved, setApproved] = useState(new Set());
  const [result, setResult] = useState(null);
  const [tab, setTab] = useState("overview");
  const fileRef = useRef(null);

  const guard = (label, fn) => async (...a) => {
    setError(""); setBusy(label);
    try { await fn(...a); } catch (e) { setError(e.message); } finally { setBusy(""); }
  };

  const upload = guard("Uploading…", async (file) => {
    if (!file) return;
    const form = new FormData();
    form.append("file", file);
    const s = await call("/sessions", { form });
    setSession(s);
    const p = await call(`/sessions/${s.session_id}/plan`, { key, json: { max_retries: retries } });
    setPlan(p.plan);
    setApproved(new Set(p.plan.map((x) => x.id)));
    setStage(2);
  });

  const run = guard("Cleaning & building dashboard…", async () => {
    const r = await call(`/sessions/${session.session_id}/run`, {
      key, json: { approved_ids: [...approved], max_retries: retries },
    });
    setResult(r); setTab("overview"); setStage(3);
  });

  const reset = async () => {
    if (session) call(`/sessions/${session.session_id}`, { method: "DELETE" }).catch(() => {});
    setSession(null); setPlan([]); setResult(null); setStage(1); setError("");
  };

  const toggle = (id) => {
    const n = new Set(approved);
    n.has(id) ? n.delete(id) : n.add(id);
    setApproved(n);
  };

  const dl = (kind, label) => (
    <a className="btn ghost" href={`${base}/sessions/${session.session_id}/download/${kind}`}>{label}</a>
  );

  const tabs = result ? [
    ["overview", "Overview"], ["data", "Data"],
    ["charts", `Charts (${result.charts.length})`], ["insights", "Insights"],
    ["report", "Report"], ["kit", "Power BI kit"], ["logs", "Logs"],
  ] : [];

  return (
    <div className="wrap">
    <div className="row" style={{ justifyContent: "space-between" }}>
      <h1>Agentic CSV Cleaner</h1>
        {stage > 1 && (
       <button className="ghost" onClick={reset} disabled={!!busy}>🗑 Clear</button>
  )}
    </div>
<p className="sub">Upload → review the plan → approve → cleaned data, dashboard &amp; report.</p>

      <div className="steps">
        {["1 Upload", "2 Approve plan", "3 Results"].map((t, i) => (
          <span key={t} className={"step" + (stage === i + 1 ? " on" : "")}>{t}</span>
        ))}
      </div>

      {error && <div className="err">{error}</div>}

      <div className="card row">
        <label>Anthropic API key (optional)&nbsp;
          <input type="password" value={key} onChange={(e) => setKey(e.target.value)}
                 placeholder="sk-ant-… (blank = server key / rule-based)" size={34} />
        </label>
        <label>Max re-clean retries&nbsp;
          <input type="number" min={1} max={5} value={retries} style={{ width: 60 }}
                 onChange={(e) => setRetries(Math.min(5, Math.max(1, +e.target.value || 1)))} />
        </label>
      </div>

      {busy && <div className="card">⏳ {busy}</div>}

      {stage === 1 && !busy && (
        <div className={"drop" + (over ? " over" : "")}
             onClick={() => fileRef.current.click()}
             onDragOver={(e) => { e.preventDefault(); setOver(true); }}
             onDragLeave={() => setOver(false)}
             onDrop={(e) => { e.preventDefault(); setOver(false); upload(e.dataTransfer.files[0]); }}>
          <input ref={fileRef} type="file" accept=".csv,text/csv" hidden
                 onChange={(e) => upload(e.target.files[0])} />
          <b>Drop a CSV here</b> or click to browse (max 50 MB)
        </div>
      )}

      {stage === 2 && session && !busy && (
        <>
          <div className="card">
            <b>{session.file_name}</b> — {session.rows} rows × {session.columns} columns
            <div style={{ marginTop: 12 }}><Table data={session.preview} /></div>
          </div>
          <div className="card">
            <div className="row" style={{ justifyContent: "space-between" }}>
              <b>Cleaning plan ({approved.size}/{plan.length} approved)</b>
              <span className="row">
                <button className="ghost" onClick={() => setApproved(new Set(plan.map((p) => p.id)))}>All</button>
                <button className="ghost" onClick={() => setApproved(new Set())}>None</button>
              </span>
            </div>
            {plan.length === 0 && <p className="sub">Nothing to clean — the data looks tidy.</p>}
            {plan.map((s) => (
              <label className="plan" key={s.id}>
                <input type="checkbox" checked={approved.has(s.id)} onChange={() => toggle(s.id)} />
                <div>
                  <span className="tag">#{s.id} {s.action}</span>{" "}
                  {s.column && <b>{s.column}</b>}{" "}
                  {s.params && Object.keys(s.params).length > 0 && (
                    <span className="sub">{JSON.stringify(s.params)}</span>
                  )}
                  <div className="sub" style={{ margin: 0 }}>{s.reason}</div>
                </div>
              </label>
            ))}
          </div>
          <div className="row">
            <button onClick={run}>Run approved steps</button>
            <button className="ghost" onClick={reset}>Start over</button>
          </div>
        </>
      )}

      {stage === 3 && result && !busy && (
        <>
          <div className="row" style={{ marginBottom: 16 }}>
            {dl("cleaned_csv", "⬇ Cleaned CSV")}
            {dl("report", "⬇ Report (.md)")}
            {dl("kit", "⬇ Power BI kit (.zip)")}
            {result.has_plotly && dl("dashboard", "⬇ Dashboard (.html)")}
            <button className="ghost" onClick={reset}>New file</button>
          </div>

          <div className="tabs">
            {tabs.map(([k, l]) => (
              <button key={k} className={"tab" + (tab === k ? " on" : "")} onClick={() => setTab(k)}>{l}</button>
            ))}
          </div>

          {tab === "overview" && (
            <>
              <div className="metrics" style={{ marginBottom: 16 }}>
                {Object.entries(result.metrics).map(([k, v]) => (
                  <div className="card metric" key={k}>
                    <div className="lbl">{k}</div>
                    <div className="val">{v.before} → {v.after}</div>
                  </div>
                ))}
              </div>
              <div className="card">
                <b className={result.validation.passed ? "ok" : "bad"}>
                  {result.validation.passed ? "✅ Validation passed" : "⚠️ Validation has issues"}
                </b>
                {result.validation.issues.map((i, n) => (
                  <div key={n} className="sub">• {i.check}{i.column ? ` (${i.column})` : ""}: {i.detail}</div>
                ))}
              </div>
            </>
          )}

          {tab === "data" && (
            <>
              <h3>Cleaned (first 200 rows)</h3><Table data={result.cleaned} />
              <h3>Original (first 200 rows)</h3><Table data={result.original} />
            </>
          )}

          {tab === "charts" && (result.charts.length === 0
            ? <p className="sub">No charts (is plotly installed on the server?).</p>
            : result.charts.map((c, i) => (
              <div className="card" key={i}>
                <b>{c.title}</b>
                {c.message && <div className="sub">{c.message}</div>}
                {c.figure && <Chart figure={c.figure} />}
              </div>
            )))}

          {tab === "insights" && <div className="card"><ReactMarkdown>{result.insights}</ReactMarkdown></div>}
          {tab === "report" && <div className="card"><ReactMarkdown>{result.report}</ReactMarkdown></div>}

          {tab === "kit" && Object.entries(result.kit).map(([k, v]) => (
            <div className="card" key={k}><b>{k}</b><pre>{asText(v)}</pre></div>
          ))}

          {tab === "logs" && (
            <div className="card">
              <b>Execution log</b><pre>{result.log.join("\n")}</pre>
              <b>Agent log</b><pre>{result.logs.join("\n")}</pre>
            </div>
          )}
        </>
      )}
    </div>
  );
}
