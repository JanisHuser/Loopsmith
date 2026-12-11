// Sandboxes tab (More → Sandboxes): every sandbox of the project and who uses it, the user's own demo sandbox, and a
// live desktop of the one picked (the demo: you control it; a worker's: watch only).
// Uses helpers from app.js ($, esc, api, guard, toast, state).
// The embedded desktop holds a VNC connection, so it only exists while this tab is open.

const demo = { pid: null, sel: "demo:dev", screen: null, data: null, timer: null };

const SBX_DOT = { run: "var(--accent)", wait: "var(--warn)", ok: "var(--ok)", idle: "var(--muted)", err: "var(--bad)" };

async function loadDemo() {
  const pid = state.pid;
  if (demo.pid !== pid) { demo.pid = pid; demo.sel = "demo:dev"; demo.screen = null; }
  const d = await api(`/api/projects/${pid}/sandboxes`).catch(() => null);
  if (pid !== state.pid || state.tab !== "demo") return;
  demo.data = d;
  if (d && !d.boxes.some((b) => b.key === demo.sel)) demo.sel = "demo:dev";
  renderSandboxes();
  clearTimeout(demo.timer);
  demo.timer = setTimeout(() => state.tab === "demo" && loadDemo(), 4000);
}

function sbxState(b) {
  if (b.waiting.length && !b.holders.length) return "wait";
  if (b.holders.length || b.lane) return "run";
  if (b.history[0] && b.history[0].exit) return "err";
  if (b.history[0]) return "ok";
  return "idle";
}

const sbxAgo = (t) => {
  const s = Math.max(0, Math.round(Date.now() / 1000 - t));
  return s < 60 ? `${s}s` : s < 3600 ? `${Math.floor(s / 60)}m ${s % 60}s` : `${Math.floor(s / 3600)}h ${Math.floor(s % 3600 / 60)}m`;
};
const sbxTime = (t) => new Date(t * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

function sbxCard(b, d) {
  const st = sbxState(b), on = b.key === demo.sel;
  const meta = b.kind === "demo"
    ? (d.demo.source ? `${d.demo.source === "main" ? "latest verified" : d.demo.source + " work in progress"} @ ${d.demo.commit}` : "no code yet")
    : [b.branch, b.state].filter(Boolean).join(" · ");
  const doing = b.kind === "demo" ? (d.app.running ? "App running" : "App not running") : b.doing;
  return `<button class="sbx-card${on ? " on" : ""}" data-sbx="${esc(b.key)}">
    <span class="sbx-card-head"><span class="sbx-dot${st === "run" ? " pulse" : ""}" style="background:${SBX_DOT[st]}"></span>
      <b>${esc(b.title)}</b><span class="sbx-tag">${esc(b.tag)}</span></span>
    <span class="sbx-doing">${esc(doing)}</span>
    <span class="sbx-meta mono">${esc(meta)}</span></button>`;
}

function renderSandboxes() {
  const d = demo.data;
  if (!d) { $("#sbx-list").innerHTML = `<div class="muted">Sandbox status not available.</div>`; return; }
  $("#sbx-list").innerHTML = d.boxes.map((b) => sbxCard(b, d)).join("");
  $$("#sbx-list [data-sbx]").forEach((el) => el.onclick = () => { demo.sel = el.dataset.sbx; renderSandboxes(); });
  const b = d.boxes.find((x) => x.key === demo.sel) || d.boxes[0];
  renderSbxHead(b, d);
  renderDemoScreen(b, d);
  const panel = $("#sbx-panel"), html = b.kind === "demo" ? demoPanel(d) : watchPanel(b, d);
  // Refreshes leave the panel alone while it is the same, or while the user is typing in it.
  const typing = panel.dataset.key === b.key && panel.contains(document.activeElement) && document.activeElement !== document.body;
  if (!typing && (panel.dataset.key !== b.key || panel.dataset.html !== html)) {
    panel.innerHTML = html; panel.dataset.key = b.key; panel.dataset.html = html;
    wireSbxPanel(b);
  }
  const n = d.limit ? `${d.in_use} of ${d.limit} max` : `${d.in_use} (no limit)`;
  $("#sbx-policy").innerHTML = `<b>Sandbox policy</b>
    <span>One sandbox per feature, requested by its agents</span>
    <span class="muted">In use now: ${n}, over all projects</span>
    <span class="muted">A feature's sandbox is removed when the feature ends, a run gate's after each run, the main workspace's when idle${d.idle_minutes ? ` for ${d.idle_minutes} min` : " (off)"}; yours is made afresh on every Start app and removed on Stop app.</span>
    ${d.enabled ? "" : `<span class="state wait">Sandboxes are off${d.problem ? ": " + esc(d.problem) : ""}: commands run on this machine and there are no desktops.</span>`}`;
}

function renderSbxHead(b, d) {
  const st = sbxState(b);
  $("#sbx-host").textContent = b.name;
  $("#sbx-mode").textContent = b.kind === "demo" ? "You control" : "Watching · read-only";
  $("#sbx-status").textContent = b.kind === "demo" ? (d.app.running ? "App running" : b.desktop ? "Desktop idle" : "No sandbox until you start the app")
    : b.holders.length ? `In use by ${b.holders.map((h) => h.label).join(", ")} · ${sbxAgo(b.holders[0].since)}`
    : st === "wait" ? "Waiting for a free sandbox"
    : b.history[0] ? `Idle since ${sbxTime(b.history[0].t)}` : b.state;
}

function renderDemoScreen(b, d) {
  const box = $("#demo-screen"), pid = state.pid;
  const src = `/desktop/${encodeURIComponent(pid)}?box=${encodeURIComponent(b.key.replace(":dev", ""))}${b.kind === "demo" ? "" : "&view=1"}`;
  $("#demo-open").hidden = !b.desktop;
  $("#demo-open").href = src;
  if (b.desktop) {
    if (demo.screen === src && box.querySelector("iframe")) return;  // keep the running VNC session
    demo.screen = src;
    box.innerHTML = `<iframe title="Live desktop of ${esc(b.title)}" src="${src}"></iframe>`;
    return;
  }
  demo.screen = null;
  const why = !d.enabled ? `Live desktops need per-project sandboxes. Turn them on in <a href="#" data-goto="settings">Settings</a>.`
    : b.kind === "demo" ? `<b>Start the app to see it here</b><br>Every start makes a new sandbox with the code freshly checked out; Loopsmith opens ${esc(d.app.url || "the app")} in the sandbox browser once it answers. The build loop is not affected.`
    : b.state === "not created" ? "This sandbox is made when an agent first runs a command in it."
    : `This sandbox is ${esc(b.state)}.`;
  box.innerHTML = `<div class="demo-empty">${why}</div>`;
}

function demoPanel(d) {
  const a = d.app, cmd = $("#app-cmd"), url = $("#app-url"), src = $("#demo-src");
  const keep = (el, v) => el && el.dataset.touched ? el.value : v;  // keep what the user is typing across refreshes
  const wip = d.boxes.filter((b) => b.kind === "feature");
  const cur = keep(src, d.demo.source || "main");
  return `<div class="sbx-panel-head"><b>Your demo</b><span class="muted small">${d.demo.source
      ? `runs ${d.demo.source === "main" ? "the latest verified code" : esc(d.demo.source) + "'s work in progress"} @ <span class="mono">${esc(d.demo.commit)}</span> ${esc(d.demo.subject || "")}`
      : "gets the latest verified code when you start the app"}</span></div>
    <div class="sbx-form">
      <label>Start command<input id="app-cmd" class="mono" spellcheck="false" value="${esc(keep(cmd, a.command))}"></label>
      <label>Open in sandbox browser<input id="app-url" class="mono" spellcheck="false" placeholder="http://localhost:8000/" value="${esc(keep(url, a.url))}"></label>
      <label>Code to run<select id="demo-src">
        <option value="main"${cur === "main" ? " selected" : ""}>Latest verified (main)</option>
        ${wip.map((b) => `<option value="${esc(b.box)}"${cur === b.box ? " selected" : ""}>Builder's work in progress (${esc(b.box)})</option>`).join("")}
      </select></label>
    </div>
    <div class="sbx-actions">
      <button class="btn primary" id="app-start">${a.running ? "↻ Restart app" : "▶ Start app"}</button>
      ${a.running ? `<button class="btn" id="app-stop">■ Stop app</button>` : ""}
      <button class="btn" id="app-reset" title="Plan default: ${esc(a.defaults.command || "(none)")}">Reset to plan</button>
    </div>`;
}

function watchPanel(b, d) {
  const steps = b.history.length ? b.history.map((h) => `<li><span class="mono muted">${sbxTime(h.t)}</span>
      <span><b>${esc(h.by)}</b> ${esc(h.cmd)}${h.exit === null ? "" : h.exit ? ` <span class="state fail">exit ${h.exit}</span>` : ` <span class="muted">exit 0</span>`}</span></li>`).join("")
    : `<li class="muted">No commands yet.</li>`;
  const holder = b.holders.length
    ? `You are watching. ${esc(b.holders.map((h) => h.label).join(", "))} keeps control of this sandbox until its run ends.`
    : b.waiting.length ? `${esc(b.waiting.join(", "))} waits for a free sandbox (${d.in_use} of ${d.limit} in use).`
    : "Nobody uses this sandbox right now.";
  const copy = !b.copyable ? "" : b.kind === "feature" ? b.box : "main";
  return `<div class="sbx-panel-head"><b>${esc(b.title)}</b><span class="sbx-tag">${esc(b.tag)}</span></div>
    <p class="muted small">${holder}${b.lane ? ` Step: ${esc(b.lane.step || "")}${b.lane.detail ? " · " + esc(b.lane.detail) : ""}.` : ""}</p>
    <ul class="sbx-steps">${steps}</ul>
    <div class="sbx-actions">
      ${copy ? `<button class="btn" id="sbx-copy" data-src="${esc(copy)}">Copy into my demo</button>` : ""}
      ${b.stoppable ? `<button class="btn danger" id="sbx-stop">Stop worker</button>` : ""}
    </div>`;
}

function wireSbxPanel(b) {
  const pid = state.pid, d = () => demo.data;  // read at click time: refreshes keep an unchanged panel
  ["#app-cmd", "#app-url", "#demo-src"].forEach((s) => { const el = $(s); if (el) el.oninput = () => el.dataset.touched = "1"; });
  const on = (sel, fn) => { const el = $(sel); if (el) el.onclick = guard(async () => { el.disabled = true; try { await fn(); } finally { el.disabled = false; } }); };
  const put = (r) => { demo.data = r; renderSandboxes(); };
  on("#app-start", async () => {
    const body = { command: $("#app-cmd").value, url: $("#app-url").value, source: $("#demo-src").value };
    put(await api(`/api/projects/${pid}/sandboxes/demo/app/start`, { method: "POST", body }));
    toast($("#app-url").value ? "App starting on a new sandbox: it opens in the sandbox browser when ready." : "App started on a new demo sandbox.");
  });
  on("#app-stop", async () => put(await api(`/api/projects/${pid}/sandboxes/demo/app/stop`, { method: "POST" })));
  on("#app-reset", async () => {
    ["#app-cmd", "#app-url", "#demo-src"].forEach((s) => { $(s).dataset.touched = ""; });
    $("#app-cmd").value = d().app.defaults.command; $("#app-url").value = d().app.defaults.url; $("#demo-src").value = "main";
  });
  on("#sbx-copy", async () => {
    const src = $("#sbx-copy").dataset.src;
    put(await api(`/api/projects/${pid}/sandboxes/demo/copy`, { method: "POST", body: { source: src } }));
    demo.sel = "demo:dev"; renderSandboxes();
    toast(`Your demo now has ${src === "main" ? "the latest verified code" : src + "'s work in progress"}: start the app.`);
  });
  on("#sbx-stop", async () => {
    if (!confirm(`Stop the worker building ${b.box}? The other features go on; nothing new starts until you continue the loop.`)) return;
    put(await api(`/api/projects/${pid}/sandboxes/lanes/${encodeURIComponent(b.box)}/stop`, { method: "POST" }));
  });
}

// Leaving the tab closes the VNC connection.
function closeDemo() {
  clearTimeout(demo.timer);
  demo.screen = null;
  const box = $("#demo-screen"); if (box) box.innerHTML = "";
}

window.loadDemo = loadDemo;
window.closeDemo = closeDemo;
