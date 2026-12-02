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
  else if (st === "requirements") { active = "spec"; mode = "active"; }
  else if (st === "planning") { active = "plan"; mode = "active"; }
  else if (st === "testing") { active = "checks"; mode = "active"; }
  else if (st === "building") { active = p.built ? "fix" : "build"; mode = "active"; }
  else if (st === "verifying") { active = "verify"; mode = "active"; }
  else if (st === "done") { active = "done"; mode = "past"; }
  else if (st === "needs_attention") { active = "verify"; mode = "fail"; }
  else if (st === "awaiting_approval") { mode = "wait"; }
  else if (st === "draft") { active = reqs.length ? "spec" : "chat"; mode = "wait"; }
  const sub = {
    chat: chatBusy ? "assistant working…" : chatWaiting ? "waiting for you" : chatDone ? "done ✓" : reqChats.length ? "draft" : "not started",
    spec: reqs.length ? `${reqs.length} requirements` : "empty",
    plan: p.plan ? ((p.plan.stack || "").length > 18 ? p.plan.stack.slice(0, 17) + "…" : p.plan.stack) : "—",
    checks: auto.length ? `${withCheck.length}/${auto.length} written` : "—",
    build: sprintSub(p.plan) || (tasks.length ? `${tasks.filter((t) => t.done).length}/${tasks.length} tasks` : "—"),
    verify: p.history?.length ? `${passed}/${reqs.length} met` : "—",
    done: st === "done" ? "all verified ✓" : "",
    fix: p.iteration ? `iteration ${p.iteration}` : "fix failures",
  };
  return { active, mode, sub, order: STAGES.map((s) => s.id), iteration: p.iteration || 0 };
}

function sprintSub(plan) {
  const sp = plan?.sprints; if (!sp) return "";
  const finished = sp.filter((s) => s.status === "done" || s.status === "carried").length;
  const cur = sp.find((s) => s.status === "active");
  return cur ? `sprint ${cur.id} (${finished}/${sp.length})` : `${finished}/${sp.length} sprints`;
}

// usage phase -> pipeline stage
const PHASE_STAGE = { "chat-requirements": "chat", requirements: "spec", planning: "plan", scrum: "build", verifier: "checks",
  builder: "build", reviewer: "verify", fixer: "fix" };
function stageCost(usage) {
  const out = {};
  if (!usage) return out;
  for (const [phase, a] of Object.entries(usage.by_phase || {})) {
    const st = PHASE_STAGE[phase]; if (!st) continue;
    const o = out[st] ||= { tokens: 0, secs: 0 };
    o.tokens += a.tokens;
    // real time from the step log where available (includes running tests); chats only have model time
    o.secs += usage.phase_wall_s?.[phase] ?? a.ms / 1000;
  }
  return out;
}
const fmtCost = (c) => c ? `${ktok(c.tokens)} tok · ${dur(c.secs)}` : "";

function renderPipeline(p, sessions, usage) {
  const ps = pipelineState(p, sessions);
  const cost = stageCost(usage);
  const W = 1000, nodeW = 124, nodeH = 70, y = 24, gap = (W - 20 - nodeW * STAGES.length) / (STAGES.length - 1);
  const x = (i) => 10 + i * (nodeW + gap);
  const idx = (id) => ps.order.indexOf(id);
  const activeIdx = ps.active === "fix" ? idx("verify") : idx(ps.active);
  const cls = (id) => {
    const i = idx(id);
    if (id === ps.active) return ps.mode;
    if (ps.active === "fix" && id === "verify") return "past";
    if (ps.mode === "past" || i < activeIdx) return "past";
    return "idle";
  };
  const node = (id, label, sub, nx, ny, c) => `<g class="node ${c}" data-stage="${id}">
      <title>${esc(label)}${cost[id] ? ` · ${num(cost[id].tokens)} tokens · ${dur(cost[id].secs)} real time` : ""}</title>
      <rect x="${nx}" y="${ny}" width="${nodeW}" height="${nodeH}" rx="10"/>
      <text x="${nx + nodeW / 2}" y="${ny + 22}" text-anchor="middle">${esc(label)}</text>
      <text class="sub" x="${nx + nodeW / 2}" y="${ny + 39}" text-anchor="middle">${esc(sub)}</text>
      <text class="sub cost" x="${nx + nodeW / 2}" y="${ny + 57}" text-anchor="middle">${esc(fmtCost(cost[id]))}</text></g>`;
  const arrow = (x1, y1, x2, y2, c) => `<path class="edge ${c}" d="M${x1} ${y1} L${x2 - 7} ${y2}"/>
      <polygon class="ah ${c}" points="${x2},${y2} ${x2 - 9},${y2 - 5} ${x2 - 9},${y2 + 5}"/>`;
  let svg = "";
  STAGES.forEach((s, i) => {
    if (i < STAGES.length - 1) {
      const c = i < activeIdx || ps.mode === "past" ? "past" : i === activeIdx && ps.mode === "active" ? "flow" : "";
      svg += arrow(x(i) + nodeW, y + nodeH / 2, x(i + 1), y + nodeH / 2, c);
    }
  });
  // fix loop under "Verify": verify -> fix -> verify
  const vx = x(idx("verify")), fy = y + nodeH + 46, fx = vx;
  const loopActive = ps.active === "fix" || (ps.active === "verify" && ps.iteration > 0);
  const lc = loopActive ? (ps.mode === "active" ? "flow" : "loop") : ps.iteration ? "loop" : "";
  svg += `<path class="edge ${lc}" d="M${vx + 30} ${y + nodeH} C ${vx + 30} ${y + nodeH + 24}, ${vx + 10} ${fy - 20}, ${vx + 24} ${fy - 3}"/>
    <polygon class="ah ${lc}" points="${vx + 26},${fy} ${vx + 18},${fy - 9} ${vx + 29},${fy - 8}"/>
    <path class="edge ${lc}" d="M${vx + nodeW - 30} ${fy} C ${vx + nodeW - 16} ${fy - 20}, ${vx + nodeW - 30} ${y + nodeH + 24}, ${vx + nodeW - 30} ${y + nodeH + 8}"/>
    <polygon class="ah ${lc}" points="${vx + nodeW - 30},${y + nodeH + 1} ${vx + nodeW - 35},${y + nodeH + 10} ${vx + nodeW - 25},${y + nodeH + 10}"/>`;
  svg += `<text class="looplabel" x="${vx - 10}" y="${fy + nodeH / 2 + 4}" text-anchor="end">⟲ ${ps.iteration ? `iteration ${ps.iteration}` : "loop until verified"}</text>`;
  STAGES.forEach((s, i) => { svg += node(s.id, s.label, ps.sub[s.id], x(i), y, cls(s.id)); });
  svg += node("fix", "Fix failures", ps.sub.fix, fx, fy, ps.active === "fix" ? ps.mode : ps.iteration ? "past" : "idle");
  // "requirements chat" feeds back into spec when the user edits later
  $("#pipe-flow").innerHTML = `<svg viewBox="0 0 ${W} ${fy + nodeH + 10}" role="img" aria-label="Pipeline: currently ${esc(ps.active)}">${svg}</svg>`;
  $$("#pipe-flow [data-stage]").forEach((g) => g.onclick = () => {
    const st = g.dataset.stage;
    if (st === "chat") switchTab("chat");
    else if (st === "plan") { $("#plan-box").open = true; $("#plan-box").scrollIntoView({ behavior: "smooth" }); }
    else $("#req-pane").scrollIntoView({ behavior: "smooth", block: "start" });
  });
  $$("#pipe-flow [data-stage]").forEach((g) => g.style.cursor = "pointer");
  renderNextStep(p, ps, sessions);
  renderChart(p);
}

function renderTiles(p) {
  if (!$("#pipe-tiles")) return;
  const working = (p.running && (p.phase_detail || "").match(/REQ-\d+/)) ? p.phase_detail.match(/REQ-\d+/)[0] : null;
  $("#pipe-tiles").innerHTML = p.requirements.map((r) => {
    const st = r.result ? (r.result.passed ? "pass" : "fail") : "";
    const what = r.result ? (r.result.passed ? "verified" : r.result.check && !r.result.check.passed ? "check fails" : "review fails")
      : r.check?.command ? "check ready" : r.verification === "review" ? "review only" : "no check yet";
    return `<div class="tile ${st} ${r.id === working ? "active" : ""}" title="${esc(r.title)}\n${esc(r.check?.command || "")}" data-req="${esc(r.id)}">
      <b>${esc(r.id)}</b><span>${esc(r.title)}</span><small>${r.id === working ? "working…" : what}</small></div>`;
  }).join("") || `<p class="muted">No requirements yet. Start a Requirements chat.</p>`;
  $$("#pipe-tiles [data-req]").forEach((t) => t.onclick = () => switchTab("reqs"));
}

function renderNextStep(p, ps, sessions) {
  const reqs = p.requirements, failing = reqs.filter((r) => r.result && !r.result.passed);
  const chatBusy = (sessions || []).some((s) => s.status === "working");
  const waitingChat = (sessions || []).find((s) => s.status === "waiting");
  const btn = (label, act, cls = "primary") => `<button class="${cls}" data-next="${act}">${label}</button>`;
  let title, text, actions = "";
  if (window.renderApproval?.(p)) return;
  if (p.running) {
    title = "Working"; text = esc(p.phase_detail || "The loop is running.");
    actions = btn("■ Stop", "stop", "danger");
  } else if (chatBusy) {
    title = "The assistant is answering"; text = "It is working on your last chat message.";
    actions = btn("Open chat", "chat");
  } else if (waitingChat && !(p.status === "needs_attention")) {
    title = "Waiting for your answer";
    text = `The ${waitingChat.mode} chat “${esc(waitingChat.title.slice(0, 60))}” is waiting for your reply. Mark it done when nothing is left to discuss.`;
    actions = btn("Open chat", `chat:${waitingChat.id}`);
  } else if (!reqs.length) {
    title = "Describe what to build";
    text = "Start a requirements chat: the assistant interviews you and writes testable requirements as you go.";
    actions = btn("+ Requirements chat", "newchat") + btn("✨ Draft from description", "draft", "ghost");
  } else if (p.status === "done" && reqs.every((r) => r.result?.passed)) {
    title = "All requirements verified ✓";
    text = `${reqs.length} of ${reqs.length} met. Add or change requirements to keep going; the loop re-verifies everything.`;
    actions = btn("Open files", "files", "") + btn("+ Requirement", "add", "ghost");
  } else if (p.status === "done") {
    const open = reqs.filter((r) => !r.result?.passed);
    title = `${open.length} requirement${open.length === 1 ? "" : "s"} not verified yet`;
    text = `${reqs.length - open.length} of ${reqs.length} met. ${open.map((r) => esc(r.id)).join(", ")} ${open.length === 1 ? "was" : "were"} added or changed after the last run.`;
    actions = btn("▶ Continue loop", "build") + btn(`Open ${esc(open[0].id)}`, `req:${open[0].id}`, "ghost");
  } else if (p.status === "needs_attention" && !failing.length) {
    title = "Requirements met, but gates still failing";
    text = `${esc(p.phase_detail || "")} Open the Quality tab for the findings, or relax the gate in the project's Guidance tab.`;
    actions = btn("Open quality", "quality") + btn("▶ Continue loop", "build", "ghost");
  } else if (p.status === "needs_attention") {
    title = `${failing.length} requirement${failing.length === 1 ? "" : "s"} still failing`;
    text = `After ${p.iteration} iterations. Open them below to read the test output and reviewer notes, then adjust the requirement, add guidance, or let it try again.`;
    actions = btn("▶ Continue loop", "build") + (failing[0] ? btn(`Open ${failing[0].id}`, `req:${failing[0].id}`, "ghost") : "");
  } else if (p.status === "error") {
    title = "The loop hit an error"; text = esc(p.phase_detail || ""); actions = btn("▶ Retry", "build");
  } else if (p.plan && p.plan_reqs && reqs.filter((r) => !p.plan_reqs.includes(r.id)).length * 2 >= reqs.length) {
    title = "Requirements changed a lot since planning";
    text = "More than half of the requirements are new since the plan was made. Continue if the architecture still fits, or start over with a new plan.";
    actions = btn("▶ Continue loop", "build") + btn("Start over with new plan", "replan", "ghost");
  } else if (p.status === "stopped" || p.iteration || p.plan) {
    title = "Paused"; text = esc(p.phase_detail || "Continue where it stopped."); actions = btn("▶ Continue loop", "build");
  } else {
    title = "Review the requirements, then build";
    text = `${reqs.length} requirements. Check that every acceptance criterion is concrete, then start the loop. It plans, writes locked tests, builds and verifies until all pass.`;
    actions = btn("▶ Run loop", "build") + btn("Refine in chat", "chat", "ghost");
  }
  $("#next-step").innerHTML = `<div class="ns-label">Next step</div><h4>${title}</h4><p>${text}</p><div class="row gap wrap">${actions}</div>`;
  $$("#next-step [data-next]").forEach((b) => b.onclick = () => {
    const a = b.dataset.next;
    if (a === "build") $("#btn-build").click();
    else if (a === "stop") $("#btn-stop").click();
    else if (a === "chat") switchTab("chat");
    else if (a.startsWith("chat:")) { switchTab("chat"); window.loadSession?.(a.slice(5)); }
    else if (a === "newchat") window.newSession?.("requirements");
    else if (a === "draft") $("#btn-draft").click();
    else if (a === "files") switchTab("files");
    else if (a === "quality") switchTab("quality");
    else if (a === "add") { $("#req-new-title").focus(); $("#req-new-title").scrollIntoView({ behavior: "smooth", block: "center" }); }
    else if (a === "replan") $("#btn-replan").click();
    else if (a.startsWith("req:")) window.openReq?.(a.slice(4));
  });
}

function renderChart(p) {
  const h = p.history || [], total = p.requirements.length || 1;
  if (!h.length) { $("#pipe-chart").innerHTML = `<p class="muted">Appears after the first verification round.</p>`; return; }
  const W = 420, H = 150, pad = 26, bw = Math.min(36, (W - pad - 8) / h.length - 6);
  let svg = "";
  for (let k = 0; k <= 4; k++) {
    const yy = H - pad - (H - pad - 8) * k / 4;
    svg += `<line class="gridl" x1="${pad}" x2="${W}" y1="${yy}" y2="${yy}"/><text x="${pad - 4}" y="${yy + 4}" text-anchor="end">${Math.round(total * k / 4)}</text>`;
  }
  h.forEach((it, i) => {
    const x0 = pad + 6 + i * (bw + 6), ok = it.passed.length, bad = it.failed.length, sc = (H - pad - 8) / total;
    svg += `<rect class="bad" x="${x0}" y="${H - pad - (ok + bad) * sc}" width="${bw}" height="${bad * sc}" rx="2"><title>iteration ${it.iteration}: failing ${it.failed.join(", ")}</title></rect>
      <rect class="ok" x="${x0}" y="${H - pad - ok * sc}" width="${bw}" height="${ok * sc}" rx="2"><title>iteration ${it.iteration}: ${ok}/${ok + bad} met</title></rect>
      <text x="${x0 + bw / 2}" y="${H - pad + 14}" text-anchor="middle">${it.iteration}</text>`;
  });
  $("#pipe-chart").innerHTML = `<div class="chart"><svg viewBox="0 0 ${W} ${H}">${svg}</svg></div>`;
}

function setActivity(e) {
  if (!e?.role) return;
  const what = e.kind === "tool" ? e.text : e.kind === "tool_result" ? `↳ ${e.text.split("\n")[0]}` : e.text.split("\n")[0];
  $("#pipe-activity").innerHTML = `<b>${esc(e.role)}</b> ${esc(what.slice(0, 200))}`;
  $("#pipe-activity").title = what;
}

window.renderPipeline = renderPipeline;
window.setActivity = setActivity;
