import { useMemo, useState } from "react";
import CodeBlock from "../components/CodeBlock.jsx";

export default function Approval({ data, busy, onRun, onReject }) {
  const { plan, profile } = data;
  const [checked, setChecked] = useState(() => new Set(plan.map((s) => s.id)));

  const allOn = checked.size === plan.length;
  const toggle = (id) =>
    setChecked((prev) => {
      const next = new Set(prev);
      next.has(id) ? next.delete(id) : next.add(id);
      return next;
    });
  const profileText = useMemo(() => JSON.stringify(profile, null, 2), [profile]);

  return (
    <section>
      <h2 className="page-title">Approve the cleaning plan</h2>
      <p className="lede">Untick any step you don't want. Only ticked steps run.</p>

      <CodeBlock title="Data profile" code={profileText} />

      {plan.length === 0 ? (
        <p className="note">The planner found nothing to clean. Your data already looks tidy.</p>
      ) : (
        <div className="table-wrap">
          <table className="plan">
            <thead>
              <tr>
                <th>
                  <input type="checkbox" aria-label="Select all steps" checked={allOn}
                         onChange={() => setChecked(allOn ? new Set() : new Set(plan.map((s) => s.id)))} />
                </th>
                <th>Action</th><th>Column</th><th>Params</th><th>Reason</th>
              </tr>
            </thead>
            <tbody>
              {plan.map((s) => (
                <tr key={s.id} className={checked.has(s.id) ? "" : "off"}>
                  <td>
                    <input type="checkbox" aria-label={`Apply step ${s.id}`}
                           checked={checked.has(s.id)} onChange={() => toggle(s.id)} />
                  </td>
                  <td><code>{s.action}</code></td>
                  <td>{s.column ?? <span className="muted">all text columns</span>}</td>
                  <td><code>{Object.keys(s.params).length ? JSON.stringify(s.params) : ""}</code></td>
                  <td>{s.reason}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <div className="actions">
        <button className="primary" disabled={busy}
                onClick={() => onRun(plan.filter((s) => checked.has(s.id)).map((s) => s.id))}>
          Approve and run {checked.size}/{plan.length} steps
        </button>
        <button className="ghost" disabled={busy} onClick={onReject}>Reject and start over</button>
      </div>
    </section>
  );
}
