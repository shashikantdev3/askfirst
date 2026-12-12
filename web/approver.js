// The approver page: the requests waiting for one named approver, in this browser's workspace.
import { api, demoCode, inr, loadConfig, params, setDemoCode } from "./common.js";

const $ = (id) => document.getElementById(id);
const NEEDS_CODE = "Access code needed.";
let lastKey = "";
let token = "";  // demo approver sign-in: bound to the selected approver, sent as a header

async function signIn() {
  token = "";
  const r = await api("/api/approver/token", { method: "POST", body: { approver_id: $("approver").value } });
  if (r.ok) token = (await r.json()).token;
}

async function load() {
  if (!token) await signIn();
  let r = token ? await api("/api/approvals", { token }) : null;
  if (r && r.status === 403) {  // the token ran out: sign in again once
    await signIn();
    r = token ? await api("/api/approvals", { token }) : null;
  }
  const tbody = $("rows");
  if (!r || !r.ok) { token = ""; $("msg").textContent = NEEDS_CODE; return; }
  const { approvals } = await r.json();
  if ($("msg").textContent === NEEDS_CODE) $("msg").textContent = "";
  const key = $("approver").value + JSON.stringify(approvals.map((a) => [a.reference, a.status, a.summary]));
  if (key === lastKey) return;  // redraw only on change, so buttons stay put while clicked
  lastKey = key;
  tbody.replaceChildren();
  if (!approvals.length) {
    const tr = document.createElement("tr"); const td = document.createElement("td");
    td.colSpan = 5; td.className = "muted"; td.textContent = "No requests for this approver."; tr.append(td); tbody.append(tr);
  }
  for (const a of approvals) {
    const tr = document.createElement("tr");
    const f = a.fields;
    const cells = [
      a.reference,
      `${f.subject}${f.amount_inr ? `, Rs ${inr(f.amount_inr)}` : ""}.${a.details ? ` ${a.details}` : ""} (clause ${f.clause_id})`,
      a.requester_name,
    ];
    const labels = ["Reference", "Request", "From"];
    cells.forEach((c, i) => {
      const td = document.createElement("td"); td.textContent = c; td.dataset.label = labels[i];
      if (i === 0) td.className = "ref";
      if (i === 1 && a.summary) {
        if (a.reason) {
          const why = document.createElement("p"); why.className = "case-reason";
          const b = document.createElement("b"); b.textContent = "Why it comes to you: ";
          why.append(b, a.reason); td.append(why);
        }
        const p = document.createElement("p"); p.className = "case-summary";
        p.textContent = a.summary;
        const by = document.createElement("small"); by.className = "muted";
        by.textContent = ` Summary by the ${a.summary_by || "template"}.`;
        p.append(by); td.append(p);
      }
      tr.append(td);
    });
    const st = document.createElement("td"); st.className = "st"; const span = document.createElement("span");
    span.className = `status ${a.status}`; span.textContent = a.status.replace(/_/g, " "); st.append(span); tr.append(st);
    const act = document.createElement("td"); act.className = "act";
    if (a.status === "awaiting_approver") {
      for (const [label, approve, cls] of [["Approve", true, "primary"], ["Reject", false, "ghost"]]) {
        const b = document.createElement("button"); b.className = `${cls} small`; b.textContent = label;
        b.onclick = () => decide(a.reference, approve); act.append(b, " ");
      }
    }
    tr.append(act);
    tbody.append(tr);
  }
}

async function decide(reference, approve) {
  const r = await api(`/api/approvals/${encodeURIComponent(reference)}/decide`,
    { method: "POST", body: { approve }, token });
  const out = await r.json();
  $("msg").textContent = out.message || out.detail;
  load();
}

async function refresh() { await signIn(); lastKey = ""; await load(); }
$("load").onclick = refresh;
$("approver").onchange = refresh;
$("code").onchange = () => { setDemoCode($("code").value); refresh(); };

try {
  const cfg = await loadConfig(() => { $("msg").textContent = "Waking up the demo"; });
  $("msg").textContent = "";
  for (const e of cfg.employees.filter((x) => x.role !== "team_lead")) {
    const o = document.createElement("option");
    o.value = e.id; o.textContent = `${e.name}, ${e.title} (${e.id})`;
    $("approver").append(o);
  }
  $("approver").value = params.get("as") || "E201";
  $("code-row").hidden = !cfg.needs_code;
  $("code").value = demoCode();
  if (!cfg.needs_code || demoCode()) await load(); else $("msg").textContent = NEEDS_CODE;
  setInterval(() => { if (token) load(); }, 3000);
} catch (err) {
  $("msg").textContent = err.message;
}
