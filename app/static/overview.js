// Overview: the agent pipeline, the current task and sprint cards, the stories and concept at a glance, and questions
// from agents.
// Uses helpers from app.js ($, $$, esc, api, guard, toast, state, switchTab, num, dur, ktok).

const AGENTS = [  // roles: agent role prefixes in events/usage; by: names in the decision log
  { id: "thinker", name: "Thinker", job: "Product discovery", roles: ["thinker", "chat-requirements"], by: ["thinker"] },
  { id: "realist", name: "Realist", job: "User stories", roles: ["realist", "requirements"], by: ["realist"] },
  { id: "architect", name: "Architect", job: "Architecture · sprints", roles: ["planning"], by: ["planner"] },
  { id: "devops", name: "DevOps", job: "Sandbox environment", roles: ["devops"], by: ["devops"] },
  { id: "scrum", name: "Scrum Master", job: "Sprint planning · tickets", roles: ["scrum"], by: ["scrum-master"] },
  { id: "workers", name: "Workers", job: "Implementation", roles: ["builder", "fixer"], by: [] },
  { id: "qa", name: "QA", job: "Acceptance tests · review", roles: ["verifier", "reviewer"], by: ["qa"] },
];
const OPEN_TICKET = ["backlog", "ready", "assigned", "in_progress", "review", "qa", "blocked", "rework"];

// Orchestrator step (set by the backend at every step) -> [label, agent card it hands work to]
const ORCH_STEPS = {
  thinker: ["Thinker", "thinker"], realist: ["Realist", "realist"], architect: ["Architect", "architect"],
  environment: ["Environment setup", "devops"], sprint_planning: ["Sprint planning", "scrum"], write_tests: ["Writing acceptance tests", "qa"], setup: ["Setup", null],
  acceptance_tests: ["Acceptance tests", "qa"], unit_tests: ["Unit tests", "qa"], static_analysis: ["Static analysis", "qa"],
  run_app: ["Run phase", "qa"], review: ["QA review", "qa"], worker: ["Worker", "workers"], fixer: ["Fixer", "workers"],
  dispute: ["Dispute review", "qa"], merge: ["Merging", null],
};

// What the orchestrator is doing: its current step while running, otherwise why it is not running.
function orchState(p) {
  const s = p.running && p.orch && ORCH_STEPS[p.orch.step];
  if (s) {
    const secs = Math.max(0, Date.now() / 1000 - (p.orch.since || Date.now() / 1000));
    return { label: s[0], cls: "run", detail: p.orch.detail, since: secs < 60 ? `${Math.round(secs)}s` : dur(secs) };
  }
  if (p.running) return { label: "Working", cls: "run", detail: p.phase_detail || "" };
  if (p.status === "awaiting_approval") return { label: "Waiting for your approval", cls: "wait", detail: p.approval?.title || "" };
  if ((p.clarifications || []).some((c) => c.status === "open")) return { label: "Waiting for your answers", cls: "wait", detail: "an agent asked a question" };
  const [label, cls] = { done: ["Completed", "ok"], needs_attention: ["Needs attention", "bad"], error: ["Error", "bad"],
    stopped: ["Stopped", "idle"] }[p.status] || ["Idle", "idle"];
  return { label, cls, detail: p.phase_detail || (cls === "idle" ? "Start the loop when the stories are ready." : "") };
}

function workingAgent(p) {
  if (!p.running) return null;
  const s = p.orch && ORCH_STEPS[p.orch.step];
  if (s) return s[1];
  const d = p.phase_detail || "";
  return { requirements: /Thinker/.test(d) ? "thinker" : "realist", planning: /sprint planning/.test(d) ? "scrum" : "architect",
    testing: "qa", building: "workers", verifying: "qa" }[p.status] || null;
}

function agentFacts(p) {
  const reqs = p.requirements || [], plan = p.plan, sprints = plan?.sprints || [], tickets = p.tickets || [];
  const c = p.concept || {};
  const hasConcept = !!(c.problem || c.goals?.length || c.functionality?.length);
  const sts = p.stories || [], ready = sts.filter((s) => s.ready).length;
  const passed = reqs.filter((r) => r.result?.passed).length;
  const storiesDone = sts.filter((s) => s.requirements.length && s.requirements.every((id) =>
    reqs.find((r) => r.id === id)?.result?.passed)).length;
  const finished = sprints.filter((s) => s.status === "done" || s.status === "carried").length;
  const cur = sprints.find((s) => s.status === "active");
  const bugs = tickets.filter((t) => t.type === "bug" && OPEN_TICKET.includes(t.status)).length;
  const doneT = tickets.filter((t) => t.status === "done").length;
  const active = tickets.find((t) => t.status === "in_progress");
  return {
    thinker: { done: hasConcept, line: hasConcept ? `${c.open_questions?.length || 0} open question(s)` : "no concept yet" },
    realist: { done: sts.length > 0 && ready === sts.length, warn: sts.length > 0 && ready < sts.length,
      line: sts.length ? `${sts.length} stories (${ready} ready) · ${reqs.length} reqs` : reqs.length ? `${reqs.length} requirements` : "no stories yet" },
    architect: { done: !!plan, line: plan ? `${(plan.stack || "").slice(0, 28)}${sprints.length ? ` · ${sprints.length} sprints` : ""}` : "no plan yet" },
    devops: { done: p.environment?.status === "ready", warn: p.environment?.status === "failed",
      line: p.environment ? (p.environment.status === "ready" ? "sandbox ready" : "setup failed") : "not set up yet" },
    scrum: { done: sprints.length > 0 && finished === sprints.length,
      line: sprints.length ? (cur ? `sprint ${cur.id} · ${finished}/${sprints.length} done` : `${finished}/${sprints.length} sprints done`) : "sprints off" },
    workers: { done: tickets.length > 0 && doneT === tickets.length && finished === sprints.length,
      line: active ? `on ${active.id}: ${active.title}` : tickets.length ? `${doneT}/${tickets.length} tickets done` : p.built ? "built" : "idle" },
    qa: { done: p.status === "done", warn: p.status === "needs_attention",
      line: p.history?.length ? `${passed}/${reqs.length} reqs pass${sts.length ? ` · ${storiesDone}/${sts.length} stories` : ""}${bugs ? ` · ${bugs} bug(s)` : ""}` : "nothing verified yet" },
  };
}

function agentCost(roles) {
  const u = state.usage?.by_phase; if (!u) return "";
  let tok = 0, s = 0;
  roles.forEach((r) => { if (u[r]) { tok += u[r].tokens; s += state.usage.phase_wall_s?.[r] ?? u[r].ms / 1000; } });
  return tok ? `${ktok(tok)} tok · ${dur(s)}` : "";
}

// "read_file({"path": "a.py"})" -> "→ read_file: a.py"
function shortText(a) {
  const line = (a.text || "").split("\n")[0];
  if (a.kind !== "tool") return line;
  const m = line.match(/^(\w+)\((.*)\)$/);
  if (!m) return line;
  let arg = "";
  try { arg = Object.values(JSON.parse(m[2])).find((v) => typeof v === "string") || ""; } catch (e) { arg = ""; }
  return `→ ${m[1]}${arg ? `: ${arg}` : ""}`;
}

function lastActivity(p, agent) {
  const fromLog = (p.decisions || []).filter((d) => agent.by.includes(d.by))
    .map((d) => ({ role: d.by, kind: "decision", text: d.text, t: d.t }));
  const a = [...agent.roles.map((r) => p.activity?.[r]).filter(Boolean), ...fromLog].sort((x, y) => y.t - x.t)[0];
  if (!a) return null;
  const ago = Math.max(0, Date.now() / 1000 - a.t);
  return { ...a, ago: ago < 60 ? "just now" : ago < 3600 ? `${Math.round(ago / 60)} min ago` : `${Math.round(ago / 3600)} h ago` };
}

const AGENT_STATE = { working: "● Working now", warn: "! Attention", done: "✓ Complete", idle: "○ Idle" };

function renderAgents(p) {
  const working = workingAgent(p), facts = agentFacts(p);
  const waiting = p.status === "awaiting_approval" || (p.clarifications || []).some((c) => c.status === "open");
  const o = orchState(p);
  const stage = (LIFECYCLE_STAGES.find(([k]) => k === (p.stage || "idea")) || [0, "Idea"])[1];
  const top = `<div class="pipeline-top"><strong>Orchestrator <span class="orch-state ${o.cls}">· ${esc(o.label)}${o.cls === "run" && o.label !== "Working" ? " active" : ""}</span></strong>
      ${waiting && o.cls !== "wait" ? `<span class="badge waitme">waiting for you</span>` : ""}
      <span class="muted small">Current stage: ${esc(stage)}${p.iteration ? ` · iteration ${p.iteration}` : ""}</span></div>
    ${o.detail ? `<div class="orch-detail" title="${esc(o.detail)}">${esc(o.detail)}${o.since ? ` <span class="muted">· ${o.since}</span>` : ""}</div>` : ""}`;
  const completed = !p.running && p.status === "done";  // nothing is current: no "last agent" in the tooltips
  const cards = AGENTS.map((a) => {
    const f = facts[a.id], act = completed ? null : lastActivity(p, a), cost = agentCost(a.roles);
    const st = a.id === working ? "working" : f.warn ? "warn" : f.done ? "done" : "idle";
    const tip = [a.job, act ? `Last: ${act.role} ${shortText(act).slice(0, 120)} (${act.ago})` : "", cost].filter(Boolean).join("\n");
    return `<div class="agent ${st}" data-agent="${a.id}" tabindex="0" role="button" title="${esc(tip)}">
        <div class="agent-name">${a.name}</div>
        <div class="agent-state">${AGENT_STATE[st]}</div>
        <div class="agent-desc">${esc(f.line)}</div></div>`;
  }).join("");
  setHtml($("#pipe-flow"), top + `<div class="agents">${cards}</div>`);
  $$("#pipe-flow [data-agent]").forEach((el) => el.onclick = el.onkeydown = (e) => {
    if (e.type === "keydown" && e.key !== "Enter") return;
    openAgent(el.dataset.agent);
  });
  $("#pipe-updated").textContent = `Updated ${new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" })}`;
  renderSprintStrip(p);
  renderCurrentTask(p);
  renderStoryCard(p);
  renderConceptCard(p);
}

function openAgent(id) {
  const open = (box) => { $(box).open = true; $(box).scrollIntoView({ behavior: "smooth", block: "start" }); };
  if (id === "thinker") expandConcept();
  else if (id === "realist") $("#stories-head").scrollIntoView({ behavior: "smooth", block: "start" });
  else if (id === "architect") open("#plan-box");
  else if (id === "devops") $("#sandbox-bar").scrollIntoView({ behavior: "smooth", block: "center" });
  else if (id === "scrum" || id === "workers") switchTab("board");
  else if (id === "qa") open("#matrix-box");
}

const pill = (text, cls = "") => `<span class="pill ${cls}">${esc(text)}</span>`;

// What is being worked on right now: the worker's ticket, else the orchestrator's step, else what comes next.
function renderCurrentTask(p) {
  const t = (p.tickets || []).find((x) => x.status === "in_progress") || (p.tickets || []).find((x) => x.status === "assigned");
  const o = orchState(p);
  let html;
  if (t && p.running) {
    const story = (p.stories || []).find((s) => s.id === t.story);
    const desc = (t.description || "").replace(/\s+/g, " ").trim();
    html = `<div class="task-label">Current task · ${esc(t.id)}</div><h3>${esc(t.title)}</h3>
      <p>${esc(desc.length > 260 ? `${desc.slice(0, 257)}…` : desc || "The worker implements this ticket; QA verifies it when the sprint's tickets are built.")}</p>
      <div class="task-meta">${pill(`Sprint ${t.sprint}`)}${pill(t.type)}${story ? pill(`${story.id} · ${story.title}`) : ""}
        ${t.attempts ? pill(`attempt ${t.attempts + 1}`, "warn") : ""}${o.since ? pill(`Running · ${o.since}`, "run") : ""}</div>
      <div class="task-foot"><button class="ghost tiny" data-ticket="${esc(t.id)}" data-sprint="${esc(t.sprint)}">Open ticket →</button></div>`;
  } else if (p.running) {
    html = `<div class="task-label">Current step</div><h3>${esc(o.label)}</h3><p>${esc(o.detail || "The orchestrator is working.")}</p>
      <div class="task-meta">${o.since ? pill(`Running · ${o.since}`, "run") : ""}</div>`;
  } else {
    html = `<div class="task-label">Current task</div><h3>${esc(o.label)}</h3><p>${esc(o.detail || "Nothing is running.")}</p>`;
  }
  setHtml($("#current-task"), html);
  const b = $("#current-task [data-ticket]");
  if (b) b.onclick = () => { switchTab("board"); window.openTicket?.(b.dataset.sprint, b.dataset.ticket); };
}

function renderSprintStrip(p) {
  const sprints = p.plan?.sprints || [], tickets = p.tickets || [];
  if (!sprints.length) {
    const tasks = p.plan?.tasks || [];
    setHtml($("#sprint-strip"), `<div class="card-top"><span class="card-title">Build</span></div>
      <p class="small muted">${p.plan ? `All-at-once build · ${tasks.filter((t) => t.done).length}/${tasks.length} tasks` : "No plan yet. The Architect plans when you run the loop."}</p>`);
    return;
  }
  const cur = sprints.find((s) => s.status === "active") || sprints.find((s) => s.status === "todo") || sprints[sprints.length - 1];
  const mine = tickets.filter((t) => t.sprint === cur.id), done = mine.filter((t) => t.status === "done").length;
  const count = (sts) => mine.filter((t) => sts.includes(t.status)).length;
  const label = { active: "In progress", todo: "Up next", done: "Done", carried: "Carried over" }[cur.status] || cur.status;
  const finished = sprints.filter((s) => s.status === "done" || s.status === "carried").length;
  const stats = [["Ready", ["backlog", "ready"]], ["In progress", ["assigned", "in_progress", "review", "qa"]],
    ["Blocked / rework", ["blocked", "rework", "failed"]], ["Done", ["done"]]];
  setHtml($("#sprint-strip"), `<div class="card-top"><span class="card-title" title="${esc(cur.goal)}">Sprint ${esc(cur.id)} · ${esc(cur.goal)}</span>
      <button class="ghost tiny" data-open-board>Open board →</button></div>
    <div class="ov-sprint-row"><strong>${done} of ${mine.length} task${mine.length === 1 ? "" : "s"} complete</strong><span>${esc(label)} · sprint ${sprints.indexOf(cur) + 1} of ${sprints.length} · ${finished} finished</span></div>
    <div class="sprintbar"><i style="width:${mine.length ? Math.round(done / mine.length * 100) : 0}%"></i></div>
    <div class="sprint-stats">${stats.map(([l, s]) => `<div class="sstat"><b>${count(s)}</b><span>${l}</span></div>`).join("")}</div>`);
  $("#sprint-strip [data-open-board]").onclick = () => { switchTab("board"); window.showSprint?.(cur.id); };
}

// The stories at a glance, failing and in-progress ones first; the full editor is further down.
function renderStoryCard(p) {
  const reqs = p.requirements || [], sts = p.stories || [], working = workingReq();
  const END = { pass: "Verified", fail: "Failing", working: "In progress", "": "Pending" };
  const rank = { working: 0, fail: 1, "": 2, pass: 3 };
  let rows;
  if (sts.length) {
    rows = sts.map((s) => {
      const st = storyStatus(s, reqs, working), mine = reqs.filter((r) => s.requirements.includes(r.id));
      const ok = mine.filter((r) => r.result?.passed).length;
      const sub = mine.length ? `${mine.length} requirement${mine.length === 1 ? "" : "s"} · ${ok} verified` : "no requirements linked";
      return { id: s.id, title: s.title, st, sub };
    });
  } else {
    rows = reqs.map((r) => ({ id: r.id, title: r.title, st: r.id === working ? "working" : reqStatus(r), sub: reqLine(r) }));
  }
  const verified = rows.filter((r) => r.st === "pass").length;
  const shown = [...rows].sort((x, y) => rank[x.st] - rank[y.st]).slice(0, 6);
  setHtml($("#ov-stories"), `<div class="ov-req-head"><div><h2>${sts.length ? "User stories" : "Requirements"}</h2>
      <div class="muted small">${rows.length} ${sts.length ? "user stories" : "requirements"} · ${verified} verified</div></div>
      <button class="ghost tiny" data-all>View all →</button></div>
    <div class="ov-req-list">${shown.map((r) => `<div class="ov-req ${r.st}" data-open="${esc(r.id)}" tabindex="0" role="button">
        <span class="check ${r.st || "todo"}">${ICON[r.st]}</span>
        <div class="grow"><div class="ov-req-name"><span class="ov-req-id">${esc(r.id)}</span>${esc(r.title)}</div><small>${esc(r.sub)}</small></div>
        <span class="end">${END[r.st]}</span></div>`).join("") || `<p class="muted small pad">No user stories yet. Start a Requirements chat or press ✨ Draft below.</p>`}
      ${rows.length > shown.length ? `<div class="ov-req more muted small" data-all>+ ${rows.length - shown.length} more</div>` : ""}</div>`);
  $$("#ov-stories [data-all]").forEach((b) => b.onclick = () => $("#stories-head").scrollIntoView({ behavior: "smooth", block: "start" }));
  $$("#ov-stories [data-open]").forEach((el) => el.onclick = () => {
    window.openReq?.(el.dataset.open); $("#stories-head").scrollIntoView({ behavior: "smooth", block: "start" });
  });
}

// Product concept: the problem and counts; "Expand" shows the full concept (and its editor) from stories.js.
function renderConceptCard(p) {
  const c = p.concept || {}, n = (k) => (c[k] || []).length, qs = n("open_questions");
  const rows = [["Goals", n("goals") ? `${n("goals")} defined` : "none yet"],
    ["Proposed functionality", n("functionality") ? `${n("functionality")} items` : "none yet"],
    ["Open questions", qs ? `<span class="warn-text">${qs} open</span>` : "none"]];
  setHtml($("#concept-brief"), `<p>${esc(c.problem || "The Thinker writes the concept: chat with it (Chat → Requirements) or press ✨ Draft.")}</p>
    ${rows.map(([k, v]) => `<div class="concept-row"><strong>${k}</strong><span>${v}</span></div>`).join("")}`);
}

function expandConcept(show = true) {
  $("#concept-box").hidden = !show;
  $("#concept-toggle").textContent = show ? "Collapse ↑" : "Expand ↓";
  if (show) $("#concept-card").scrollIntoView({ behavior: "smooth", block: "start" });
}
$("#concept-toggle").onclick = () => expandConcept($("#concept-box").hidden);

// Questions from agents (blocking ones and assumptions to check), shown as the next step and on the board.
function clarificationsHtml(p) {
  const list = (p.clarifications || []).filter((c) => c.status === "open" || c.status === "assumed");
  if (!list.length) return "";
  return list.map((c) => `<div class="clar ${c.status}" data-cid="${esc(c.id)}">
      <div class="small"><span class="mono">${esc(c.id)}</span> · ${esc(c.kind)} <b class="mono">${esc(c.ref)}</b> · asked by <span class="mono">${esc(c.by)}</span>
        ${c.status === "assumed" ? `<span class="badge">continued on an assumption</span>` : `<span class="badge fail">blocking</span>`}</div>
      <p class="clar-q">${esc(c.question)}</p>
      ${c.assumption ? `<p class="small muted">Assumption: ${esc(c.assumption)}</p>` : ""}
      <div class="row gap"><input class="grow" placeholder="${c.status === "assumed" ? "Correct the assumption (optional)" : "Your answer"}">
        <button class="${c.status === "open" ? "primary" : ""}" data-answer>Answer</button></div></div>`).join("");
}

function bindClarifications(root) {
  $$(`${root} [data-cid]`).forEach((el) => {
    const send = guard(async () => {
      const answer = $("input", el).value.trim();
      if (!answer) return $("input", el).focus();
      state.project = await api(`/api/projects/${state.pid}/clarifications/${el.dataset.cid}`, { method: "POST", body: { answer } });
      toast("Answer sent"); window.refreshProject?.(true);
    });
    $("[data-answer]", el).onclick = send;
    $("input", el).onkeydown = (e) => { if (e.key === "Enter") send(); };
  });
}

function renderClarifications(p) {
  const open = (p.clarifications || []).filter((c) => c.status === "open");
  if (!open.length) return false;
  setHtml($("#next-step"), `<div class="ns-label">Agents need your input</div><h4>${open.length} question${open.length > 1 ? "s" : ""} waiting</h4>
    <p class="small muted">Blocked tickets wait for these answers; the rest of the sprint goes on.</p>${clarificationsHtml(p)}`);
  bindClarifications("#next-step");
  return true;
}

Object.assign(window, { renderAgents, renderClarifications, clarificationsHtml, bindClarifications, expandConcept });

// ---- change requests: queued while the loop runs, applied by the orchestrator at the next iteration boundary
const CHANGE_ST = { pending: ["building", "queued"], applied: ["pass", "applied"], failed: ["fail", "failed"],
  cancelled: ["", "cancelled"], replaced: ["", "replaced"] };
function renderChanges(p) {
  const list = (p.changes || []).slice().reverse().slice(0, 8);
  $("#changes-hint").textContent = p.running ? "Changes are queued for the next iteration (sprint start or QA round)."
    : "Changes are queued and applied when the loop starts.";
  setHtml($("#changes"), list.map((c) => {
    const [cls, label] = CHANGE_ST[c.status] || ["", c.status];
    return `<li><span class="badge ${cls}">${label}</span> <span class="mono small">${esc(c.id)}</span>
      ${c.kind === "edit" ? `<span class="muted">${esc(c.text)}</span>` : esc(c.text)}
      ${c.note ? `<span class="muted small">· ${esc(c.note)}</span>` : ""}
      ${c.status === "pending" ? `<button class="ghost small" data-cancel="${esc(c.id)}">Cancel</button>` : ""}</li>`;
  }).join(""));
  $$("#changes [data-cancel]").forEach((b) => b.onclick = guard(async () => {
    state.project = await api(`/api/projects/${state.pid}/changes/${b.dataset.cancel}/cancel`, { method: "POST" });
    renderChanges(state.project);
  }));
}
$("#change-form").onsubmit = guard(async (e) => {
  e.preventDefault();
  const text = $("#change-text").value.trim(); if (!text) return $("#change-text").focus();
  state.project = await api(`/api/projects/${state.pid}/changes`, { method: "POST", body: { text } });
  $("#change-text").value = "";
  toast(state.project.running ? "Queued: the Realist folds it in at the next iteration" : "Queued: applied when the loop starts");
  renderChanges(state.project);
});
window.renderChanges = renderChanges;
