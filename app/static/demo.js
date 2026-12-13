// Sandboxes tab: the user's own demo and the sandbox of every lane on the left; on the right the one picked, in three
// views: Browser (the app's web UI, served by app/api/webui.py on a port of its own), Console (the commands that ran,
// who ran them, what they printed) and Desktop (VNC). The demo: you control it; a worker's: watch only.
// Uses helpers from app.js ($, esc, api, guard, toast, state, setHtml), agents.js and lanes.js (laneStage).
// Views hold connections, so they only exist while this tab is open; they stay loaded while you switch between them.

const demo = { pid: null, sel: "demo:dev", data: null, timer: null, poll: null, webOk: null,
  view: "browser", size: "desktop", dock: false, who: "all", form: false, logs: {}, page: {}, con: null };

async function loadDemo() {
  const pid = state.pid;
  if (demo.pid !== pid) { closeScreens(); Object.assign(demo, { pid, sel: "demo:dev", who: "all", logs: {}, page: {} }); }
  const d = await api(`/api/projects/${pid}/sandboxes`).catch(() => null);
  if (d?.boxes.some((b) => b.url)) await checkWeb(d.web_port);
  if (pid !== state.pid || state.tab !== "demo") return;
  demo.data = d;
  if (d && !d.boxes.some((b) => b.key === demo.sel)) demo.sel = "demo:dev";
  renderSandboxes();
  clearTimeout(demo.timer);
  demo.timer = setTimeout(() => state.tab === "demo" && loadDemo(), 4000);
}
const webHost = (port) => `${location.protocol}//${location.hostname}:${port}`;
// Whether this browser reaches the port of the web UIs (it may not be published): without it the desktop is shown.
async function checkWeb(port) {
  if (demo.webOk) return;
  demo.webOk = await fetch(`${webHost(port)}/__loopsmith/ping`, { mode: "no-cors", signal: AbortSignal.timeout(2500) })
    .then(() => true, () => false);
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
  return s < 60 ? `${s}s` : s < 3600 ? `${Math.floor(s / 60)}m` : `${Math.floor(s / 3600)}h ${Math.floor(s % 3600 / 60)}m`;
};
const sbxTime = (t) => new Date(t * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
const svg = (d) => `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${d}"/></svg>`;
const SBX_ICON = {
  browser: "M3 5h18v14H3zM3 9h18M7 7h.01", console: "M4 17l6-6-6-6M12 19h8", desktop: "M3 4h18v12H3zM8 20h8M12 16v4",
  phone: "M7 3h10v18H7zM11 18h2", back: "M15 6l-6 6 6 6", forward: "M9 6l6 6-6 6", reload: "M20 11a8 8 0 1 0-2.3 5.7M20 4v7h-7",
  close: "M6 6l12 12M18 6L6 18", eye: AGENT_ID.reviewer[1],
  hand: "M8 13V5a2 2 0 0 1 4 0v6M12 11V4a2 2 0 0 1 4 0v7M16 10a2 2 0 0 1 4 0v4a7 7 0 0 1-7 7h-1a7 7 0 0 1-6-3l-2.5-4a2 2 0 0 1 3.3-2.2L8 14" };

// The agent in a box: the one that works in its lane, else whoever ran the last command.
function sbxAgent(b) {
  const f = b.kind === "feature" && featuresOf(state.project).find((x) => x.id === b.box);
  return (f && laneStage(state.project, f).agent) || (b.holders[0] && agentKey(b.holders[0].label)) || "";
}
function sbxNote(b) {
  if (b.waiting.length && !b.holders.length) return ["Waiting for a free sandbox", "warn"];
  if (b.holders.length || b.lane) return [b.doing + (b.holders[0] ? ` · ${sbxAgo(b.holders[0].since)}` : ""), ""];
  return [b.history[0] ? `Idle since ${sbxTime(b.history[0].t).slice(0, 5)}` : b.state === "off" ? "Not used yet" : b.doing || b.state, "idle"];
}
const isMine = (b) => b.kind === "demo";
const boxName = (b) => b.kind === "feature" ? `lane-${b.box.toLowerCase()}` : b.kind === "demo" ? "demo" : b.key.replace(":dev", "").replace(":", "-");
const holderName = (b) => { const a = sbxAgent(b); return a ? AGENT_ID[a][0] : b.holders[0] ? agentLabel(b.holders[0].label) : ""; };
const demoCode = (d) => d.demo.source ? `${d.demo.source} @ ${d.demo.commit}` : "";

// ---- the list -------------------------------------------------------------------------------------------------------
function sbxRow(b) {
  const a = sbxAgent(b), live = sbxState(b) === "run", [note, tone] = sbxNote(b);
  return `<button type="button" class="sbx-row" data-sbx="${esc(b.key)}" aria-pressed="${b.key === demo.sel}"><span class="sbx-mark ag-${a || "none"} ${live ? "live" : ""}">${live ? `<i class="halo"></i>` : ""}<i></i></span>
    <span><span class="sbx-id"><b>${esc(b.kind === "feature" ? b.box : b.title)}</b>${b.kind === "feature" ? `<em>${esc(boxName(b))}</em>` : ""}</span><small class="${tone}">${esc(note)}</small></span></button>`;
}
function demoCard(d) {
  const run = d.app.running;
  return `<button type="button" class="sbx-demo" data-sbx="demo:dev" aria-pressed="${demo.sel === "demo:dev"}"><span><b>Your demo</b><span class="sbx-app ${run ? "run" : ""}"><i></i>${run ? "running" : "not running"}</span></span>
    <small>${demoCode(d) ? `${esc(d.demo.source)} @ <span class="mono">${esc(d.demo.commit)}</span> · you control it` : "Latest verified code when you start it"}</small></button>`;
}
function renderSandboxes() {
  const d = demo.data;
  window.renderPhone?.();
  if (!d) { $("#sbx-list").innerHTML = `<p class="sbx-policy">Sandbox status not available.</p>`; return; }
  const lanes = d.boxes.filter((b) => b.kind === "feature"), other = d.boxes.filter((b) => !["feature", "demo"].includes(b.kind));
  const group = (title, list) => list.length ? `<span class="cap">${title}</span>${list.map(sbxRow).join("")}` : "";
  setHtml($("#sbx-demo"), demoCard(d));
  setHtml($("#sbx-list"), (group("Lane sandboxes", lanes) || `<span class="cap">Lane sandboxes</span><p class="sbx-policy">A lane gets its sandbox with the first command an agent runs in it.</p>`) + group("Project", other));
  $$(".sbx-side [data-sbx]").forEach((el) => el.onclick = () => { if (demo.sel !== el.dataset.sbx) demo.who = "all"; demo.sel = el.dataset.sbx; renderSandboxes(); });
  const b = d.boxes.find((x) => x.key === demo.sel) || d.boxes[0];
  renderSbxHead(b, d);
  renderSbxBar(b, d);
  renderDemoForm(b, d);
  renderScreen(b, d);
  $("#sbx-policy").classList.toggle("off", !d.enabled);
  setHtml($("#sbx-policy"), `<span>${d.limit ? `${d.in_use} of ${d.limit} sandboxes` : `${d.in_use} sandbox(es)`} in use, over all projects. A lane’s sandbox is removed when its feature ends.</span>
    ${d.enabled ? "" : `<b>Sandboxes are off${d.problem ? `: ${esc(d.problem)}` : ""}</b>: commands run on this machine, without a browser or desktop. <a href="#" data-goto="settings">Settings</a>`}`);
}

// ---- the one picked: head, views and actions ------------------------------------------------------------------------
function renderSbxHead(b, d) {
  const a = sbxAgent(b), mine = isMine(b);
  const note = mine ? (demoCode(d) ? `${demoCode(d)} · ${d.demo.source === "main" ? "latest verified code" : "work in progress"}` : "Start the app to try the latest verified code") : sbxNote(b)[0];
  setHtml($("#sbx-head"), `${a && !mine ? agentAvatar(a) : ""}<h2>${esc(b.kind === "feature" ? `${b.box} · ${boxName(b)}` : b.title)}</h2><span class="sbx-doing">${esc(note)}</span><span class="spacer"></span>
    <span class="sbx-mode ${mine ? "mine" : ""}">${svg(mine ? SBX_ICON.hand : SBX_ICON.eye)}${mine ? "You control" : "Watching · read-only"}</span>`);
}
const VIEWS = { browser: "Browser", console: "Console", desktop: "Desktop (VNC)" };
// What the sandbox can show, and what is shown: your pick where it has it; an app without a web UI starts on its desktop.
const sbxViews = (b) => b.url ? ["browser", "console", "desktop"] : ["console", "desktop"];
const sbxView = (b) => demo.view === "browser" && (!b.url || demo.webOk === false && !demo.picked) ? "desktop" : demo.view;

const desktopUrl = (b) => `/desktop/${encodeURIComponent(state.pid)}?box=${encodeURIComponent(b.key.replace(":dev", ""))}${isMine(b) ? "" : "&view=1"}`;
const webUrl = (b, to = "") => `${webHost(demo.data.web_port)}/__loopsmith/open/${encodeURIComponent(state.pid)}?box=${encodeURIComponent(b.key)}${to ? `&to=${encodeURIComponent(to)}` : ""}`;
const windowUrl = (b) => sbxView(b) === "browser" ? (demo.webOk && b.desktop ? webUrl(b) : "") : b.desktop ? desktopUrl(b) : "";

function renderSbxBar(b, d) {
  const cur = sbxView(b), run = d.app.running, win = windowUrl(b);
  const btn = (act, label, cls = "") => `<button type="button" class="hbtn ${cls}" data-act="${act}">${label}</button>`;
  setHtml($("#sbx-bar"), `<div class="sbx-views" role="tablist" aria-label="View">${sbxViews(b).map((v) =>
      `<button type="button" role="tab" data-view="${v}" aria-selected="${v === cur}">${svg(SBX_ICON[v])}${VIEWS[v]}</button>`).join("")}</div><span class="spacer"></span>
    ${win ? `<a class="hbtn" target="_blank" rel="noopener" href="${esc(win)}">Open in window</a>` : ""}${isMine(b)
      ? `${btn("form", "What it runs")}${btn("start", run ? "Restart app" : "Start app", run ? "" : "primary")}${run ? btn("stop", "Stop app", "danger") : ""}`
      : `${b.copyable ? btn("copy", "Copy into my demo") : ""}${b.stoppable ? btn("stopworker", "Stop worker", "danger") : ""}`}`);
  $$("#sbx-bar [data-view]").forEach((el) => el.onclick = () => { demo.view = el.dataset.view; demo.picked = true; renderSandboxes(); });
  const act = { start: startDemo, stop: stopDemo, copy: () => copyToDemo(b), stopworker: () => stopWorker(b), form: async () => { demo.form = !demo.form; renderSandboxes(); } };
  $$("#sbx-bar [data-act]").forEach((el) => el.onclick = guard(async () => {
    const label = el.textContent;
    el.disabled = true;
    if (el.dataset.act === "start") el.textContent = "Starting…";
    try { await act[el.dataset.act](); } finally { if (el.isConnected) { el.disabled = false; el.textContent = label; } }
  }));
}

// What the demo runs: command, address and code. Open before the first start, or when asked for.
function renderDemoForm(b, d) {
  const panel = $("#sbx-panel");
  panel.hidden = !(isMine(b) && (demo.form || !d.app.command));
  if (panel.hidden || panel.contains(document.activeElement)) return;  // leave it alone while the user is typing
  const a = d.app, cur = d.demo.source || "main", wip = d.boxes.filter((x) => x.kind === "feature");
  const val = (id, v) => { const el = $(id); return el?.dataset.touched ? el.value : v; };  // keep edits across refreshes
  const src = val("#demo-src", cur);
  if (!setHtml(panel, `<div class="sbx-form">
      <label>Start command<input id="app-cmd" class="mono" spellcheck="false" value="${esc(val("#app-cmd", a.command))}"></label>
      <label>Address in the sandbox<input id="app-url" class="mono" spellcheck="false" placeholder="empty: a desktop or command-line app" value="${esc(val("#app-url", a.url))}"></label>
      <label>Code to run<select id="demo-src"><option value="main"${src === "main" ? " selected" : ""}>Latest verified (main)</option>
        ${wip.map((x) => `<option value="${esc(x.box)}"${src === x.box ? " selected" : ""}>Work in progress (${esc(x.box)})</option>`).join("")}</select></label></div>
    <div class="sbx-foot"><span class="muted small">Every start makes a new sandbox with the code freshly checked out. The build loop goes on meanwhile.</span><span class="spacer"></span>
      <button type="button" class="hbtn small" id="app-reset" title="Plan default: ${esc(a.defaults.command || "(none)")}">Reset to plan</button></div>`)) return;
  const fields = ["#app-cmd", "#app-url", "#demo-src"];
  fields.forEach((s) => { $(s).oninput = () => { $(s).dataset.touched = "1"; }; });
  $("#app-reset").onclick = () => {
    const def = demo.data.app.defaults;
    [def.command, def.url, "main"].forEach((v, i) => { $(fields[i]).value = v; $(fields[i]).dataset.touched = "1"; });
  };
}

async function startDemo() {
  const d = demo.data, shown = !$("#sbx-panel").hidden && $("#app-cmd");
  const body = shown ? { command: $("#app-cmd").value, url: $("#app-url").value, source: $("#demo-src").value }
    : { command: d.app.command, url: d.app.url, source: d.demo.source || "main" };
  const pid = state.pid, r = await api(`/api/projects/${pid}/sandboxes/demo/app/start`, { method: "POST", body });
  if (pid !== state.pid) return;
  demo.data = r;
  if (r.boxes.some((x) => x.url)) await checkWeb(r.web_port);
  demo.logs["demo:dev"] = []; delete demo.page["demo:dev"];
  demo.sel = "demo:dev"; demo.form = false; document.activeElement?.blur();
  renderSandboxes();
  toast("App starting on a new sandbox: it shows here once it answers.");
}
async function stopDemo() {
  demo.data = await api(`/api/projects/${state.pid}/sandboxes/demo/app/stop`, { method: "POST" });
  renderSandboxes();
}
async function copyToDemo(b) {
  const source = b.kind === "feature" ? b.box : "main";
  demo.data = await api(`/api/projects/${state.pid}/sandboxes/demo/copy`, { method: "POST", body: { source } });
  demo.sel = "demo:dev"; renderSandboxes();
  toast(`Your demo now has ${source === "main" ? "the latest verified code" : `${source}'s work in progress`}: start the app.`);
}
async function stopWorker(b) {
  if (!confirm(`Stop the worker building ${b.box}? The other features go on; nothing new starts until you continue the loop.`)) return;
  demo.data = await api(`/api/projects/${state.pid}/sandboxes/lanes/${encodeURIComponent(b.box)}/stop`, { method: "POST" });
  renderSandboxes();
}

// ---- the views ------------------------------------------------------------------------------------------------------
// One pane per view in #sbx-screen, made when first shown and kept until its content is another one (key).
function screenPane(view, key, html, wire) {
  const box = $("#sbx-screen");
  let el = box.querySelector(`[data-pane="${view}"]`);
  if (!el) { el = document.createElement("div"); el.className = `sbx-pane ${view}`; el.dataset.pane = view; box.append(el); }
  if (el.dataset.key !== key) { el.innerHTML = html; el.dataset.key = key; wire?.(el); }
  return el;
}
const sbxEmpty = (title, text) => `<div class="demo-empty"><b>${title}</b><p>${text}</p></div>`;

function renderScreen(b, d) {
  const view = sbxView(b);
  $$("#sbx-screen [data-pane]").forEach((el) => { if (el.dataset.box !== b.key) el.remove(); });  // its connections close
  const pane = { browser: browserPane, console: consolePane, desktop: desktopPane }[view](b, d);
  pane.dataset.box = b.key;
  $$("#sbx-screen [data-pane]").forEach((el) => { el.hidden = el !== pane; });
  clearTimeout(demo.poll);
  if (view === "console") loadConsole(b);
}

function desktopPane(b, d) {
  if (b.desktop) {
    const note = isMine(b) ? "you have control" : `view only${holderName(b) ? ` · ${holderName(b)} has control` : ""}`;
    return screenPane("desktop", `${desktopUrl(b)}#${isMine(b) ? d.demo.at : note}`, `<div class="vnc-head"><i></i><span>VNC · ${esc(boxName(b))}</span><span class="spacer"></span><span>${esc(note)}</span></div>
      <iframe title="Live desktop of ${esc(b.title)}" src="${esc(desktopUrl(b))}"></iframe>`);
  }
  const [title, text] = !d.enabled ? ["Sandboxes are off", `Live desktops need per-project sandboxes. Turn them on in <a href="#" data-goto="settings">Settings</a>.`]
    : isMine(b) ? ["Start the app to see it here", "Every start makes a new sandbox with the code freshly checked out. The build loop is not affected."]
    : b.state === "not created" ? ["No sandbox yet", "It is made when an agent first runs a command in it."] : ["No desktop", `This sandbox is ${esc(b.state)}.`];
  return screenPane("desktop", title + text, sbxEmpty(title, text));
}

// Browser: the app's web UI with a toolbar; inspect.js inside the app reports its address and console.
function browserPane(b, d) {
  const mine = isMine(b), port = d.web_port;
  const off = demo.webOk === false ? ["Port " + port + " is not reachable from this browser", "Loopsmith serves the app's web UI from it. With Docker, publish it (the current docker-compose.yml does) and restart Loopsmith. Meanwhile, Desktop (VNC) shows the app."]
    : b.desktop ? null : mine ? ["Start the app to see it here", "Its web UI loads straight into this page."] : ["No app running", "The app shows here while an agent runs it in this sandbox."];
  if (off) return screenPane("browser", off[0], sbxEmpty(...off));
  const tool = (act, label) => `<button type="button" class="br-tool" data-br="${act}" aria-label="${label}">${svg(SBX_ICON[act])}</button>`;
  const el = screenPane("browser", `${b.key}#${mine ? d.demo.at : ""}`, `<div class="br-bar">${tool("back", "Back")}${tool("forward", "Forward")}${tool("reload", "Reload")}
      <form class="br-url"><i></i><input aria-label="Address" class="mono" spellcheck="false" autocapitalize="off" autocomplete="off" ${mine ? "" : "readonly"}></form>
      <div class="br-sizes" role="group" aria-label="Viewport"><button type="button" data-size="desktop" aria-label="Desktop width">${svg(SBX_ICON.desktop)}</button><button type="button" data-size="phone" aria-label="Phone width">${svg(SBX_ICON.phone)}</button></div>
      <button type="button" class="br-dock">${svg(SBX_ICON.console)}Console<em hidden></em></button></div>
    <div class="br-stage"><iframe title="Web UI of ${esc(b.title)}" sandbox="allow-scripts allow-same-origin allow-forms allow-popups allow-modals allow-downloads" src="${esc(webUrl(b))}"></iframe></div>
    <section class="br-con" aria-label="Browser console"><header><b>Browser console</b><span></span><span class="spacer"></span><button type="button" class="br-clear">Clear</button><button type="button" class="br-tool" aria-label="Close console">${svg(SBX_ICON.close)}</button></header><div class="br-log mono" tabindex="0"></div></section>`,
    (pane) => wireBrowser(pane, b));
  paintBrowser(el, b);
  return el;
}
function wireBrowser(el, b) {
  const frame = el.querySelector("iframe"), input = el.querySelector(".br-url input");
  const tell = (what) => frame.contentWindow.postMessage({ loopsmith: what }, webHost(demo.data.web_port));
  el.querySelectorAll("[data-br]").forEach((x) => x.onclick = () => {
    if (x.dataset.br === "reload" && !demo.page[b.key]) frame.src = webUrl(b);  // the app never answered: try again
    else tell(x.dataset.br);
  });
  el.querySelector("form").onsubmit = (e) => {
    e.preventDefault();
    if (input.readOnly) return;
    const to = input.value.trim().replace(/^(https?:\/\/)?(localhost|127\.0\.0\.1|0\.0\.0\.0)(:\d+)?/, "");
    input.blur();
    frame.src = webUrl(b, to.startsWith("/") ? to : `/${to}`);
  };
  const toggle = () => { demo.dock = !demo.dock; paintBrowser(el, b); };
  el.querySelector(".br-dock").onclick = el.querySelector(".br-con .br-tool").onclick = toggle;
  el.querySelector(".br-clear").onclick = () => { demo.logs[b.key] = []; paintBrowser(el, b); };
  el.querySelectorAll("[data-size]").forEach((x) => x.onclick = () => { demo.size = x.dataset.size; paintBrowser(el, b); });
}
function paintBrowser(el, b) {
  const page = demo.page[b.key], input = el.querySelector(".br-url input"), logs = demo.logs[b.key] || [];
  const base = (() => { try { return new URL(b.url).host; } catch { return ""; } })();
  if (document.activeElement !== input) input.value = page || isMine(b) ? base + (page?.path || "/") : "no app running";
  el.querySelector(".br-url").classList.toggle("on", !!page);
  el.querySelector('[data-br="back"]').disabled = !page?.back;
  el.querySelector('[data-br="forward"]').disabled = !page?.forward;
  el.querySelectorAll("[data-size]").forEach((x) => x.setAttribute("aria-pressed", x.dataset.size === demo.size));
  el.querySelector(".br-stage").classList.toggle("phone", demo.size === "phone");
  const count = (lvl) => logs.filter((g) => g.lvl === lvl).length, errors = count("error"), warnings = count("warn");
  const dock = el.querySelector(".br-dock"), badge = dock.querySelector("em");
  dock.setAttribute("aria-pressed", demo.dock);
  badge.hidden = !errors; badge.textContent = errors;
  const con = el.querySelector(".br-con");
  con.hidden = !demo.dock;
  if (!demo.dock) return;
  const n = (k, word) => `${k} ${word}${k === 1 ? "" : "s"}`;
  con.querySelector("header span").textContent = `${n(errors, "error")} · ${n(warnings, "warning")} · ${n(logs.length, "message")}`;
  showLog(con.querySelector(".br-log"), logs.map((g) => `<div class="${g.lvl}"><span>${sbxTime(g.t)}</span><b>${g.lvl}</b><span title="${esc(g.msg)}">${esc(g.msg)}</span></div>`).join("") || `<p>Nothing logged yet.</p>`);
}
// A log that follows its end unless the reader scrolled up.
function showLog(el, html, toEnd = false) {
  if (el._html === html) return;
  const end = toEnd || el._html === undefined || el.scrollTop + el.clientHeight >= el.scrollHeight - 30;
  el._html = html; el.innerHTML = html;
  if (end) el.scrollTop = el.scrollHeight;
}
const LOG_LEVELS = ["info", "warn", "error", "net"];
window.addEventListener("message", (e) => {  // from inspect.js; the app is an agent's code: only plain values are taken
  const el = $('#sbx-screen [data-pane="browser"]'), m = e.data, b = demo.data?.boxes.find((x) => x.key === el?.dataset.box);
  if (!b || !m?.loopsmith || e.source !== el.querySelector("iframe")?.contentWindow) return;
  if (m.loopsmith === "page") demo.page[b.key] = { path: String(m.path).slice(0, 2000), back: !!m.back, forward: !!m.forward };
  else if (m.loopsmith === "log" && LOG_LEVELS.includes(m.lvl)) {
    demo.logs[b.key] = [...(demo.logs[b.key] || []), { lvl: m.lvl, t: Number(m.t) || 0, msg: String(m.msg).slice(0, 2000) }].slice(-300);
  } else return;
  clearTimeout(demo.paint);  // an app that logs a lot is painted once per burst
  demo.paint = setTimeout(() => el.isConnected && paintBrowser(el, b), 60);
});

// Console: the commands of the sandbox, who ran them and what they printed; in your demo you can type your own.
function consolePane(b, d) {
  const mine = isMine(b), run = mine && b.desktop, holder = holderName(b);
  const shell = mine ? `demo${d.app.running ? ` $ ${d.app.command}` : ""}` : `${boxName(b)}${holder ? ` · ${holder} holds this sandbox` : ""}`;
  const note = mine ? "Start the app to type commands here." : holder ? `${holder} keeps control until its run ends. You are watching.` : "You are watching: agents run the commands here.";
  const el = screenPane("console", `${b.key}:${run}`, `<header><span class="mono"></span><span class="spacer"></span><span class="con-who" role="group" aria-label="Whose commands"></span></header>
    <div class="con-out mono" tabindex="0" aria-label="Console output"></div>
    ${run ? `<form class="con-in mono"><span>$</span><input class="mono" aria-label="Command to run in your demo" placeholder="Your demo · type commands here (each starts in /workspace)" autocomplete="off" autocapitalize="off" spellcheck="false"></form>`
      : `<footer>${svg(mine ? SBX_ICON.hand : SBX_ICON.eye)}<span></span></footer>`}`, (pane) => wireConsole(pane, b));
  el.querySelector("header .mono").textContent = shell;
  if (!run) el.querySelector("footer span").textContent = note;
  return el;
}
function wireConsole(el, b) {
  demo.con = null;
  const form = el.querySelector("form");
  if (form) form.onsubmit = guard(async (e) => {
    e.preventDefault();
    const input = form.querySelector("input"), command = input.value.trim(), pid = state.pid;
    if (!command || input.disabled) return;
    input.disabled = true;
    try {
      const c = await api(`/api/projects/${pid}/sandboxes/demo/console`, { method: "POST", body: { command } });
      input.value = "";
      if (el.isConnected) { demo.con = c; paintConsole(el, b, true); }
    } finally { input.disabled = false; input.focus(); }
  });
}
async function loadConsole(b) {
  const pid = state.pid, el = $('#sbx-screen [data-pane="console"]');
  const c = await api(`/api/projects/${pid}/sandboxes/console?box=${encodeURIComponent(b.key)}`).catch(() => null);
  if (!el?.isConnected || el.hidden || pid !== state.pid || el.dataset.box !== b.key) return;
  if (c) { demo.con = c; paintConsole(el, b); }
  clearTimeout(demo.poll);
  demo.poll = setTimeout(() => loadConsole(b), 2000);
}
const conWho = (by) => by === "you" ? "You" : agentLabel(by);
function conLines(c, d, b) {
  const lines = [], add = (t, who, by, text, cls = "") => lines.push({ t, who, by, text, cls });
  if (isMine(b) && c.app) {
    add(d.demo.at, "App", "", `$ ${d.app.command}`, "cmd");
    c.app.trimEnd().split("\n").forEach((x) => add(0, "App", "", x));
  }
  for (const h of c.commands) {
    const who = conWho(h.by);
    add(h.t, who, h.by, `$ ${h.cmd}`, "cmd");
    if (h.out.trim()) h.out.trimEnd().split("\n").forEach((x) => add(0, who, h.by, x));
    if (h.exit === null) add(0, who, h.by, "running…", "note");
    else if (h.exit) add(0, who, h.by, `exit ${h.exit}`, "bad");
    else if (!h.out.trim()) add(0, who, h.by, "exit 0", "ok");
  }
  return lines;
}
function paintConsole(el, b, toEnd = false) {
  const c = demo.con;
  if (!c) return;
  const lines = conLines(c, demo.data, b), people = [...new Map(lines.map((l) => [l.who, l.by])).entries()];
  if (demo.who !== "all" && !people.some(([w]) => w === demo.who)) demo.who = "all";
  const chip = (w, by) => `<button type="button" data-who="${esc(w)}" aria-pressed="${demo.who === w}" class="ag-${agentKey(by) || "none"}"><i></i>${w === "all" ? "All" : esc(w)}</button>`;
  setHtml(el.querySelector(".con-who"), chip("all", "") + (people.length > 1 ? people.map(([w, by]) => chip(w, by)).join("") : ""));
  el.querySelectorAll("[data-who]").forEach((x) => x.onclick = () => { demo.who = x.dataset.who; paintConsole(el, b, true); });
  const line = (l) => `<div class="${l.cls}"><span>${l.t ? sbxTime(l.t) : ""}</span><b class="ag-${agentKey(l.by) || "none"}">${esc(l.who)}</b><span>${esc(l.text)}</span></div>`;
  showLog(el.querySelector(".con-out"), lines.filter((l) => demo.who === "all" || l.who === demo.who).map(line).join("")
    || `<p>${isMine(b) ? "Nothing printed yet. Start the app to see its output here." : "No commands yet."}</p>`, toEnd);
}

// Leaving the tab closes the connections.
function closeDemo() {
  clearTimeout(demo.timer);
  closeScreens();
}
function closeScreens() {
  clearTimeout(demo.poll);
  demo.webOk = null;
  const box = $("#sbx-screen"); if (box) box.innerHTML = "";
}

window.loadDemo = loadDemo;
window.closeDemo = closeDemo;
