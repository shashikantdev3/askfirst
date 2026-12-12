// AskFirst client: sign in, stream mic audio, play the agent, show transcript, clauses and the
// pending action card. All text from the server is inserted with textContent.

import { LABELS, api, demoCode, fillFields, inr, loadConfig, params, setDemoCode, workspace } from "./common.js";

const $ = (id) => document.getElementById(id);
const state = { ws: null, pending: null, cfg: null, mic: null, logTimer: null, agentBubble: null,
  userBubble: null, timer: null, started: 0, limit: 600, expiryTimer: null, outcomeTimer: null, replyMs: null };

// ---------------------------------------------------------------- setup

async function init() {
  $("start").disabled = true;
  const cfg = await loadConfig(() => { $("start").textContent = "Waking up the demo"; });
  $("start").textContent = "Start";
  $("start").disabled = false;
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
  $("code").value = demoCode();
  $("floor-row").hidden = cfg.voice_number === "off";
  showLog(params.get("debug") === "1");
  $("log-toggle").onclick = () => showLog($("debug").hidden);
  $("shop-floor").onchange = () => send({ type: "shop_floor", on: $("shop-floor").checked });
  for (const b of $("try").querySelectorAll("button")) {
    b.onclick = () => send({ type: "text", text: b.textContent });
  }
  trySaying(0);
  $("start").onclick = start;
}

function start() {
  setDemoCode($("code").value);
  $("signin-error").textContent = "";
  const proto = location.protocol === "https:" ? "wss" : "ws";
  const ws = new WebSocket(`${proto}://${location.host}/ws`);
  ws.binaryType = "arraybuffer";
  ws.onopen = () => ws.send(JSON.stringify({ type: "start", employee_id: $("employee").value, code: demoCode(), workspace }));
  ws.onmessage = (m) => (typeof m.data === "string" ? onEvent(JSON.parse(m.data)) : playPcm(m.data));
  ws.onclose = () => {
    stopMic(); setTimer(null);
    if (!state.ended) addSystem("Session ended.");
    offerRestart();
  };
  state.ws = ws;
}

// What to say next, following the steps in the README. It only ever moves forward.
function trySaying(step) {
  state.tryStep = Math.max(step, state.tryStep || 0);
  for (const b of $("try").querySelectorAll("button")) b.hidden = Number(b.dataset.step) !== state.tryStep;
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
      $("log-toggle").hidden = false;
      if ($("shop-floor").checked) send({ type: "shop_floor", on: true });
      pollAudit();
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
    case "voice_number":
      $("floor-row").classList.toggle("on", ev.on);
      $("floor-note").textContent = ev.reason === "background noise"
        ? "on: background noise heard, voice confirm needs the number" : FLOOR_NOTE;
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
      if ($("app").hidden) showProblem($("signin-error"), ev);
      else showProblem(addSystem(""), ev);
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
  if (role === "agent") showReplyTime(bubble); else if (!ev.typed) ear.heardUser = true;
  bubble.classList.toggle("partial", !ev.final);
  if (ev.typed) bubble.classList.add("typed");
  if (ev.echo) bubble.classList.add("echo");
  if (ev.final) {
    if (role === "user") state.userBubble = null; else state.agentBubble = null;
    if (role === "user" && !ev.echo) trySaying(1);
    if (role === "agent" && isFiller(ev.text)) {
      if (bubble.replyMs != null) state.replyMs = bubble.replyMs;  // "Okay.": the next line shows it
      bubble.remove();
    }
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

// A plain sentence, and the video when no session can start.
function showProblem(el, ev) {
  el.textContent = ev.message;
  if (!/^https:\/\//.test(ev.video_url || "")) return;
  const a = document.createElement("a");
  a.href = ev.video_url; a.target = "_blank"; a.rel = "noopener"; a.className = "link";
  a.textContent = "Watch the demo video";
  el.append(" ", a);
}

function addSystem(text) {
  const d = document.createElement("div");
  d.className = "bubble system";
  d.textContent = text;
  $("transcript").append(d);
  $("transcript").scrollTop = $("transcript").scrollHeight;
  return d;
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
      const fresh = makeClause(await r.json());
      // Another partial transcript may have added it while we waited.
      el = document.querySelector(`.clause[data-id="${CSS.escape(id)}"]`) || fresh;
    }
    el.classList.add("cited");
    $("clauses").prepend(el);
  }
}

// ---------------------------------------------------------------- pending action card

const FLOOR_NOTE = "voice confirm needs the number on your screen";

// The action is still waiting: say why that reply did not count, inside its card.
const NOTICES = {
  number_required: 'Heard "confirm" without the number. Not accepted.',
  wrong_number: "That was not the number. Here is a new one.",
  voice_off: "Voice confirm is off for this action after two wrong numbers. Press Confirm.",
  spoke_over_agent: "That came while the assistant was speaking. Please say it again.",
  no_speech: "Not clear above the background noise. Please say it again.",
  reask: 'Please say "confirm" to go ahead, or cancel.',
  not_read_back: "Listen to the read-back first.",
  stale_confirm: "The details changed. Check them again.",
};

const narrow = window.matchMedia("(max-width: 820px)");

function syncSheet() {
  document.body.classList.toggle("sheet-open", !$("pending-card").hidden || !$("outcome-card").hidden);
  $("transcript").scrollTop = $("transcript").scrollHeight;
}

function showPending(p) {
  state.pending = p && p.state && ["proposed", "read_back"].includes(p.state) ? p : null;
  $("pending-card").hidden = !state.pending;
  syncSheet();
  clearInterval(state.expiryTimer);
  if (!state.pending) return;
  $("outcome-card").hidden = true;
  if (p.kind === "log_spend_exception") trySaying(2);
  syncSheet();
  $("pending-card").querySelector("h2").textContent = LABELS[p.kind] || p.kind;
  $("pending-tier").textContent = p.tier === "high" ? "approver decides" : "you confirm";
  $("pending-tier").className = `badge ${p.tier === "high" ? "warn" : ""}`;
  $("pending-readback").textContent = p.read_back;
  fillFields($("pending-fields"), p.fields);
  const digits = p.screen_number ? [...p.screen_number].join(" ") : "";
  $("pending-number").hidden = !digits;
  $("number-digits").textContent = digits;
  $("pending-notice").hidden = true;
  $("pending-hint").textContent = !p.voice_ready ? "Listen to the read-back first."
    : p.voice_off ? "Press Confirm to go ahead, or say what to change."
      : digits ? `Say "confirm ${digits}" or press Confirm. Or say what to change.`
        : 'Say "confirm" to go ahead, or say what to change.';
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
  if (ev.outcome === "committed") trySaying(3);
  if (ev.outcome === "needs_approver" || ev.outcome === "submitted_for_approval") trySaying(4);
  if (state.pending && NOTICES[ev.outcome]) {
    $("pending-notice").textContent = NOTICES[ev.outcome];
    $("pending-notice").hidden = false;
    return;
  }
  const titles = { committed: "Done", submitted_for_approval: "Sent to the approver",
    cancelled: "Cancelled", needs_approver: "Needs an approver", expired: "Expired",
    stale_confirm: "Changed, check again", invalid: "More details needed",
    already_committed: "Already done" };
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
  const r = await api("/api/records");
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

function showLog(on) {
  $("debug").hidden = !on;
  document.body.classList.toggle("log-open", on);
  $("log-toggle").textContent = on ? "Hide gate log" : "Show gate log";
  $("log-toggle").setAttribute("aria-pressed", String(on));
  pollAudit();
  if (on && narrow.matches) $("debug").scrollIntoView({ behavior: "smooth" });
}

async function pollAudit() {
  clearTimeout(state.logTimer);
  if ($("debug").hidden || !state.ws || state.ws.readyState > 1) return;
  const r = await api("/api/audit?limit=40");
  if (r.ok) {
    const { rows } = await r.json();
    const ol = $("audit");
    ol.replaceChildren();
    for (const row of rows.filter((r) => r.event !== "latency").reverse()) {
      const li = document.createElement("li");
      li.className = `o-${row.event === "echo" ? "echo" : row.event === "number" ? "number" : row.outcome}`;
      const why = row.reason ? ` (${row.reason})` : "";
      li.textContent = `${row.event} / ${row.source} -> ${row.outcome}${why}${row.text ? `: "${row.text}"` : ""}${row.reference ? ` ${row.reference}` : ""}`;
      ol.append(li);
    }
  }
  clearTimeout(state.logTimer);
  state.logTimer = setTimeout(pollAudit, 1500);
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
      hearLevel(data.db);
      drawLevel(data.peak);
    };
    src.connect(node);
    state.mic = { stream, ctx };
    $("mic").setAttribute("aria-pressed", "true");
    document.body.classList.add("mic-on");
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
  document.body.classList.remove("mic-on");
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

// ---------------------------------------------------------------- reply time
// From the end of the user's speech, judged from the microphone level, to the moment the first
// agent audio plays. The level has to stand 7 dB above the room's floor in 3 of the last 5 chunks
// (40 ms each), so one bang on a shop floor is not speech. Shown on every spoken reply.

const ear = { floor: [], recent: [], speechEnd: 0, replyStart: 0, heardUser: false };

function hearLevel(db) {
  ear.floor.push(db);
  if (ear.floor.length > 200) ear.floor.shift();
  const floor = [...ear.floor].sort((a, b) => a - b)[Math.floor(ear.floor.length / 5)];
  ear.recent.push(db > Math.max(floor + 7, -50));
  if (ear.recent.length > 5) ear.recent.shift();
  if (ear.recent.at(-1) && ear.recent.filter(Boolean).length >= 3) ear.speechEnd = performance.now();
}

function replyStarts(inMs) {
  const at = performance.now() + inMs;
  if (ear.heardUser && ear.speechEnd > ear.replyStart) {
    const ms = Math.round(at - ear.speechEnd);
    if (ms > 0) {
      state.replyMs = ms;
      send({ type: "latency", ms });
      if (state.agentBubble) showReplyTime(state.agentBubble);
    }
  }
  ear.replyStart = at;
  ear.heardUser = false;
}

function showReplyTime(bubble) {
  if (state.replyMs != null && bubble.replyMs == null) { bubble.replyMs = state.replyMs; state.replyMs = null; }
  if (bubble.replyMs == null) return;
  const chip = document.createElement("span");
  chip.className = "reply-time";
  chip.textContent = `Replied in ${(bubble.replyMs / 1000).toFixed(1)} s`;
  chip.title = "From the end of your speech, by microphone level, to the first sound of the reply";
  bubble.append(chip);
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
  if (player.at <= player.ctx.currentTime) replyStarts(30);  // silence until now: a new reply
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
    $("timer").textContent = `${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")} left`;
    $("timer").classList.toggle("soon", left <= 120);
    $("timer").classList.toggle("warn", left <= 30);
    if (left <= 30 && !warned) {
      warned = true;
      addSystem("30 seconds left in this session. Start a new one any time.");
    }
  };
  tick();
  state.timer = setInterval(tick, 1000);
}

init().catch((err) => { $("signin-error").textContent = err.message; });
