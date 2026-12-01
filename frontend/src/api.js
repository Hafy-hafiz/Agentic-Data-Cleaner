// Thin client for the FastAPI backend. In dev Vite proxies /api; in prod FastAPI serves the UI.
const BASE = import.meta.env.VITE_API_URL || "";

async function request(path, { apiKey, ...opts } = {}) {
  const headers = { ...(opts.headers || {}) };
  if (apiKey) headers["X-Anthropic-Key"] = apiKey;
  const res = await fetch(BASE + path, { ...opts, headers });
  if (!res.ok) {
    let msg = res.statusText;
    try {
      const j = await res.json();
      msg = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail);
    } catch { /* keep statusText */ }
    throw new Error(msg || "Request failed");
  }
  return res.json();
}

const json = (body) => ({
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

export const api = {
  upload(file) {
    const fd = new FormData();
    fd.append("file", file);
    return request("/api/sessions", { method: "POST", body: fd });
  },
  plan(sid, { apiKey, maxRetries }) {
    return request(`/api/sessions/${sid}/plan`, { apiKey, ...json({ max_retries: maxRetries }) });
  },
  run(sid, approvedIds, { apiKey, maxRetries }) {
    return request(`/api/sessions/${sid}/run`, {
      apiKey,
      ...json({ approved_ids: approvedIds, max_retries: maxRetries }),
    });
  },
  remove(sid) {
    return request(`/api/sessions/${sid}`, { method: "DELETE" }).catch(() => {});
  },
  downloadUrl: (sid, kind) => `${BASE}/api/sessions/${sid}/download/${kind}`,
};
