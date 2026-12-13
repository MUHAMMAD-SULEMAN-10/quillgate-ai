"use strict";
const $ = (id) => document.getElementById(id);
const STEPS = ["router", "collector", "analyst", "writer", "fact_checker"];
const STEP_LABEL = { router: "Router", collector: "Collector", analyst: "Analyst", writer: "Writer", fact_checker: "Fact-checker" };
let mode = "login";
let abortCtl = null;

// ---------- helpers ----------
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

async function api(path, opts = {}) {
  const res = await fetch(path, {
    credentials: "same-origin",
    ...opts,
    headers: { "Content-Type": "application/json", "X-Quillgate": "1", ...(opts.headers || {}) },
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw Object.assign(new Error((data.error && data.error.message) || "Request failed"), { body: data.error || {}, status: res.status });
  return data;
}

function show(el, on) { el.hidden = !on; }
function errText(e) { const b = e.body || e; return (b.message || e.message || "Something went wrong.") + (b.hint ? " " + b.hint : ""); }

// ---------- minimal safe markdown ----------
function renderMarkdown(src) {
  const out = []; let list = false;
  const close = () => { if (list) { out.push("</ul>"); list = false; } };
  for (const raw of src.split("\n")) {
    let line = esc(raw);
    line = line.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>").replace(/\[S(\d+)\]/g, '<a class="cite" href="#src-$1">[S$1]</a>');
    if (/^#{1,6}\s/.test(raw)) { close(); out.push("<h3>" + line.replace(/^#{1,6}\s/, "") + "</h3>"); }
    else if (/^\s*([-*]|\d+\.)\s/.test(raw)) { if (!list) { out.push("<ul>"); list = true; } out.push("<li>" + line.replace(/^\s*([-*]|\d+\.)\s/, "") + "</li>"); }
    else if (/^&gt;\s?/.test(line)) { close(); out.push("<blockquote>" + line.replace(/^&gt;\s?/, "") + "</blockquote>"); }
    else if (!raw.trim()) { close(); }
    else { close(); out.push("<p>" + line + "</p>"); }
  }
  close();
  return out.join("");
}

// ---------- health + auth ----------
async function checkHealth() {
  let h = null;
  for (let attempt = 0; attempt < 2 && !h; attempt++) {   // one quick retry (server may be restarting)
    try { h = await api("/api/health"); } catch { await new Promise((r) => setTimeout(r, 1500)); }
  }
  let msg = "";
  if (!h) msg = "Cannot reach the Quillgate AI server. Check that it is running. This message clears by itself when it is back.";
  else if (!h.local_reachable) msg = "Local model server is not running. Start Ollama (run: ollama serve).";
  else if (h.missing_models.length) msg = "Missing local models: " + h.missing_models.join(", ") + ". Run: ollama pull <name>";
  else if (h.dev_no_auth) msg = "Development mode: login is switched off (DEV_NO_AUTH=1).";
  $("health").textContent = msg;
  show($("health"), !!msg);
  return h;
}

function setAuthMode(m) {
  mode = m;
  $("auth-title").textContent = m === "login" ? "Log in" : "Create an account";
  $("auth-submit").textContent = m === "login" ? "Log in" : "Create account";
  $("auth-toggle").textContent = m === "login" ? "Create an account" : "I already have an account";
  $("password").autocomplete = m === "login" ? "current-password" : "new-password";
  show($("auth-error"), false);
}

async function enterApp(email) {
  $("useremail").textContent = email;
  show($("userbox"), true); show($("auth"), false); show($("app"), true);
  loadHistory();
}

async function boot() {
  const h = await checkHealth();
  try { const me = await api("/api/auth/me"); enterApp(me.email); }
  catch { show($("app"), false); show($("userbox"), false); show($("auth"), true); setAuthMode("login"); }
}

$("auth-toggle").addEventListener("click", () => setAuthMode(mode === "login" ? "register" : "login"));
$("auth-submit").addEventListener("click", async () => {
  try {
    const r = await api("/api/auth/" + mode, { method: "POST", body: JSON.stringify({ email: $("email").value, password: $("password").value }) });
    $("password").value = "";
    enterApp(r.email);
  } catch (e) { $("auth-error").textContent = errText(e); show($("auth-error"), true); }
});
$("password").addEventListener("keydown", (e) => { if (e.key === "Enter") $("auth-submit").click(); });
$("logout").addEventListener("click", async () => { await api("/api/auth/logout", { method: "POST" }); location.reload(); });

// ---------- streaming ----------
async function* readEvents(body) {
  const reader = body.getReader(); const dec = new TextDecoder(); let buf = "";
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let i;
    while ((i = buf.indexOf("\n\n")) !== -1) {
      const block = buf.slice(0, i); buf = buf.slice(i + 2);
      const ev = (block.match(/^event: (.*)$/m) || [])[1];
      const data = (block.match(/^data: (.*)$/m) || [])[1];
      if (ev && data) yield { ev, data: JSON.parse(data) };
    }
  }
}

function resetLive() {
  show($("live"), true);
  $("pipeline").innerHTML = STEPS.map((s) => `<span class="step" id="step-${s}">${STEP_LABEL[s]}</span>`).join("");
  for (const id of ["route", "warnings", "sources", "claims", "tools"]) $(id).innerHTML = "";
  $("notes").textContent = ""; $("report").innerHTML = ""; show($("stats"), false);
  reportText = ""; claimItems = [];
}
let reportText = "";
let claimItems = [];

function renderClaims(items) {
  if (!items.length) { $("claims").innerHTML = ""; return; }
  const ok = items.filter((c) => c.verdict === "supported").length;
  const review = items.filter((c) => c.verdict !== "supported");
  $("claims").innerHTML =
    `<p><b>Fact-check:</b> ${ok} of ${items.length} claims matched their sources.</p>` +
    (review.length
      ? `<details><summary>${review.length} claim(s) need a human check</summary>` +
        review.map((c) => `<div class="claim"><span class="v-${esc(c.verdict)}">${esc(c.verdict)}</span><span>${esc(c.claim)}</span></div>`).join("") +
        "</details>"
      : "");
}

function setStage(name) {
  let reached = false;
  for (const s of STEPS) {
    const el = $("step-" + s);
    if (s === name) { el.className = "step active"; reached = true; }
    else el.className = reached ? "step" : "step done";
  }
}

function toolRow(t) {
  return `<li><span class="t-${esc(t.status)}">${t.status === "ok" ? "✓" : "✗"}</span><b>${esc(t.name)}</b><span>${esc(t.detail)}</span>` +
    `<span class="ms">${t.ms ? esc(t.ms) + " ms" : ""}</span></li>`;
}

function handle({ ev, data }) {
  switch (ev) {
    case "tool": $("tools").innerHTML += toolRow(data); break;
    case "stage": setStage(data.name); break;
    case "route":
      if (data.stage === "plan") $("route").innerHTML = `<span class="badge">${esc(data.level)} data</span><span class="badge">${esc(data.reason)}</span>`;
      else if (data.stage === "writer") $("route").innerHTML += `<span class="badge ${data.where === "cloud" ? "cloud" : ""}">Writer: ${esc(data.where.toUpperCase())} · ${esc(data.model)}</span>`;
      break;
    case "source": $("sources").innerHTML += `<div class="source" id="src-${data.id}">[S${data.id}] ${esc(data.title)} <span class="muted">${esc(data.url)}</span></div>`; break;
    case "warning": $("warnings").innerHTML += `<div class="warning">${esc(errText(data))}</div>`; break;
    case "token":
      if (data.stage === "analyst") $("notes").textContent += data.text;
      else { reportText += data.text; $("report").innerHTML = renderMarkdown(reportText); }
      break;
    case "reset": reportText = ""; $("report").innerHTML = ""; break;
    case "replace": reportText = data.text; $("report").innerHTML = renderMarkdown(reportText); break;
    case "approval_required": askApproval(data); break;
    case "claim_check": claimItems.push(data); renderClaims(claimItems); break;
    case "stats": renderStats(data); break;
    case "saved": loadHistory(); break;
    case "error": $("error").textContent = errText(data); show($("error"), true); break;
    case "done": for (const s of STEPS) $("step-" + s).className = "step done"; break;
  }
}

function renderStats(s) {
  $("stats").innerHTML =
    `<div class="stat"><b>${s.local_pct}%</b>kept on device</div>` +
    `<div class="stat"><b>${s.bytes_cloud} B</b>sent to cloud</div>` +
    `<div class="stat"><b>$${s.est_cost_saved_usd}</b>estimated API cost saved</div>` +
    `<div class="stat"><b>${s.claims_verified}/${s.claims_verified + s.claims_flagged}</b>claims verified</div>`;
  show($("stats"), true);
}

function askApproval(d) {
  $("approval-meta").textContent = `${d.bytes} bytes · ${d.redactions} item(s) redacted · model ${d.model}`;
  $("approval-payload").textContent = d.payload;
  const answer = async (approved) => {
    $("approval").close();
    try { await api("/api/approve", { method: "POST", body: JSON.stringify({ id: d.id, approved }) }); } catch (e) { /* stream reports the outcome */ }
  };
  $("approve").onclick = () => answer(true);
  $("deny").onclick = () => answer(false);
  $("approval").oncancel = () => answer(false);
  $("approval").showModal();
}

async function readFiles() {
  const out = [];
  for (const f of $("files").files) {
    if (f.size > 200000) throw new Error(`${f.name} is too large (limit about 200 KB of text).`);
    out.push({ name: f.name, text: await f.text() });
  }
  return out;
}

$("run").addEventListener("click", async () => {
  show($("error"), false);
  let documents;
  try { documents = await readFiles(); } catch (e) { $("error").textContent = e.message; show($("error"), true); return; }
  const urls = $("urls").value.split("\n").map((u) => u.trim()).filter(Boolean);
  resetLive();
  abortCtl = new AbortController();
  $("run").disabled = true; show($("stop"), true);
  try {
    const res = await fetch("/api/research", {
      method: "POST", credentials: "same-origin", signal: abortCtl.signal,
      headers: { "Content-Type": "application/json", "X-Quillgate": "1" },
      body: JSON.stringify({ topic: $("topic").value, urls, documents, offline: $("offline").checked, allow_cloud: $("allow-cloud").checked, opt_in_cloud: $("opt-in").checked }),
    });
    if (!res.ok) { const d = await res.json().catch(() => ({})); throw Object.assign(new Error("Request failed"), { body: d.error || {} }); }
    for await (const item of readEvents(res.body)) handle(item);
  } catch (e) {
    if (e.name !== "AbortError") { $("error").textContent = errText(e); show($("error"), true); }
  } finally { $("run").disabled = false; show($("stop"), false); }
});
$("stop").addEventListener("click", () => abortCtl && abortCtl.abort());

// ---------- history ----------
async function loadHistory() {
  try {
    const { reports } = await api("/api/reports");
    $("history").innerHTML = reports.length ? reports.map((r) =>
      `<li><div class="meta"><div class="title" title="${esc(r.title)}">${esc(r.title)}</div>` +
      `<div class="muted small">${new Date(r.created * 1000).toLocaleString()}</div></div>` +
      `<div class="actions"><button class="ghost" data-open="${r.id}">Open</button>` +
      `<a class="btn" href="/api/reports/${r.id}/export">Markdown</a>` +
      `<a class="btn" href="/api/reports/${r.id}/export.json">JSON proof</a>` +
      `<button class="danger" data-del="${r.id}">Delete</button></div></li>`
    ).join("") : '<li class="muted">No saved reports yet.</li>';
  } catch (e) { $("history").innerHTML = `<li class="error">${esc(errText(e))}</li>`; }
}

$("history").addEventListener("click", async (e) => {
  const open = e.target.dataset.open, del = e.target.dataset.del;
  try {
    if (open) {
      const r = await api("/api/reports/" + open);
      resetLive(); reportText = r.markdown; $("report").innerHTML = renderMarkdown(r.markdown);
      $("sources").innerHTML = r.sources.map((s) => `<div class="source" id="src-${s.id}">[S${s.id}] ${esc(s.title)} <span class="muted">${esc(s.url)}</span></div>`).join("");
      claimItems = r.claims; renderClaims(claimItems);
      $("tools").innerHTML = (r.tools || []).map(toolRow).join("");
      renderStats(r.stats); for (const s of STEPS) $("step-" + s).className = "step done";
    } else if (del && confirm("Delete this report?")) { await api("/api/reports/" + del, { method: "DELETE" }); loadHistory(); }
  } catch (err) { $("error").textContent = errText(err); show($("error"), true); }
});

$("delete-all").addEventListener("click", async () => {
  if (!confirm("Delete your account, all reports and logs on this computer? This cannot be undone.")) return;
  try { await api("/api/me/data", { method: "DELETE" }); location.reload(); } catch (e) { $("error").textContent = errText(e); show($("error"), true); }
});

setInterval(checkHealth, 30000);                 // keep the banner honest
window.addEventListener("focus", checkHealth);
boot();