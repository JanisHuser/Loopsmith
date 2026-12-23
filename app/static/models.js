// Models + Settings pages. Uses helpers from app.js ($, $$, esc, api, toast, guard, state).
const gb = (n) => n == null ? "?" : n >= 2 ** 30 ? `${(n / 2 ** 30).toFixed(1)} GB` : `${(n / 2 ** 20).toFixed(0)} MB`;
const FIT = { gpu: "fits in VRAM", offload: "GPU + RAM offload", too_large: "too large" };
const fitBadge = (f) => f ? `<span class="badge ${f}" title="${f === "offload" ? "Runs split across GPU and system RAM: slower, fine for MoE models" : ""}">${FIT[f]}</span>` : "";
const RECOMMENDED = [
  { repo: "unsloth/Qwen3-Coder-30B-A3B-Instruct-GGUF", note: "best start · MoE" },
  { repo: "unsloth/gpt-oss-20b-GGUF", note: "fast" },
  { repo: "unsloth/Devstral-Small-2507-GGUF", note: "agentic · dense 24B" },
  { repo: "unsloth/Qwen3-Coder-Next-GGUF", note: "stronger · needs RAM" },
  { repo: "unsloth/Qwen2.5-Coder-14B-Instruct-GGUF", note: "fits in VRAM" },
];
const ms = { tab: "host", host: null, runModel: null, timer: null, repo: null };

// A role: what it needs from its model, and the agents that use it.
const ROLE_INFO = { MODEL_REQUIREMENTS: ["the requirements chat", ["requirements"]], MODEL_PLANNING: ["few calls, use the strongest", ["architect", "designer"]],
  MODEL_BUILDER: ["most tokens, fast and good at code", ["builder", "devops"]], MODEL_LEAF: ["one function body per call: small and fast", ["builder"]], MODEL_TESTS: ["strong and thorough", ["verifier"]],
  MODEL_REVIEW: ["ideally different from the builder", ["reviewer", "qa"]], MODEL_ASK: ["anything fast", ["analyst"]] };
const hostOf = (url) => { try { return new URL(url).host; } catch { return url; } };
// The servers that take a role (key MODEL_BUILDER -> group "builder"); a server without roles takes every one.
function serversFor(servers, key) {
  const group = key.replace(/^MODEL_/, "").toLowerCase();
  return servers.filter((w, i) => !i || !w.roles.length || w.roles.includes(group));
}
async function loadRoleModels() {
  const [r, h, oll, q] = await Promise.all([api("/api/models/roles"), api("/api/health").catch(() => null),
    api("/api/ollama").catch(() => null), api("/api/queue").catch(() => null)]);
  const servers = q?.servers?.workers || [];
  const names = new Set([...(h?.llm?.available || []), ...((oll?.models || []).map((m) => m.name))]);
  r.roles.forEach((x) => x.model && names.add(x.model));
  const opts = [...names].sort();
  $("#m-current").innerHTML = `Default: <span class="mono">${esc(r.default)}</span>. A change applies to the next model call.`;
  const effective = (key) => r.roles.find((x) => x.key === key)?.effective;
  if (effective("MODEL_REVIEW") === effective("MODEL_BUILDER")) ROLE_INFO.MODEL_REVIEW[0] = "same model as the builder: another one finds more";
  else ROLE_INFO.MODEL_REVIEW[0] = "different from the builder, as it should be";
  $("#role-models").innerHTML = `<div><div class="role-row head"><span>Role</span><span>Agents</span><span>Model</span><span>Runs on</span></div>${r.roles.map((x) => {
    const [hint, agents] = ROLE_INFO[x.key] || ["", []], on = serversFor(servers, x.key);
    return `<div class="role-row"><span class="role-name"><b>${esc(x.label)}</b><small>${esc(hint)}</small></span>
      <span class="role-agents">${agents.map((a) => `<span class="ag ag-${agentKey(a)}"><i class="sq ag-${agentKey(a)}"></i>${esc(agentLabel(a))}</span>`).join("")}</span>
      <select data-role="${esc(x.key)}" data-label="${esc(x.label)}" aria-label="Model for ${esc(x.label)}"><option value="">Default · ${esc(r.default)}</option>
        ${opts.map((n) => `<option ${n === x.model ? "selected" : ""}>${esc(n)}</option>`).join("")}</select>
      <span class="role-on">${on.map((w) => `<span title="${esc(w.url)}">${esc(hostOf(w.url))}</span>`).join("") || "no server"}</span></div>`;
  }).join("")}</div>`;
  $$("#role-models [data-role]").forEach((sel) => sel.onchange = guard(async () => {
    sel.disabled = true;
    try {
      const res = await api("/api/models/roles", { method: "PUT", body: { role: sel.dataset.role, model: sel.value } });
      toast(`${sel.dataset.label}: ${res.model || "default model"}`);
    } finally { sel.disabled = false; loadRoleModels(); }
  }));
}

// Every model server (LLM_BASE_URL + LLM_WORKERS), checked live: reachable, the models its roles use, its load.
const GROUP_LABEL = { requirements: "Requirements", planning: "Planning", builder: "Builder", leaf: "Stub filler", tests: "Tests",
  review: "Review", ask: "Ask chats" };
// One model at a time (LLM_SWAP): the model whose turn it is, and what waits for the GPU.
function swapLine(s) {
  if (!s || !s.on) return "";
  const wait = Object.entries(s.waiting || {}).map(([m, n]) => `${n} for ${m}`).join(", ");
  return `<div class="srv-swap small">Loaded now: <b class="mono">${esc(s.loaded || "none yet")}</b>${
    wait ? ` · waiting: ${esc(wait)}` : ""} · ${s.swaps} switch${s.swaps === 1 ? "" : "es"}</div>`;
}
function serverCard(w, s) {
  const [tone, state_] = !w.ok ? ["bad", "Unreachable"] : w.down ? ["warn", "Skipped"] : ["ok", "Reachable"];
  const byModel = {};
  Object.entries(w.models).forEach(([g, m]) => (byModel[m] ||= []).push(GROUP_LABEL[g] || g));
  const all = Object.keys(byModel).length === 1 && !w.roles.length;
  const rows = Object.entries(byModel).map(([m, gs]) => {
    const missing = w.ok && (w.missing || []).includes(m), win = (w.windows || {})[m];
    return `<div class="srv-model"><b class="mono" title="${esc(m)}">${esc(m)}</b>${win ? `<span>${Math.round(win / 1024)}k</span>` : ""}
      <em class="${missing ? "bad" : ""}" title="${esc(missing ? "not on this server" : gs.join(", "))}">${missing ? "not on this server" : all ? "all roles" : esc(gs.length > 2 ? `${gs.length} roles` : gs.join(", "))}</em></div>`;
  }).join("");
  return `<div class="srv"><div class="srv-head"><i class="sdot ${tone}"></i><b>${esc(hostOf(w.url))}</b>${w.default ? `<span class="srv-tag">Default</span>` : ""}${
      w.provider && w.provider !== "openai" ? `<span class="srv-tag">${esc(w.provider)}</span>` : ""}<span class="srv-st ${tone}">${state_}</span></div>
    <span class="mono srv-url">${esc(w.url)}</span>${w.ok ? "" : `<span class="srv-err">${esc(w.error)}</span>`}<div class="srv-models">${rows}</div>${w.default ? swapLine(s) : ""}
    ${serverLoad(w)}</div>`;
}
// Busy slots: per model when the server gives a model slots of its own (llama-server's --parallel), else the server's.
function loadLine(busy, slots, runs, model) {
  return `<div class="srv-load"><span>${slots ? `${busy} of ${slots} slot${slots === 1 ? "" : "s"} busy` : `${busy} call(s) now`}${
    model ? ` · <span class="mono">${esc(model)}</span>` : ""}${runs ? ` · ${runs} run${runs === 1 ? "" : "s"} placed` : ""}</span><span class="srv-bar"><i style="width:${slots ? Math.min(100, busy / slots * 100) : 0}%"></i></span></div>`;
}
function serverLoad(w) {
  const per = w.per_model || [], own = per.filter((m) => m.own);
  if (!own.length) return loadLine(w.busy, w.slots, per.reduce((n, m) => n + m.runs, 0), "");
  return own.map((m) => loadLine(m.busy, m.slots, m.runs, m.model)).join("");
}
async function loadModelServers() {
  const r = await api("/api/models/servers").catch((e) => ({ servers: [], error: e.message }));
  setHtml($("#model-servers"), (r.error ? `<p class="small bad-text">More model servers: ${esc(r.error)}</p>` : "") + (r.unserved?.length ? `<p class="small bad-text">No server runs the model of: ${esc(r.unserved.map((g) => GROUP_LABEL[g] || g).join(", "))}. Their calls get another model, or fail.</p>` : "")
    + r.servers.map((w) => serverCard(w, r.swap)).join(""));
}
// More servers are lines of the LLM_WORKERS setting.
$("#btn-add-server").onclick = () => window.openSetting("LLM_WORKERS");

async function loadModelsPage() {
  loadRoleModels();
  loadModelServers();
  $("#recommended").innerHTML = RECOMMENDED.map((r) => `<button class="chip" data-repo="${esc(r.repo)}">${esc(r.repo.split("/")[1].replace(/-GGUF$/, ""))} <small>${esc(r.note)}</small></button>`).join("");
  $$("#recommended [data-repo]").forEach((b) => b.onclick = () => showFiles(b.dataset.repo));
  switchModelTab(ms.tab);
  clearInterval(ms.timer);
  ms.timer = setInterval(() => { if (state.page === "models") { refreshModels(); loadModelServers(); } else clearInterval(ms.timer); }, 4000);
}
window.loadModelsPage = loadModelsPage;

window.switchModelTab = switchModelTab;
function switchModelTab(t) {
  ms.tab = t === "ollama" ? "ollama" : "host";
  t = ms.tab;
  window.syncHash?.();
  $$("#m-tabs button").forEach((b) => b.classList.toggle("on", b.dataset.mt === t));
  $("#mt-host").hidden = t !== "host"; $("#mt-ollama").hidden = t !== "ollama";
  refreshModels(true);
}
$$("#m-tabs button").forEach((b) => b.onclick = () => switchModelTab(b.dataset.mt));

async function refreshModels(full) {
  if (ms.tab === "host") return refreshHost(full);
  return refreshOllama();
}

// --------------------------------------------------------------- llama.cpp host
async function refreshHost(full) {
  let st;
  try { st = await api("/api/modelhost/status"); }
  catch (e) {
    const missing = /No model host configured/.test(e.message);
    $("#host-missing").hidden = !missing; $("#host-body").hidden = true;
    if (!missing) { $("#host-missing").hidden = false; $("#host-missing").innerHTML = `<b>Model host error:</b> ${esc(e.message)} — check <a href="#" data-goto="settings">Settings</a>.`; }
    return;
  }
  ms.host = st;
  $("#host-missing").hidden = true; $("#host-body").hidden = false;
  const gpu = st.gpus[0];
  const stat = (v, l) => `<div class="stat"><div class="v">${v}</div><div class="l">${l}</div></div>`;
  $("#host-status").innerHTML =
    (gpu ? stat(`${gb(gpu.vram_used)} / ${gb(gpu.vram_total)}`, `VRAM · ${esc(gpu.name)}`) : stat("—", "no NVIDIA GPU detected")) +
    stat(gb(st.ram.total), "system RAM") + stat(gb(st.disk.free), `<span title="${esc(st.models_dir)}">free disk in models folder</span>`);
  const sv = st.server;
  $("#server-card").innerHTML = `<div class="row gap wrap"><b>llama-server</b> <span class="badge ${esc(sv.state.split(" ")[0])}">${esc(sv.state)}</span>
      ${sv.model ? `<span class="mono">${esc(sv.model)}</span> <span class="muted">ctx ${sv.params.ctx} · ngl ${sv.params.ngl} · n-cpu-moe ${sv.params.n_cpu_moe} · port ${sv.port}</span>` : ""}
      <span class="spacer"></span>${sv.state !== "stopped" ? `<button class="danger" id="btn-srv-stop">Stop</button>` : ""}</div>
    ${llamaCard(st)}
    <details id="srv-logs"><summary class="muted">server log</summary><pre class="logs" id="srv-log"></pre></details>`;
  $("#llama-update") && ($("#llama-update").onclick = guard(async (e) => {
    e.preventDefault();
    if (!confirm("Download the newest llama.cpp build and switch to it? (Takes effect the next time you start a model.)")) return;
    await api("/api/modelhost/llama/install", { method: "POST", body: { variant: $("#llama-variant").value } }); refreshHost();
  }));
  $$("[data-install]").forEach((b) => b.onclick = guard(async () => {
    const variant = $("#llama-variant").value;
    if (!confirm(`Download and install the official llama.cpp build (${variant}) from github.com/ggml-org/llama.cpp on the GPU PC? About 0.3-0.8 GB.`)) return;
    await api("/api/modelhost/llama/install", { method: "POST", body: { variant } }); refreshHost();
  }));
  $("#btn-srv-stop") && ($("#btn-srv-stop").onclick = guard(async () => { await api("/api/modelhost/server/stop", { method: "POST" }); refreshHost(); }));
  $("#srv-logs").ontoggle = loadLogs; if (ms.logsOpen) { $("#srv-logs").open = true; loadLogs(); }
  renderDownloads(st.downloads);
  if (full || st.downloads.some((d) => d.status === "done" && !ms.seen?.[d.id])) {
    ms.seen = Object.fromEntries(st.downloads.map((d) => [d.id, d.status === "done"]));
    const models = await api("/api/modelhost/models");
    $("#host-models").innerHTML = models.length ? `<table><tr><th>Model</th><th>From</th><th class="n">Size</th><th>Fit</th><th></th></tr>` +
      models.map((m) => `<tr><td class="mono">${esc(m.name)}${m.parts > 1 ? ` <small class="muted">(${m.parts} parts)</small>` : ""}</td>
        <td class="muted">${esc(m.repo)}</td><td class="n">${gb(m.size)}</td><td>${fitBadge(m.fit)}</td>
        <td class="row gap end">${sv.model === m.id && sv.state !== "stopped" ? `<span class="badge ready">running</span>` : ""}
          <button data-run="${esc(m.id)}" data-fit="${m.fit}" data-size="${m.size}">Run…</button>
          <button class="ghost danger" data-del="${esc(m.id)}">Delete</button></td></tr>`).join("") + "</table>"
      : `<p class="muted">No models downloaded yet. Pick one below.</p>`;
    $$("#host-models [data-run]").forEach((b) => b.onclick = () => openRun(b.dataset.run, b.dataset.fit, +b.dataset.size));
    $$("#host-models [data-del]").forEach((b) => b.onclick = guard(async () => {
      if (!confirm(`Delete ${b.dataset.del} from the GPU PC's disk?`)) return;
      await api(`/api/modelhost/models?id=${encodeURIComponent(b.dataset.del)}`, { method: "DELETE" }); refreshHost(true);
    }));
  }
}
async function loadLogs() {
  ms.logsOpen = $("#srv-logs").open;
  if (!ms.logsOpen) return;
  const r = await api("/api/modelhost/server/logs?n=200").catch(() => ({ lines: [] }));
  const el = $("#srv-log"); el.textContent = r.lines.join("\n"); el.scrollTop = el.scrollHeight;
}
function openRun(id, fit, size) {
  ms.runModel = id;
  $("#run-form").hidden = false; $("#run-name").textContent = id;
  const moe = /A3B|A\d+B|gpt-oss|MoE/i.test(id);
  const vram = ms.host?.gpus?.[0]?.vram_total || 0;
  // starting point for --n-cpu-moe: share of the model that won't fit in VRAM, as layers out of ~48
  const suggested = fit === "offload" && moe && vram ? Math.min(48, Math.max(4, Math.ceil(48 * (1 - (vram - 3 * 2 ** 30) / size)))) : 0;
  $("#run-moe").value = suggested;
  $("#run-hint").textContent = fit === "gpu" ? "Fits in VRAM: keep -ngl 99 and --n-cpu-moe 0."
    : moe ? `MoE model larger than VRAM: experts of ${suggested} layers go to system RAM. Lower --n-cpu-moe until VRAM is nearly full for more speed; raise it if loading fails.`
    : fit === "offload" ? "Dense model larger than VRAM: lower -ngl (e.g. 30) to offload layers to RAM. Expect slow generation." : "This model is probably too large for this machine.";
  $("#run-form").scrollIntoView({ behavior: "smooth", block: "center" });
}
$("#btn-run-cancel").onclick = () => $("#run-form").hidden = true;
$("#btn-run").onclick = guard(async () => {
  $("#btn-run").disabled = true;
  try {
    await api("/api/modelhost/server/start", { method: "POST", body: { model: ms.runModel, ctx: +$("#run-ctx").value,
      ngl: +$("#run-ngl").value, n_cpu_moe: +$("#run-moe").value, extra: $("#run-extra").value } });
    $("#run-form").hidden = true; ms.logsOpen = true;
    toast("Starting llama-server. Loopsmith now points at it (watch the log until it's ready).");
    loadModelsPage(); loadHealth();
  } finally { $("#btn-run").disabled = false; }
});

function llamaCard(st) {
  const L = st.llama, inst = L.install;
  const busy = ["downloading", "extracting"].includes(inst.status);
  const opts = L.variants.map((v) => `<option value="${v.id}" ${v.recommended ? "selected" : ""}>${esc(v.label)}${v.recommended ? " (recommended)" : ""}${!v.ok ? " (driver too old)" : ""}</option>`).join("");
  const progress = busy || inst.status === "error" ? `<div class="progress"><div style="width:${inst.total ? Math.floor(inst.done / inst.total * 100) : 0}%"></div></div>
    <div class="muted small">${esc(inst.status)} ${esc(inst.tag)} · ${gb(inst.done)} / ${gb(inst.total)} ${inst.error ? `<span style="color:var(--bad)">${esc(inst.error)}</span>` : ""}</div>` : "";
  if (!L.path || busy || inst.status === "error") {
    return `<div style="margin-top:10px"><b>${L.path ? "Update llama.cpp" : "llama.cpp is not installed on the GPU PC yet."}</b>
      ${L.variants.length ? `<div class="row gap" style="margin-top:6px"><select id="llama-variant" style="width:auto">${opts}</select>
        <button class="primary" data-install ${busy ? "disabled" : ""}>${busy ? "Installing..." : "Install llama.cpp"}</button></div>
        <div class="muted small">GPU driver: CUDA ${esc(st.cuda_driver || "not detected")} · ${esc(st.os)}</div>`
      : `<p class="muted">Automatic install supports Windows and Linux. Install llama.cpp manually and start the host with --llama-server.</p>`}${progress}</div>`;
  }
  return `<div class="muted small" style="margin-top:6px">llama.cpp: <span class="mono">${esc(L.path)}</span>${inst.tag ? ` (${esc(inst.tag)})` : ""}
    ${L.variants.length ? ` · <a href="#" id="llama-update">update</a><span hidden><select id="llama-variant">${opts}</select></span>` : ""}</div>`;
}

function renderDownloads(list) {
  $("#downloads").innerHTML = list.length ? list.slice().reverse().map((d) => {
    const pct = d.total ? Math.floor((d.done / d.total) * 100) : 0;
    const eta = d.speed && d.total ? Math.round((d.total - d.done) / d.speed / 60) : null;
    return `<div class="dl"><div class="row gap"><b class="mono">${esc(d.files[0].split("/").pop())}</b>${d.files.length > 1 ? ` <small class="muted">+${d.files.length - 1} parts</small>` : ""}
      <span class="spacer"></span><span class="badge ${d.status === "done" ? "pass" : d.status === "error" ? "fail" : ""}">${esc(d.status)}</span>
      <button class="ghost" data-dl="${esc(d.id)}">${["downloading", "queued"].includes(d.status) ? "Cancel" : "Dismiss"}</button></div>
      <div class="progress"><div style="width:${pct}%"></div></div>
      <div class="muted small">${gb(d.done)} / ${gb(d.total)} · ${pct}%${d.speed ? ` · ${(d.speed / 2 ** 20).toFixed(1)} MB/s` : ""}${eta != null && d.status === "downloading" ? ` · ~${eta} min left` : ""}
      ${d.error ? `<span style="color:var(--bad)"> · ${esc(d.error)}</span>` : ""}</div></div>`;
  }).join("") : `<p class="muted">No downloads.</p>`;
  $$("#downloads [data-dl]").forEach((b) => b.onclick = guard(async () => { await api(`/api/modelhost/downloads/${b.dataset.dl}`, { method: "DELETE" }); refreshHost(); }));
}

$("#hf-search-form").onsubmit = guard(async (e) => {
  e.preventDefault();
  const q = $("#hf-q").value.trim(); if (!q) return;
  $("#hf-results").innerHTML = `<li class="muted">Searching…</li>`;
  const rows = await api(`/api/modelhost/hf/search?q=${encodeURIComponent(q)}`);
  $("#hf-results").innerHTML = rows.map((r) => `<li data-repo="${esc(r.repo)}" title="${esc(r.repo)}">${esc(r.repo)}<small>⬇ ${num(r.downloads)} · ♥ ${r.likes}</small></li>`).join("") || `<li class="muted">No GGUF models found</li>`;
  $$("#hf-results [data-repo]").forEach((li) => li.onclick = () => showFiles(li.dataset.repo));
});
async function showFiles(repo) {
  ms.repo = repo;
  $$("#hf-results li").forEach((li) => li.classList.toggle("active", li.dataset.repo === repo));
  $("#hf-files").innerHTML = `<p class="muted">Loading ${esc(repo)}…</p>`;
  try {
    const vs = await api(`/api/modelhost/hf/files?repo=${encodeURIComponent(repo)}`);
    if (ms.repo !== repo) return;
    const main = vs.filter((v) => !v.mmproj);
    $("#hf-files").innerHTML = `<div class="card"><div class="row gap"><b>${esc(repo)}</b><span class="spacer"></span>
        <a href="https://huggingface.co/${esc(repo)}" target="_blank" rel="noopener" class="small">model card ↗</a></div>
      <p class="muted small">Q4_K_M is the usual sweet spot; Q5/Q6 are better but bigger; Q2/Q3 lose noticeable quality.</p>
      <div class="scroll-x"><table><tr><th>Variant</th><th>Quant</th><th class="n">Size</th><th>Fit on GPU PC</th><th></th></tr>` +
      main.map((v, i) => `<tr><td class="mono small">${esc(v.name)}${v.files.length > 1 ? ` <small class="muted">(${v.files.length} parts)</small>` : ""}</td>
        <td>${esc(v.quant)}${/Q4_K_M/i.test(v.quant) ? ` <span class="badge pass">recommended</span>` : ""}</td><td class="n">${gb(v.size)}</td><td>${fitBadge(v.fit)}</td>
        <td><button data-v="${i}" ${v.fit === "too_large" ? "title='Probably too large for this machine'" : ""}>Download</button></td></tr>`).join("") +
      `</table></div></div>`;
    $$("#hf-files [data-v]").forEach((b) => b.onclick = guard(async () => {
      const v = main[+b.dataset.v];
      if (ms.host && v.size > ms.host.disk.free) return toast(`Not enough disk space on the GPU PC (${gb(ms.host.disk.free)} free)`, true);
      if (!confirm(`Download ${v.name} (${gb(v.size)}) to the GPU PC?`)) return;
      await api("/api/modelhost/downloads", { method: "POST", body: { repo, files: v.files } });
      toast("Download started"); refreshHost();
    }));
  } catch (e) { $("#hf-files").innerHTML = `<p style="color:var(--bad)">${esc(e.message)}</p>`; }
}

// --------------------------------------------------------------- ollama
async function refreshOllama() {
  let st;
  try { st = await api("/api/ollama"); }
  catch (e) {
    const missing = /No Ollama URL/.test(e.message);
    $("#ollama-missing").hidden = false; $("#ollama-body").hidden = true;
    if (!missing) $("#ollama-missing").innerHTML = `<b>Ollama error:</b> ${esc(e.message)}`;
    return;
  }
  $("#ollama-missing").hidden = true; $("#ollama-body").hidden = false;
  $("#ollama-pulls").innerHTML = st.pulls.filter((p) => p.status !== "done" || Date.now() / 1000 - p.started < 60).map((p) => {
    const pct = p.total ? Math.floor(p.done / p.total * 100) : 0;
    return `<div class="dl"><div class="row gap"><b class="mono">${esc(p.name)}</b><span class="spacer"></span><span class="badge ${p.status === "done" ? "pass" : p.error ? "fail" : ""}">${esc(p.status)}</span></div>
      <div class="progress"><div style="width:${pct}%"></div></div><div class="muted small">${gb(p.done)} / ${gb(p.total)} ${p.error ? esc(p.error) : ""}</div></div>`;
  }).join("");
  $("#ollama-models").innerHTML = st.models.length ? `<table><tr><th>Model</th><th>Params</th><th>Quant</th><th class="n">Size</th><th></th></tr>` +
    st.models.map((m) => `<tr><td class="mono">${esc(m.name)}${st.running.includes(m.name) ? ` <span class="badge ready">loaded</span>` : ""}</td><td>${esc(m.params)}</td><td>${esc(m.quant)}</td>
      <td class="n">${gb(m.size)}</td><td class="row gap end"><button data-use="${esc(m.name)}">Use in Loopsmith</button>
      <button class="ghost danger" data-odel="${esc(m.name)}">Delete</button></td></tr>`).join("") + "</table>" : `<p class="muted">Nothing pulled yet.</p>`;
  $$("#ollama-models [data-use]").forEach((b) => b.onclick = guard(async () => {
    b.disabled = true; b.textContent = "Preparing...";
    const r = await api("/api/ollama/use", { method: "POST", body: { name: b.dataset.use } });
    toast(r.note ? `Loopsmith now uses ${r.model}. Note: ${r.note}` : `Loopsmith now uses ${r.model} (${r.ctx / 1024}k context)`, !!r.note);
    loadModelsPage(); loadHealth();
  }));
  $$("#ollama-models [data-odel]").forEach((b) => b.onclick = guard(async () => {
    if (!confirm(`Delete ${b.dataset.odel} from Ollama?`)) return;
    await api("/api/ollama/delete", { method: "POST", body: { name: b.dataset.odel } }); refreshOllama();
  }));
}
$("#ollama-pull-form").onsubmit = guard(async (e) => {
  e.preventDefault(); const name = $("#ollama-name").value.trim(); if (!name) return;
  await api("/api/ollama/pull", { method: "POST", body: { name } }); $("#ollama-name").value = ""; refreshOllama();
});

// --------------------------------------------------------------- settings (the page itself: settings.js)
$("#btn-test-conn").onclick = guard(async () => {
  const h = await api("/api/health");
  const host = await api("/api/modelhost/status").then(() => "ok").catch((e) => e.message);
  const oll = await api("/api/ollama").then(() => "ok").catch((e) => e.message);
  toast(`LLM: ${h.llm.ok ? "ok" : h.llm.error || "unreachable"} · GitHub: ${h.github.configured ? (h.github.ok ? h.github.login : "error") : "no token"} · Model host: ${host} · Ollama: ${oll}`, !h.llm.ok);
  loadHealth();
});
