// Product concept (Thinker) and user-story fields (Realist) for the Overview.
// Uses helpers from app.js ($, $$, esc, api, guard, toast, state).

const CONCEPT_FIELDS = [["problem", "Problem"], ["goals", "Goals & expected outcomes"], ["functionality", "Proposed functionality"],
  ["constraints", "Known constraints"], ["open_questions", "Open questions"], ["decisions", "Approved decisions"]];
const SCORE_LABEL = { business_value: "business value", user_impact: "user impact", complexity: "complexity", risk: "risk", clarity: "clarity" };
const concept = { editing: false };

function renderConcept() {
  const p = state.project; if (!p) return;
  const c = p.concept || {};
  const empty = !CONCEPT_FIELDS.some(([k]) => (Array.isArray(c[k]) ? c[k].length : c[k]));
  $("#concept-sum").textContent = empty ? "not written yet" : (c.open_questions?.length ? `${c.open_questions.length} open question(s)` : "no open questions");
  if (concept.editing) return;
  $("#concept").innerHTML = (empty ? `<p class="muted small">The Thinker writes the concept: chat with it (Chat → Requirements) or press ✨ Draft.</p>` :
    CONCEPT_FIELDS.map(([k, label]) => {
      const v = c[k];
      if (!v || (Array.isArray(v) && !v.length)) return "";
      return `<div class="cpt"><b>${label}</b>${Array.isArray(v) ? `<ul>${v.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : `<p>${esc(v)}</p>`}</div>`;
    }).join("")) + `<div class="row gap"><button id="concept-edit" class="ghost">Edit</button></div>`;
  $("#concept-edit").onclick = () => { concept.editing = true; renderConceptEdit(); };
}

function renderConceptEdit() {
  const c = state.project.concept || {};
  $("#concept").innerHTML = CONCEPT_FIELDS.map(([k, label]) => `<label>${label}${k === "problem" ? "" : ' <span class="muted">(one per line)</span>'}
      <textarea data-c="${k}" rows="${k === "problem" ? 3 : 4}">${esc(Array.isArray(c[k]) ? c[k].join("\n") : c[k] || "")}</textarea></label>`).join("") +
    `<div class="row gap"><button id="concept-save" class="primary">Save</button><button id="concept-cancel" class="ghost">Cancel</button></div>`;
  $("#concept-cancel").onclick = () => { concept.editing = false; renderConcept(); };
  $("#concept-save").onclick = guard(async () => {
    const body = {};
    $$("#concept [data-c]").forEach((el) => { body[el.dataset.c] = el.dataset.c === "problem" ? el.value : el.value.split("\n").map((s) => s.trim()).filter(Boolean); });
    state.project = await api(`/api/projects/${state.pid}/concept`, { method: "PUT", body });
    concept.editing = false; renderConcept(); toast("Concept saved");
  });
}

// ---- user story fields inside the requirement pane
const listHtml = (items) => `<ul>${items.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>`;

function storyView(r) {
  const s = r.story || {};
  const scores = Object.entries(r.scores || {});
  const ready = r.ready === undefined ? "" : r.ready ? `<span class="badge pass">ready</span>`
    : `<span class="badge fail" title="${esc((r.missing || []).join(", "))}">needs clarification</span>`;
  return `<div class="story">
      ${s.as_a ? `<p class="story-line">As a <b>${esc(s.as_a)}</b>, I want <b>${esc(s.i_want)}</b>, so that <b>${esc(s.so_that)}</b>.</p>` : ""}
      <div class="row gap wrap small">${ready}
        ${r.score != null ? `<span class="badge">score ${r.score}</span>` : ""}
        ${r.complexity ? `<span class="badge">${r.complexity} pts</span>` : ""}
        ${scores.map(([k, v]) => `<span class="muted">${esc(SCORE_LABEL[k] || k)} ${v}/5</span>`).join(" · ")}</div>
      ${r.missing?.length ? `<p class="small" style="color:var(--bad)">Missing: ${esc(r.missing.join(", "))}</p>` : ""}
    </div>`;
}

function storyDetails(r) {
  const parts = [["functional", "Functional requirements"], ["non_functional", "Non-functional requirements"],
    ["edge_cases", "Edge cases"], ["dod", "Definition of Done (story)"]].filter(([k]) => r[k]?.length)
    .map(([k, label]) => `<h4>${label}</h4>${listHtml(r[k])}`).join("");
  return parts + (r.depends_on?.length ? `<h4>Depends on</h4><p class="mono small">${esc(r.depends_on.join(", "))}</p>` : "");
}

function storyEdit(r) {
  const s = r.story || {}, sc = r.scores || {};
  const lines = (k, label, rows = 3) => `<label>${label} <span class="muted">(one per line)</span><textarea data-sl="${k}" rows="${rows}">${esc((r[k] || []).join("\n"))}</textarea></label>`;
  return `<div class="row gap wrap story-edit">
      ${[["as_a", "As a"], ["i_want", "I want"], ["so_that", "So that"]].map(([k, l]) => `<label class="grow">${l}<input data-ss="${k}" value="${esc(s[k] || "")}"></label>`).join("")}</div>
    ${lines("functional", "Functional requirements")}${lines("non_functional", "Non-functional requirements", 2)}
    ${lines("edge_cases", "Edge cases")}${lines("dod", "Definition of Done (story-specific)", 2)}
    <div class="row gap wrap">
      <label class="inline">Depends on <input data-sd value="${esc((r.depends_on || []).join(", "))}" placeholder="REQ-1, REQ-2" size="14"></label>
      <label class="inline">Complexity <select data-sx><option value="">—</option>${[1, 2, 3, 5, 8, 13].map((n) => `<option ${n === r.complexity ? "selected" : ""}>${n}</option>`).join("")}</select></label>
      ${Object.keys(SCORE_LABEL).map((k) => `<label class="inline">${SCORE_LABEL[k]} <select data-sc="${k}"><option value="">—</option>${[1, 2, 3, 4, 5].map((n) => `<option ${n === sc[k] ? "selected" : ""}>${n}</option>`).join("")}</select></label>`).join("")}
    </div>`;
}

// Wire the story inputs to the requirement object; `changed` schedules the auto-save.
function bindStoryEdit(r, changed) {
  $$("#req-pane [data-ss]").forEach((el) => el.oninput = () => { r.story = { ...(r.story || {}), [el.dataset.ss]: el.value }; changed(); });
  $$("#req-pane [data-sl]").forEach((el) => el.oninput = () => { r[el.dataset.sl] = el.value.split("\n").map((x) => x.trim()).filter(Boolean); changed(); });
  $$("#req-pane [data-sd]").forEach((el) => el.oninput = () => { r.depends_on = el.value.split(",").map((x) => x.trim()).filter(Boolean); changed(); });
  $$("#req-pane [data-sx]").forEach((el) => el.onchange = () => { r.complexity = el.value ? +el.value : null; changed(); });
  $$("#req-pane [data-sc]").forEach((el) => el.onchange = () => {
    r.scores = { ...(r.scores || {}) };
    if (el.value) r.scores[el.dataset.sc] = +el.value; else delete r.scores[el.dataset.sc];
    changed();
  });
}

$("#btn-refine").onclick = guard(async () => {
  await api(`/api/projects/${state.pid}/refine-requirements`, { method: "POST" });
  toast("Realist is refining the user stories…"); window.refreshProject?.();
});
Object.assign(window, { renderConcept, storyView, storyDetails, storyEdit, bindStoryEdit });
