// Loop controls: the status in the project head, the workers, questions from agents (clarifications) and change requests.
// Uses helpers from app.js ($, $$, esc, api, guard, toast, state, dur, setHtml).

// Orchestrator step (set by the backend at every step) -> [label, the agent that does it (agents.js)]
const ORCH_STEPS = {
  analysis: ["Codebase analysis", "architect"], thinker: ["Thinker", "thinker"], realist: ["Realist", "realist"], architect: ["Architect", "architect"],
  environment: ["Environment setup", "devops"], prod_check: ["Prod check", "devops"], feature_planning: ["Feature planning", "scrum"], write_tests: ["Writing acceptance tests", "qa"], setup: ["Setup", null],
  acceptance_tests: ["Acceptance tests", "verifier"], unit_tests: ["Unit tests", "verifier"], static_analysis: ["Static analysis", "verifier"],
  run_app: ["Run phase", "verifier"], attack: ["Attacking the app", "exploiter"], review: ["QA review", "qa"], worker: ["Worker", "builder"], tickets: ["Next ticket", "builder"], fixer: ["Fixer (no features)", "builder"],
  dispute: ["Dispute review", "qa"], merge: ["Merging", "merge"],
};

// What the orchestrator is doing: its current step while running, otherwise why it is not running.
function orchState(p) {
  if (p.queued) return { label: "Queued", cls: "wait", detail: `the loop ${p.queued}; chats go first` };
  const s = p.running && p.orch && ORCH_STEPS[p.orch.step];
  if (s) {
    const secs = Math.max(0, Date.now() / 1000 - (p.orch.since || Date.now() / 1000));
    return { label: s[0], agent: s[1], cls: "run", detail: p.orch.detail, since: secs < 60 ? `${Math.round(secs)}s` : dur(secs) };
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

// The project head: a dot and a word for the loop's state; its tooltip and the banner on the Lanes tab say what it does or waits for.
function renderLoopStatus(p) {
  const o = orchState(p), el = $("#loop-status"), run = p.running && !p.queued;
  el.className = `ph-status ${run ? "run" : o.cls}`;
  setHtml(el, `<i></i>${esc(run ? "Running" : o.label)}`);
  el.title = [o.label, o.detail, p.running && p.iteration ? `iteration ${p.iteration}` : "", o.since].filter(Boolean).join(" · ");
  if (Date.now() - loopCtl.at > 4000) loadWorkers();
}
// "2 / 3 workers busy": the queue's workers, shared by all projects.
const loopCtl = { at: 0 };
async function loadWorkers() {
  loopCtl.at = Date.now();
  const q = await api("/api/queue").catch(() => null);
  $("#workers-busy").hidden = !q;
  if (q) $("#workers-busy").innerHTML = `<b>${q.items.filter((i) => i.state === "running").length} / ${q.workers}</b> workers busy`;
  window.renderPhone?.();
}

// Questions from agents, as cards under "Waiting for you" in the Chat tab: blocking ones, and assumptions an agent
// continued on (the answer may correct them). A card opens to its answer form.
function openClarifications(p) { return (p?.clarifications || []).filter((c) => c.status === "open" || c.status === "assumed"); }
function clarificationsHtml(p, prefix = "") {
  return openClarifications(p).map((c) => {
    const t = (p.tickets || []).find((x) => x.id === c.ref), where = t?.feature || c.ref;
    return `<details class="ask ${c.status}" id="${prefix}ask-${esc(c.id)}" data-cid="${esc(c.id)}"><summary>${agentAvatar(c.by)}
      <span><em>${c.status === "assumed" ? "Assumption" : "Question"} · ${c.status === "assumed" ? "" : "blocks "}${esc(where)}</em><strong>${esc(c.question)}</strong></span></summary>
      <div class="ask-body"><p>${agentNameHtml(c.by)} asks on <span class="mono">${esc(c.ref)}</span>.${c.assumption ? ` It went on assuming: ${esc(c.assumption)}` : ""}</p>
      <form><textarea id="${prefix}ask-in-${esc(c.id)}" rows="2" aria-label="Answer" placeholder="${c.status === "assumed" ? "Correct the assumption (optional)" : "Your answer"}"></textarea>
        <button class="hbtn primary small" data-answer>Reply</button></form></div></details>`;
  }).join("");
}

function bindClarifications(root) {
  $$(`${root} [data-cid]`).forEach((el) => {
    $("form", el).onsubmit = guard(async (e) => {
      e.preventDefault();
      const answer = $("textarea", el).value.trim();
      if (!answer) return $("textarea", el).focus();
      state.project = await api(`/api/projects/${state.pid}/clarifications/${el.dataset.cid}`, { method: "POST", body: { answer } });
      toast("Answer sent"); window.refreshProject?.(true);
    });
  });
}

// The banner on the Lanes tab while a question blocks an agent: it leads to the answer form in the Chat tab.
function renderClarifications(p) {
  const open = openClarifications(p).filter((c) => c.status === "open");
  if (!open.length) return false;
  setHtml($("#next-step"), `<div class="banner attention" role="alert">${agentAvatar(open[0].by, "lg")}<div class="banner-copy">
      <strong>${open.length === 1 ? `${esc(agentLabel(open[0].by))} asks on ${esc(open[0].ref)}:` : `${open.length} questions wait for you:`}</strong> <span>${esc(open[0].question)}</span></div>
      <div class="title-actions"><button class="btn primary" data-ask="${esc(open[0].id)}">Answer</button></div></div>`);
  $("#next-step [data-ask]").onclick = (e) => openAsk(e.currentTarget.dataset.ask);
  return true;
}
// Leads to the answer form of a question, in the Chat tab.
function openAsk(id) {
  if (window.isPhone?.()) { state.sid = null; state.session = null; }  // the questions stand in the list of chats
  switchTab("chat");
  setTimeout(() => { const el = $(`#ask-${CSS.escape(id)}`); if (el) { el.open = true; $("textarea", el).focus(); } }, 300);
}

Object.assign(window, { renderLoopStatus, renderClarifications, openClarifications, clarificationsHtml, bindClarifications });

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
