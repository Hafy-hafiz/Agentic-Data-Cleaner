import { useState } from "react";
import ReactMarkdown from "react-markdown";
import { api } from "../api.js";
import DataTable from "../components/DataTable.jsx";
import PlotlyChart from "../components/PlotlyChart.jsx";
import CodeBlock from "../components/CodeBlock.jsx";

function Metric({ label, m }) {
  const d = m.after - m.before;
  return (
    <div className="metric">
      <span className="label">{label}</span>
      <span className="value">{m.after.toLocaleString()}</span>
      <span className={"delta" + (d === 0 ? "" : d < 0 ? " down" : " up")}>
        {d === 0 ? "no change" : (d > 0 ? "+" : "") + d.toLocaleString() + " from " + m.before.toLocaleString()}
      </span>
    </div>
  );
}

const TABS = [
  ["kit", "Power BI kit"], ["charts", "Charts"], ["cleaned", "Cleaned data"],
  ["report", "Report"], ["original", "Original"],
];

export default function Results({ sid, result }) {
  const [tab, setTab] = useState("kit");
  const { validation: v, metrics: m, kit } = result;
  const dl = (kind) => api.downloadUrl(sid, kind);

  return (
    <section>
      <h2 className="page-title">Results</h2>

      <div className={"banner " + (v.passed ? "ok" : "warn")}>
        {v.passed ? "Validation passed." : "Validation finished with remaining issues:"}
        {!v.passed && (
          <ul>{v.issues.map((i, k) => <li key={k}>{i.check} ({i.column ?? "dataset"}): {i.detail}</li>)}</ul>
        )}
      </div>

      <div className="metrics">
        <Metric label="Rows" m={m.rows} />
        <Metric label="Missing cells" m={m.missing} />
        <Metric label="Duplicate rows" m={m.duplicates} />
        <Metric label="Columns" m={m.columns} />
      </div>

      <div className="actions">
        <a className="btn primary" href={dl("kit")}>Power BI kit (.zip)</a>
        <a className="btn" href={dl("cleaned_csv")}>Cleaned CSV</a>
        <a className="btn" href={dl("report")}>Report (.md)</a>
        {result.has_plotly && <a className="btn" href={dl("dashboard")}>Dashboard (.html)</a>}
      </div>

      <div className="tabs" role="tablist">
        {TABS.map(([id, label]) => (
          <button key={id} role="tab" aria-selected={tab === id}
                  className={tab === id ? "on" : ""} onClick={() => setTab(id)}>{label}</button>
        ))}
      </div>

      {tab === "kit" && (
        <div className="panel md">
          <p className="muted">
            The zip holds data CSVs, load_data.pq (Power Query), measures.dax, queries.dax,
            blueprint.md, theme.json and a Claude MCP prompt.
          </p>
          <ReactMarkdown>{kit.blueprint}</ReactMarkdown>
          <CodeBlock title="DAX measures" code={kit.measures} />
          <CodeBlock title="Power Query (M)" code={kit.m} />
          <CodeBlock title="DAX test queries" code={kit.queries} />
          <CodeBlock title="Power BI theme (theme.json)" code={kit.theme} />
        </div>
      )}

      {tab === "charts" && (
        <div className="charts">
          {!result.has_plotly && (
            <p className="note">Install plotly on the server for chart previews: <code>python -m pip install plotly</code></p>
          )}
          {result.charts.map((c, i) => (
            <figure key={i} className="chart">
              <figcaption><b>{c.title}</b><span>{c.message}</span></figcaption>
              <PlotlyChart figure={c.figure} />
            </figure>
          ))}
        </div>
      )}

      {tab === "cleaned" && <DataTable data={result.cleaned} />}
      {tab === "original" && <DataTable data={result.original} />}
      {tab === "report" && <div className="panel md"><ReactMarkdown>{result.report}</ReactMarkdown></div>}
    </section>
  );
}
