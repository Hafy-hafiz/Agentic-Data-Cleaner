import { useState } from "react";
import { api } from "./api.js";
import Upload from "./steps/Upload.jsx";
import Approval from "./steps/Approval.jsx";
import Results from "./steps/Results.jsx";

const STAGES = [
  { id: "upload", label: "Upload", hint: "Load a CSV" },
  { id: "approval", label: "Approve", hint: "Review the plan" },
  { id: "done", label: "Results", hint: "Data, charts, Power BI kit" },
];

export default function App() {
  const [stage, setStage] = useState("upload");
  const [sid, setSid] = useState(null);
  const [upload, setUpload] = useState(null);
  const [planData, setPlanData] = useState(null);
  const [result, setResult] = useState(null);
  const [logs, setLogs] = useState([]);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [maxRetries, setMaxRetries] = useState(3);

  const opts = { apiKey: apiKey.trim(), maxRetries };

  // Wraps every call: busy label, error banner, one place for failures.
  async function guard(label, fn) {
    setBusy(label);
    setError("");
    try {
      await fn();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy("");
    }
  }

  const onUpload = (file) =>
    guard("Reading file…", async () => {
      const u = await api.upload(file);
      setSid(u.session_id);
      setUpload(u);
      setLogs([]);
    });

  const onStart = () =>
    guard("Profiling and planning…", async () => {
      const p = await api.plan(sid, opts);
      setPlanData(p);
      setLogs(p.logs);
      setStage("approval");
    });

  const onRun = (ids) =>
    guard("Executing, validating, building the dashboard…", async () => {
      const r = await api.run(sid, ids, opts);
      setResult(r);
      setLogs(r.logs);
      setStage("done");
    });

  function reset() {
    if (sid) api.remove(sid);
    setStage("upload"); setSid(null); setUpload(null);
    setPlanData(null); setResult(null); setLogs([]); setError("");
  }

  const current = STAGES.findIndex((s) => s.id === stage);

  return (
    <div className="shell">
      <aside className="rail">
        <h1 className="brand">CSV Cleaner</h1>
        <p className="sub">Agents plan. You approve. Pandas executes.</p>

        <ol className="stages">
          {STAGES.map((s, i) => (
            <li key={s.id} className={i < current ? "past" : i === current ? "now" : ""}>
              <span className="dot">{i + 1}</span>
              <span><b>{s.label}</b><small>{s.hint}</small></span>
            </li>
          ))}
        </ol>

        <details className="settings">
          <summary>Settings</summary>
          <label>
            Anthropic API key (optional)
            <input type="password" value={apiKey} autoComplete="off"
                   placeholder="Empty = rule-based agents"
                   onChange={(e) => setApiKey(e.target.value)} />
          </label>
          <label>
            Max re-clean attempts: {maxRetries}
            <input type="range" min="1" max="5" value={maxRetries}
                   onChange={(e) => setMaxRetries(+e.target.value)} />
          </label>
        </details>

        <section className="trace" aria-label="Agent trace">
          <h2>Agent trace</h2>
          {logs.length === 0 && <p className="muted">Nothing has run yet.</p>}
          <ul>{logs.map((l, i) => <li key={i}>{l}</li>)}</ul>
        </section>

        {stage !== "upload" && <button className="ghost" onClick={reset}>Start over</button>}
      </aside>

      <main className="main">
        {error && <div className="banner error" role="alert">{error}</div>}
        {busy && <div className="banner busy" role="status"><i className="spin" />{busy}</div>}

        {stage === "upload" && (
          <Upload upload={upload} busy={!!busy} onUpload={onUpload} onStart={onStart} />
        )}
        {stage === "approval" && planData && (
          <Approval data={planData} busy={!!busy} onRun={onRun} onReject={reset} />
        )}
        {stage === "done" && result && <Results sid={sid} result={result} />}
      </main>
    </div>
  );
}
