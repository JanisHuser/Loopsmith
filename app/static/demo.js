// Demo tab: start the project's app on the sandbox desktop and use it live (noVNC, embedded).
// Uses helpers from app.js ($, esc, api, guard, toast, state, refreshProject).
// The embedded desktop holds a VNC connection, so it only exists while this tab is open.

const demo = { pid: null };

async function loadDemo() {
  const pid = state.pid;
  const [s, a] = await Promise.all([api(`/api/projects/${pid}/sandbox`).catch(() => null),
    api(`/api/projects/${pid}/app`).catch(() => null)]);
  if (pid !== state.pid || state.tab !== "demo") return;
  renderDemoControls(s, a);
  renderDemoScreen(s);
}

function renderDemoControls(s, a) {
  const ok = s?.sandboxed && a;
  $("#demo-controls").hidden = !ok;
  if (!ok) return;
  const cmd = $("#app-cmd"), url = $("#app-url");
  if (!cmd.dataset.touched) cmd.value = a.command;
  if (!url.dataset.touched) url.value = a.url;
  [cmd, url].forEach((i) => i.oninput = () => i.dataset.touched = "1");
  $("#app-default").textContent = a.custom
    ? `Plan default: ${a.defaults.command || "(none)"}${a.defaults.url ? " · " + a.defaults.url : ""}`
    : "From the plan's setup and run commands.";
  $("#app-stop").hidden = !a.running;
  $("#app-start").textContent = a.running ? "↻ Restart app" : "▶ Start app";
  $("#demo-status").textContent = a.running ? "App running" : a.command ? "App not running" : "";
  $("#demo-status").className = `state ${a.running ? "pass" : ""}`;
  if (!a.command) { $("#app-cfg").hidden = false; $("#demo-status").textContent = "The plan has no run command yet: enter one."; }
}

function renderDemoScreen(s) {
  const box = $("#demo-screen"), pid = state.pid;
  const live = s?.sandboxed && s.desktop;
  $("#demo-open").hidden = !live;
  $("#demo-open").href = `/desktop/${encodeURIComponent(pid)}`;
  if (live) {
    if (demo.pid === pid && box.querySelector("iframe")) return;  // keep the running VNC session
    demo.pid = pid;
    box.innerHTML = `<iframe title="Live sandbox desktop" src="/desktop/${encodeURIComponent(pid)}"></iframe>`;
    return;
  }
  demo.pid = null;
  box.innerHTML = `<div class="demo-empty muted">${!s ? "Sandbox status not available."
    : !s.sandboxed ? `The demo runs on the project's sandbox desktop. Turn on per-project sandboxes in <a href="#" data-goto="settings">Settings</a>.`
    : s.state === "running" ? "This sandbox has no desktop. Reset it under Code → Sandbox."
    : "The sandbox is not running. ▶ Start app starts it."}</div>`;
}

// Leaving the tab closes the VNC connection.
function closeDemo() {
  demo.pid = null;
  const box = $("#demo-screen"); if (box) box.innerHTML = "";
}

$("#app-edit").onclick = () => { $("#app-cfg").hidden = !$("#app-cfg").hidden; };
$("#app-start").onclick = guard(async () => {
  if (state.project?.running) throw new Error("Stop the build loop first: it starts the app itself to verify it.");
  const pid = state.pid, cmd = $("#app-cmd"), url = $("#app-url");
  $("#app-start").disabled = true; $("#demo-status").textContent = "Starting…";
  try {
    const r = await api(`/api/projects/${pid}/app/start`, { method: "POST", body: { command: cmd.value, url: url.value } });
    cmd.dataset.touched = ""; url.dataset.touched = "";
    toast(r.url ? `App starting: ${r.url} opens in the sandbox browser when ready.` : "App started on the sandbox desktop.");
  } finally { $("#app-start").disabled = false; }
  loadDemo();
});
$("#app-stop").onclick = guard(async () => {
  await api(`/api/projects/${state.pid}/app/stop`, { method: "POST" }); loadDemo();
});

window.loadDemo = loadDemo;
window.closeDemo = closeDemo;
