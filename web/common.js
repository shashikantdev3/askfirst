// Shared by the three pages: the browser's demo workspace, the access code, and the API calls.
// The code, the workspace id and the approver token go in headers, never in a URL.

const store = {
  get(k) { try { return localStorage.getItem(k) || ""; } catch { return ""; } },
  set(k, v) { try { localStorage.setItem(k, v); } catch { /* private window: this page only */ } },
};

// A random id for this browser's own demo register, so two visitors never meet.
function ownWorkspace() {
  let id = store.get("askfirst.workspace");
  if (!/^[0-9a-f]{32}$/.test(id)) {
    id = [...crypto.getRandomValues(new Uint8Array(16))].map((b) => b.toString(16).padStart(2, "0")).join("");
    store.set("askfirst.workspace", id);
  }
  return id;
}

export const params = new URLSearchParams(location.search);

// ?code= may prefill the demo code. It leaves the address bar and the history at once.
if (params.has("code")) {
  store.set("askfirst.code", params.get("code"));
  const clean = new URLSearchParams(params);
  clean.delete("code");
  const query = clean.toString();
  history.replaceState(null, "", location.pathname + (query ? `?${query}` : "") + location.hash);
}

// ?workspace=enterprise shows the register that Gemini Enterprise writes to.
export const workspace = params.get("workspace") === "enterprise" ? "enterprise" : ownWorkspace();

let code = params.get("code") || store.get("askfirst.code");
export const demoCode = () => code;
export function setDemoCode(value) { code = value.trim(); store.set("askfirst.code", code); }

export async function api(path, { method = "GET", body, token } = {}) {
  const headers = { "X-Workspace": workspace };
  if (code) headers["X-Demo-Code"] = code;
  if (token) headers.Authorization = `Bearer ${token}`;
  if (body) headers["Content-Type"] = "application/json";
  return fetch(path, { method, headers, body: body ? JSON.stringify(body) : undefined });
}

// The first visit after a quiet spell can hit a sleeping server.
export async function loadConfig(onSlow) {
  const slow = setTimeout(onSlow, 1200);
  try {
    for (let attempt = 1; ; attempt++) {
      try {
        const r = await fetch("/api/config");
        if (r.ok) return await r.json();
      } catch { /* not up yet */ }
      if (attempt >= 5) throw new Error("The demo did not answer. Please reload the page.");
      await new Promise((done) => setTimeout(done, 1000 * attempt));
    }
  } finally {
    clearTimeout(slow);
  }
}

export const LABELS = { log_spend_exception: "Log a spend exception",
  file_compliance_ticket: "File a compliance ticket", request_approval: "Send an approval request" };

const FIELD_LABELS = { amount_inr: "Amount", clause_id: "Clause", approver_id: "Approver" };

export const inr = (n) => Number(n).toLocaleString("en-IN");

export function fillFields(dl, fields) {
  dl.replaceChildren();
  for (const [k, v] of Object.entries(fields)) {
    const dt = document.createElement("dt");
    dt.textContent = FIELD_LABELS[k] || k.replace(/_/g, " ");
    const dd = document.createElement("dd");
    dd.textContent = k === "amount_inr" ? `Rs ${inr(v)}` : v;
    dl.append(dt, dd);
  }
}
