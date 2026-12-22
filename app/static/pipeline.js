// The banner that says what comes next or what waits for you (Lanes tab), and the progress chart (Quality tab).
// Uses helpers from app.js ($, $$, esc, api, state, switchTab).

function renderPipeline(p, sessions) {
  renderNextStep(p, sessions);
  renderChart(p);
}

function renderNextStep(p, sessions) {
  const reqs = p.requirements, failing = reqs.filter((r) => r.result && !r.result.passed);
  const chatBusy = (sessions || []).some((s) => s.status === "working" || s.status === "queued");
  const waitingChat = (sessions || []).find((s) => s.status === "blocked") || (sessions || []).find((s) => s.status === "waiting");
  const btn = (label, act, cls = "primary") => `<button class="btn ${cls === "ghost" ? "" : cls}" data-next="${act}">${label}</button>`;
  let title, text, actions = "";
  if (window.renderClarifications?.(p)) return;
  let tone = "next";  // next: a suggestion · attention: something waits for you · ok: nothing to do
  if (p.running) {
    tone = "ok"; title = "Nothing needs you right now";
    text = p.queued ? `The loop is queued: it ${esc(p.queued)}.` : "The loop is running.";
  } else if (chatBusy) {
    title = "The assistant is answering"; text = "It is working on your last message in Chat.";
    actions = btn("Open chat", "chat");
  } else if (waitingChat && !(p.status === "needs_attention")) {
    title = "Waiting for your answer";
    text = waitingChat.status === "blocked"
      ? `The ${waitingChat.mode} chat “${esc(waitingChat.title.slice(0, 60))}” asked you questions and waits for the answers.`
      : `The ${waitingChat.mode} chat “${esc(waitingChat.title.slice(0, 60))}” is waiting for your reply.`;
    actions = btn("Open chat", `chat:${waitingChat.id}`);
  } else if (p.exploiter === "only") {
    const found = (p.exploits || []).filter((x) => ["open", "noted"].includes(x.status)).length;
    title = found ? `The exploiter broke the app ${found === 1 ? "once" : `${found} times`}` : p.status === "done" ? "The app held" : "Not attacked yet";
    text = esc(p.phase_detail || "") + (found ? ". To have them fixed, switch the project to building on the Exploitation tab." : "");
    actions = (found ? btn("Open exploits", "exploitation") : "") + btn(p.attacks ? "Attack again" : "Attack", "build", found ? "ghost" : "primary");
  } else if (!reqs.length) {
    title = "Describe what to build";
    text = "In a chat, @requirements asks what the product must do and writes it down, one short file per requirement. Agree the stories on the Requirements page: only what you agreed is built.";
    actions = btn("Open the chat", "newchat") + btn("Requirements", "requirements", "ghost");
  } else if (p.status === "done" && reqs.every((r) => r.result?.passed)) {
    title = "All requirements verified ✓";
    text = `${reqs.length} of ${reqs.length} met. Add or change requirements to continue.`;
    actions = btn("Open files", "files", "") + btn("Write a requirement", "newchat", "ghost");
  } else if (p.status === "done") {
    const open = reqs.filter((r) => !r.result?.passed);
    title = `${open.length} requirement${open.length === 1 ? "" : "s"} not verified yet`;
    text = `${reqs.length - open.length} of ${reqs.length} met. ${open.map((r) => esc(r.id)).join(", ")} ${open.length === 1 ? "was" : "were"} added or changed after the last run.`;
    actions = btn("Continue loop", "build") + btn(`Open ${esc(open[0].id)}`, `req:${open[0].id}`, "ghost");
  } else if (p.status === "needs_attention" && (p.plan?.features || []).some((x) => x.status === "active")) {
    const sp = p.plan.features.find((x) => x.id === p.halted) || p.plan.features.find((x) => x.status === "active");
    title = `${esc(sp.id)} · ${esc(laneName(sp))} waits for you`;
    text = `${esc(p.phase_detail || "")} The stories after it wait, unless you skip it.`;
    actions = btn("Keep building", "build") + (sp.id === "F0" ? "" : btn(`Skip ${esc(sp.id)}`, `skip:${sp.id}`, "ghost")) + btn(`Open ${esc(sp.id)}`, `lane:${sp.id}`, "ghost");
  } else if (p.status === "needs_attention" && !failing.length) {
    title = "Requirements met, but gates still failing";
    text = `${esc(p.phase_detail || "")} Open the Quality tab for the findings, or relax the gate in the project's Guidance tab.`;
    actions = btn("Open quality", "quality") + btn("Continue loop", "build", "ghost");
  } else if (p.status === "needs_attention") {
    title = `${failing.length} requirement${failing.length === 1 ? "" : "s"} still failing`;
    text = `After ${p.iteration} iterations. Each one shows its test output and reviewer notes.`;
    actions = btn("Continue loop", "build") + (failing[0] ? btn(`Open ${failing[0].id}`, `req:${failing[0].id}`, "ghost") : "");
  } else if (p.status === "error") {
    title = "The loop hit an error"; text = esc(p.phase_detail || ""); actions = btn("Retry", "build");
  } else if (p.status === "stopped" || p.iteration || p.plan) {
    title = "Paused"; text = esc(p.phase_detail || "Continue where it stopped."); actions = btn("Continue loop", "build");
  } else {
    title = "Ready to build";
    text = `${reqs.length} requirement${reqs.length === 1 ? "" : "s"} agreed. The stories are built one after the other, in the order you agreed them.`;
    actions = btn("Run loop", "build") + btn("Open the chat", "chat", "ghost");
  }
  if (waitingChat || ["needs_attention", "error"].includes(p.status)) tone = "attention";
  if (tone === "ok") { setHtml($("#next-step"), ""); return; }  // running and nothing waits for you: no banner
  const icon = tone === "attention"
    ? `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 8v5M12 16.5v.01"/></svg>`
    : `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12h14M13 6l6 6-6 6"/></svg>`;
  setHtml($("#next-step"), `<div class="banner ${tone}" role="${tone === "attention" ? "alert" : "status"}">${icon}<div class="banner-copy">
      <strong>${title}${/[\w)]$/.test(title) ? "." : ""}</strong> <span>${text}</span></div>${actions ? `<div class="title-actions">${actions}</div>` : ""}</div>`);
  $$("#next-step [data-next]").forEach((b) => b.onclick = () => {
    const a = b.dataset.next;
    if (a === "build") $("#btn-build").click();
    else if (a === "stop") $("#btn-stop").click();
    else if (a === "chat") switchTab("chat");
    else if (a.startsWith("chat:")) { switchTab("chat"); window.loadSession?.(a.slice(5)); }
    else if (a === "newchat") window.newSession?.("requirements");
    else if (a === "files") switchTab("code");
    else if (["quality", "exploitation", "requirements"].includes(a)) switchTab(a);
    else if (a.startsWith("req:")) window.openReq?.(a.slice(4));
    else if (a.startsWith("lane:")) openLane(a.slice(5));
    else if (a.startsWith("skip:")) {
      const sid = a.slice(5);
      if (!confirm(`Skip ${sid}? The loop goes on with the next story. What was built of it stays on its branch, out of the development branch, until you reopen it.`)) return;
      api(`/api/projects/${state.pid}/features/${sid}/skip`, { method: "POST" })
        .then((pr) => { state.project = pr; toast(`${sid} skipped: continue the loop`); window.refreshProject?.(true); })
        .catch((e) => toast(e.message, true));
    }
  });
}

function renderChart(p) {
  const all = p.history || [], total = p.requirements.length || 1;
  if (!all.length) { $("#pipe-chart").innerHTML = `<p class="muted">Appears after the first verification round.</p>`; return; }
  const W = 420, H = 150, pad = 26;
  const h = all.slice(-Math.floor((W - pad - 8) / 10));  // the latest rounds that fit, each bar at least 4 wide
  const bw = Math.min(36, (W - pad - 8) / h.length - 6), every = Math.ceil(h.length / 12);  // labels that do not overlap
  let svg = "";
  for (let k = 0; k <= 4; k++) {
    const yy = H - pad - (H - pad - 8) * k / 4;
    svg += `<line class="gridl" x1="${pad}" x2="${W}" y1="${yy}" y2="${yy}"/><text x="${pad - 4}" y="${yy + 4}" text-anchor="end">${Math.round(total * k / 4)}</text>`;
  }
  h.forEach((it, i) => {
    const x0 = pad + 6 + i * (bw + 6), ok = it.passed.length, bad = it.failed.length, sc = (H - pad - 8) / total;
    svg += `<rect class="bad" x="${x0}" y="${H - pad - (ok + bad) * sc}" width="${bw}" height="${bad * sc}" rx="2"><title>iteration ${it.iteration}: failing ${it.failed.join(", ")}</title></rect>
      <rect class="ok" x="${x0}" y="${H - pad - ok * sc}" width="${bw}" height="${ok * sc}" rx="2"><title>iteration ${it.iteration}: ${ok}/${ok + bad} met</title></rect>
      ${(h.length - 1 - i) % every ? "" : `<text x="${x0 + bw / 2}" y="${H - pad + 14}" text-anchor="middle">${it.iteration}</text>`}`;
  });
  setHtml($("#pipe-chart"), `<div class="chart"><svg viewBox="0 0 ${W} ${H}">${svg}</svg></div>`);
}

function setActivity(e) {
  if (!e?.role) return;
  const what = e.kind === "tool" ? e.text : e.kind === "tool_result" ? `↳ ${e.text.split("\n")[0]}` : e.text.split("\n")[0];
  $("#pipe-activity").innerHTML = `<b>${esc(e.role)}</b> ${esc(what.slice(0, 200))}`;
  $("#pipe-activity").title = what;
}

window.renderPipeline = renderPipeline;
window.setActivity = setActivity;
