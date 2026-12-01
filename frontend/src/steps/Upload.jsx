import { useRef, useState } from "react";
import DataTable from "../components/DataTable.jsx";

export default function Upload({ upload, busy, onUpload, onStart }) {
  const input = useRef(null);
  const [over, setOver] = useState(false);
  const pick = (f) => f && onUpload(f);

  return (
    <section>
      <h2 className="page-title">Upload a CSV</h2>
      <div
        className={"drop" + (over ? " over" : "")}
        onDragOver={(e) => { e.preventDefault(); setOver(true); }}
        onDragLeave={() => setOver(false)}
        onDrop={(e) => { e.preventDefault(); setOver(false); pick(e.dataTransfer.files[0]); }}
      >
        <p>Drop a .csv file here, or</p>
        <button disabled={busy} onClick={() => input.current.click()}>Choose file</button>
        <input ref={input} type="file" accept=".csv,text/csv" hidden
               onChange={(e) => pick(e.target.files[0])} />
        <small>Up to 50 MB. UTF-8, Latin-1, and ; tab | separators are detected.</small>
      </div>

      {upload && (
        <div className="preview">
          <div className="row">
            <p><b>{upload.file_name}</b> — {upload.rows.toLocaleString()} rows × {upload.columns} columns.
              Showing the first 20 rows.</p>
            <button className="primary" disabled={busy} onClick={onStart}>Start agents</button>
          </div>
          <DataTable data={upload.preview} />
        </div>
      )}
    </section>
  );
}
