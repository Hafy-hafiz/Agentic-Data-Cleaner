export default function DataTable({ data, limit = 200 }) {
  if (!data) return null;
  const rows = data.rows.slice(0, limit);
  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr><th className="idx" />{data.columns.map((c) => <th key={c}>{c}</th>)}</tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i}>
              <td className="idx">{i}</td>
              {r.map((v, j) => (
                <td key={j} className={v === null ? "nul" : ""}>{v === null ? "∅" : String(v)}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
