// Loop controls on the Features tab: the orchestrator's status line, questions from agents (clarifications) and change
// requests.
// Uses helpers from app.js ($, $$, esc, api, guard, toast, state, dur, setHtml).

// Orchestrator step (set by the backend at every step) -> [label, agent card it hands work to]
const ORCH_STEPS = {
  analysis: ["Codebase analysis", "architect"], thinker: ["Thinker", "thinker"], realist: ["Realist", "realist"], architect: ["Architect", "architect"],
  environment: ["Environment setup", "devops"], prod_check: ["Prod check", "devops"], feature_planning: ["Feature planning", "scrum"], write_tests: ["Writing acceptance tests", "qa"], setup: ["Setup", null],
  acceptance_tests: ["Acceptance tests", "qa"], unit_tests: ["Unit tests", "qa"], static_analysis: ["Static analysis", "qa"],
  run_app: ["Run phase", "qa"], review: ["QA review", "qa"], worker: ["Worker", "workers"], fixer: ["Fixer (no features)", "workers"],
  dispute: ["Dispute review", "qa"], merge: ["Merging", null],
};

// What the orchestrator is doing: its current step while running, otherwise why it is not running.
function orchState(p) {
  if (p.queued) return { label: "Queued", cls: "wait", detail: `the loop ${p.queued}; chats go first` };
  const s = p.running && p.orch && ORCH_STEPS[p.orch.step];
  if (s) {
    const secs = Math.max(0, Date.now() / 1000 - (p.orch.since || Date.now() / 1000));
    return { label: s[0], cls: "run", detail: p.orch.detail, since: secs < 60 ? `${Math.round(secs)}s` : dur(secs) };
  }
  const lanes = Object.entries(p.lanes || {});
  if (p.running && lanes.length) {  // features built side by side, each in its own clone and sandbox
    const one = ([sid, l]) => `${sid}: ${(ORCH_STEPS[l.step] || [l.detail || "working"])[0]}`;
    return { label: lanes.length === 1 ? `Building ${lanes[0][0]}` : `Building ${lanes.length} features`,
      cls: "run", detail: lanes.map(one).join(" · ") };
  }
  if (p.running) return { label: "Working", cls: "run", detail: p.phase_detail || "" };
  if (p.status === "awaiting_approval") return { label: "Waiting for your approval", cls: "wait", detail: p.approval?.title || "" };
  if ((p.clarifications || []).some((c) => c.status === "open")) return { label: "Waiting for your answers", cls: "wait", detail: "an agent asked a question" };
  const [label, cls] = { done: ["Completed", "ok"], needs_attention: ["Needs attention", "bad"], error: ["Error", "bad"],
    stopped: ["Stopped", "idle"] }[p.status] || ["Idle", "idle"];
  return { label, cls, detail: p.phase_detail || (cls === "idle" ? "Start the loop when the stories are ready." : "") };
}

// A pill next to the loop buttons in the project head: what the orchestrator does right now (with the iteration and
// how long the step has run), or why it is not running.
function renderLoopStatus(p) {
  const o = orchState(p), el = $("#loop-status");
  const it = p.running && p.iteration ? `iteration ${p.iteration}` : "";
  const text = [o.label, o.detail, it, o.since].filter(Boolean).join(" · ");
  el.className = `loop-pill ${o.cls}`;
  setHtml(el, `<span class="loop-dot"></span><span class="loop-text">${esc(text)}</span>`);
  el.title = text;
}

// Questions from agents: blocking ones, and assumptions an agent continued on (the answer may correct them).
function clarificationsHtml(p) {
  const list = (p.clarifications || []).filter((c) => c.status === "open" || c.status === "assumed");
  return list.map((c) => `<div class="clarification ${c.status}" data-cid="${esc(c.id)}">
      <div class="clarification-copy"><div class="clarification-label">${c.status === "assumed" ? "Assumption" : "Question · blocking"} · ${esc(c.id)} · ${esc(c.ref)}</div>
        <strong class="clarification-question">${esc(c.question)}</strong>
        ${c.assumption ? `<span class="clarification-note">Assumed: ${esc(c.assumption)}</span>` : ""}</div>
      <form><input aria-label="Answer" placeholder="${c.status === "assumed" ? "Correct the assumption (optional)" : "Your answer"}">
        <button class="btn ${c.status === "open" ? "primary" : ""}" data-answer>Reply</button></form></div>`).join("");
}

function bindClarifications(root) {
  $$(`${root} [data-cid]`).forEach((el) => {
    $("form", el).onsubmit = guard(async (e) => {
      e.preventDefault();
      const answer = $("input", el).value.trim();
      if (!answer) return $("input", el).focus();
      state.project = await api(`/api/projects/${state.pid}/clarifications/${el.dataset.cid}`, { method: "POST", body: { answer } });
      toast("Answer sent"); window.refreshProject?.(true);
    });
  });
}

// Open questions are shown on the board (#board-questions); the next-step banner stays empty meanwhile.
function renderClarifications(p) {
  if (!(p.clarifications || []).some((c) => c.status === "open")) return false;
  setHtml($("#next-step"), "");
  return true;
}

Object.assign(window, { renderLoopStatus, renderClarifications, clarificationsHtml, bindClarifications });

// ---- change requests: queued while the loop runs, applied by the orchestrator at the next iteration boundary
const CHANGE_ST = { pending: ["building", "queued"], applied: ["pass", "applied"], failed: ["fail", "failed"],
  cancelled: ["", "cancelled"], replaced: ["", "replaced"] };
function renderChanges(p) {
  const list = (p.changes || []).slice().reverse().slice(0, 8);
  $("#changes-hint").textContent = p.running ? "Applied at the next feature start or QA round."
    : "Applied when the loop starts.";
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
