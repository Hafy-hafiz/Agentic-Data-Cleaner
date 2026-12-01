import { useState } from "react";

export default function CodeBlock({ title, code }) {
  const [copied, setCopied] = useState(false);
  async function copy() {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch { /* clipboard blocked */ }
  }
  return (
    <details className="code">
      <summary>{title}</summary>
      <button className="ghost small" onClick={copy}>{copied ? "Copied" : "Copy"}</button>
      <pre>{code}</pre>
    </details>
  );
}
