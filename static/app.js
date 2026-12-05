/* GreenVenture voice UI.
 * Speech-to-text and text-to-speech use the browser's Web Speech API (free, no keys).
 * Agent events stream from /api/chat as Server-Sent Events and drive three panels:
 * the conversation, the live business model, and the "agent at work" activity feed.
 */
"use strict";

const $ = (id) => document.getElementById(id);
const GREETING =
  "Hello, I'm GreenVenture, your sustainable business advisor. Tell me about your business idea, " +
  "and I'll help you build a plan that makes money without harming nature.";

const app = {
  sessionId: localStorage.getItem("gv_session") || null,
  busy: false,
  dashboard: null,
  variant: null,
  variantCount: 0,
  turnEnded: true,
};

// ------------------------------------------------------------------ helpers
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const isNum = (v) => typeof v === "number" && isFinite(v);
function num(v, maxDigits = 2) {
  if (!isNum(v)) return "–";
  const abs = Math.abs(v);
  const digits = abs >= 1000 ? 0 : abs >= 10 ? 1 : maxDigits;
  return v.toLocaleString("en-US", { maximumFractionDigits: digits });
}
function money(v, cur) { return isNum(v) ? `${cur} ${Math.round(v).toLocaleString("en-US")}` : "–"; }
function compact(v, cur = "") {
  if (!isNum(v)) return "–";
  const abs = Math.abs(v), p = cur ? cur + " " : "";
  if (abs >= 1e6) return `${p}${(v / 1e6).toFixed(2)}M`;
  if (abs >= 1e4) return `${p}${Math.round(v / 1e3)}k`;
  return `${p}${Math.round(v).toLocaleString("en-US")}`;
}
const years = (v) => (isNum(v) ? `${v.toFixed(1)} yrs` : "never");

function setStatus(kind, text) {
  const el = $("status");
  el.className = `status ${kind}`;
  $("statusText").textContent = text || { idle: "Ready", listening: "Listening…", thinking: "Thinking…", speaking: "Speaking…" }[kind];
}

// --------------------------------------------------------------- messages
function addMessage(role, text, opts = {}) {
  const el = document.createElement("div");
  el.className = `msg ${role}`;
  const who = role === "user" ? "Entrepreneur" : role === "assistant" ? "GreenVenture" : "Problem";
  el.innerHTML = `<span class="who">${who}</span><span class="body"></span>`;
  const body = el.querySelector(".body");
  if (opts.typing) body.innerHTML = '<span class="typing"><span></span><span></span><span></span></span>';
  else body.textContent = text;
  if (opts.sources) renderSources(el, opts.sources);
  $("messages").appendChild(el);
  $("messages").scrollTop = $("messages").scrollHeight;
  return el;
}

// The evidence behind a reply, shown under it (never spoken): "Sources: A · B · 3 tools used".
const SOURCES_SHOWN = 3;
function renderSources(el, src) {
  const items = src?.items || [];
  const n = src?.tools_used || 0;
  el.querySelector(".sources")?.remove();
  if (!items.length && !n) return;
  const chip = (i) => {
    const tip = i.kind === "fact" ? `Fact sheet ${i.id}${i.publisher ? " · " + i.publisher : ""}` : i.url;
    const label = `<span class="src ${esc(i.kind)}" title="${esc(tip)}">${esc(i.label)}</span>`;
    return i.url ? `<a href="${esc(i.url)}" target="_blank" rel="noopener">${label}</a>` : label;
  };
  const parts = items.slice(0, SOURCES_SHOWN).map(chip);
  const more = items.length - SOURCES_SHOWN;
  if (more > 0) parts.push(`<span class="more" title="${esc(items.slice(SOURCES_SHOWN).map((i) => i.label).join("\n"))}">+${more} more</span>`);
  if (n) parts.push(`<span class="count">${n} tool${n === 1 ? "" : "s"} used</span>`);
  const line = document.createElement("div");
  line.className = "sources";
  line.innerHTML = (items.length ? "<b>Sources:</b> " : "<b>No sources cited</b> · ") + parts.join(" · ");
  el.appendChild(line);
}

// ------------------------------------------------------------ text-to-speech
const tts = { buffer: "", pending: 0, keep: [] };

function speakable(text) {
  return text
    .replace(/https?:\/\/\S+/g, "")
    .replace(/[*_#`>|]/g, " ")
    .replace(/(\d)\s*%/g, "$1 per cent")
    .replace(/\bkWh\b/g, "kilowatt-hours")
    .replace(/\bkWp\b/g, "kilowatts peak")
    .replace(/\bm³|\bm3\b/g, "cubic metres")
    .replace(/CO2e?|CO₂e?/g, "C O 2")
    .replace(/~/g, "about ")
    .replace(/→|->/g, " to ")
    .replace(/\s+/g, " ")
    .trim();
}

function pickVoice() {
  const voices = speechSynthesis.getVoices();
  const chosen = localStorage.getItem("gv_voice");
  return voices.find((v) => v.name === chosen) || null;
}

function speak(sentence) {
  if (!$("speakOut").checked || !("speechSynthesis" in window)) return;
  const text = speakable(sentence);
  if (!text) return;
  const u = new SpeechSynthesisUtterance(text);
  const voice = pickVoice();
  if (voice) { u.voice = voice; u.lang = voice.lang; }
  u.rate = 1.03;
  tts.pending++;
  tts.keep.push(u); // Chrome can drop events of garbage-collected utterances
  const done = () => {
    tts.pending = Math.max(0, tts.pending - 1);
    tts.keep = tts.keep.filter((x) => x !== u);
    if (tts.pending === 0) onSpeechIdle();
  };
  u.onend = done;
  u.onerror = done;
  setStatus("speaking");
  speechSynthesis.speak(u);
}

function ttsFeed(delta) {
  tts.buffer += delta;
  // speak each complete sentence as soon as it arrives (decimals like 0.44 are not sentence ends)
  let m;
  while ((m = tts.buffer.match(/^([\s\S]*?[.!?])(\s+)/))) {
    speak(m[1]);
    tts.buffer = tts.buffer.slice(m[0].length);
  }
}
function ttsFlush() { if (tts.buffer.trim()) speak(tts.buffer); tts.buffer = ""; }
function ttsStop() {
  tts.buffer = "";
  tts.pending = 0;
  tts.keep = [];
  if ("speechSynthesis" in window) speechSynthesis.cancel();
}
function onSpeechIdle() {
  if (!app.turnEnded) return;
  if (!stt.listening) setStatus(app.busy ? "thinking" : "idle");
  if ($("handsFree").checked && !app.busy && !stt.listening) setTimeout(() => startListening(), 350);
}

function loadVoices() {
  const select = $("voiceSelect");
  const voices = speechSynthesis.getVoices().filter((v) => v.lang.startsWith("en"));
  select.hidden = !voices.length;  // no empty picker while the browser is still loading voices
  if (!voices.length) return;
  const preferred = ["Microsoft Ryan Online (Natural)", "Microsoft Guy Online (Natural)", "Microsoft Andrew Online (Natural)",
    "Google UK English Male", "Daniel", "Google US English", "Samantha"];
  let chosen = localStorage.getItem("gv_voice");
  if (!voices.some((v) => v.name === chosen)) {
    chosen = (preferred.map((p) => voices.find((v) => v.name.startsWith(p))).find(Boolean) || voices[0]).name;
    localStorage.setItem("gv_voice", chosen);
  }
  select.innerHTML = voices.map((v) => `<option ${v.name === chosen ? "selected" : ""}>${esc(v.name)}</option>`).join("");
}

// ------------------------------------------------------------ speech-to-text
const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
const stt = { rec: null, listening: false, carried: "", final: "", interim: "", timer: null, ptt: false };
const SILENCE_MS = 1900;

function currentTranscript() { return `${stt.carried} ${stt.final} ${stt.interim}`.replace(/\s+/g, " ").trim(); }

function startListening(ptt = false) {
  if (!SR) { $("micHint").textContent = "Voice input needs Chrome or Edge - please type instead."; return; }
  if (stt.listening) return;
  ttsStop(); // barge-in: stop talking when the entrepreneur speaks
  if (app.busy) fetch("/api/interrupt", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ session_id: app.sessionId }) });
  Object.assign(stt, { listening: true, carried: "", final: "", interim: "", ptt });
  const rec = new SR();
  rec.lang = $("sttLang").value;
  rec.continuous = true;
  rec.interimResults = true;
  rec.onresult = (e) => {
    let fin = "", inter = "";
    for (let i = 0; i < e.results.length; i++) {
      if (e.results[i].isFinal) fin += e.results[i][0].transcript + " ";
      else inter += e.results[i][0].transcript + " ";
    }
    stt.final = fin; stt.interim = inter;
    $("caption").textContent = currentTranscript();
    clearTimeout(stt.timer);
    if (!stt.ptt && currentTranscript()) stt.timer = setTimeout(() => stopListening(true), SILENCE_MS);
  };
  rec.onerror = (e) => {
    if (e.error === "no-speech" || e.error === "aborted") return;
    const msg = { "not-allowed": "Microphone blocked - allow it in the browser's address bar, or type instead.",
      network: "Speech service unreachable - check the internet connection, or type instead.",
      "audio-capture": "No microphone found - type instead." }[e.error] || `Speech recognition error: ${e.error}`;
    $("micHint").textContent = msg;
    stopListening(false);
  };
  rec.onend = () => {
    // Chrome stops recognition after a pause; keep listening until we decide to stop
    if (stt.listening) {
      stt.carried = `${stt.carried} ${stt.final}`; stt.final = ""; stt.interim = "";
      try { rec.start(); } catch (_) { /* already restarting */ }
    }
  };
  stt.rec = rec;
  try { rec.start(); } catch (err) { console.warn(err); }
  $("micBtn").classList.add("on");
  $("micHint").textContent = ptt ? "Listening… release Space to send" : "Listening… pause to send, or tap to send now";
  setStatus("listening");
}

function stopListening(send) {
  if (!stt.listening) return;
  stt.listening = false;
  clearTimeout(stt.timer);
  const text = currentTranscript();
  try { stt.rec && stt.rec.stop(); } catch (_) { /* ignore */ }
  $("micBtn").classList.remove("on");
  $("micHint").innerHTML = "Tap to talk, or hold <kbd>Space</kbd>";
  $("caption").textContent = "";
  setStatus(app.busy ? "thinking" : "idle");
  if (send && text) sendMessage(text);
}

// ------------------------------------------------------------- agent stream
async function sendMessage(text) {
  text = text.trim();
  if (!text) return;
  ttsStop();
  addMessage("user", text);
  const bubble = addMessage("assistant", "", { typing: true });
  const ctx = { bubble, text: "", notes: null, tools: {}, error: false };
  app.busy = true;
  app.turnEnded = false;
  setLiveStage("thinking");
  setStatus("thinking");
  activityTurn(text);
  try {
    const resp = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: app.sessionId, text }),
    });
    if (!resp.ok || !resp.body) throw new Error(`server answered ${resp.status}`);
    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buf = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      let idx;
      while ((idx = buf.indexOf("\n\n")) >= 0) {
        const chunk = buf.slice(0, idx);
        buf = buf.slice(idx + 2);
        for (const line of chunk.split("\n")) {
          if (line.startsWith("data: ")) handleEvent(JSON.parse(line.slice(6)), ctx);
        }
      }
    }
  } catch (err) {
    showError(ctx, "I lost the connection to my server. Is it still running? Please try again.", String(err));
  } finally {
    app.busy = false;
    app.turnEnded = true;
    setLiveStage(null);
    ttsFlush();
    if (!ctx.text && !ctx.error) ctx.bubble.remove();
    if (tts.pending === 0) onSpeechIdle();
  }
}

function showError(ctx, message, detail) {
  ctx.error = true;
  const el = addMessage("error", message);
  if (detail) el.title = detail;
  ttsFeed(message + " ");
}

function handleEvent(ev, ctx) {
  switch (ev.type) {
    case "session":
      app.sessionId = ev.session_id;
      localStorage.setItem("gv_session", ev.session_id);
      break;
    case "text":
      ctx.text += ev.delta;
      ctx.bubble.querySelector(".body").textContent = ctx.text;
      $("messages").scrollTop = $("messages").scrollHeight;
      ttsFeed(ev.delta);
      break;
    case "note":
      addNote(ctx, ev.delta);
      break;
    case "tool_start":
      setLiveStage(stageForTool(ev.name));
      ctx.notes = null;
      ctx.tools[ev.id] = activityTool(ev.name);
      break;
    case "tool_call":
      setLiveStage(stageForTool(ev.name, ev.input));
      (ctx.tools[ev.id] || (ctx.tools[ev.id] = activityTool(ev.name))).querySelector(".input").textContent =
        JSON.stringify(ev.input, null, 2);
      break;
    case "tool_result": {
      const el = ctx.tools[ev.id] || (ctx.tools[ev.id] = activityTool(ev.name));
      el.classList.remove("running");
      if (!ev.ok) el.classList.add("failed");
      el.querySelector(".mark").textContent = ev.ok ? "✓" : "✗";
      el.querySelector(".summary").textContent = ev.summary || "";
      el.querySelector(".output").textContent = JSON.stringify(ev.result, null, 2);
      if (ev.name === "update_business_model" && ev.ok) markFresh(ev.result);
      if (ev.name === "rate_sustainability" && ev.ok) flashScorecard();
      break;
    }
    case "state":
      renderDashboard(ev.state);
      break;
    case "error":
      showError(ctx, ev.message, ev.detail);
      break;
    case "turn_end":
      setLiveStage(null);
      if (ctx.text && ev.sources) renderSources(ctx.bubble, ev.sources);
      if (ev.usage) $("usage").textContent = `${ev.seconds}s · ${ev.usage.api_calls} calls`;
      break;
  }
}

// ----------------------------------------------------------- activity feed
function activityTurn(text) {
  const el = document.createElement("div");
  el.className = "act turn";
  el.textContent = `▸ "${text.length > 60 ? text.slice(0, 57) + "…" : text}"`;
  $("activity").appendChild(el);
  $("activity").scrollTop = $("activity").scrollHeight;
}
function activityTool(name) {
  const el = document.createElement("div");
  el.className = "act running";
  el.innerHTML = `<div class="head"><span class="mark">⏳</span><span class="name">${esc(name)}</span></div>
    <div class="summary">working…</div>
    <details><summary>input / output</summary><pre class="input"></pre><pre class="output"></pre></details>`;
  $("activity").appendChild(el);
  $("activity").scrollTop = $("activity").scrollHeight;
  return el;
}
function addNote(ctx, delta) {
  if (!ctx.notes) {
    if (!delta.trim()) return;
    ctx.notes = document.createElement("div");
    ctx.notes.className = "act note";
    $("activity").appendChild(ctx.notes);
  }
  ctx.notes.textContent += delta;
  if (delta.endsWith("\n")) ctx.notes = null;
  $("activity").scrollTop = $("activity").scrollHeight;
}
function markFresh(result) {
  const tabs = ["money", "evidence", "changes"];
  if ((result.results?.impacts || []).length) tabs.push("nature");
  for (const t of tabs) {
    const b = document.querySelector(`.tabs button[data-tab="${t}"]`);
    if (b && !b.classList.contains("active")) b.classList.add("fresh");
  }
}

// --------------------------------------------------------------- dashboard
const CAT_ICON = { energy: "⚡", water: "💧", waste: "🗑️", carbon: "🏭", end_of_life: "♻️", materials: "🧱", other: "🌍" };
const CASES = ["pessimistic", "likely", "optimistic"];

function renderDashboard(d) {
  if (!d) return;
  app.dashboard = d;
  renderPlan(d.plan || []);
  renderProgress(d.progress);
  const m = d.model;
  const names = Object.keys(m.variants || {});
  if (names.length > app.variantCount) app.variant = names[names.length - 1]; // show a newly created variant
  app.variantCount = names.length;
  if (!app.variant || !m.variants[app.variant]) app.variant = names[0] || null;
  $("variantTabs").innerHTML = names.length > 1
    ? names.map((n) => `<button data-variant="${esc(n)}" class="${n === app.variant ? "active" : ""}">${esc(n)}</button>`).join("")
    : "";
  renderCanvas(m.profile || {});
  const v = app.variant ? m.variants[app.variant] : null;
  const cur = m.profile?.currency || "AED";
  renderRedFlags(v, d);
  renderKpis(v, m, cur);
  renderMoney(v, cur);
  renderNature(v, m);
  renderEvidence(v, d);
  renderChanges(m.history || []);
  SC.render($("scorecard"), m, app.variant);
  renderWhatIf(v, m);
  broadcast({ type: "dashboard", dashboard: { model: m } });
  broadcast({ type: "variant", variant: app.variant });
}

// ------------------------------------------------- scorecard + pop-out sync
const channel = "BroadcastChannel" in window ? new BroadcastChannel("greenventure") : null;
function broadcast(msg) { try { channel && channel.postMessage(msg); } catch (_) { /* ignore */ } }
if (channel) channel.onmessage = (e) => {
  if (e.data?.type === "hello" && app.dashboard) {
    broadcast({ type: "dashboard", dashboard: { model: app.dashboard.model } });
    broadcast({ type: "variant", variant: app.variant });
  }
};
function flashScorecard() {
  const el = document.querySelector(".panel.sustain");
  el.classList.remove("flash");
  void el.offsetWidth; // restart the animation
  el.classList.add("flash");
}

// -------------------------------------------------------- what-if sandbox
const wi = { key: "", overrides: {}, timer: null, seq: 0 };

function sliderRange(i) {
  let lo = Math.min(i.pessimistic, i.optimistic, i.likely), hi = Math.max(i.pessimistic, i.optimistic, i.likely);
  if (hi === lo) { lo = i.likely * 0.5; hi = i.likely * 1.5; if (lo > hi) [lo, hi] = [hi, lo]; }
  else { const pad = (hi - lo) * 0.5; lo -= pad; hi += pad; }
  if (Math.min(i.pessimistic, i.optimistic, i.likely) >= 0) lo = Math.max(0, lo);
  const step = (hi - lo) / 200;
  return { lo, hi, step };
}

function renderWhatIf(v, m) {
  const el = $("tab-whatif");
  const inputs = (v?.inputs || []).filter((i) => isNum(i.likely) && !(i.likely === 0 && i.pessimistic === 0 && i.optimistic === 0));
  if (!v?.results?.financials || !inputs.length) {
    wi.key = "";
    el.innerHTML = '<p class="empty-note">Once the model has numbers, drag any input here and watch profit, payback and impacts change instantly. Nothing is saved until you ask the advisor.</p>';
    return;
  }
  const key = `${app.sessionId}|${v.name}|${m.revision}`;
  if (key === wi.key) return; // keep slider positions while the model is unchanged
  wi.key = key;
  wi.overrides = {};
  const drivers = (v.results.top_drivers || []).map((d) => d.input);
  const ordered = [...inputs].sort((a, b) => {
    const da = drivers.indexOf(a.name), db = drivers.indexOf(b.name);
    return (da < 0 ? 99 : da) - (db < 0 ? 99 : db);
  });
  el.innerHTML = `<div class="wi-intro">A sandbox for the decision-maker: drag the levers to test ideas. Results are recalculated by the
      same engine; <b>the model is not changed</b> until you ask the advisor.</div>
    <div id="wiResults" class="wi-results"></div>
    ${ordered.map((i) => {
      const r = sliderRange(i);
      return `<div class="wi-row" data-name="${esc(i.name)}"><label for="wi-${esc(i.name)}">${esc(i.label)}${drivers.includes(i.name) ? '<span class="wi-driver">moves profit</span>' : ""}
          <span class="note">model: ${num(i.likely, 4)} ${esc(i.unit)}</span></label>
        <input type="range" id="wi-${esc(i.name)}" min="${r.lo}" max="${r.hi}" step="${r.step}" value="${i.likely}" data-likely="${i.likely}">
        <span class="wi-val">${num(i.likely, 4)} <span class="note">${esc(i.unit)}</span></span></div>`;
    }).join("")}
    <div class="wi-actions"><button id="wiReset" class="ghost small">Reset all</button>
      <button id="wiApply" class="ghost small" title="Ask the advisor to make these changes in the real model">Ask the advisor to apply these</button></div>`;
  el.querySelectorAll("input[type=range]").forEach((inp) => inp.addEventListener("input", () => {
    const row = inp.closest(".wi-row"), name = row.dataset.name, val = parseFloat(inp.value), base = parseFloat(inp.dataset.likely);
    const tol = (parseFloat(inp.step) || 0) / 2;
    if (Math.abs(val - base) <= tol) { delete wi.overrides[name]; row.classList.remove("changed"); inp.value = base; }
    else { wi.overrides[name] = val; row.classList.add("changed"); }
    row.querySelector(".wi-val").innerHTML = `${num(wi.overrides[name] ?? base, 4)} <span class="note">${esc(v.inputs.find((x) => x.name === name)?.unit || "")}</span>`;
    clearTimeout(wi.timer);
    wi.timer = setTimeout(() => runWhatIf(v, m), 90);
  }));
  $("wiReset").addEventListener("click", () => { wi.key = ""; renderWhatIf(v, m); });
  $("wiApply").addEventListener("click", () => {
    const changes = Object.entries(wi.overrides);
    if (!changes.length) return;
    const labels = Object.fromEntries(v.inputs.map((i) => [i.name, i]));
    sendMessage(`Please update the ${v.name} model: ` + changes.map(([k, x]) => `set ${labels[k].label} to ${num(x, 4)} ${labels[k].unit}`).join("; ") + ".");
  });
  showWhatIf(v, null);
}

async function runWhatIf(v, m) {
  const seq = ++wi.seq;
  if (!Object.keys(wi.overrides).length) { showWhatIf(v, null); return; }
  try {
    const r = await fetch("/api/whatif", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: app.sessionId, variant: v.name, overrides: wi.overrides }) });
    if (!r.ok) throw new Error(await r.text());
    const out = await r.json();
    if (seq === wi.seq) showWhatIf(v, out);
  } catch (err) {
    $("wiResults").innerHTML = `<div class="warn">What-if failed: ${esc(String(err).slice(0, 160))}</div>`;
  }
}

function showWhatIf(v, out) {
  const cur = app.dashboard?.model?.profile?.currency || "AED";
  const f0 = v.results.financials.likely, f = out ? out.financials : f0;
  const tile = (label, now, was, fmt, better) => {
    let delta = "";
    if (out && isNum(now) && isNum(was) && Math.abs(now - was) > 1e-9) {
      const good = better === "higher" ? now > was : now < was;
      delta = `<div class="delta ${good ? "up" : "down"}">${now > was ? "▲" : "▼"} from ${fmt(was)}</div>`;
    } else if (out && now !== was && !(isNum(now) && isNum(was))) {
      delta = `<div class="delta down">was ${fmt(was)}</div>`;
    }
    return `<div class="kpi"><div class="label">${esc(label)}</div><div class="value">${fmt(now)}</div>${delta}</div>`;
  };
  let html = tile("Profit per year", f.annual_profit, f0.annual_profit, (x) => compact(x, cur), "higher") +
    tile("Payback", f.payback_years, f0.payback_years, years, "lower") +
    tile("Investment", f.capex, f0.capex, (x) => compact(x, cur), "lower");
  const impacts0 = v.results.impacts || [];
  for (const i0 of impacts0.slice(0, 3)) {
    const i1 = out ? out.impacts.find((x) => x.id === i0.id) : i0;
    html += tile(`${i0.label} (${i0.unit})`, i1?.likely, i0.likely, (x) => num(x), "lower");
  }
  $("wiResults").innerHTML = html;
}

function renderPlan(plan) {
  const icons = { pending: "○", in_progress: "◐", done: "●", skipped: "–" };
  $("plan").innerHTML = plan.length
    ? plan.map((s) => `<li class="${esc(s.status)}"><span class="icon">${icons[s.status] || "○"}</span><span>${esc(s.title)}</span></li>`).join("")
    : '<li class="empty-note">The agent writes its plan here.</li>';
}

function renderCanvas(p) {
  const fields = [["idea", "Idea"], ["location", "Location"], ["customers", "Customers"],
    ["value_proposition", "Value proposition"], ["revenue_model", "How it makes money"]];
  const cells = fields.filter(([k]) => p[k]).map(([k, l]) => `<div class="cell"><b>${l}</b><span>${esc(p[k])}</span></div>`);
  $("canvas").className = cells.length ? "canvas" : "canvas empty-note";
  $("canvas").innerHTML = cells.length ? cells.join("") : "Tell the advisor your idea. The model builds here as it works.";
}

function kpiDelta(v, m, key, better) {
  if (!v || v.name === "baseline" || !m.variants.baseline?.results?.financials) return "";
  const b = m.variants.baseline.results.financials.likely[key], o = v.results?.financials?.likely?.[key];
  if (!isNum(b) || !isNum(o) || b === o) return "";
  const diff = o - b, good = better === "higher" ? diff > 0 : diff < 0;
  const txt = key === "payback_years" ? `${diff > 0 ? "+" : ""}${diff.toFixed(1)} yrs` : `${diff > 0 ? "+" : "−"}${compact(Math.abs(diff))}`;
  return `<div class="delta ${good ? "up" : "down"}">${txt} vs baseline</div>`;
}

function renderKpis(v, m, cur) {
  const f = v?.results?.financials;
  if (!f) { $("kpis").innerHTML = ""; return; }
  const carbon = (v.results.impacts || []).find((i) => i.category === "carbon");
  const tiles = [
    { label: "Profit per year", value: compact(f.likely.annual_profit, cur), range: `${compact(f.pessimistic.annual_profit)} to ${compact(f.optimistic.annual_profit)}`,
      cls: f.likely.annual_profit > 0 ? "good" : "bad", delta: kpiDelta(v, m, "annual_profit", "higher") },
    { label: "Payback", value: years(f.likely.payback_years), range: `${years(f.optimistic.payback_years)} to ${years(f.pessimistic.payback_years)}`,
      cls: f.likely.payback_years ? "" : "bad", delta: kpiDelta(v, m, "payback_years", "lower") },
    { label: "Investment", value: compact(f.likely.capex, cur), range: `${compact(f.optimistic.capex)} to ${compact(f.pessimistic.capex)}`,
      delta: kpiDelta(v, m, "capex", "lower") },
    { label: "Margin", value: isNum(f.likely.profit_margin_pct) ? `${num(f.likely.profit_margin_pct, 1)}%` : "–",
      range: `${num(f.pessimistic.profit_margin_pct, 1)}% to ${num(f.optimistic.profit_margin_pct, 1)}%` },
  ];
  if (carbon) tiles.push({ label: `${carbon.label} (${carbon.unit})`, value: num(carbon.likely), range: `${num(carbon.pessimistic)} to ${num(carbon.optimistic)}` });
  $("kpis").style.gridTemplateColumns = `repeat(${tiles.length}, 1fr)`;
  $("kpis").innerHTML = tiles.map((t) => `<div class="kpi ${t.cls || ""}"><div class="label">${esc(t.label)}</div>
    <div class="value">${t.value}</div><div class="range">${t.range}</div>${t.delta || ""}</div>`).join("");
}

function caseCells(obj, fmt) {
  return CASES.map((c) => `<td class="num ${c === "likely" ? "likely" : ""} ${isNum(obj[c]) && obj[c] < 0 ? "neg" : ""}">${fmt(obj[c])}</td>`).join("");
}

function renderMoney(v, cur) {
  const r = v?.results;
  if (!r?.financials) { $("tab-money").innerHTML = '<p class="empty-note">No numbers yet - the advisor asks a few questions first.</p>'; return; }
  const f = r.financials;
  const row = (label, key, fmt, cls = "") => `<tr class="${cls}"><td>${label}</td>${caseCells(Object.fromEntries(CASES.map((c) => [c, f[c][key]])), fmt)}</tr>`;
  let html = `<table><thead><tr><th></th><th class="num">Pessimistic</th><th class="num">Likely</th><th class="num">Optimistic</th></tr></thead><tbody>
    ${row("Up-front investment", "capex", (x) => money(x, cur))}
    ${row("Revenue per year", "annual_revenue", (x) => money(x, cur))}
    ${row("Running costs per year", "annual_opex", (x) => money(x, cur))}
    ${row("Profit per year", "annual_profit", (x) => money(x, cur), "total")}
    ${row("Margin", "profit_margin_pct", (x) => (isNum(x) ? num(x, 1) + "%" : "–"))}
    ${row("Payback", "payback_years", (x) => (isNum(x) ? `${x.toFixed(1)} yrs` : "none"))}
  </tbody></table>`;
  if ((r.lines || []).length) {
    const kindName = { capex: "Investment", revenue: "Revenue", opex: "Running cost", metric: "Driver" };
    html += `<div class="section-title">How the numbers are built</div><table><thead><tr><th>Line</th><th class="num">Likely</th></tr></thead><tbody>` +
      r.lines.map((l) => `<tr><td>${esc(l.label)} <span class="badge calc">${kindName[l.kind] || l.kind}</span>
        <div class="formula">${esc(l.formula)}</div></td><td class="num">${num(l.likely)} ${esc(l.unit || "")}</td></tr>`).join("") + "</tbody></table>";
  }
  if ((r.top_drivers || []).length) {
    html += `<div class="section-title">What moves profit most</div><table><tbody>` + r.top_drivers.map((d) =>
      `<tr><td>${esc(d.label)} <span class="formula">(${num(d.range[0])} to ${num(d.range[1])} ${esc(d.unit)})</span></td>
       <td class="num">${money(d.profit_at_pessimistic, cur)} to ${money(d.profit_at_optimistic, cur)}</td></tr>`).join("") + "</tbody></table>";
  }
  html += (r.warnings || []).map((w) => `<div class="warn">${esc(w)}</div>`).join("");
  if (r.formula_errors) html += Object.entries(r.formula_errors).map(([k, e]) => `<div class="warn">${esc(k)}: ${esc(e)}</div>`).join("");
  $("tab-money").innerHTML = html;
}

function renderNature(v, m) {
  const verdict = m.profile?.environmental_verdict;
  const impacts = v?.results?.impacts || [];
  let html = verdict ? `<div class="verdict"><b>Honest verdict:</b> ${esc(verdict)}</div>` : "";
  if (!impacts.length) {
    $("tab-nature").innerHTML = html + '<p class="empty-note">Energy, water, waste, carbon and end-of-life impacts appear here once modelled.</p>';
    return;
  }
  html += `<table><thead><tr><th>Impact per year</th><th class="num">Pessimistic</th><th class="num">Likely</th><th class="num">Optimistic</th><th>Unit</th></tr></thead><tbody>` +
    impacts.map((i) => `<tr><td><span class="cat">${CAT_ICON[i.category] || "🌍"}</span>${esc(i.label)}</td>${caseCells(i, (x) => num(x))}<td>${esc(i.unit)}</td></tr>`).join("") +
    "</tbody></table>";
  // baseline vs other variants
  const names = Object.keys(m.variants);
  const base = m.variants.baseline?.results?.impacts;
  if (base && names.length > 1) {
    const others = names.filter((n) => n !== "baseline");
    const ids = [...new Set([...base.map((i) => i.id), ...others.flatMap((n) => (m.variants[n].results?.impacts || []).map((i) => i.id))])];
    const find = (n, id) => (m.variants[n].results?.impacts || []).find((i) => i.id === id);
    html += `<div class="section-title">Baseline vs ${others.map(esc).join(", ")} (likely case)</div><table><thead><tr><th>Impact</th><th class="num">baseline</th>` +
      others.map((n) => `<th class="num">${esc(n)}</th><th class="num">change</th>`).join("") + "</tr></thead><tbody>" +
      ids.map((id) => {
        const b = find("baseline", id);
        const any = b || others.map((n) => find(n, id)).find(Boolean);
        return `<tr><td><span class="cat">${CAT_ICON[any.category] || "🌍"}</span>${esc(any.label)} <span class="formula">${esc(any.unit)}</span></td>
          <td class="num">${b ? num(b.likely) : "–"}</td>` + others.map((n) => {
            const o = find(n, id);
            const ch = b && o && isNum(b.likely) && isNum(o.likely) && b.likely !== 0 ? ((o.likely - b.likely) / Math.abs(b.likely)) * 100 : null;
            return `<td class="num">${o ? num(o.likely) : "–"}</td><td class="num ${isNum(ch) && ch > 0 ? "neg" : ""}">${isNum(ch) ? (ch > 0 ? "+" : "") + num(ch, 0) + "%" : ""}</td>`;
          }).join("") + "</tr>";
      }).join("") + "</tbody></table>";
  }
  $("tab-nature").innerHTML = html;
}

function sourceBadge(inp) {
  const kind = inp.source_kind;
  let label = { user: "Entrepreneur", calc: "Calculated", assumption: "Assumption - to confirm" }[kind];
  let link = "";
  if (kind === "fact") label = "Fact sheet " + inp.source.split(":")[1];
  if (kind === "web") {
    const url = inp.source.slice(4);
    try { label = new URL(url).hostname.replace(/^www\./, ""); } catch (_) { label = "web"; }
    link = url;
  }
  const badge = `<span class="badge ${kind}" title="${esc(inp.note || inp.source)}">${esc(label)}</span>`;
  return link ? `<a href="${esc(link)}" target="_blank" rel="noopener">${badge}</a>` : badge;
}

function renderEvidence(v, d) {
  let html = "";
  const unconfirmed = v?.results?.unconfirmed_assumptions || [];
  if (unconfirmed.length) html += `<div class="warn"><b>${unconfirmed.length} assumption${unconfirmed.length > 1 ? "s" : ""} to confirm:</b> ${unconfirmed.map((a) => esc(a.label)).join(", ")}</div>`;
  const inputs = v?.inputs || [];
  html += inputs.length
    ? `<table><thead><tr><th>Input</th><th class="num">Likely</th><th class="num">Range</th><th>Unit</th><th>Source</th></tr></thead><tbody>` +
      inputs.map((i) => `<tr><td>${esc(i.label)}${i.note ? `<div class="note">${esc(i.note)}</div>` : ""}</td><td class="num">${num(i.likely, 4)}</td>
        <td class="num">${i.pessimistic === i.optimistic ? "fixed" : `${num(i.pessimistic, 4)} to ${num(i.optimistic, 4)}`}</td>
        <td>${esc(i.unit)}</td><td>${sourceBadge(i)}</td></tr>`).join("") + "</tbody></table>"
    : '<p class="empty-note">Every number the advisor uses appears here with its source.</p>';
  if ((d.facts_used || []).length) {
    html += `<div class="section-title">Fact sheet entries used</div><table><tbody>` + d.facts_used.map((f) =>
      `<tr><td><span class="badge fact">${esc(f.id)}</span> ${esc(f.title)}</td><td>${f.url ? `<a href="${esc(f.url)}" target="_blank" rel="noopener">${esc(f.source || "link")}</a>` : esc(f.source)}</td></tr>`).join("") + "</tbody></table>";
  }
  if ((d.web_sources || []).length) {
    html += `<div class="section-title">Web pages retrieved</div><ul>` + d.web_sources.map((u) => `<li><a href="${esc(u)}" target="_blank" rel="noopener">${esc(u)}</a></li>`).join("") + "</ul>";
  }
  $("tab-evidence").innerHTML = html;
}

function renderChanges(history) {
  if (!history.length) { $("tab-changes").innerHTML = '<p class="empty-note">When something changes - budget, location, a new rule - the recalculation is logged here.</p>'; return; }
  const label = { capex: "Investment", annual_revenue: "Revenue/yr", annual_opex: "Costs/yr", annual_profit: "Profit/yr", payback_years: "Payback (yrs)" };
  $("tab-changes").innerHTML = history.slice().reverse().map((h) => `<div class="change">
    <div class="meta">Revision ${h.revision} · ${esc(h.variant)}${h.reason ? " · " + esc(h.reason) : ""}</div>
    ${h.metric_deltas.length ? "<ul>" + h.metric_deltas.map((dl) => `<li><b>${esc(label[dl.metric] || dl.metric)}</b>: ${num(dl.before)} → ${num(dl.after)} ${esc(dl.unit || "")}</li>`).join("") + "</ul>" : ""}
    <details><summary class="formula">${h.changes.length} model edits</summary><ul>${h.changes.map((c) => `<li class="formula">${esc(c)}</li>`).join("")}</ul></details>
  </div>`).join("");
}

// ----------------------------------------------------------- progress bar
// Stage status comes from the server (what is on the board); the live stage comes from the tool
// the agent is running right now, so judges always see what it is doing.
function stageForTool(name, input) {
  const greener = input && input.variant && String(input.variant).toLowerCase() !== "baseline";
  if (["lookup_facts", "web_search", "read_webpage"].includes(name)) return "research";
  if (name === "calculate") return "money";
  if (name === "update_business_model") return greener ? "greener" : "money";
  if (name === "rate_sustainability") return greener ? "greener" : "nature";
  return "thinking"; // update_plan, flag_risk: keep pulsing the current stage
}
function setLiveStage(stage) {
  app.liveStage = stage;
  renderProgress(app.dashboard?.progress);
}
function renderProgress(p) {
  const stages = p?.stages;
  if (!stages) return;
  const live = app.liveStage === "thinking" ? stages.find((s) => s.status === "current")?.key : app.liveStage;
  const mark = { done: "✓", skipped: "–", current: "", todo: "" };
  const word = { done: "done", skipped: "skipped", current: "next", todo: "to do" };
  $("progress").innerHTML = stages.map((s, i) => {
    const working = s.key === live;
    const tip = working ? "working on this now" : word[s.status];
    return `${i ? '<span class="arrow" aria-hidden="true">→</span>' : ""}<span class="stage ${s.status}${working ? " working" : ""}" title="${esc(s.label)}: ${tip}">` +
      `<span class="dot" aria-hidden="true">${mark[s.status] || i + 1}</span>${esc(s.label)}${working ? '<span class="sr"> (working on this now)</span>' : ""}</span>`;
  }).join("");
}

// -------------------------------------------------------------- red flags
function flagSource(f, d) {
  if (f.source_kind === "fact") {
    const ids = f.source.slice(5).split(/[\s,;+&]+/).filter(Boolean);
    return ids.map((id) => {
      const fact = (d.facts_used || []).find((x) => x.id === id.toUpperCase());
      const label = `Fact sheet ${esc(id.toUpperCase())}${fact ? " · " + esc(fact.title) : ""}`;
      return fact?.url ? `<a href="${esc(fact.url)}" target="_blank" rel="noopener">${label}</a>` : label;
    }).join(", ");
  }
  if (f.source_kind === "web") {
    const url = f.source.slice(4).trim();
    let host = url;
    try { host = new URL(url).hostname.replace(/^www\./, ""); } catch (_) { /* keep url */ }
    return `<a href="${esc(url)}" target="_blank" rel="noopener">${esc(host)}</a>`;
  }
  if (f.source_kind === "user") return "The entrepreneur";
  if (f.source_kind === "assumption") return "Assumption - to confirm";
  return esc(f.source);
}
function renderRedFlags(v, d) {
  const flags = v?.red_flags || [];
  const icon = { law: "⚖", safety: "⚠", money: "▼", nature: "🌿", other: "!" };
  $("redFlags").innerHTML = flags.map((f) => `<div class="red-flag ${esc(f.severity)}" role="alert">
      <span class="icon" aria-hidden="true">${icon[f.kind] || "!"}</span>
      <div class="text"><b>${esc(f.title)}</b> <span class="detail">${esc(f.detail)}</span>
        <div class="src">Source: ${flagSource(f, d)}</div></div>
    </div>`).join("");
}

// -------------------------------------------------------------- plan export
function scorecardMarkdown(v) {
  const card = v.sustainability;
  if (!card?.dimensions?.length) return "";
  let md = `### Sustainability scorecard: ${Math.round(card.overall)}/100 (${card.overall_label})\n\n| Dimension | Score | Status | Why | Fix |\n|---|---:|---|---|---|\n`;
  for (const r of card.dimensions) md += `| ${SC.dimName(r.dimension)} | ${Math.round(r.score)} | ${r.label} | ${r.rationale} | ${r.improvement || ""} |\n`;
  return md + "\n";
}

function planMarkdown() {
  const d = app.dashboard;
  if (!d) return "# GreenVenture plan\n\n(no model yet)\n";
  const m = d.model, p = m.profile || {}, cur = p.currency || "AED";
  let md = `# GreenVenture business plan\n\n`;
  for (const [k, l] of [["idea", "Idea"], ["location", "Location"], ["customers", "Customers"], ["value_proposition", "Value proposition"], ["revenue_model", "How it makes money"], ["environmental_verdict", "Environmental verdict"]]) {
    if (p[k]) md += `**${l}:** ${p[k]}\n\n`;
  }
  for (const [name, v] of Object.entries(m.variants)) {
    const f = v.results?.financials;
    md += `## Variant: ${name}\n\n${v.description ? v.description + "\n\n" : ""}`;
    if (f) {
      md += `| | Pessimistic | Likely | Optimistic |\n|---|---:|---:|---:|\n`;
      for (const [key, l] of [["capex", "Up-front investment"], ["annual_revenue", "Revenue / yr"], ["annual_opex", "Running costs / yr"], ["annual_profit", "Profit / yr"], ["payback_years", "Payback (yrs)"]]) {
        md += `| ${l} | ${CASES.map((c) => (key === "payback_years" ? (isNum(f[c][key]) ? f[c][key].toFixed(1) : "none") : money(f[c][key], cur))).join(" | ")} |\n`;
      }
      md += "\n";
    }
    if ((v.results?.impacts || []).length) {
      md += `| Impact / yr | Pessimistic | Likely | Optimistic | Unit |\n|---|---:|---:|---:|---|\n`;
      for (const i of v.results.impacts) md += `| ${i.label} | ${num(i.pessimistic)} | ${num(i.likely)} | ${num(i.optimistic)} | ${i.unit} |\n`;
      md += "\n";
    }
    if ((v.red_flags || []).length) {
      md += `### Red flags\n\n` + v.red_flags.map((f) => `- **${f.title}** (${f.severity}): ${f.detail} Source: ${f.source}`).join("\n") + "\n\n";
    }
    md += scorecardMarkdown(v);
    md += `### Inputs and sources\n\n| Input | Likely | Range | Unit | Source | Note |\n|---|---:|---|---|---|---|\n`;
    for (const i of v.inputs) md += `| ${i.label} | ${num(i.likely, 4)} | ${num(i.pessimistic, 4)} to ${num(i.optimistic, 4)} | ${i.unit} | ${i.source} | ${i.note || ""} |\n`;
    md += "\n";
  }
  if ((d.facts_used || []).length) {
    md += `## Fact sheet entries used\n\n` + d.facts_used.map((f) => `- ${f.id}: ${f.title} (${f.source}${f.url ? ", " + f.url : ""})`).join("\n") + "\n\n";
  }
  if ((d.web_sources || []).length) md += `## Web sources\n\n` + d.web_sources.map((u) => `- ${u}`).join("\n") + "\n\n";
  if ((m.history || []).length) {
    md += `## Change log\n\n` + m.history.map((h) => `- r${h.revision} (${h.variant})${h.reason ? " - " + h.reason : ""}: ` +
      h.metric_deltas.map((x) => `${x.metric} ${num(x.before)} -> ${num(x.after)}`).join("; ")).join("\n") + "\n";
  }
  return md;
}

// ------------------------------------------------------------------- wiring
function wire() {
  $("micBtn").addEventListener("click", () => (stt.listening ? stopListening(true) : startListening(false)));
  $("stopBtn").addEventListener("click", () => { ttsStop(); onSpeechIdle(); });
  $("textForm").addEventListener("submit", (e) => {
    e.preventDefault();
    const t = $("textInput").value;
    $("textInput").value = "";
    if (stt.listening) stopListening(false);
    sendMessage(t);
  });
  const typing = (el) => ["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName);
  document.addEventListener("keydown", (e) => {
    if (e.code === "Space" && !e.repeat && !typing(e.target) && $("startOverlay").classList.contains("hidden")) {
      e.preventDefault();
      if (!stt.listening) startListening(true);
    }
  });
  document.addEventListener("keyup", (e) => {
    if (e.code === "Space" && !typing(e.target) && stt.listening && stt.ptt) { e.preventDefault(); stopListening(true); }
  });
  $("tabs").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-tab]");
    if (!b) return;
    document.querySelectorAll(".tabs button").forEach((x) => x.classList.toggle("active", x === b));
    b.classList.remove("fresh");
    document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.id === `tab-${b.dataset.tab}`));
  });
  $("variantTabs").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-variant]");
    if (!b) return;
    app.variant = b.dataset.variant;
    renderDashboard(app.dashboard);
  });
  $("voiceSelect").addEventListener("change", (e) => localStorage.setItem("gv_voice", e.target.value));
  $("sttLang").value = localStorage.getItem("gv_lang") || "en-US";
  $("sttLang").addEventListener("change", (e) => localStorage.setItem("gv_lang", e.target.value));
  $("handsFree").checked = localStorage.getItem("gv_handsfree") === "1";
  $("handsFree").addEventListener("change", (e) => localStorage.setItem("gv_handsfree", e.target.checked ? "1" : "0"));
  $("downloadBtn").addEventListener("click", () => {
    const blob = new Blob([planMarkdown()], { type: "text/markdown" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "GreenVenture_plan.md";
    a.click();
  });
  $("resetBtn").addEventListener("click", async () => {
    ttsStop();
    if (stt.listening) stopListening(false);
    const d = await (await fetch("/api/reset", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ session_id: app.sessionId }) })).json();
    app.sessionId = d.session_id;
    localStorage.setItem("gv_session", d.session_id);
    Object.assign(app, { variant: null, variantCount: 0 });
    $("messages").innerHTML = "";
    $("activity").innerHTML = "";
    renderDashboard(d);
    addMessage("assistant", GREETING);
    speak(GREETING);
  });
  const themeLabel = () => { $("themeBtn").textContent = SC.isDark() ? "◑ Light" : "◐ Dark"; };
  themeLabel();
  $("themeBtn").addEventListener("click", () => { SC.toggleTheme(); themeLabel(); });
  window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", themeLabel);
  window.addEventListener("storage", (e) => { if (e.key === "gv_theme") themeLabel(); });
  $("popoutBtn").addEventListener("click", () => {
    const w = window.open("/static/scorecard.html", "gvScorecard", "width=820,height=920");
    if (!w) alert("The browser blocked the pop-out window - allow pop-ups for this site.");
  });
  const loadDemo = async () => {
    ttsStop();
    if (stt.listening) stopListening(false);
    const r = await fetch("/api/demo", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ session_id: app.sessionId }) });
    if (!r.ok) { addMessage("error", "Could not load the demo."); return; }
    const d = await r.json();
    app.sessionId = d.session_id;
    localStorage.setItem("gv_session", d.session_id);
    Object.assign(app, { variant: "baseline", variantCount: Object.keys(d.model.variants).length });
    $("messages").innerHTML = "";
    $("activity").innerHTML = "";
    $("startOverlay").classList.add("hidden");
    for (const t of d.transcript || []) addMessage(t.role, t.text, { sources: t.sources });
    renderDashboard(d);
    flashScorecard();
  };
  $("demoBtn").addEventListener("click", loadDemo);
  $("overlayDemoBtn").addEventListener("click", loadDemo);
  $("startBtn").addEventListener("click", () => {
    $("startOverlay").classList.add("hidden");
    if (!$("messages").querySelector(".msg.user, .msg.assistant")) { addMessage("assistant", GREETING); speak(GREETING); }
  });
  if ("speechSynthesis" in window) {
    loadVoices();
    speechSynthesis.onvoiceschanged = loadVoices;
  }
  if (!SR) $("browserNote").textContent = "This browser has no speech recognition: use Chrome or Edge for voice, or type.";
}

async function restore() {
  try {
    const h = await (await fetch("/api/health")).json();
    if (!h.credentials_found) addMessage("error", `No API key found on the server. Put ${h.key_name || "GEMINI_API_KEY"}=... in the .env file (see README), then restart. Meanwhile, press Demo to explore a sample business.`);
  } catch (_) { /* server down: the first message will say so */ }
  if (!app.sessionId) return;
  const resp = await fetch(`/api/state?session_id=${encodeURIComponent(app.sessionId)}`);
  if (!resp.ok) { app.sessionId = null; localStorage.removeItem("gv_session"); return; }
  const d = await resp.json();
  for (const t of d.transcript || []) addMessage(t.role, t.text, { sources: t.sources });
  renderDashboard(d);
  if ((d.transcript || []).length) $("startOverlay").classList.add("hidden");
}

wire();
restore();
