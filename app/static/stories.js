// Product concept (Thinker) and user-story fields (Realist) for the Overview.
// Uses helpers from app.js ($, $$, esc, api, guard, toast, state).

const CONCEPT_FIELDS = [["problem", "Problem"], ["goals", "Goals & expected outcomes"], ["functionality", "Proposed functionality"],
  ["constraints", "Known constraints"], ["open_questions", "Open questions"], ["decisions", "Approved decisions"]];
const SCORE_LABEL = { business_value: "business value", user_impact: "user impact", complexity: "complexity", risk: "risk", clarity: "clarity" };
const concept = { editing: false };

// The concept beside the stories, one card each: the problem, the Realist's concerns (they conflict with a decision or
// with each other), the open questions, then the settled decisions and the rest of the concept folded away.
const nonEmpty = (v) => Array.isArray(v) ? v.length : !!v;
const cptCard = (cls, title, count, body) => `<section class="ov-card cpt-card ${cls}">
    <div class="ov-card-head"><h2>${title}</h2>${count ? `<span class="cpt-count">${count}</span>` : ""}</div>${body}</section>`;
const cptFold = (title, items) => `<details class="ov-card cpt-fold"><summary>${title}</summary>${listHtml(items)}</details>`;

function renderConcept() {
  const p = state.project; if (!p) return;
  const c = p.concept || {}, concerns = p.concerns || [], qs = c.open_questions || [];
  const empty = !CONCEPT_FIELDS.some(([k]) => nonEmpty(c[k]));
  const rest = [["goals", "Goals"], ["functionality", "Proposed functionality"], ["constraints", "Known constraints"]].filter(([k]) => nonEmpty(c[k]));
  $("#concept-sum").textContent = empty ? "not written yet" : (qs.length ? `${qs.length} open question(s)` : "no open questions");
  if (concept.editing) return;
  const html = (empty ? cptCard("", "Product concept", 0, `<p class="cpt-text muted">Not written yet. Start a chat with @thinker or draft it from the description.</p>`)
    : cptCard("", "Problem", 0, `<p class="cpt-text">${esc(c.problem || "Not described yet.")}</p>`))
    + (concerns.length ? cptCard("bad", "Concerns to resolve", concerns.length,
      `${concerns.map((x) => `<div class="cpt-concern">${esc(x)}</div>`).join("")}<a href="#" class="cpt-link" data-resolve>Resolve with @thinker</a>`) : "")
    + (qs.length ? cptCard("warn", "Open questions", qs.length,
      `<ol class="cpt-list">${qs.map((x) => `<li>${esc(x)}</li>`).join("")}</ol><button class="hbtn dark small" data-discuss>Answer in chat</button>`) : "")
    + (nonEmpty(c.decisions) ? cptFold(`Approved decisions (${c.decisions.length} settled)`, c.decisions) : "")
    + (rest.length ? `<details class="ov-card cpt-fold"><summary>Goals, functionality and constraints</summary>${
      rest.map(([k, label]) => `<h3 class="cpt-sub">${label}</h3>${listHtml(c[k])}`).join("")}</details>` : "")
    + `<button id="concept-edit" class="hbtn small cpt-edit">Edit concept</button>`;
  if (!setHtml($("#concept"), html)) return;
  $("#concept-edit").onclick = () => { concept.editing = true; renderConceptEdit(); };
  const discuss = $("#concept [data-discuss]");
  if (discuss) discuss.onclick = guard(() => window.discussOpenQuestions());
  const resolve = $("#concept [data-resolve]");
  if (resolve) resolve.onclick = guard(async (e) => { e.preventDefault(); await window.discussOpenQuestions("Let's resolve the Realist's concerns."); });
}

function renderConceptEdit() {
  const c = state.project.concept || {};
  $("#concept")._html = null;
  $("#concept").innerHTML = `<section class="ov-card cpt-card">` + CONCEPT_FIELDS.map(([k, label]) => `<label>${label}${k === "problem" ? "" : ' <span class="muted">(one per line)</span>'}
      <textarea data-c="${k}" rows="${k === "problem" ? 3 : 4}">${esc(Array.isArray(c[k]) ? c[k].join("\n") : c[k] || "")}</textarea></label>`).join("") +
    `<div class="title-actions"><button id="concept-save" class="hbtn primary small">Save</button><button id="concept-cancel" class="hbtn small">Cancel</button></div></section>`;
  $("#concept-cancel").onclick = () => { concept.editing = false; renderConcept(); };
  $("#concept-save").onclick = guard(async () => {
    const body = {};
    $$("#concept [data-c]").forEach((el) => { body[el.dataset.c] = el.dataset.c === "problem" ? el.value : el.value.split("\n").map((s) => s.trim()).filter(Boolean); });
    state.project = await api(`/api/projects/${state.pid}/concept`, { method: "PUT", body });
    concept.editing = false; renderConcept(); toast("Concept saved");
  });
}

// ---- user stories: the planning layer. A story links the requirements (verified units) it delivers.
const listHtml = (items) => `<ul>${items.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>`;
const sq = { dirty: false, timer: null };

async function flushStories() {
  clearTimeout(sq.timer);
  if (!sq.dirty) return;
  sq.dirty = false;
  const stories = state.project.stories.map(({ score, ready, missing, ...rest }) => rest);
  state.project = await api(`/api/projects/${state.pid}/stories`, { method: "PUT", body: { stories } });
  const el = $("#req-saved"); if (el) el.textContent = state.project.queued ? "queued for the next iteration" : "saved ✓";
  if (!rq.editing) renderReqs();
}

async function createStory(title) {
  await flushStories();
  const stories = [...(state.project.stories || []), { title, story: {}, requirements: [] }];
  state.project = await api(`/api/projects/${state.pid}/stories`, { method: "PUT", body: { stories } });
  rq.cur = state.project.stories[state.project.stories.length - 1].id; rq.editing = true;
  renderReqs(); renderReqPane();
  $("#req-pane [data-ss=as_a]")?.focus();
}

async function linkRequirement(storyId, reqId) {
  const stories = state.project.stories.map((x) => x.id === storyId
    ? { ...x, requirements: [...new Set([...x.requirements, reqId])] } : x);
  state.project = await api(`/api/projects/${state.pid}/stories`, { method: "PUT", body: { stories } });
}

function storySummary(st) {
  const s = st.story || {};
  const ready = st.ready ? `<span class="badge pass">ready</span>`
    : `<span class="badge fail" title="${esc((st.missing || []).join(", "))}">needs clarification</span>`;
  return `<div class="story">
      ${s.as_a ? `<p class="story-line">As a <b>${esc(s.as_a)}</b>, I want <b>${esc(s.i_want)}</b>, so that <b>${esc(s.so_that)}</b>.</p>` : `<p class="muted small">No "As a / I want / So that" yet.</p>`}
      <div class="row gap wrap small">${ready}
        ${st.score != null ? `<span class="badge">score ${st.score}</span>` : ""}
        ${st.complexity ? `<span class="badge">${st.complexity} pts</span>` : ""}
        <span class="badge">${esc(st.priority || "must")}</span>
        ${Object.entries(st.scores || {}).map(([k, v]) => `<span class="muted">${esc(SCORE_LABEL[k] || k)} ${v}/5</span>`).join(" · ")}</div>
      ${st.missing?.length ? `<p class="small" style="color:var(--bad)">Missing: ${esc(st.missing.join(", "))}</p>` : ""}
    </div>`;
}

function renderStoryPane(st) {
  const p = state.project, reqs = p.requirements, s = st.story || {}, sc = st.scores || {};
  const status = storyStatus(st, reqs, workingReq());
  const [stLabel, stCls] = REQ_ST[status];
  const head = `<div class="note-head"><span class="rid big">${esc(st.id)}</span><h3>${esc(st.title)}</h3>
      <span class="st ${stCls}">${stLabel}</span><span id="req-saved" class="muted small"></span><span class="spacer"></span>
      <div class="seg"><button data-sm="view" class="${rq.editing ? "" : "on"}">Read</button><button data-sm="edit" class="${rq.editing ? "on" : ""}">Edit</button></div>
      <button class="ghost danger" data-sm="del">Delete</button></div>`;
  const linked = st.requirements.map((id) => reqs.find((r) => r.id === id)).filter(Boolean);
  let body;
  if (!rq.editing) {
    body = `<div class="note-view req-view">${storySummary(st)}
      ${st.description ? `<p>${esc(st.description).replace(/\n/g, "<br>")}</p>` : ""}
      <h4>Requirements <span class="muted small">(each verified by its own test)</span></h4>
      <ul class="story-reqs">${linked.map((r) => `<li><a href="#" data-open="${esc(r.id)}"><span class="ricon">${ICON[reqStatus(r)]}</span>
        <span class="mono">${esc(r.id)}</span> ${esc(r.title)}</a>${r.kind === "non_functional" ? ` <span class="nfr">NFR</span>` : ""}
        <span class="muted small">${esc(reqLine(r))}</span></li>`).join("") || `<li class="muted">None linked yet.</li>`}</ul>
      <button class="ghost" data-add-req>+ Requirement</button>
      ${st.edge_cases?.length ? `<h4>Edge cases</h4>${listHtml(st.edge_cases)}` : ""}
      ${st.dod?.length ? `<h4>Definition of Done (story)</h4>${listHtml(st.dod)}` : ""}
      ${st.depends_on?.length ? `<h4>Depends on</h4><p class="small">${st.depends_on.map((id) => `<a href="#" data-open="${esc(id)}" class="mono">${esc(id)}</a>`).join(", ")}</p>` : ""}
    </div>`;
  } else {
    const lines = (k, label, rows = 3) => `<label>${label} <span class="muted">(one per line)</span><textarea data-sl="${k}" rows="${rows}">${esc((st[k] || []).join("\n"))}</textarea></label>`;
    body = `<div class="note-view req-edit">
      <label>Title<input data-st="title" value="${esc(st.title)}"></label>
      <div class="row gap wrap story-edit">${[["as_a", "As a"], ["i_want", "I want"], ["so_that", "So that"]].map(([k, l]) =>
        `<label class="grow">${l}<input data-ss="${k}" value="${esc(s[k] || "")}"></label>`).join("")}</div>
      <label>Description<textarea data-st="description" rows="2">${esc(st.description || "")}</textarea></label>
      <label>Requirements <span class="muted">(ids, comma-separated)</span><input data-sd="requirements" value="${esc(st.requirements.join(", "))}"></label>
      ${lines("edge_cases", "Edge cases")}${lines("dod", "Definition of Done (story-specific)", 2)}
      <div class="row gap wrap">
        <label class="inline">Depends on <input data-sd="depends_on" value="${esc((st.depends_on || []).join(", "))}" placeholder="US-1" size="12"></label>
        <label class="inline">Priority <select data-st="priority">${["must", "should", "could"].map((x) => `<option ${x === st.priority ? "selected" : ""}>${x}</option>`).join("")}</select></label>
        <label class="inline">Complexity <select data-sx><option value="">—</option>${[1, 2, 3, 5, 8, 13].map((n) => `<option ${n === st.complexity ? "selected" : ""}>${n}</option>`).join("")}</select></label>
        ${Object.keys(SCORE_LABEL).map((k) => `<label class="inline">${SCORE_LABEL[k]} <select data-sc="${k}"><option value="">—</option>${[1, 2, 3, 4, 5].map((n) => `<option ${n === sc[k] ? "selected" : ""}>${n}</option>`).join("")}</select></label>`).join("")}
      </div>
      <p class="muted small">Saves automatically.</p></div>`;
  }
  const pane = $("#req-pane"), key = `${st.id}:${rq.editing}`;
  if (pane.dataset.req !== key) { pane._html = null; pane.scrollTop = 0; }  // another story: fresh view
  setHtml(pane, head + body);
  pane.dataset.req = key;
  $$("#req-pane [data-open]").forEach((a) => a.onclick = (e) => { e.preventDefault(); openReq(a.dataset.open); });
  const add = $("#req-pane [data-add-req]");
  if (add) add.onclick = guard(() => window.addRequirement(st.title, st.id));
  $$("#req-pane [data-sm]").forEach((b) => b.onclick = guard(async () => {
    if (b.dataset.sm === "del") {
      if (!confirm(`Delete ${st.id} "${st.title}"? Its requirements stay.`)) return;
      state.project.stories = state.project.stories.filter((x) => x.id !== st.id);
      sq.dirty = true; rq.cur = null; await flushStories(); return renderReqs();
    }
    await flushStories(); rq.editing = b.dataset.sm === "edit"; renderStoryPane(st);
  }));
  const changed = () => { sq.dirty = true; $("#req-saved").textContent = "editing…"; clearTimeout(sq.timer); sq.timer = setTimeout(flushStories, 1200); };
  $$("#req-pane [data-st]").forEach((el) => el.oninput = el.onchange = () => { st[el.dataset.st] = el.value; changed(); });
  $$("#req-pane [data-ss]").forEach((el) => el.oninput = () => { st.story = { ...(st.story || {}), [el.dataset.ss]: el.value }; changed(); });
  $$("#req-pane [data-sl]").forEach((el) => el.oninput = () => { st[el.dataset.sl] = el.value.split("\n").map((x) => x.trim()).filter(Boolean); changed(); });
  $$("#req-pane [data-sd]").forEach((el) => el.oninput = () => { st[el.dataset.sd] = el.value.split(",").map((x) => x.trim()).filter(Boolean); changed(); });
  $$("#req-pane [data-sx]").forEach((el) => el.onchange = () => { st.complexity = el.value ? +el.value : null; changed(); });
  $$("#req-pane [data-sc]").forEach((el) => el.onchange = () => {
    st.scores = { ...(st.scores || {}) };
    if (el.value) st.scores[el.dataset.sc] = +el.value; else delete st.scores[el.dataset.sc];
    changed();
  });
}
window.addEventListener("beforeunload", () => { if (sq.dirty) flushStories(); });

$("#btn-refine").onclick = guard(async () => {
  await api(`/api/projects/${state.pid}/refine-requirements`, { method: "POST" });
  toast("Realist is refining the user stories…"); window.refreshProject?.();
});
Object.assign(window, { renderConcept, renderStoryPane, createStory, linkRequirement, flushStories });
