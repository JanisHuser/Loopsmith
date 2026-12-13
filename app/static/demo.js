// Sandboxes tab: the user's own demo and the sandbox of every lane on the left, the live desktop of the one picked on the
// right (the demo: you control it; a worker's: watch only) with the commands that ran in it.
// Uses helpers from app.js ($, esc, api, guard, toast, state, setHtml), agents.js and lanes.js (laneStage).
// The embedded desktop holds a VNC connection, so it only exists while this tab is open.

const demo = { pid: null, sel: "demo:dev", screen: null, data: null, timer: null };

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

// The agent in a box: the one that works in its lane, else whoever ran the last command.
function sbxAgent(b) {
  const f = b.kind === "feature" && featuresOf(state.project).find((x) => x.id === b.box);
  return (f && laneStage(state.project, f).agent) || (b.holders[0] && agentKey(b.holders[0].label)) || "";
}
function sbxNote(b) {
  if (b.waiting.length && !b.holders.length) return ["Waiting for a free sandbox", "warn"];
  if (b.holders.length || b.lane) return [b.doing, ""];
  return [b.history[0] ? `Idle since ${sbxTime(b.history[0].t)}` : b.state === "off" ? "Not used yet" : b.doing || b.state, "idle"];
}
function sbxRow(b) {
  const a = sbxAgent(b), live = sbxState(b) === "run", [note, tone] = sbxNote(b);
  return `<button class="sbx-row ${b.key === demo.sel ? "on" : ""}" data-sbx="${esc(b.key)}"><span class="sbx-mark ag-${a || "none"} ${live ? "live" : ""}">${live ? `<i class="halo"></i>` : ""}<i></i></span>
    <span><span class="sbx-id"><b>${esc(b.kind === "feature" ? b.box : b.title)}</b>${b.kind === "feature" ? `<em>lane-${esc(b.box.toLowerCase())}</em>` : ""}</span><small class="${tone}">${esc(note)}</small></span></button>`;
}
function demoCard(d) {
  const a = d.app, box = d.boxes.find((b) => b.kind === "demo");
  return `<div class="sbx-demo ${demo.sel === box?.key ? "on" : ""}"><div><b>Your demo</b><span class="sbx-app ${a.running ? "run" : ""}"><i></i>${a.running ? "App running" : "Not running"}</span></div>
    <p>${d.demo.source ? `${d.demo.source === "main" ? "Latest verified code" : `${esc(d.demo.source)}, work in progress`} · <span class="mono">${esc(d.demo.source)} @ ${esc(d.demo.commit)}</span>` : "Gets the latest verified code when you start the app."}</p>
    <div class="sbx-btns"><button class="hbtn small" data-demo="open">Open</button><button class="hbtn small" data-demo="start">${a.running ? "Restart" : "Start"}</button>${
      a.running ? `<button class="hbtn small danger" data-demo="stop">Stop</button>` : ""}</div></div>`;
}

function renderSandboxes() {
  const d = demo.data;
  window.renderPhone?.();
  if (!d) { $("#sbx-list").innerHTML = `<p class="sbx-policy">Sandbox status not available.</p>`; return; }
  const lanes = d.boxes.filter((b) => b.kind === "feature"), other = d.boxes.filter((b) => !["feature", "demo"].includes(b.kind));
  const group = (title, list) => list.length ? `<span class="cap">${title}</span>${list.map(sbxRow).join("")}` : "";
  if (setHtml($("#sbx-demo"), demoCard(d))) wireDemoCard();
  if (setHtml($("#sbx-list"), (group("Lanes", lanes) || `<span class="cap">Lanes</span><p class="sbx-policy">A lane gets its sandbox with the first command an agent runs in it.</p>`) + group("Project", other)))
    $$("#sbx-list [data-sbx]").forEach((el) => el.onclick = () => { demo.sel = el.dataset.sbx; renderSandboxes(); });
  const b = d.boxes.find((x) => x.key === demo.sel) || d.boxes[0];
  renderSbxHead(b, d);
  renderDemoScreen(b, d);
  const panel = $("#sbx-panel"), html = (b.kind === "demo" ? demoPanel(d) : "") + commandsPanel(b);
  // Refreshes leave the panel alone while it is the same, or while the user is typing in it.
  const typing = panel.dataset.key === b.key && panel.contains(document.activeElement) && document.activeElement !== document.body;
  if (!typing && (panel.dataset.key !== b.key || panel.dataset.html !== html)) {
    panel.innerHTML = html; panel.dataset.key = b.key; panel.dataset.html = html;
    wireSbxPanel(b);
  }
  $("#sbx-policy").classList.toggle("off", !d.enabled);
  $("#sbx-policy").innerHTML = `<span>${d.limit ? `${d.in_use} of ${d.limit} sandboxes` : `${d.in_use} sandbox(es)`} in use, over all projects. One per feature; removed when the feature ends.</span>
    ${d.enabled ? "" : `<b>Sandboxes are off${d.problem ? `: ${esc(d.problem)}` : ""}</b>: commands run on this machine and there are no desktops. <a href="#" data-goto="settings">Settings</a>`}`;
}

function renderSbxHead(b, d) {
  const a = sbxAgent(b), mine = b.kind === "demo", held = b.holders[0];
  const doing = mine ? (d.app.running ? "App running" : "Start the app to see it here") : b.holders.length || b.lane
    ? `${b.lane?.detail || b.doing}${held ? ` · ${sbxAgo(held.since)}` : ""}` : sbxNote(b)[0];
  setHtml($("#sbx-head"), `${a ? agentAvatar(a) : ""}<h2>${esc(b.kind === "feature" ? `${b.box} · lane-${b.box.toLowerCase()}` : b.title)}</h2><span class="sbx-doing">${esc(doing)}</span><span class="spacer"></span>
    <span class="sbx-mode">${mine ? "You control it" : `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${AGENT_ID.reviewer[1]}"/></svg>Watching · read-only`}</span>
    ${b.desktop ? `<a class="hbtn small" target="_blank" rel="noopener" href="${esc(desktopUrl(b))}">Open in window</a>` : ""}`);
  $("#sbx-host").textContent = mine && d.app.running && d.app.url ? d.app.url : b.name;
}
const desktopUrl = (b) => `/desktop/${encodeURIComponent(state.pid)}?box=${encodeURIComponent(b.key.replace(":dev", ""))}${b.kind === "demo" ? "" : "&view=1"}`;

function renderDemoScreen(b, d) {
  const box = $("#demo-screen"), src = desktopUrl(b);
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
  return `<section class="sbx-card"><div class="sbx-card-head"><span class="cap">What your demo runs</span>
      <button class="hbtn small" id="app-reset" title="Plan default: ${esc(a.defaults.command || "(none)")}">Reset to plan</button></div>
    <div class="sbx-form">
      <label>Start command<input id="app-cmd" class="mono" spellcheck="false" value="${esc(keep(cmd, a.command))}"></label>
      <label>Open in sandbox browser<input id="app-url" class="mono" spellcheck="false" placeholder="http://localhost:8000/" value="${esc(keep(url, a.url))}"></label>
      <label>Code to run<select id="demo-src">
        <option value="main"${cur === "main" ? " selected" : ""}>Latest verified (main)</option>
        ${wip.map((b) => `<option value="${esc(b.box)}"${cur === b.box ? " selected" : ""}>Builder's work in progress (${esc(b.box)})</option>`).join("")}
      </select></label>
    </div>
    <div class="sbx-foot"><button class="hbtn primary" id="app-start">${a.running ? "Restart app" : "Start app"}</button>
      ${a.running ? `<button class="hbtn danger" id="app-stop">Stop app</button>` : ""}<span class="muted small">Every start makes a new sandbox; the loop goes on meanwhile.</span></div></section>`;
}

function commandsPanel(b) {
  const copy = !b.copyable ? "" : b.kind === "feature" ? b.box : "main";
  return `<section class="sbx-card"><div class="sbx-card-head"><span class="cap">Commands in this sandbox</span>
      ${copy ? `<button class="hbtn small" id="sbx-copy" data-src="${esc(copy)}">Copy into my demo</button>` : ""}
      ${b.stoppable ? `<button class="hbtn small danger" id="sbx-stop">Stop worker</button>` : ""}</div>
    ${b.history.map((h) => `<div class="sbx-cmd"><span class="mono">${sbxTime(h.t)}</span>${agentNameHtml(h.by)}<span class="mono" title="${esc(h.cmd)}">${esc(h.cmd)}</span>
      <span class="sbx-exit ${h.exit === null ? "" : h.exit ? "bad" : "ok"}">${h.exit === null ? "running" : `exit ${h.exit}`}</span></div>`).join("") || `<p class="sbx-none">No commands yet.</p>`}</section>`;
}

const startDemo = async (body) => {
  demo.data = await api(`/api/projects/${state.pid}/sandboxes/demo/app/start`, { method: "POST", body });
  demo.sel = "demo:dev"; renderSandboxes();
  toast(body.url ? "App starting on a new sandbox: it opens in the sandbox browser when ready." : "App started on a new demo sandbox.");
};
const stopDemo = async () => { demo.data = await api(`/api/projects/${state.pid}/sandboxes/demo/app/stop`, { method: "POST" }); renderSandboxes(); };
function wireDemoCard() {
  const open = () => {
    demo.sel = "demo:dev"; renderSandboxes();
    const b = demo.data.boxes.find((x) => x.kind === "demo");
    if (isPhone() && b?.desktop) window.open(desktopUrl(b), "_blank", "noopener");  // too small to use inside the page
  };
  const act = { open, stop: stopDemo,
    start: () => startDemo({ command: demo.data.app.command, url: demo.data.app.url, source: demo.data.demo.source || "main" }) };
  $$("#sbx-demo [data-demo]").forEach((b) => b.onclick = guard(async () => { b.disabled = true; try { await act[b.dataset.demo](); } finally { b.disabled = false; } }));
}

function wireSbxPanel(b) {
  const pid = state.pid, d = () => demo.data;  // read at click time: refreshes keep an unchanged panel
  ["#app-cmd", "#app-url", "#demo-src"].forEach((s) => { const el = $(s); if (el) el.oninput = () => el.dataset.touched = "1"; });
  const on = (sel, fn) => { const el = $(sel); if (el) el.onclick = guard(async () => { el.disabled = true; try { await fn(); } finally { el.disabled = false; } }); };
  const put = (r) => { demo.data = r; renderSandboxes(); };
  on("#app-start", () => startDemo({ command: $("#app-cmd").value, url: $("#app-url").value, source: $("#demo-src").value }));
  on("#app-stop", stopDemo);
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
