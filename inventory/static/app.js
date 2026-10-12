const $ = (id) => document.getElementById(id);
let sessionId = null;
let recorder = null;
let chunks = [];
let recStart = 0;
let busy = false;
let serverTts = false;

async function getRecorder() {
  if (recorder) return recorder;
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
  });
  recorder = new MediaRecorder(stream);
  recorder.ondataavailable = (e) => e.data.size && chunks.push(e.data);
  recorder.onstop = onRecorded;
  return recorder;
}

async function startRec() {
  if (busy || (recorder && recorder.state === "recording")) return;
  try {
    const r = await getRecorder();
    speechSynthesis.cancel();
    chunks = [];
    recStart = performance.now();
    r.start();
    $("ptt").classList.add("rec");
    $("ptt-label").textContent = "Listening…";
  } catch (err) {
    showReply(`Microphone unavailable: ${err.message}`);
  }
}

function stopRec() {
  if (recorder && recorder.state === "recording") recorder.stop();
  $("ptt").classList.remove("rec");
}

async function onRecorded() {
  if (performance.now() - recStart < 400) {  // accidental tap
    $("ptt-label").textContent = "Hold to talk";
    return;
  }
  const blob = new Blob(chunks, { type: recorder.mimeType });
  const form = new FormData();
  form.append("audio", blob, "speech.webm");
  form.append("session_id", sessionId || "");
  form.append("user", $("user").value);
  await send(() => fetch("/api/voice", { method: "POST", body: form }));
}

async function sendText(text) {
  await send(() => fetch("/api/text", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text, session_id: sessionId, user: $("user").value || null }),
  }));
}

async function post(path) {
  await send(() => fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ session_id: sessionId }),
  }));
}

async function send(doFetch) {
  setBusy(true);
  try {
    const res = await doFetch();
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || res.statusText);
    render(data);
  } catch (err) {
    showReply(`Error: ${err.message}`);
  } finally {
    setBusy(false);
  }
}

function setBusy(b) {
  busy = b;
  $("ptt").classList.toggle("busy", b);
  $("ptt-label").textContent = b ? "Thinking…" : "Hold to talk";
}

function render(d) {
  sessionId = d.session_id ?? null;
  if (d.transcript !== undefined) $("transcript").textContent = d.transcript ? `“${d.transcript}”` : "";
  showReply(d.reply || "");
  const list = $("pending-list");
  list.replaceChildren();
  for (const p of d.pending || []) {
    const li = document.createElement("li");
    li.textContent = p.summary;
    for (const w of p.warnings) {
      const s = document.createElement("span");
      s.className = "warn";
      s.textContent = `⚠ ${w}`;
      li.append(s);
    }
    list.append(li);
  }
  $("pending").hidden = !(d.pending && d.pending.length);
  const t = d.timings || {};
  const parts = [];
  if (t.stt_ms != null) parts.push(`speech→text ${(t.stt_ms / 1000).toFixed(1)} s`);
  if (t.llm_ms != null) parts.push(`Claude ${(t.llm_ms / 1000).toFixed(1)} s (${t.llm_rounds} calls)`);
  if (t.total_ms != null) parts.push(`total ${(t.total_ms / 1000).toFixed(1)} s`);
  $("timings").textContent = parts.join(" · ");
  if (d.applied && d.applied.length) refreshStatus();
}

function showReply(text) {
  $("reply").textContent = text;
  speak(text);
}

function speak(text) {
  if (!text) return;
  if (serverTts) {
    new Audio(`/api/tts?text=${encodeURIComponent(text)}`).play().catch(() => {});
  } else if ("speechSynthesis" in window) {
    speechSynthesis.cancel();
    speechSynthesis.speak(new SpeechSynthesisUtterance(text));
  }
}

async function refreshStatus() {
  const s = await (await fetch("/api/status")).json();
  serverTts = s.tts;
  const sel = $("user");
  const current = sel.value;
  sel.replaceChildren(new Option("- say your name -", ""), ...s.users.map((u) => new Option(u, u)));
  sel.value = current;
  $("printers").replaceChildren(...s.printers.map((p) => {
    const li = document.createElement("li");
    li.className = p.busy ? "busy-dot" : "free-dot";
    li.textContent = p.name;
    const sub = document.createElement("span");
    sub.className = "sub";
    sub.textContent = p.detail;
    li.append(sub);
    return li;
  }));
  $("low").replaceChildren(...(s.low_stock.length ? s.low_stock.map((i) => {
    const li = document.createElement("li");
    li.textContent = `${i.name}: ${i.qty} ${i.unit}`;
    const sub = document.createElement("span");
    sub.className = "sub";
    sub.textContent = i.reason;
    li.append(sub);
    return li;
  }) : [Object.assign(document.createElement("li"), { textContent: "All good" })]));
}

const ptt = $("ptt");
ptt.addEventListener("pointerdown", (e) => { ptt.setPointerCapture(e.pointerId); startRec(); });
ptt.addEventListener("pointerup", stopRec);
ptt.addEventListener("pointercancel", stopRec);
ptt.addEventListener("contextmenu", (e) => e.preventDefault());

// Space doubles as push-to-talk, so a USB arcade-button encoder mapped to Space works as-is.
document.addEventListener("keydown", (e) => {
  if (e.code === "Space" && !e.repeat && document.activeElement.tagName !== "INPUT") {
    e.preventDefault();
    startRec();
  }
});
document.addEventListener("keyup", (e) => {
  if (e.code === "Space" && document.activeElement.tagName !== "INPUT") stopRec();
});

$("confirm").addEventListener("click", () => post("/api/confirm"));
$("cancel").addEventListener("click", () => post("/api/cancel"));
$("typed").addEventListener("submit", (e) => {
  e.preventDefault();
  const text = $("typed-text").value.trim();
  if (!text) return;
  $("typed-text").value = "";
  $("typed-text").blur();
  sendText(text);
});

refreshStatus();
setInterval(refreshStatus, 30000);
