// The confirm page for an action prepared in Gemini Enterprise. Nothing happens on load: only the
// user's click sends the confirm, bound to the action id and the fields shown.
import { LABELS, api, demoCode, fillFields, loadConfig, setDemoCode } from "./common.js";

const $ = (id) => document.getElementById(id);
const actionId = encodeURIComponent(location.pathname.split("/").pop());
let card = null;

async function load() {
  const r = await api(`/api/pending/${actionId}`);
  if (r.status === 403 || r.status === 429) {
    $("code-row").hidden = false;
    $("title").textContent = r.status === 403 ? "Enter the demo access code" : "Too many wrong codes. Wait a few minutes.";
    return;
  }
  if (!r.ok) { $("title").textContent = "No such action"; return; }
  $("code-row").hidden = true;
  card = await r.json();
  $("title").textContent = LABELS[card.kind] || card.kind;
  $("readback").textContent = card.read_back.replace(/ Say confirm [^.]*\.$/, "");
  fillFields($("fields"), card.fields);
  const open = ["proposed", "read_back"].includes(card.state) && card.seconds_left > 0;
  $("buttons").hidden = !open;
  $("msg").textContent = open ? `Open for ${card.seconds_left} more seconds.` :
    card.reference ? `Done: ${card.reference}.` : `This action is ${card.state}. Nothing was done.`;
}

async function act(kind) {
  $("buttons").hidden = true;
  const body = kind === "confirm" ? { fields_hash: card.fields_hash } : undefined;
  const r = await api(`/api/pending/${actionId}/${kind}`, { method: "POST", body });
  const out = await r.json();
  $("msg").textContent = out.message || out.detail;
  if (out.outcome === "submitted_for_approval") {
    const to = encodeURIComponent(card.fields.approver_id);
    $("approver-link").href = `/approver?as=${to}${out.shared ? "&workspace=enterprise" : ""}`;
    $("next").hidden = false;
  }
}

$("confirm").onclick = () => act("confirm");
$("cancel").onclick = () => act("cancel");
$("code").onchange = () => { setDemoCode($("code").value); load(); };

try {
  await loadConfig(() => { $("title").textContent = "Waking up the demo"; });
  $("code").value = demoCode();
  await load();
} catch (err) {
  $("title").textContent = err.message;
}
