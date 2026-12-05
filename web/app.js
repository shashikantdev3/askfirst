// AskFirst client: sign in, stream mic audio, play the agent, show transcript, clauses and the
// pending action card. All text from the server is inserted with textContent.

const $ = (id) => document.getElementById(id);
const params = new URLSearchParams(location.search);
const state = { ws: null, pending: null, cfg: null, code: "", mic: null, agentBubble: null,
  userBubble: null, timer: null, started: 0, limit: 600, expiryTimer: null, outcomeTimer: null };

// ---------------------------------------------------------------- setup

async function init() {
  const cfg = await (await fetch("/api/config")).json();
  state.cfg = cfg;
  $("model-badge").textContent = cfg.model === "live" ? "Gemini Live" : `offline: ${cfg.model} model`;
  $("model-badge").classList.toggle("warn", cfg.model !== "live");
  for (const e of cfg.employees) {
    const o = document.createElement("option");
    o.value = e.id;
    o.textContent = `${e.name}, ${e.title} (${e.id})`;
    $("employee").append(o);
  }
  if (params.get("as")) $("employee").value = params.get("as");
  $("code-row").hidden = !cfg.needs_code;
  $("code").value = params.get("code") || "";
  $("debug").hidden = params.get("debug") !== "1";
  $("start").onclick = start;
}

function start() {
  state.code = $("code").value.trim();
  $("signin-error").textContent = "";
  const proto = location.protocol === "https:" ? "wss" : "ws";
  const ws = new WebSocket(`${proto}://${location.host}/ws`);
  ws.binaryType = "arraybuffer";
  ws.onopen = () => ws.send(JSON.stringify({ type: "start", employee_id: $("employee").value, code: state.code }));
  ws.onmessage = (m) => (typeof m.data === "string" ? onEvent(JSON.parse(m.data)) : playPcm(m.data));
  ws.onclose = () => {
    stopMic(); setTimer(null);
    if (!state.ended) addSystem("Session ended.");
    offerRestart();
  };
  state.ws = ws;
}

// ---------------------------------------------------------------- server events

function onEvent(ev) {
  switch (ev.type) {
    case "ready": {
      $("signin").hidden = true;
      $("app").hidden = false;
      const e = ev.employee;
      $("who").textContent = `${e.name}, ${e.title}. Limit Rs ${inr(e.approval_limit_inr)}, exception ceiling Rs ${inr(e.exception_ceiling_inr)}.`;
      state.limit = ev.limit_seconds;
      $("timer").title = `Each voice session is limited to ${Math.round(ev.limit_seconds / 60)} minutes to keep the demo within budget. Start a new one any time.`;
      setTimer(Date.now());
      addSystem(ev.model === "live" ? "Connected. Tap to talk." :
        'Offline model. Type questions; type "/say confirm" to simulate speaking.');
      loadRecords();
      if (!$("debug").hidden) pollAudit();
      break;
    }
    case "transcript":
      onTranscript(ev);
      break;
    case "clauses":
      showClauses(ev.clauses, []);
      break;
    case "pending":
      showPending(ev.pending);
      break;
    case "gate":
      onGate(ev);
      break;
    case "interrupted":
      stopPlayback();
      state.agentBubble = null;
      break;
    case "turn_complete":
      state.agentBubble = null;
      break;
    case "ended":
      state.ended = true;
      addSystem(ev.message || `Session ended: ${ev.reason}.`);
      offerRestart();
      break;
    case "error":
      if ($("app").hidden) $("signin-error").textContent = ev.message;
      else addSystem(`Problem: ${ev.message}`);
      break;
  }
}

function onTranscript(ev) {
  const role = ev.role;
  let bubble = role === "user" ? state.userBubble : state.agentBubble;
  if (!bubble) {
    bubble = document.createElement("div");
    bubble.className = `bubble ${role}`;
    $("transcript").append(bubble);
    if (role === "user") state.userBubble = bubble; else state.agentBubble = bubble;
  }
  bubble.textContent = role === "agent" ? refsAsWritten(ev.text) : ev.text;
  bubble.classList.toggle("partial", !ev.final);
  if (ev.typed) bubble.classList.add("typed");
  if (ev.echo) bubble.classList.add("echo");
  if (ev.final) {
    if (role === "user") state.userBubble = null; else state.agentBubble = null;
    if (role === "agent" && isFiller(ev.text)) bubble.remove();
  }
  if (role === "agent" && ev.clauses && ev.clauses.length) highlightClauses(ev.clauses);
  $("transcript").scrollTop = $("transcript").scrollHeight;
}

// Speech says "SE 0103"; the card and the register write SE-0103. Show it the same way.
function refsAsWritten(text) {
  return (text || "").replace(/\b(SE|CT|AR)[\s-]*(\d{4})\b/g, "$1-$2");
}

// A cut-off "One" (from "one moment") or a lone number is not worth a bubble.
function isFiller(text) {
  const words = (text || "").trim().split(/\s+/).filter(Boolean);
  if (words.length >= 2) return false;
  const w = (words[0] || "").toLowerCase().replace(/[^a-z0-9]/g, "");
  return !["yes", "no", "done", "haan", "nahi"].includes(w);
}

// One tap to start again: same person, same code, a fresh voice session.
function offerRestart() {
  if (document.querySelector("#transcript .restart")) return;
  const b = document.createElement("button");
  b.className = "primary restart";
  b.textContent = "Start a new session";
  b.onclick = () => { b.remove(); state.ended = false; start(); };
  $("transcript").append(b);
  $("transcript").scrollTop = $("transcript").scrollHeight;
}

function addSystem(text) {
  const d = document.createElement("div");
  d.className = "bubble system";
  d.textContent = text;
  $("transcript").append(d);
  $("transcript").scrollTop = $("transcript").scrollHeight;
}

// ---------------------------------------------------------------- clauses

function makeClause(c) {
  const el = document.createElement("article");
  el.className = "clause";
  el.dataset.id = c.clause_id;
  const h = document.createElement("h3");
  h.textContent = `${c.clause_id}  ${c.policy}`;
  const p = document.createElement("p");
  p.textContent = c.text;
  el.append(h, p);
  return el;
}

function showClauses(clauses, cited) {
  $("clauses").replaceChildren(...clauses.map(makeClause));
  highlightClauses(cited);
}

async function highlightClauses(ids) {
  for (const id of ids) {
    let el = document.querySelector(`.clause[data-id="${CSS.escape(id)}"]`);
    if (!el) {
      const r = await fetch(`/api/clauses/${encodeURIComponent(id)}`);
      if (!r.ok) continue;
      el = makeClause(await r.json());
    }
    el.classList.add("cited");
    $("clauses").prepend(el);
  }
}

// ---------------------------------------------------------------- pending action card

const LABELS = { log_spend_exception: "Log a spend exception", file_compliance_ticket: "File a compliance ticket",
  request_approval: "Send an approval request" };

const FIELD_LABELS = { amount_inr: "Amount", clause_id: "Clause", approver_id: "Approver" };

const narrow = window.matchMedia("(max-width: 820px)");

function syncSheet() {
  document.body.classList.toggle("sheet-open", !$("pending-card").hidden || !$("outcome-card").hidden);
}

function showPending(p) {
  state.pending = p && p.state && ["proposed", "read_back"].includes(p.state) ? p : null;
  $("pending-card").hidden = !state.pending;
  syncSheet();
  clearInterval(state.expiryTimer);
  if (!state.pending) return;
  $("outcome-card").hidden = true;
  syncSheet();
  $("pending-card").querySelector("h2").textContent = LABELS[p.kind] || p.kind;
  $("pending-tier").textContent = p.tier === "high" ? "approver decides" : "you confirm";
  $("pending-tier").className = `badge ${p.tier === "high" ? "warn" : ""}`;
  $("pending-readback").textContent = p.read_back;
  const dl = $("pending-fields");
  dl.replaceChildren();
  for (const [k, v] of Object.entries(p.fields)) {
    const dt = document.createElement("dt"); dt.textContent = FIELD_LABELS[k] || k.replace(/_/g, " ");
    const dd = document.createElement("dd"); dd.textContent = k === "amount_inr" ? `Rs ${inr(v)}` : v;
    dl.append(dt, dd);
  }
  $("pending-hint").textContent = p.voice_ready ? 'Say "confirm" to go ahead, or say what to change.'
    : "Listen to the read-back first.";
  const total = 60, endAt = Date.now() + p.seconds_left * 1000;
  const tick = () => {
    const left = Math.max(0, (endAt - Date.now()) / 1000);
    $("expiry-bar").style.width = `${(left / total) * 100}%`;
    if (left <= 0) { clearInterval(state.expiryTimer); $("pending-hint").textContent = "Expired. Nothing was done."; }
  };
  tick();
  state.expiryTimer = setInterval(tick, 250);
}

function onGate(ev) {
  if (ev.pending) showPending(ev.pending);
  const titles = { committed: "Done", submitted_for_approval: "Sent to the approver",
    cancelled: "Cancelled", needs_approver: "Needs an approver", expired: "Expired",
    stale_confirm: "Changed, check again", reask: 'Please say "confirm"', not_read_back: "Not yet",
    invalid: "More details needed", already_committed: "Already done",
    spoke_over_agent: 'Say "confirm" again', no_speech: 'Say "confirm" again' };
  if (!titles[ev.outcome]) return;
  const card = $("outcome-card");
  card.hidden = false;
  card.className = `card outcome ${ev.outcome}`;
  $("outcome-title").textContent = ev.reference ? `${titles[ev.outcome]}: ${ev.reference}` : titles[ev.outcome];
  $("outcome-text").textContent = ev.message;
  if (["committed", "submitted_for_approval", "cancelled"].includes(ev.outcome)) {
    showPending(null);
    loadRecords();
  }
  syncSheet();
  clearTimeout(state.outcomeTimer);
  if (narrow.matches && !state.pending) {
    // On a phone the result sits over the page; let it go after a moment.
    state.outcomeTimer = setTimeout(() => { card.hidden = true; syncSheet(); }, 8000);
  }
}

$("confirm-btn").onclick = () => {
  if (state.pending) send({ type: "confirm", action_id: state.pending.action_id, fields_hash: state.pending.fields_hash });
};
$("cancel-btn").onclick = () => {
  if (state.pending) send({ type: "cancel", action_id: state.pending.action_id });
};

// ---------------------------------------------------------------- records and audit

async function loadRecords() {
  const r = await fetch(`/api/records?code=${encodeURIComponent(state.code)}`);
  if (!r.ok) return;
  const { records } = await r.json();
  const ul = $("records");
  ul.replaceChildren();
  if (!records.length) { const li = document.createElement("li"); li.className = "muted"; li.textContent = "Nothing logged yet."; ul.append(li); }
  for (const rec of records) {
    const li = document.createElement("li");
    const f = rec.fields;
    const what = f.vendor ? `${f.vendor}, Rs ${inr(f.amount_inr)}` : (f.summary || f.subject || "");
    const b = document.createElement("b"); b.textContent = rec.reference;
    const s = document.createElement("span"); s.textContent = ` ${LABELS[rec.kind] || rec.kind}: ${what}`;
    const how = rec.confirmed_by === "confirm_button" ? "button" : "voice";
    const decider = rec.decided_by ? ` by ${personName(rec.decided_by)}` : "";
    const st = document.createElement("em");
    st.textContent = rec.kind === "request_approval"
      ? ` sent by ${how}; ${rec.status.replace(/_/g, " ")}${decider}`
      : ` ${rec.status.replace(/_/g, " ")}, confirmed by ${how}`;
    li.append(b, s, st);
    ul.append(li);
  }
}
$("refresh").onclick = loadRecords;

async function pollAudit() {
  if (!state.ws || state.ws.readyState > 1) return;
  const r = await fetch(`/api/audit?code=${encodeURIComponent(state.code)}&limit=40`);
  if (r.ok) {
    const { rows } = await r.json();
    const ol = $("audit");
    ol.replaceChildren();
    for (const row of rows.slice().reverse()) {
      const li = document.createElement("li");
      li.className = `o-${row.event === "echo" ? "echo" : row.outcome}`;
      const why = row.reason ? ` (${row.reason})` : "";
      li.textContent = `${row.event} / ${row.source} -> ${row.outcome}${why}${row.text ? `: "${row.text}"` : ""}${row.reference ? ` ${row.reference}` : ""}`;
      ol.append(li);
    }
  }
  setTimeout(pollAudit, 1500);
}

// ---------------------------------------------------------------- typed input

$("typed").onsubmit = (e) => {
  e.preventDefault();
  const text = $("typed-input").value.trim();
  if (!text) return;
  send({ type: "text", text });
  $("typed-input").value = "";
};
$("end").onclick = () => { send({ type: "end" }); state.ws && state.ws.close(); };

function send(obj) { if (state.ws && state.ws.readyState === 1) state.ws.send(JSON.stringify(obj)); }

// ---------------------------------------------------------------- microphone

$("mic").onclick = () => (state.mic ? stopMic() : startMic());

async function startMic() {
  try {
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
    const ctx = new AudioContext({ sampleRate: 16000 });
    await ctx.audioWorklet.addModule("/static/pcm-worklet.js");
    const src = ctx.createMediaStreamSource(stream);
    const node = new AudioWorkletNode(ctx, "pcm-capture");
    node.port.onmessage = ({ data }) => {
      if (state.ws && state.ws.readyState === 1) state.ws.send(data.pcm);
      drawLevel(data.peak);
    };
    src.connect(node);
    state.mic = { stream, ctx };
    $("mic").setAttribute("aria-pressed", "true");
    $("mic-label").textContent = "Listening";
    $("mic").title = "Listening. Tap to mute the microphone";
  } catch (err) {
    addSystem(`Microphone not available: ${err.message}. You can type instead.`);
  }
}

function stopMic() {
  if (!state.mic) return;
  state.mic.stream.getTracks().forEach((t) => t.stop());
  state.mic.ctx.close();
  state.mic = null;
  $("mic").setAttribute("aria-pressed", "false");
  $("mic-label").textContent = "Tap to talk";
  $("mic").title = "Talk";
  drawLevel(0);
}

function drawLevel(peak) {
  const c = $("level").getContext("2d");
  c.clearRect(0, 0, 300, 6);
  c.fillStyle = "#0f766e";
  c.fillRect(0, 0, Math.min(300, peak * 600), 6);
}

// ---------------------------------------------------------------- playback (24 kHz PCM)

const player = { ctx: null, at: 0, sources: [] };

function playPcm(buf) {
  if (!player.ctx) player.ctx = new AudioContext({ sampleRate: 24000 });
  const pcm = new Int16Array(buf);
  const audio = player.ctx.createBuffer(1, pcm.length, 24000);
  const ch = audio.getChannelData(0);
  for (let i = 0; i < pcm.length; i++) ch[i] = pcm[i] / 0x8000;
  const src = player.ctx.createBufferSource();
  src.buffer = audio;
  src.connect(player.ctx.destination);
  player.at = Math.max(player.at, player.ctx.currentTime + 0.03);
  src.start(player.at);
  player.at += audio.duration;
  player.sources.push(src);
  src.onended = () => { player.sources = player.sources.filter((s) => s !== src); };
}

function stopPlayback() {
  for (const s of player.sources) { try { s.stop(); } catch { /* already stopped */ } }
  player.sources = [];
  if (player.ctx) player.at = player.ctx.currentTime;
}

// ---------------------------------------------------------------- helpers

function inr(n) { return Number(n).toLocaleString("en-IN"); }

function personName(id) {
  const e = (state.cfg && state.cfg.employees || []).find((x) => x.id === id);
  return e ? e.name : id;
}

function setTimer(startMs) {
  clearInterval(state.timer);
  $("timer").hidden = !startMs;
  if (!startMs) return;
  let warned = false;
  const tick = () => {
    const left = Math.max(0, state.limit - Math.floor((Date.now() - startMs) / 1000));
    $("timer").textContent = `Session: ${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")} left`;
    $("timer").classList.toggle("warn", left <= 30);
    if (left <= 30 && !warned) {
      warned = true;
      addSystem("30 seconds left in this session. Start a new one any time.");
    }
  };
  tick();
  state.timer = setInterval(tick, 1000);
}

init();
