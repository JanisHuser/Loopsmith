// Debug page: hardware load, token cost and the live model calls of every worker.
// Uses helpers from app.js ($, $$, esc, api, toast, guard, state, num, ktok, ago).
const dbg = { timers: [], hist: {}, sel: null, selSince: 0, names: {} };
const HIST = 60;  // samples kept for the sparklines

const bytes = (n) => n == null ? "–" : n >= 2 ** 30 ? `${(n / 2 ** 30).toFixed(1)} GB` : `${(n / 2 ** 20).toFixed(0)} MB`;
const pct = (v) => v == null ? "–" : `${Math.round(v)}%`;
const secs = (s) => s < 60 ? `${s.toFixed(1)}s` : `${Math.floor(s / 60)}m ${Math.round(s % 60)}s`;

function push(key, v) {
  const h = dbg.hist[key] || (dbg.hist[key] = []);
  h.push(v ?? 0); if (h.length > HIST) h.shift();
  return h;
}
function spark(vals, max = 100) {
  if (!vals || vals.length < 2) return "";
  const w = 120, h = 26, step = w / (HIST - 1), off = w - (vals.length - 1) * step;
  const pts = vals.map((v, i) => `${(off + i * step).toFixed(1)},${(h - Math.min(v, max) / max * (h - 2) - 1).toFixed(1)}`).join(" ");
  return `<svg class="spark" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" aria-hidden="true"><polyline points="${pts}"/></svg>`;
}
function meter(label, value, max, text, key) {
  const p = max ? Math.min(100, value / max * 100) : 0;
  const cls = p > 90 ? "bad" : p > 70 ? "warn" : "";
  return `<div class="dbg-meter"><div class="dbg-meter-head"><span>${esc(label)}</span><b>${esc(text)}</b></div>
    <div class="dbg-bar ${cls}"><i style="width:${p.toFixed(1)}%"></i></div>${key ? spark(push(key, p)) : ""}</div>`;
}
const hwCard = (title, sub, body) => `<section class="surface dbg-card"><div class="dbg-card-head"><h4>${esc(title)}</h4>
  <span class="muted small">${sub}</span></div>${body}</section>`;

// --------------------------------------------------------------- hardware
async function loadResources() {
  const r = await api("/api/debug/resources");
  const cards = [];
  const l = r.local;
  let body = "";
  if (l.cpu != null) body += meter("CPU", l.cpu, 100, pct(l.cpu), "cpu");
  if (l.memory) body += meter("Memory", l.memory.used, l.memory.total, `${bytes(l.memory.used)} / ${bytes(l.memory.total)}`, "mem");
  body += meter("Disk (data)", l.disk.used, l.disk.total, `${bytes(l.disk.free)} free`);
  if (l.per_cpu) body += `<div class="dbg-cores" title="Load per core">${l.per_cpu.map((c) => `<i style="--p:${c}%" title="${Math.round(c)}%"></i>`).join("")}</div>`;
  const facts = [`${l.cores} cores`, l.load ? `load ${l.load.join(" · ")}` : "",
    l.process ? `Loopsmith ${bytes(l.process.rss)} · ${l.process.threads} threads · ${pct(l.process.cpu)} CPU` : ""].filter(Boolean);
  body += `<div class="muted small">${esc(facts.join(" · "))}${l.note ? ` · ${esc(l.note)}` : ""}</div>`;
  cards.push(hwCard("Loopsmith server", "this machine", body));

  const mh = r.model_host;
  if (mh) {
    if (mh.error) cards.push(hwCard("Model host", esc(mh.url), `<div class="dbg-error small">${esc(mh.error)}</div>`));
    else {
      (mh.gpus || []).forEach((g, i) => {
        let b = "";
        if (g.util != null) b += meter("GPU load", g.util, 100, pct(g.util), `gpu${i}`);
        b += meter("VRAM", g.vram_used, g.vram_total, `${bytes(g.vram_used)} / ${bytes(g.vram_total)}`, `vram${i}`);
        if (g.power != null && g.power_limit) b += meter("Power", g.power, g.power_limit, `${Math.round(g.power)} W / ${Math.round(g.power_limit)} W`, `pw${i}`);
        if (g.temp != null) b += `<div class="muted small">${Math.round(g.temp)} °C</div>`;
        cards.push(hwCard(g.name, `GPU ${i} · model host`, b));
      });
      let b = "";
      if (mh.ram?.total) b += mh.ram.available != null
        ? meter("RAM", mh.ram.total - mh.ram.available, mh.ram.total, `${bytes(mh.ram.total - mh.ram.available)} / ${bytes(mh.ram.total)}`, "hostram")
        : `<div class="small">RAM ${bytes(mh.ram.total)}</div>`;
      if (mh.cpu?.load1 != null) b += meter("CPU load (1 min)", mh.cpu.load1, mh.cpu.cores, `${mh.cpu.load1} on ${mh.cpu.cores} cores`, "hostcpu");
      const sv = mh.server || {};
      b += `<div class="small">llama-server <span class="badge ${sv.state === "ready" ? "pass" : ""}">${esc(sv.state || "?")}</span>
        <span class="mono">${esc(sv.model || "")}</span></div>`;
      if (!(mh.gpus || []).length) b += `<div class="muted small">No NVIDIA GPU reported.</div>`;
      cards.push(hwCard("Model host", esc(mh.url), b));
    }
  }
  const ol = r.ollama;
  if (ol) {
    const b = ol.error ? `<div class="dbg-error small">${esc(ol.error)}</div>` : !ol.loaded.length ? `<div class="muted small">No model loaded.</div>`
      : ol.loaded.map((m) => meter(m.name, m.vram, m.size, `${bytes(m.vram)} of ${bytes(m.size)} in VRAM`)).join("");
    cards.push(hwCard("Ollama", esc(ol.url), b));
  }
  if (r.sandboxes) {
    const b = !r.sandboxes.length ? `<div class="muted small">No sandbox running.</div>` : r.sandboxes.map((s) => s.error
      ? `<div class="dbg-error small">${esc(s.name)}: ${esc(s.error)}</div>`
      : `<div class="dbg-sbx"><b class="small">${esc(dbg.names[s.pid] || s.pid)}</b>
          ${meter("CPU", s.cpu || 0, 100 * Math.max(1, Math.ceil((s.cpu || 0) / 100)), pct(s.cpu), `sbx-cpu-${s.pid}`)}
          ${meter("Memory", s.memory, s.memory_limit, `${bytes(s.memory)} / ${bytes(s.memory_limit)}`)}</div>`).join("");
    cards.push(hwCard("Sandboxes", "docker", b));
  }
  $("#dbg-hw").innerHTML = cards.join("");
  $("#dbg-res-at").textContent = `updated ${new Date(r.t * 1000).toLocaleTimeString()}`;
  const e = r.endpoint;
  $("#dbg-endpoint").innerHTML = `Model <b class="mono">${esc(e.model)}</b> at <span class="mono">${esc(e.base_url)}</span>
    <span class="badge ${e.remote ? "building" : "pass"}">${e.remote ? "remote API" : "local"}</span>`;
}

// --------------------------------------------------------------- cost
const money = (v, cur) => `${cur} ${!v ? "0.00" : v < 1 ? v.toFixed(4) : v.toFixed(2)}`;
async function loadCost() {
  const c = await api("/api/debug/cost");
  Object.assign(dbg.names, c.names);
  const cur = c.currency, pr = c.pricing;
  $("#dbg-pricing").textContent = `${cur} ${pr.input_per_m} in / ${pr.output_per_m} out per 1M tokens · ${pr.gpu_watts} W · ${cur} ${pr.kwh_price}/kWh`;
  $("#dbg-cost-note").innerHTML = c.endpoint.remote && !c.endpoint.priced
    ? `<div class="card dbg-warn small">The model runs on a remote API, but no token prices are set, so API cost shows 0.
       Set them under <a href="#" data-goto="settings">Settings → Cost</a>.</div>` : "";
  const W = { hour: "Last hour", day: "Last 24 hours", all: "All time" };
  $("#dbg-cost").innerHTML = Object.entries(W).map(([k, label]) => {
    const w = c.windows[k];
    return `<div class="stat"><div class="v">${money(w.cost.total, cur)}</div><div class="l">${label}</div>
      <div class="small muted">${ktok(w.prompt)} in · ${ktok(w.completion)} out · ${num(w.calls)} calls<br>
      API ${money(w.cost.api, cur)} · energy ${money(w.cost.energy, cur)}</div></div>`;
  }).join("");
  const table = (title, rows, label) => `<h4 class="dbg-table-title">${title}</h4>` + (!rows.length ? `<p class="muted small">No model calls yet.</p>`
    : `<table><tr><th>${label}</th><th class="num">Calls</th><th class="num">In</th><th class="num">Out</th><th class="num">Cost</th></tr>${rows
      .sort((a, b) => b[1].cost.total - a[1].cost.total || b[1].prompt - a[1].prompt)
      .map(([k, a]) => `<tr><td class="mono small">${esc(k)}</td><td class="num">${num(a.calls)}</td><td class="num">${ktok(a.prompt)}</td>
        <td class="num">${ktok(a.completion)}</td><td class="num">${money(a.cost.total, cur)}</td></tr>`).join("")}</table>`);
  $("#dbg-cost-model").innerHTML = table("By model", Object.entries(c.by_model), "Model");
  $("#dbg-cost-project").innerHTML = table("By project", Object.entries(c.by_project).map(([k, a]) => [c.names[k] || k, a]), "Project");
}

// --------------------------------------------------------------- workers + live calls
const who = (x) => `${esc(dbg.names[x.pid] || x.pid || "—")} · <b>${esc(x.role || "call")}</b>${x.iteration != null ? ` · it. ${x.iteration}` : ""}`;
function callStats(x) {
  const parts = [x.active ? (x.out_tokens ? `streaming ${secs(x.elapsed_s)}` : `waiting ${secs(x.elapsed_s)}`) : secs(x.elapsed_s),
    `${num(x.messages)} msgs`, x.prompt ? `${ktok(x.prompt)} in` : "", `${ktok(x.out_tokens)} out`, x.tok_per_s ? `${x.tok_per_s} tok/s` : ""];
  return parts.filter(Boolean).join(" · ");
}
// The model servers (LLM_WORKERS): calls in flight per server, its slots, and whether it is skipped as unreachable.
function serversHtml(s) {
  if (!s || (s.workers.length < 2 && !s.error)) return "";
  const row = (w) => `<li><span class="badge ${w.down ? "error" : w.busy ? "building" : ""}">${w.down ? "unreachable" : `${w.busy}/${w.slots || "∞"}`}</span>
    <span class="mono small">${esc(w.url)}</span>${w.model ? ` · ${esc(w.model)}` : ""} · <span class="muted">${w.roles.length ? esc(w.roles.join(", ")) : "all roles"}</span></li>`;
  return `<div class="dbg-queue-head">Model servers</div>`
    + (s.error ? `<p class="small" style="color:var(--bad)">More model servers: ${esc(s.error)}</p>` : "")
    + `<ol class="dbg-queue">${s.workers.map(row).join("")}</ol>`;
}
// The work queue: chat turns and loop tasks; chats are picked first, one worker always stays free for them.
function queueHtml(q) {
  if (!q) return "";
  return queueItemsHtml(q) + serversHtml(q.servers);
}
function queueItemsHtml(q) {
  const waiting = q.items.filter((x) => x.state === "queued");
  const head = `<div class="dbg-queue-head">Queue · ${q.workers} worker${q.workers === 1 ? "" : "s"} · ${q.items.length - waiting.length} running · ${waiting.length} waiting`
    + (q.model.chats_waiting ? ` · ${q.model.chats_waiting} chat call${q.model.chats_waiting === 1 ? "" : "s"} first in line for the model` : "") + `</div>`;
  if (!q.items.length) return head;
  return head + `<ol class="dbg-queue">${q.items.map((x) => `<li><span class="badge ${x.state === "running" ? "building" : ""}">${x.kind}</span>
    ${esc(dbg.names[x.pid] || x.pid)} · ${esc(x.label)} · <span class="muted">${x.state === "running" ? "running" : x.waits_for ? `waits for ${esc(x.waits_for)}` : "queued"}</span></li>`).join("")}</ol>`;
}
async function loadLive() {
  const pid = $("#dbg-pid").value;
  const l = await api(`/api/debug/live${pid ? `?pid=${encodeURIComponent(pid)}` : ""}`);
  Object.assign(dbg.names, l.names);
  const sel = $("#dbg-pid");
  const opts = Object.entries(l.names);
  if (sel.options.length - 1 !== opts.length) {
    sel.innerHTML = `<option value="">All projects</option>` + opts.map(([id, n]) => `<option value="${esc(id)}">${esc(n)}</option>`).join("");
    sel.value = pid;
  }
  $("#dbg-workers").innerHTML = (l.loops.length ? l.loops.map((x) => `<span class="badge building">loop</span> ${esc(x.name)} · ${esc(x.status)}${x.iteration ? ` · iteration ${x.iteration}` : ""}`).join(" &nbsp; ")
    : "No loop running.") + (l.chats ? ` &nbsp; <span class="badge">${l.chats} chat${l.chats > 1 ? "s" : ""} answering</span>` : "")
    + queueHtml(l.queue);
  // Active calls: one card each, its output streaming in.
  const box = $("#dbg-active");
  const ids = new Set(l.active.map((x) => String(x.id)));
  $$(".dbg-call", box).forEach((el) => { if (!ids.has(el.dataset.id)) el.remove(); });
  if (!l.active.length && !$(".dbg-call", box)) box.innerHTML = `<div class="muted small dbg-idle">No model call in flight.</div>`;
  else $(".dbg-idle", box)?.remove();
  l.active.forEach((x) => {
    let el = $(`.dbg-call[data-id="${x.id}"]`, box);
    if (!el) {
      el = document.createElement("article");
      el.className = "surface dbg-call"; el.dataset.id = x.id;
      el.innerHTML = `<div class="dbg-call-head"><span class="dbg-dot"></span><span class="grow small"></span><span class="mono small muted"></span>
        <button class="btn small">Inspect</button></div><div class="dbg-call-in small muted"></div><pre class="code dbg-out"></pre>`;
      $("button", el).onclick = () => selectCall(x.id);
      box.appendChild(el);
    }
    $(".dbg-call-head .grow", el).innerHTML = `${who(x)} — ${esc(callStats(x))}${x.note ? ` <span class="badge fail">${esc(x.note)}</span>` : ""}`;
    $(".dbg-call-head .mono", el).textContent = x.model;
    $(".dbg-call-in", el).textContent = x.input_preview ? `↳ ${x.input_preview.replace(/\s+/g, " ").slice(-160)}` : "";
    const out = $(".dbg-out", el);
    const stick = out.scrollHeight - out.scrollTop - out.clientHeight < 30;
    out.textContent = (x.output_preview || "") + (x.tool_names.length ? `\n→ ${x.tool_names.join(", ")}(…)` : "") || "…waiting for the first token";
    if (stick) out.scrollTop = out.scrollHeight;
  });
  $("#dbg-recent").innerHTML = `<h4 class="dbg-table-title">Recent calls</h4>` + (!l.recent.length ? `<p class="muted small">No finished calls since the server started.</p>`
    : `<table class="dbg-recent"><tr><th>When</th><th>Worker</th><th class="opt">Model</th><th class="num">Time</th><th class="num opt">In</th><th class="num opt">Out</th><th class="num opt">tok/s</th><th>Result</th></tr>${l.recent.map((x) => `
      <tr data-call="${x.id}" class="${dbg.sel === x.id ? "sel" : ""}"><td class="small">${ago(x.ended)}</td><td class="small">${who(x)}</td><td class="mono small opt">${esc(x.model)}</td>
      <td class="num">${secs(x.elapsed_s)}</td><td class="num opt">${ktok(x.prompt)}</td><td class="num opt">${ktok(x.completion || x.out_tokens)}</td>
      <td class="num opt">${x.tok_per_s || "–"}</td><td class="small dbg-result">${x.error ? `<span class="badge fail" title="${esc(x.error)}">error</span>`
        : x.tool_names.length ? `<span class="mono">${esc(x.tool_names.join(", "))}</span>` : esc(x.output_preview.replace(/\s+/g, " ").slice(0, 60))}</td></tr>`).join("")}</table>`);
  $$("#dbg-recent [data-call]").forEach((tr) => tr.onclick = () => selectCall(+tr.dataset.call));
  if (dbg.sel != null && !dbg.selDone) await loadDetail();  // a finished call no longer changes
}

function selectCall(id) {
  $$("#dbg-recent tr.sel").forEach((tr) => tr.classList.remove("sel"));
  if (dbg.sel === id) { dbg.sel = null; $("#dbg-detail").hidden = true; return; }
  dbg.sel = id; dbg.selSince = 0; dbg.selDone = false;
  $(`#dbg-recent [data-call="${id}"]`)?.classList.add("sel");
  const el = $("#dbg-detail");
  el.hidden = false;
  el.innerHTML = `<div class="dbg-detail-head"><div class="grow"><div class="small dbg-d-who"></div><div class="muted small dbg-d-stats"></div></div>
      <button class="btn small" title="Close">✕</button></div><div class="dbg-d-err"></div>
    <h4 class="dbg-table-title">Input · <span class="dbg-d-count">…</span></h4><div class="dbg-msgs"></div>
    <h4 class="dbg-table-title">Output <span class="dbg-d-state"></span></h4><pre class="code dbg-detail-out"></pre>`;
  $(".dbg-detail-head button", el).onclick = () => selectCall(id);
  el.scrollIntoView({ block: "nearest", behavior: "smooth" });
  loadDetail().catch((e) => toast(e.message, true));
}

function msgText(m) {
  let t = typeof m.content === "string" ? m.content : JSON.stringify(m.content, null, 2);
  (m.tool_calls || []).forEach((c) => { t += `${t ? "\n" : ""}→ ${c.function?.name}(${c.function?.arguments || ""})`; });
  return t || "";
}
function msgHtml(m, open) {
  const t = msgText(m);
  return `<details class="dbg-msg ${esc(m.role)}" ${open ? "open" : ""}><summary><b>${esc(m.role)}</b>
    <span class="muted small">${num(t.length)} chars</span> <span class="small dbg-msg-peek">${esc(t.replace(/\s+/g, " ").slice(0, 110))}</span></summary>
    <pre class="code">${esc(t)}</pre></details>`;
}
async function loadDetail() {
  const id = dbg.sel;
  let d;
  try { d = await api(`/api/debug/calls/${id}?since=${dbg.selSince}`); } catch (e) {
    if (id === dbg.sel) $("#dbg-detail").innerHTML = `<div class="muted small pad">That call is no longer kept.</div>`;
    dbg.sel = null; return;
  }
  if (id !== dbg.sel) return;
  const el = $("#dbg-detail");
  if (d.input.length) {  // input only grows while a call is selected: append, keep what the user opened
    const first = !dbg.selSince;
    $(".dbg-msgs", el).insertAdjacentHTML("beforeend", d.input.map((m, i) => msgHtml(m, first && i === d.input.length - 1)).join(""));
    dbg.selSince = d.messages_total;
  }
  $(".dbg-d-who", el).innerHTML = who(d);
  $(".dbg-d-stats", el).textContent = `${d.model} · ${callStats(d)}`;
  $(".dbg-d-count", el).textContent = `${d.messages_total} messages`;
  const problem = d.error || d.note;
  $(".dbg-d-err", el).innerHTML = problem ? `<div class="dbg-error small">${esc(problem)}</div>` : "";
  $(".dbg-d-state", el).innerHTML = d.active ? `<span class="badge building">streaming</span>` : "";
  const o = $(".dbg-detail-out", el);
  const stick = o.scrollHeight - o.scrollTop - o.clientHeight < 30;
  const text = (d.output || "") + d.tool_calls.map((c) => `\n→ ${c.name}(${c.arguments})`).join("");
  o.textContent = text || (d.active ? "…waiting for the first token" : "(no text)");
  if (stick) o.scrollTop = o.scrollHeight;
  dbg.selDone = !d.active;
}

// --------------------------------------------------------------- polling
function every(ms, fn) {
  const run = () => { if (state.page !== "debug") return stopDebug(); if (!$("#dbg-pause").checked) fn().catch(() => {}); };
  run(); dbg.timers.push(setInterval(run, ms));
}
function stopDebug() { dbg.timers.forEach(clearInterval); dbg.timers = []; }
function loadDebugPage() {
  stopDebug();
  every(1000, loadLive);
  every(3000, loadResources);
  every(10000, loadCost);
}
window.loadDebugPage = loadDebugPage;
$("#dbg-pid").onchange = () => loadLive();
$("#dbg-clear").onclick = guard(async () => { await api("/api/debug/clear", { method: "POST" }); dbg.sel = null; $("#dbg-detail").hidden = true; loadLive(); });
