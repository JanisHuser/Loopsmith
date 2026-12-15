// Graphical pipeline for the Loop tab: flow diagram, requirement tiles, progress chart, live activity.
// Uses helpers from app.js ($, $$, esc, api, state, switchTab).

const STAGES = [
  { id: "chat", label: "Req. chat" },
  { id: "spec", label: "Requirements" },
  { id: "plan", label: "Plan & contract" },
  { id: "checks", label: "Locked checks" },
  { id: "build", label: "Build" },
  { id: "verify", label: "Verify" },
  { id: "done", label: "Done" },
];

function pipelineState(p, sessions) {
  const reqs = p.requirements || [];
  const auto = reqs.filter((r) => r.verification === "automated");
  const withCheck = auto.filter((r) => r.check);
  const tasks = p.plan?.tasks || [];
  const passed = reqs.filter((r) => r.result?.passed).length;
  const reqChats = (sessions || []).filter((s) => s.mode === "requirements");
  const chatBusy = reqChats.some((s) => s.status === "working" || s.busy);
  const chatWaiting = reqChats.some((s) => s.status === "waiting");
  const chatDone = reqChats.some((s) => s.status === "done");
  const st = p.status;
  // Where the work stands, independent of whether something is running right now.
  const progress = !reqs.length ? "chat" : !p.plan ? "spec" : withCheck.length < auto.length ? "checks"
    : !p.built ? "build" : st === "done" ? "done" : "verify";
  let active = progress, mode = "halted";
  if (chatBusy) { active = "chat"; mode = "active"; }
  else if (chatWaiting && !p.running && !p.plan) { active = "chat"; mode = "wait"; }
  else if (st === "requirements" || st === "analysis") { active = "spec"; mode = "active"; }
  else if (st === "planning") { active = "plan"; mode = "active"; }
  else if (st === "testing") { active = "checks"; mode = "active"; }
  else if (st === "building") { active = p.built ? "fix" : "build"; mode = "active"; }
  else if (st === "verifying") { active = "verify"; mode = "active"; }
  else if (st === "done") { active = "done"; mode = "past"; }
  else if (st === "needs_attention") { active = "verify"; mode = "fail"; }
  else if (st === "awaiting_approval") { mode = "wait"; }
  else if (st === "draft") { active = reqs.length ? "spec" : "chat"; mode = "wait"; }
  const sub = {
    chat: chatBusy ? "assistant working…" : chatWaiting ? "waiting for you" : reqChats.some((s) => s.status === "idle") ? "nothing open" : chatDone ? "done ✓" : reqChats.length ? "draft" : "not started",
    spec: reqs.length ? `${reqs.length} requirements` : "empty",
    plan: p.plan ? ((p.plan.stack || "").length > 18 ? p.plan.stack.slice(0, 17) + "…" : p.plan.stack) : "—",
    checks: auto.length ? `${withCheck.length}/${auto.length} written` : "—",
    build: featureSub(p.plan) || (tasks.length ? `${tasks.filter((t) => t.done).length}/${tasks.length} tasks` : "—"),
    verify: p.history?.length ? `${passed}/${reqs.length} met` : "—",
    done: st === "done" ? "all verified ✓" : "",
    fix: p.iteration ? `iteration ${p.iteration}` : "fix failures",
  };
  return { active, mode, sub, order: STAGES.map((s) => s.id), iteration: p.iteration || 0 };
}

function featureSub(plan) {
  const sp = plan?.features; if (!sp) return "";
  const finished = sp.filter((s) => s.status === "done" || s.status === "carried").length;
  const cur = sp.filter((s) => s.status === "active").map((s) => s.id);
  return cur.length ? `feature${cur.length > 1 ? "s" : ""} ${cur.join(", ")} (${finished}/${sp.length})` : `${finished}/${sp.length} features`;
}

function renderPipeline(p, sessions) {
  const ps = pipelineState(p, sessions);
  renderNextStep(p, ps, sessions);
  renderChart(p);
}

function renderNextStep(p, ps, sessions) {
  const reqs = p.requirements, failing = reqs.filter((r) => r.result && !r.result.passed);
  const chatBusy = (sessions || []).some((s) => s.status === "working" || s.status === "queued");
  const waitingChat = (sessions || []).find((s) => s.status === "blocked") || (sessions || []).find((s) => s.status === "waiting");
  const btn = (label, act, cls = "primary") => `<button class="btn ${cls === "ghost" ? "" : cls}" data-next="${act}">${label}</button>`;
  let title, text, actions = "";
  if (window.renderApproval?.(p) || window.renderClarifications?.(p)) return;
  let tone = "next";  // next: a suggestion · attention: something waits for you · ok: nothing to do
  const openQs = p.concept?.open_questions?.length || 0;
  if (openQs && !["needs_attention", "error"].includes(p.status)) {
    tone = "attention";
    title = `${openQs} discovery question${openQs === 1 ? " needs" : "s need"} your answer`;
    text = p.running ? "The loop keeps running; @thinker uses your answers in the next draft." : "Answer them in a chat with @thinker before you run the loop.";
    actions = btn("Answer in chat", "questions");
  } else if (p.running) {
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
    text = "In a chat, @thinker interviews you and writes user stories; Draft writes them from the description.";
    actions = btn("Chat with @thinker", "newchat") + btn("Draft from description", "draft", "ghost");
  } else if (p.status === "done" && reqs.every((r) => r.result?.passed)) {
    title = "All requirements verified ✓";
    text = `${reqs.length} of ${reqs.length} met. Add or change requirements to continue.`;
    actions = btn("Open files", "files", "") + btn("Add story", "add", "ghost");
  } else if (p.status === "done") {
    const open = reqs.filter((r) => !r.result?.passed);
    title = `${open.length} requirement${open.length === 1 ? "" : "s"} not verified yet`;
    text = `${reqs.length - open.length} of ${reqs.length} met. ${open.map((r) => esc(r.id)).join(", ")} ${open.length === 1 ? "was" : "were"} added or changed after the last run.`;
    actions = btn("Continue loop", "build") + btn(`Open ${esc(open[0].id)}`, `req:${open[0].id}`, "ghost");
  } else if (p.status === "needs_attention" && (p.plan?.features || []).some((x) => x.status === "active")) {
    const sp = p.plan.features.find((x) => x.id === p.halted) || p.plan.features.find((x) => x.status === "active");
    title = `Feature ${esc(sp.id)} fails QA`;
    text = `${esc(p.phase_detail || "")} No new feature starts until this one passes, unless you skip it; features already running finish.`;
    actions = btn("Keep building", "build") + btn(`Skip feature ${esc(sp.id)}`, `skip:${sp.id}`, "ghost") + btn(`Open ${esc(sp.id)}`, `lane:${sp.id}`, "ghost");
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
  } else if (p.plan && p.plan_reqs && reqs.filter((r) => !p.plan_reqs.includes(r.id)).length * 2 >= reqs.length) {
    title = "Requirements changed a lot since planning";
    text = "Over half of the requirements are newer than the plan. Start over if the architecture no longer fits.";
    actions = btn("Continue loop", "build") + btn("Start over with new plan", "replan", "ghost");
  } else if (p.status === "stopped" || p.iteration || p.plan) {
    title = "Paused"; text = esc(p.phase_detail || "Continue where it stopped."); actions = btn("Continue loop", "build");
  } else {
    title = "Review the requirements, then build";
    text = `${reqs.length} requirements. Make every acceptance criterion concrete and checkable, then run the loop.`;
    actions = btn("Run loop", "build") + btn("Refine in a chat", "chat", "ghost");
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
    else if (a === "draft") { switchTab("stories"); $("#btn-draft").click(); }
    else if (a === "files") switchTab("code");
    else if (["quality", "exploitation"].includes(a)) switchTab(a);
    else if (a === "add") { switchTab("stories"); $("#btn-add-story").click(); }
    else if (a === "replan") $("#btn-replan").click();
    else if (a.startsWith("req:")) window.openReq?.(a.slice(4));
    else if (a.startsWith("lane:")) openLane(a.slice(5));
    else if (a === "questions") window.discussOpenQuestions?.();
    else if (a.startsWith("skip:")) {
      const sid = a.slice(5);
      if (!confirm(`Skip feature ${sid}? Its open tickets are marked failed and the loop moves on to the next feature.`)) return;
      api(`/api/projects/${state.pid}/features/${sid}/skip`, { method: "POST" })
        .then((pr) => { state.project = pr; toast(`Feature ${sid} skipped: continue the loop`); window.refreshProject?.(true); })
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
