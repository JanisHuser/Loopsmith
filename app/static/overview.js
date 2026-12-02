// Overview: the agent pipeline (who does what right now), the sprint strip and questions from agents.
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

function renderAgents(p) {
  const working = workingAgent(p), facts = agentFacts(p);
  const waiting = p.status === "awaiting_approval" || (p.clarifications || []).some((c) => c.status === "open");
  const o = orchState(p);
  const banner = `<div class="orch"><b>Orchestrator</b><span class="orch-state ${o.cls}">${o.cls === "run" ? "● " : ""}${esc(o.label)}</span>
    <span class="grow orch-detail" title="${esc(o.detail)}">${esc(o.detail)}${o.since ? ` <span class="muted">· ${o.since}</span>` : ""}</span>
    <span class="muted small">stage <b>${esc(p.stage || "idea")}</b>${p.iteration ? ` · iteration ${p.iteration}` : ""}</span>
    ${waiting && o.cls !== "wait" ? `<span class="badge waitme">waiting for you</span>` : ""}</div>`;
  const completed = !p.running && p.status === "done";  // nothing is current: no "last agent" lines
  const cards = AGENTS.map((a, i) => {
    const f = facts[a.id], act = lastActivity(p, a), cost = agentCost(a.roles);
    const st = a.id === working ? "working" : f.warn ? "warn" : f.done ? "done" : "idle";
    const label = { working: "working", warn: "attention", done: "done", idle: "idle" }[st];
    return `${i ? `<div class="agent-arrow ${a.id === working ? "flow" : ""}">→</div>` : ""}
      <div class="agent ${st}" data-agent="${a.id}" tabindex="0" role="button">
        <div class="agent-top"><b>${a.name}</b><span class="agent-st ${st}">${label}</span></div>
        <div class="agent-job">${a.job}</div>
        <div class="agent-line">${esc(f.line)}</div>
        ${completed ? "" : `<div class="agent-act" title="${esc(act?.text || "")}">${act ? `<span class="mono">${esc(act.role)}</span> ${esc(shortText(act).slice(0, 90))} <span class="muted">· ${act.ago}</span>` : `<span class="muted">no activity yet</span>`}</div>`}
        <div class="agent-cost">${esc(cost)}</div>
      </div>`;
  }).join("");
  setHtml($("#pipe-flow"), banner + `<div class="agents-row">${cards}</div>`);
  $$("#pipe-flow [data-agent]").forEach((el) => el.onclick = el.onkeydown = (e) => {
    if (e.type === "keydown" && e.key !== "Enter") return;
    openAgent(el.dataset.agent);
  });
  renderSprintStrip(p);
}

function openAgent(id) {
  const open = (box) => { $(box).open = true; $(box).scrollIntoView({ behavior: "smooth", block: "start" }); };
  if (id === "thinker") open("#concept-box");
  else if (id === "realist") $("#req-pane").scrollIntoView({ behavior: "smooth", block: "start" });
  else if (id === "architect") open("#plan-box");
  else if (id === "scrum" || id === "workers") switchTab("board");
  else if (id === "qa") open("#matrix-box");
}

function renderSprintStrip(p) {
  const sprints = p.plan?.sprints || [], tickets = p.tickets || [];
  if (!sprints.length) {
    const tasks = p.plan?.tasks || [];
    setHtml($("#sprint-strip"), `<div class="ns-label">Build</div><p class="small muted">${p.plan ? `All-at-once build · ${tasks.filter((t) => t.done).length}/${tasks.length} tasks` : "No plan yet. The Architect plans when you run the loop."}</p>`);
    return;
  }
  const cur = sprints.find((s) => s.status === "active") || sprints.find((s) => s.status === "todo") || sprints[sprints.length - 1];
  const chips = sprints.slice().reverse().map((s) => {  // newest first
    const mine = tickets.filter((t) => t.sprint === s.id), done = mine.filter((t) => t.status === "done").length;
    const icon = { done: "✓", carried: "!", active: "▶", todo: "" }[s.status] || "";
    return `<button class="schip ${esc(s.status)} ${s.id === cur.id ? "cur" : ""}" data-sprint="${esc(s.id)}" title="${esc(s.goal)}">
      <b>${icon} ${esc(s.id)}</b><span>${mine.length ? `${done}/${mine.length}` : "—"}</span>
      <i style="width:${mine.length ? Math.round(done / mine.length * 100) : 0}%"></i></button>`;
  }).join("");
  const mine = tickets.filter((t) => t.sprint === cur.id);
  const count = (sts) => mine.filter((t) => sts.includes(t.status)).length;
  const cols = [["Backlog · Ready", ["backlog", "ready"]], ["In progress", ["assigned", "in_progress"]], ["Review · QA", ["review", "qa"]],
    ["Blocked · Rework", ["blocked", "rework", "failed"]], ["Done", ["done"]]];
  setHtml($("#sprint-strip"), `<div class="row gap"><div class="ns-label grow">Sprints</div><button class="ghost small" data-open-board>Open board →</button></div>
    <div class="schips">${chips}</div>
    <div class="small"><b>${esc(cur.id)}</b> ${esc(cur.goal)}</div>
    <div class="scounts">${cols.map(([l, s]) => `<div><b>${count(s)}</b><span>${l}</span></div>`).join("")}</div>`);
  $$("#sprint-strip [data-sprint]").forEach((b) => b.onclick = () => { window.showSprint?.(b.dataset.sprint); });
  $("#sprint-strip [data-open-board]").onclick = () => switchTab("board");
}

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

Object.assign(window, { renderAgents, renderClarifications, clarificationsHtml, bindClarifications });

// ---- change requests: queued while the loop runs, applied by the orchestrator at the next iteration boundary
const CHANGE_ST = { pending: ["building", "queued"], applied: ["pass", "applied"], failed: ["fail", "failed"],
  cancelled: ["", "cancelled"], replaced: ["", "replaced"] };
function renderChanges(p) {
  const list = (p.changes || []).slice().reverse().slice(0, 8);
  $("#changes-hint").textContent = p.running ? "applied at the next iteration (sprint start, QA round)" : "applied when the loop starts";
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
