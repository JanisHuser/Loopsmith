// Loopsmith UI — vanilla JS, no build step.
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const state = { pid: null, project: null, tab: "overview", openReqs: new Set(), offset: 0, events: [], sid: null, session: null,
  reqsDirty: false, kName: null, poll: null };

async function api(path, opts = {}) {
  const r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts,
    body: opts.body ? JSON.stringify(opts.body) : undefined });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.detail || `HTTP ${r.status}`);
  return data;
}
function toast(msg, err = false) {
  const d = document.createElement("div");
  d.textContent = msg; if (err) d.className = "err";
  $("#toast").appendChild(d); setTimeout(() => d.remove(), err ? 7000 : 3000);
}
const guard = (fn) => async (...a) => { try { await fn(...a); } catch (e) { toast(e.message, true); } };

// Tiny markdown: code fences, inline code, bold, headings, lists, paragraphs.
function md(src) {
  const parts = String(src || "").split(/```[\w-]*\n?/);
  return parts.map((p, i) => {
    if (i % 2) return `<pre><code>${esc(p)}</code></pre>`;
    return esc(p).replace(/`([^`]+)`/g, "<code>$1</code>").replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>")
      .replace(/^#{1,6} (.*)$/gm, "<b>$1</b>").replace(/^\s*[-*] (.*)$/gm, "• $1")
      .split(/\n{2,}/).map((x) => `<p>${x.replace(/\n/g, "<br>")}</p>`).join("");
  }).join("");
}
const ago = (t) => { const s = Date.now() / 1000 - t; return s < 60 ? "now" : s < 3600 ? `${Math.floor(s / 60)}m` : s < 86400 ? `${Math.floor(s / 3600)}h` : `${Math.floor(s / 86400)}d`; };
// Thousands separated with an apostrophe (533'848), independent of the browser's locale.
const num = (n) => String(Math.round(n || 0)).replace(/\B(?=(\d{3})+(?!\d))/g, "'");
const ktok = (n) => !n ? "0" : n < 1000 ? String(n) : n < 1e6 ? `${(n / 1000).toFixed(n < 10000 ? 1 : 0)}k` : `${(n / 1e6).toFixed(2)}M`;
const dur = (s) => { s = Math.round(s || 0); if (s < 60) return `${s}s`; const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ${String(s % 60).padStart(2, "0")}s`; return `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, "0")}m`; };
const clock = (t) => new Date(t * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

// Settings-style inputs for every field type (str, int, float, secret, text, bool, select).
function fieldInput(f, value, extra = "") {
  const k = `data-key="${esc(f.key)}" ${extra}`;
  if (f.type === "secret") return `<input type="password" ${k} autocomplete="new-password" placeholder="${f.is_set ? "•••••• (set — type to replace)" : "not set"}">`;
  if (f.type === "text") return `<textarea ${k} rows="${Math.min(10, Math.max(3, String(value ?? "").split("\n").length + 1))}" class="mono small">${esc(value)}</textarea>`;
  if (f.type === "bool") return `<label class="inline"><input type="checkbox" ${k} ${value ? "checked" : ""}> ${value ? "on" : "off"}</label>`;
  if (f.type === "select") return `<select ${k}>${(f.options || []).map((o) => `<option ${o === value ? "selected" : ""}>${esc(o)}</option>`).join("")}</select>`;
  return `<input type="${f.type === "str" ? "text" : "number"}" ${f.type === "float" ? 'step="any"' : ""} ${k} value="${esc(value)}">`;
}
function readField(el) {
  if (el.type === "checkbox") return el.checked;
  return el.value;
}
const sameValue = (a, b) => typeof b === "boolean" ? a === b : String(a) === String(b ?? "");

// --------------------------------------------------------------- sidebar
async function loadProjects() {
  const list = await api("/api/projects");
  $("#project-list").innerHTML = list.map((p) =>
    `<li data-id="${esc(p.id)}" class="${p.id === state.pid ? "active" : ""}" title="${esc(p.status)}">
       <span class="sdot ${statusTone(p.status)}"></span><span class="pname">${esc(p.name)}</span>
       ${p.waiting ? `<span class="needs-you" title="${p.waiting} thing(s) waiting for your input">${p.waiting}</span>` : ""}
       <small class="muted">${p.total ? `${p.passed}/${p.total}` : esc(p.status)}</small></li>`).join("")
    || `<li class="muted small">No projects yet</li>`;
  $$("#project-list li[data-id]").forEach((li) => li.onclick = () => openProject(li.dataset.id));
}

// --------------------------------------------------------------- routing
// Every view has a URL, so reload, back/forward and bookmarks work:
//   #/p/<project>/<tab>[/<session>]   #/models/<host|ollama>   #/settings   #/setup   #/
function currentHash() {
  if (state.page === "project" && state.pid) {
    return `#/p/${encodeURIComponent(state.pid)}/${state.tab}` + (state.tab === "chat" && state.sid ? `/${encodeURIComponent(state.sid)}` : "");
  }
  if (state.page === "models") return `#/models/${typeof ms !== "undefined" ? ms.tab : "host"}`;
  if (state.page === "settings") return "#/settings";
  if (state.page === "setup") return "#/setup";
  return "#/";
}
let hashTimer = null;
function syncHash() {
  if (state.routing) return;
  clearTimeout(hashTimer);  // coalesce the several steps of one navigation into one history entry
  hashTimer = setTimeout(() => {
    const h = currentHash();
    if (location.hash !== h) history.pushState(null, "", h);
  }, 0);
}
window.syncHash = syncHash;

async function applyRoute(hash) {
  const parts = (hash || "").replace(/^#\/?/, "").split("/").filter(Boolean).map(decodeURIComponent);
  state.routing = true;
  try {
    if (parts[0] === "p" && parts[1]) {
      let [, pid, tab = "overview", sid] = parts;
      if (["loop", "reqs"].includes(tab)) tab = "overview";  // old URLs
      if (pid !== state.pid || state.page !== "project") {
        state.tab = tab;
        try { await openProject(pid); } catch (e) { toast(`Project not found: ${pid}`, true); showPage("empty"); return; }
      } else if (tab !== state.tab) switchTab(tab);
      if (tab === "chat") {
        if (sid && sid !== state.sid) await loadSession(sid).catch(() => toast("Chat session not found", true));
        if (!sid && state.sid) { state.sid = null; state.session = null; loadSessions(); }
      }
    } else if (parts[0] === "models") {
      showPage("models");
      if (parts[1] && window.switchModelTab) window.switchModelTab(parts[1]);
    } else if (["settings", "setup"].includes(parts[0])) {
      showPage(parts[0]);
    } else {
      showPage("empty");
    }
  } finally {
    state.routing = false;
    const h = currentHash();
    if (location.hash !== h) history.replaceState(null, "", h);
  }
}
window.addEventListener("popstate", () => applyRoute(location.hash));
function showPage(page) {
  state.page = page;
  $("#empty").hidden = page !== "empty";
  $("#project").hidden = page !== "project";
  $("#models-page").hidden = page !== "models";
  $("#settings-page").hidden = page !== "settings";
  $("#setup-page").hidden = page !== "setup";
  $("#nav-models").classList.toggle("active", page === "models");
  $("#nav-settings").classList.toggle("active", page === "settings");
  if (page !== "project") $$("#project-list li").forEach((li) => li.classList.remove("active"));
  if (page === "models") window.loadModelsPage?.();
  if (page === "settings") window.loadSettings?.();
  if (page === "setup") window.startWizard?.();
  syncHash();
}
async function loadHealth() {
  const h = await api("/api/health").catch(() => null);
  if (!h) return;
  const dot = (ok) => `<span class="dot" style="background:${ok ? "var(--ok)" : "var(--bad)"}"></span>`;
  $("#health").innerHTML =
    `<div title="${esc(h.llm.error || h.llm.base_url)}">${dot(h.llm.ok)}<strong>LLM ${h.llm.ok ? "connected" : "unreachable"}</strong></div>
     <div class="health-sub mono">${esc(h.llm.model)}</div>` +
    `<div>${dot(h.github.ok)}<strong>GitHub</strong> · ${h.github.configured ? esc(h.github.login || "error") : "no token"}</div>`;
  state.health = h;
}

// --------------------------------------------------------------- new project
function openNew() { $("#form-new").reset(); syncRepoMode(); $("#dlg-new").showModal(); }
function syncRepoMode() {
  const m = $("#form-new").mode.value;
  $$("#form-new [data-mode]").forEach((d) => d.hidden = d.dataset.mode !== m);
}
$("#btn-new").onclick = openNew;
$$("#form-new [name=mode]").forEach((r) => r.onchange = syncRepoMode);
$("#form-new").onsubmit = guard(async (e) => {
  if (e.submitter?.value !== "ok") return;
  e.preventDefault();
  const f = e.target;
  $("#btn-create").disabled = true; $("#btn-create").textContent = "Creating…";
  try {
    const p = await api("/api/projects", { method: "POST", body: {
      name: f.name.value, description: f.description.value,
      repo: { mode: f.mode.value, name: f.repo_name.value, url: f.url.value, branch: f.branch.value, private: f.private.checked } } });
    $("#dlg-new").close();
    await openProject(p.id);
    if (!p.requirements.length) switchTab("chat");
  } finally { $("#btn-create").disabled = false; $("#btn-create").textContent = "Create"; }
});

// --------------------------------------------------------------- project
async function openProject(pid) {
  await api(`/api/projects/${encodeURIComponent(pid)}`);  // throws if it does not exist
  Object.assign(state, { pid, offset: 0, events: [], sid: null, session: null, kName: null });
  Object.assign(rq, { cur: null, editing: false, dirty: false });
  Object.assign(state, { usage: null, usageAt: 0 });
  Object.assign(kn, { cur: null, editing: false, dirty: false });
  $("#log").innerHTML = "";
  showPage("project");
  state.sessions = await api(`/api/projects/${pid}/sessions`).catch(() => []);
  updateChatBadge();
  $("#pipe-activity").textContent = "";
  await refreshProject(true);
  loadProjects();
  switchTab(state.tab);
}
async function refreshProject(full = false) {
  if (!state.pid) return;
  const p = await api(`/api/projects/${state.pid}`);
  const statusChanged = state.project && (state.project.status !== p.status || state.project.iteration !== p.iteration);
  state.project = p;
  renderHeader(p);
  if (full || !rq.editing) renderReqs();
  window.renderConcept?.();
  window.renderLifecycle?.();
  window.renderChanges?.(p);
  if (full) renderMeta();
  if (full || statusChanged || state.tab === "overview") renderLoop();
  if (state.tab === "history") renderHistory();
  window.renderBoard?.(state.tab !== "board");
  if (statusChanged) loadProjects();
}

// Header: breadcrumb, name + status pill, the description's first sentence, and the overall progress card.
const STATUS_LABEL = { building: "Building", planning: "Planning", testing: "Testing", verifying: "Verifying",
  requirements: "Requirements", awaiting_approval: "Waiting for you", needs_attention: "Needs attention", done: "Done",
  error: "Error", stopped: "Stopped", draft: "Draft", idle: "Idle" };
const statusTone = (s) => ["done"].includes(s) ? "ok" : ["needs_attention", "error"].includes(s) ? "bad"
  : s === "awaiting_approval" ? "wait" : ["building", "planning", "testing", "verifying", "requirements"].includes(s) ? "run" : "idle";
function renderHeader(p) {
  $("#p-name").textContent = $("#p-crumb").textContent = p.name;
  const st = $("#p-status");
  st.textContent = `● ${STATUS_LABEL[p.status] || p.status.replace(/_/g, " ")}`;
  st.className = `status ${statusTone(p.status)}`;
  const desc = (p.description || "").trim().split(/\n|(?<=\.)\s/)[0];
  $("#p-subtitle").textContent = desc.length > 180 ? `${desc.slice(0, 177)}…` : desc;
  $("#btn-build").disabled = p.running || !p.requirements.length;
  $("#btn-build").textContent = p.status === "done" || p.iteration ? "▶ Continue loop" : "▶ Run loop";
  $("#btn-stop").hidden = !p.running;
  const stage = (LIFECYCLE_STAGES.find(([k]) => k === (p.stage || "idea")) || [0, "Idea"])[1];
  $("#p-detail").textContent = `${stage}${p.iteration ? ` · Iteration ${p.iteration}` : ""}`;
  const total = p.requirements.length, passed = p.requirements.filter((r) => r.result?.passed).length;
  $("#p-big").innerHTML = total ? `${passed} <small>of ${total} requirement${total === 1 ? "" : "s"} verified</small>`
    : `0 <small>requirements yet</small>`;
  $("#p-progress > i").style.width = `${total ? (passed / total) * 100 : 0}%`;
  $("#p-progress").title = `${passed} of ${total} requirements verified`;
}

// --------------------------------------------------------------- tabs
const TAB_TITLE = { overview: "Project overview", board: "Sprint board", chat: "Chat", knowledge: "Knowledge",
  guidance: "Development guidance", quality: "Gates & quality", code: "Code", usage: "Usage", history: "Status history" };
function switchTab(tab) {
  if (["loop", "reqs"].includes(tab)) tab = "overview";
  if (["files", "repo"].includes(tab)) tab = "code";  // merged into one view
  state.tab = tab;
  $$("#tabs button").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
  $$(".tab").forEach((t) => t.hidden = t.id !== `tab-${tab}`);
  $("#project .summary").hidden = tab !== "overview";  // progress + next step belong to the overview
  $("#project .eyebrow").textContent = TAB_TITLE[tab] || "Project";
  if (tab === "overview") loadSandbox();
  ({ history: renderHistory, board: () => window.renderBoard?.(), chat: loadSessions, overview: renderLoop, knowledge: loadKnowledge, code: () => { loadFiles(); loadRepo(); }, usage: loadUsage,
     guidance: () => window.loadGuidance?.(), quality: () => window.loadQuality?.() }[tab] || (() => {}))();
  syncHash();
}
$$("#tabs button").forEach((b) => b.onclick = () => switchTab(b.dataset.tab));

$("#btn-build").onclick = guard(async () => {
  await flushReq();
  await api(`/api/projects/${state.pid}/build`, { method: "POST" });
  toast("Loop started"); switchTab("overview"); refreshProject();
});
$("#btn-logs").onclick = () => {  // the live log lives on the overview, under "Activity & details"
  switchTab("overview");
  $("#log-box").open = true;
  $("#log-box").scrollIntoView({ behavior: "smooth", block: "center" });
};
$("#btn-stop").onclick = guard(async () => {
  await api(`/api/projects/${state.pid}/stop`, { method: "POST" }); toast("Stopping after the current step…");
});

// --------------------------------------------------------------- requirements
function renderMeta() {
  const p = state.project;
  $("#p-desc").value = p.description || "";
  $("#p-answers").value = p.answers || "";
  $("#p-notes").value = (p.notes || []).join("\n");
  $("#questions").innerHTML = (p.questions?.length
    ? `<div class="muted">Open questions (Thinker / Realist):</div><ul>${p.questions.map((q) => `<li>${esc(q)}</li>`).join("")}</ul>` : "")
    + (p.concerns?.length ? `<div class="muted">Realist concerns:</div><ul>${p.concerns.map((q) => `<li>${esc(q)}</li>`).join("")}</ul>` : "");
}
function reqStatus(r) { return r.result ? (r.result.passed ? "pass" : "fail") : ""; }
function workingReq() {
  const p = state.project;
  return p?.running ? ((p.phase_detail || "").match(/REQ-\d+/) || [])[0] : null;
}
function reqLine(r) {
  const res = r.result;
  if (!res) return r.verification === "review" ? "judged by reviewer" : r.check?.command ? "test written · not verified yet" : "no test yet";
  if (res.passed) return `verified in iteration ${res.iteration}`;
  if (res.check && !res.check.passed) return `test fails (exit ${res.check.exit})`;
  return "reviewer: not met";
}
const REQ_ST = { pass: ["Verified", "done"], fail: ["Failing", "fail"], working: ["Working", "working"], "": ["Not verified", "draft"] };

// Requirements = list + detail, the same pattern as Knowledge. Edits save automatically.
const rq = { cur: null, editing: false, timer: null, dirty: false };
function setHtmlKeepScroll(el, html) {
  const top = el.scrollTop;
  el.innerHTML = html;
  el.scrollTop = top;
}
// Live views re-render on every poll. Only touch the DOM when the HTML changed, and then keep what the reader is
// doing: scroll positions, opened <details>, typed text, focus and caret. Returns whether it re-rendered.
function setHtml(el, html) {
  if (!el || el._html === html) return false;
  const all = (sel) => [...el.querySelectorAll(sel)];
  const SCROLLERS = "pre, .tk-desc, .scroll-x, .bl-body, .note-view, ol, ul";
  const top = el.scrollTop, scrolls = all(SCROLLERS).map((x) => [x.scrollTop, x.scrollLeft]), open = all("details").map((d) => d.open);
  const fields = all("input, textarea, select"), values = fields.map((x) => x.value);
  const focus = fields.indexOf(document.activeElement);
  const caret = focus >= 0 && "selectionStart" in fields[focus] ? [fields[focus].selectionStart, fields[focus].selectionEnd] : null;
  el.innerHTML = html; el._html = html;
  el.scrollTop = top;
  all(SCROLLERS).forEach((x, i) => { if (scrolls[i]) [x.scrollTop, x.scrollLeft] = scrolls[i]; });
  all("details").forEach((d, i) => { if (open[i] !== undefined) d.open = open[i]; });
  all("input, textarea, select").forEach((x, i) => {
    if (values[i] !== undefined && values[i] !== "" && x.type !== "checkbox" && x.type !== "radio") x.value = values[i];
    if (i === focus) { x.focus(); if (caret) try { x.setSelectionRange(...caret); } catch (e) { /* not a text field */ } }
  });
  return true;
}
window.setHtml = setHtml;
const ICON = { working: "◐", pass: "✓", fail: "✕", "": "○" };
// A story's state follows its requirements: verified when all pass, failing when one fails.
function storyStatus(st, reqs, working) {
  const mine = reqs.filter((r) => st.requirements.includes(r.id));
  if (mine.some((r) => r.id === working)) return "working";
  if (mine.length && mine.every((r) => r.result?.passed)) return "pass";
  return mine.some((r) => r.result && !r.result.passed) ? "fail" : "";
}
function reqItem(r, working, nested) {
  const st = r.id === working ? "working" : reqStatus(r);
  return `<li data-id="${esc(r.id)}" class="req-item ${st} ${nested ? "nested" : ""} ${r.id === rq.cur ? "active" : ""}">
    <span class="ricon">${ICON[st]}</span><span class="ttl"><span class="rid">${esc(r.id)}</span> ${esc(r.title)}${r.kind === "non_functional" ? ` <span class="nfr">NFR</span>` : ""}</span>
    <small>${r.id === working ? "working…" : esc(reqLine(r))}</small></li>`;
}
function renderReqs() {
  const p = state.project, reqs = p.requirements, sts = p.stories || [], working = workingReq();
  const passed = reqs.filter((r) => r.result?.passed).length, failing = reqs.filter((r) => r.result && !r.result.passed).length;
  $("#reqs-summary").textContent = reqs.length || sts.length ? `${sts.length} stories · ${reqs.length} requirements · ${passed} verified${failing ? ` · ${failing} failing` : ""}` : "";
  const ids = [...sts.map((x) => x.id), ...reqs.map((r) => r.id)];
  if (!rq.cur || !ids.includes(rq.cur)) rq.cur = (reqs.find((r) => r.result && !r.result.passed) || sts[0] || reqs[0])?.id || null;
  const byId = Object.fromEntries(reqs.map((r) => [r.id, r]));
  const loose = reqs.filter((r) => !(r.stories || []).length);
  const html = sts.map((st) => {
    const s = storyStatus(st, reqs, working);
    const done = st.requirements.filter((id) => byId[id]?.result?.passed).length;
    return `<li data-id="${esc(st.id)}" class="story-item ${s} ${st.id === rq.cur ? "active" : ""}">
      <span class="ricon">${ICON[s]}</span><span class="ttl"><span class="rid">${esc(st.id)}</span> ${esc(st.title)}</span>
      <small>${st.requirements.length} requirement(s) · ${done} verified${st.ready === false ? ` · <span style="color:var(--bad)">needs clarification</span>` : ""}</small></li>`
      + st.requirements.map((id) => byId[id] ? reqItem(byId[id], working, true) : "").join("");
  }).join("") + (loose.length ? `<li class="grp muted small">Not part of a story</li>` + loose.map((r) => reqItem(r, working, false)).join("") : "");
  setHtmlKeepScroll($("#req-list"), html || `<li class="muted small">No stories or requirements yet</li>`);
  $$("#req-list li[data-id]").forEach((li) => li.onclick = guard(async () => {
    await flushReq(); await window.flushStories?.(); rq.cur = li.dataset.id; rq.editing = false; renderReqs();
  }));
  if (!rq.editing) renderReqPane();
}
function renderReqPane() {
  const p = state.project;
  const story = (p.stories || []).find((x) => x.id === rq.cur);
  if (story && window.renderStoryPane) return window.renderStoryPane(story);
  const r = p.requirements.find((x) => x.id === rq.cur);
  if (!r) {
    $("#req-pane").innerHTML = `<div class="note-empty muted">No user stories yet.<br><br>
      <button class="primary" data-go-chat>+ Requirements chat</button><br><br>
      or type one on the left, or press ✨ Draft to generate stories and requirements from the description.</div>`;
    $("#req-pane [data-go-chat]").onclick = () => newSession("requirements");
    return;
  }
  const working = workingReq() === r.id, st = working ? "working" : reqStatus(r);
  const [stLabel, stCls] = REQ_ST[st];
  const res = r.result || {}, chk = res.check, v = res.verdict;
  const head = `<div class="note-head">
      <span class="rid big">${esc(r.id)}</span><h3>${esc(r.title)}</h3><span class="st ${stCls}">${stLabel}</span>
      <span id="req-saved" class="muted small"></span><span class="spacer"></span>
      <div class="seg"><button data-rm="view" class="${rq.editing ? "" : "on"}">Read</button><button data-rm="edit" class="${rq.editing ? "on" : ""}">Edit</button></div>
      <button class="ghost danger" data-rm="del">Delete</button></div>`;
  let body;
  if (!rq.editing) {
    body = `<div class="note-view req-view">
      <div class="row gap wrap small"><span class="badge">${r.kind === "non_functional" ? "non-functional" : "functional"}</span>
        ${(r.stories || []).length ? `Part of ${r.stories.map((id) => `<a href="#" data-open="${esc(id)}" class="mono">${esc(id)}</a>`).join(", ")}`
          : `<span class="muted">not part of a user story</span>`}</div>
      ${r.description ? `<p>${esc(r.description)}</p>` : `<p class="muted">No description.</p>`}
      <h4>Acceptance criteria</h4>
      <ul class="crit ${st}">${(r.acceptance_criteria || []).map((c) => `<li>${esc(c)}</li>`).join("") || `<li class="muted">None yet: add them in Edit.</li>`}</ul>
      <h4>Verification</h4>
      <p class="small">${r.verification === "review" ? "Judged by the independent reviewer (needs judgement or a browser)." :
        r.check?.command ? `Locked test: <span class="mono">${esc(r.check.command)}</span>` : "A locked test is written on the next run."}
        · priority <b>${esc(r.priority)}</b></p>
      ${chk || v ? `<h4>Last result <span class="muted small">iteration ${res.iteration}</span></h4>
        <div class="result-box ${reqStatus(r)}">
          ${chk ? `<div><b>Test</b> → exit ${chk.exit} ${chk.passed ? "✓" : "✕"}</div>${!chk.passed ? `<pre>${esc(chk.output.slice(-2500))}</pre>` : ""}` : ""}
          ${v ? `<div><b>Reviewer:</b> ${v.passed ? "pass" : "fail"} — ${esc(v.evidence)}</div>${v.fix_instructions ? `<div class="muted">Fix: ${esc(v.fix_instructions)}</div>` : ""}` : ""}
        </div>` : ""}
    </div>`;
  } else {
    body = `<div class="note-view req-edit">
      <label>Title<input data-f="title" value="${esc(r.title)}"></label>
      <label>Description<textarea data-f="description" rows="3">${esc(r.description || "")}</textarea></label>
      <label>Acceptance criteria <span class="muted">(one per line, concrete and checkable)</span>
        <textarea data-f="acceptance_criteria" rows="${Math.min(14, Math.max(4, (r.acceptance_criteria || []).length + 2))}">${esc((r.acceptance_criteria || []).join("\n"))}</textarea></label>
      <div class="row gap wrap">
        <label class="inline">Kind <select data-f="kind">${[["functional", "functional"], ["non_functional", "non-functional"]].map(([x, l]) => `<option value="${x}" ${x === (r.kind || "functional") ? "selected" : ""}>${l}</option>`).join("")}</select></label>
        <label class="inline">Priority <select data-f="priority">${["must", "should", "could"].map((x) => `<option ${x === r.priority ? "selected" : ""}>${x}</option>`).join("")}</select></label>
        <label class="inline">Verified by <select data-f="verification">${[["automated", "locked test"], ["review", "reviewer"]].map(([x, l]) => `<option value="${x}" ${x === r.verification ? "selected" : ""}>${l}</option>`).join("")}</select></label>
      </div>
      <p class="muted small">Saves automatically. Changing a requirement discards its old test; a new one is written on the next run.</p>
    </div>`;
  }
  // The pane re-renders on every poll while the loop runs; keep the reader's scroll position.
  const sameReq = $("#req-pane").dataset.req === `${r.id}:${rq.editing}`;
  const scrolls = sameReq ? $$("#req-pane .note-view, #req-pane pre").map((el) => el.scrollTop) : [];
  if (!sameReq) $("#req-pane")._html = null;
  setHtml($("#req-pane"), head + body);
  $("#req-pane").dataset.req = `${r.id}:${rq.editing}`;
  $$("#req-pane .note-view, #req-pane pre").forEach((el, i) => { if (scrolls[i]) el.scrollTop = scrolls[i]; });
  $$("#req-pane [data-rm]").forEach((b) => b.onclick = guard(async () => {
    const m = b.dataset.rm;
    if (m === "del") {
      if (!confirm(`Delete ${r.id} "${r.title}"?`)) return;
      state.project.requirements = state.project.requirements.filter((x) => x.id !== r.id);
      rq.cur = null; rq.dirty = true; await flushReq(); return renderReqs();
    }
    await flushReq(); rq.editing = m === "edit"; renderReqPane();
    if (rq.editing) $("#req-pane [data-f=title]")?.focus();
  }));
  $$("#req-pane [data-open]").forEach((a) => a.onclick = (e) => { e.preventDefault(); openReq(a.dataset.open); });
  $$("#req-pane [data-f]").forEach((el) => el.oninput = el.onchange = () => {
    r[el.dataset.f] = el.dataset.f === "acceptance_criteria" ? el.value.split("\n").map((s) => s.trim()).filter(Boolean) : el.value;
    rq.dirty = true; $("#req-saved").textContent = "editing…";
    clearTimeout(rq.timer); rq.timer = setTimeout(flushReq, 1200);
    if (el.dataset.f === "title") { const li = $(`#req-list li[data-id="${CSS.escape(r.id)}"] .ttl`); if (li) li.innerHTML = `<span class="rid">${esc(r.id)}</span> ${esc(el.value)}`; }
  });
}
async function flushReq() {
  clearTimeout(rq.timer);
  if (!rq.dirty) return;
  rq.dirty = false;
  state.project = await api(`/api/projects/${state.pid}/requirements`, { method: "PUT", body: { requirements: state.project.requirements } });
  const el = $("#req-saved"); if (el) el.textContent = state.project.queued ? "queued for the next iteration" : "saved ✓";
  if (!rq.editing) renderReqs();
}
async function saveReqs() { rq.dirty = true; await flushReq(); }
// New requirement (optionally linked to a story); returns its id.
async function addRequirement(title, storyId = "", kind = "functional") {
  await flushReq();
  const before = new Set(state.project.requirements.map((r) => r.id));
  state.project.requirements.push({ id: "", title, description: "", acceptance_criteria: [], verification: "automated", priority: "must", kind });
  state.project = await api(`/api/projects/${state.pid}/requirements`, { method: "PUT", body: { requirements: state.project.requirements } });
  const id = state.project.requirements.find((r) => !before.has(r.id))?.id;
  if (storyId && id) await window.linkRequirement?.(storyId, id);
  rq.cur = id; rq.editing = true; renderReqs(); renderReqPane();
  $("#req-pane [data-f=acceptance_criteria]")?.focus();
  return id;
}
window.addRequirement = addRequirement;
$("#req-new-form").onsubmit = guard(async (e) => {  // a new user story; requirements are added inside it
  e.preventDefault();
  const title = $("#req-new-title").value.trim(); if (!title) return $("#req-new-title").focus();
  $("#req-new-title").value = "";
  await window.createStory(title);
});
function openReq(id) {
  if (state.tab !== "overview") switchTab("overview");
  rq.cur = id; rq.editing = false; renderReqs();
  $("#req-pane").scrollIntoView({ behavior: "smooth", block: "start" });
}
window.openReq = openReq;
window.addEventListener("beforeunload", () => { if (rq.dirty) flushReq(); });
$("#btn-draft").onclick = guard(async () => {
  await saveMeta(true);
  await api(`/api/projects/${state.pid}/draft-requirements`, { method: "POST" });
  toast("Drafting requirements…"); refreshProject();
});
async function saveMeta(quiet) {
  state.project = await api(`/api/projects/${state.pid}/meta`, { method: "PUT", body: {
    description: $("#p-desc").value, answers: $("#p-answers").value,
    notes: $("#p-notes").value.split("\n").map((s) => s.trim()).filter(Boolean) } });
  if (!quiet) toast("Saved");
}
$("#btn-save-meta").onclick = guard(() => saveMeta(false));

// --------------------------------------------------------------- loop
async function loadSandbox() {
  const s = await api(`/api/projects/${state.pid}/sandbox`).catch(() => null);
  if (!s) return;
  const running = s.state === "running";
  const live = `/desktop/${encodeURIComponent(state.pid)}`;
  const desktop = !s.sandboxed ? ""
    : s.desktop ? `<a class="desktop-shot" href="${live}" target="_blank" rel="noopener" title="Open the live desktop in a new tab">
          <img id="sbx-shot" hidden alt="Current screen of the sandbox desktop"><span id="sbx-shot-msg" class="muted">Loading screen…</span></a>
        <div class="row gap small"><span id="sbx-shot-time" class="muted grow"></span>
          <a href="${live}" target="_blank" rel="noopener">Open live desktop ↗</a></div>`
    : running ? `<div class="muted" style="margin-top:6px">This sandbox was created before the virtual desktop existed. Reset it to get one.</div>`
    : `<div class="muted" style="margin-top:6px">Start the sandbox to see its desktop.</div>`;
  $("#sandbox-bar").innerHTML = s.sandboxed
    ? `<div class="row gap"><span class="badge ${running ? "pass" : ""}">${esc(s.state)}</span><span class="spacer"></span>
         ${running ? `<button class="ghost" data-sbx="stop">Stop</button>` : `<button class="ghost" data-sbx="start">Start</button>`}
         <button class="ghost" data-sbx="reset" title="Remove the container (installed packages, caches). Project files stay.">Reset</button></div>
       <div class="app-run">
         <div class="row gap"><button class="primary" id="app-start" title="Run the app in a window on the sandbox desktop">▶ Start app</button>
           <button class="ghost" id="app-stop" hidden>■ Stop app</button><span class="spacer"></span>
           <button class="ghost" id="app-edit" title="Start command and URL">⚙</button></div>
         <div id="app-cfg" hidden>
           <label>Start command<input id="app-cmd" class="mono" spellcheck="false"></label>
           <label>Open in the sandbox browser (empty = none)<input id="app-url" class="mono" spellcheck="false" placeholder="http://localhost:8000/"></label>
           <div class="muted small" id="app-default"></div>
         </div>
         <div id="app-msg" class="muted small"></div>
       </div>
       ${desktop}
       <div class="env-row small"><b>Environment</b>
         ${state.project?.environment ? `<span class="badge ${state.project.environment.status === "ready" ? "pass" : "fail"}">${esc(state.project.environment.status)}</span>
           <span class="muted" title="${esc(state.project.environment.summary || "")}">set up by the DevOps agent${state.project.environment.script ? ` · <span class="mono">${esc(state.project.environment.script)}</span>` : ""}</span>`
           : `<span class="muted">not set up yet: the DevOps agent prepares it after planning</span>`}
         <button class="ghost small" data-sbx="environment" title="Let the DevOps agent check and set up the sandbox again">Reconfigure</button></div>
       <div class="muted" style="margin-top:6px">Own container <span class="mono">${esc(s.name)}</span> · ${esc(String(s.cpus))} CPU · ${esc(s.memory)} RAM.
         Sees only this project; tests are read-only.</div>`
    : `<span class="muted">⚠ Commands run inside the Loopsmith container. Enable per-project sandboxes in Settings.</span>`;
  refreshShot();
  if (s.sandboxed) loadApp();
  $$("#sandbox-bar [data-sbx]").forEach((b) => b.onclick = guard(async () => {
    if (b.dataset.sbx === "environment") {
      await api(`/api/projects/${state.pid}/environment`, { method: "POST" });
      toast("The DevOps agent is setting up the sandbox"); return refreshProject();
    }
    if (b.dataset.sbx === "reset" && !confirm("Reset the sandbox? Caches and anything installed by hand are removed; project files stay, and the DevOps agent's environment script is re-applied to the new container.")) return;
    await api(`/api/projects/${state.pid}/sandbox/${b.dataset.sbx}`, { method: "POST" }); loadSandbox();
  }));
}

// "Start app": runs the plan's setup + start command in a terminal on the sandbox desktop and opens its URL there.
async function loadApp() {
  const pid = state.pid;
  const a = await api(`/api/projects/${pid}/app`).catch(() => null);
  if (!a || pid !== state.pid || !$("#app-start")) return;
  const cmd = $("#app-cmd"), url = $("#app-url");
  if (!cmd.dataset.touched) cmd.value = a.command;
  if (!url.dataset.touched) url.value = a.url;
  [cmd, url].forEach((i) => i.oninput = () => i.dataset.touched = "1");
  $("#app-default").textContent = a.custom
    ? `Plan default: ${a.defaults.command || "(none)"}${a.defaults.url ? " · " + a.defaults.url : ""}`
    : "From the plan's setup and run commands.";
  $("#app-stop").hidden = !a.running;
  $("#app-start").textContent = a.running ? "↻ Restart app" : "▶ Start app";
  $("#app-msg").textContent = a.running ? "Running on the sandbox desktop."
    : a.command ? "" : "The plan has no run command yet. Enter one under ⚙.";
  if (!a.command) $("#app-cfg").hidden = false;
  $("#app-edit").onclick = () => { $("#app-cfg").hidden = !$("#app-cfg").hidden; };
  $("#app-start").onclick = guard(async () => {
    if (state.project?.running) throw new Error("Stop the build loop first: it starts the app itself to verify it.");
    $("#app-start").disabled = true; $("#app-msg").textContent = "Starting…";
    try {
      const r = await api(`/api/projects/${pid}/app/start`, { method: "POST", body: { command: cmd.value, url: url.value } });
      cmd.dataset.touched = ""; url.dataset.touched = "";
      toast(r.url ? `App starting. ${r.url} opens in the sandbox browser once it is ready.` : "App started on the sandbox desktop.");
    } finally { if ($("#app-start")) $("#app-start").disabled = false; }
    loadSandbox();
  });
  $("#app-stop").onclick = guard(async () => {
    await api(`/api/projects/${pid}/app/stop`, { method: "POST" }); loadApp();
  });
}

// Current screen of the sandbox desktop, refreshed every few seconds while the overview tab is open and visible.
async function refreshShot() {
  clearTimeout(state.shotTimer);
  const gen = state.shotGen = (state.shotGen || 0) + 1;
  const img = $("#sbx-shot");
  if (!img || state.tab !== "overview" || !state.pid) return;
  let wait = 3000;
  if (!document.hidden) {
    const r = await fetch(`/api/projects/${state.pid}/sandbox/screenshot`, { cache: "no-store" }).catch(() => null);
    if (gen !== state.shotGen || !img.isConnected) return;
    const msg = $("#sbx-shot-msg");
    if (r && r.ok) {
      const url = URL.createObjectURL(await r.blob());
      if (gen !== state.shotGen) return URL.revokeObjectURL(url);
      if (img.dataset.url) URL.revokeObjectURL(img.dataset.url);
      img.src = img.dataset.url = url; img.hidden = false; msg.hidden = true;
      $("#sbx-shot-time").textContent = `Updated ${new Date().toLocaleTimeString()} · click to interact`;
    } else {
      const detail = r ? (await r.json().catch(() => ({}))).detail : "";
      msg.textContent = detail || "Screen not available."; msg.hidden = false; img.hidden = !img.dataset.url;
      wait = 6000;
    }
  }
  state.shotTimer = setTimeout(() => gen === state.shotGen && refreshShot(), wait);
}

// Per-step tokens and real time. Fetched at most every 8s (the usage log can be long).
async function loadSteps(force = false) {
  if (!state.pid || (!force && state.usageAt && Date.now() - state.usageAt < 8000)) return;
  state.usageAt = Date.now();
  state.usage = await api(`/api/projects/${state.pid}/usage`).catch(() => state.usage);
  renderSteps("#steps"); renderPipelineOnly();
}
function renderPipelineOnly() { if (state.project) window.renderPipeline?.(state.project, state.sessions, state.usage); }
function renderSteps(sel) {
  const u = state.usage; if (!u || !$(sel)) return;
  const steps = u.steps || [], p = state.project, now = Date.now() / 1000;
  const live = p?.running && steps.length && now - steps[steps.length - 1].end < 120;
  if (sel === "#steps") {
    const wall = steps.reduce((n, s) => n + s.wall_s, 0);
    $("#steps-total").textContent = steps.length ? `· ${steps.length} steps · ${ktok(steps.reduce((n, s) => n + s.tokens, 0))} tokens · ${dur(wall)} real time` : "";
  }
  if (!steps.length) { setHtml($(sel), `<p class="muted small">No loop steps yet.</p>`); return; }
  const maxTok = Math.max(...steps.map((s) => s.tokens));
  setHtml($(sel), `<table class="steps"><tr><th>Step</th><th class="c">Iter.</th><th class="n">Calls</th><th>Tokens (in / out)</th>
      <th class="n">Model</th><th class="n">Real time</th><th class="n">Started</th></tr>` +
    steps.slice().reverse().map((s, i) => {
      const running = live && i === 0;
      const wall = running ? now - s.start : s.wall_s;
      return `<tr class="${running ? "running" : ""}"><td><span class="ph ${esc(s.phase)}">${esc(s.label)}</span>${running ? ` <span class="st working">running</span>` : ""}
        ${s.model ? `<br><span class="muted small mono">${esc(s.model)}</span>` : ""}</td>
        <td class="c muted">${s.iteration ?? "–"}</td><td class="n">${s.calls}</td>
        <td><div class="tokbar"><div style="width:${Math.max(2, (s.tokens / maxTok) * 100)}%"></div></div>
          <span class="small">${ktok(s.prompt)} / ${ktok(s.completion)}</span></td>
        <td class="n">${dur(s.ms / 1000)}</td><td class="n"><b>${dur(wall)}</b></td><td class="n muted">${clock(s.start)}</td></tr>`;
    }).join("") + "</table>");
}

function renderLoop() {
  const p = state.project; if (!p) return;
  window.renderPipeline?.(p, state.sessions, state.usage);
  loadSteps();
  const hist = p.history || [];
  const LATEST = 3;  // the Overview shows the latest rounds; the full history has its own page
  if (!p.requirements.length) { setHtml($("#matrix"), `<p class="muted">No requirements yet.</p>`); }
  else {
    setHtml($("#matrix"), matrixHtml(p, hist.slice(-LATEST)) + (hist.length > LATEST
      ? `<p class="small"><a href="#/p/${encodeURIComponent(p.id)}/history" target="_blank" rel="noopener">All ${hist.length} verification rounds →</a></p>` : ""));
  }
  const plan = p.plan;
  setHtml($("#plan"), plan ? `<div><div><b>Stack:</b> ${esc(plan.stack)}</div>
      <div class="mono muted">setup: ${esc(plan.setup_command || "—")}</div>
      <div class="mono muted">test: ${esc(plan.test?.command || "—")}</div>
      <div class="mono muted">run: start ${esc(plan.run?.start || "—")} · ready ${esc(plan.run?.ready || "—")} · smoke ${esc(plan.run?.smoke || "—")}</div>
      <div class="mono muted">structure: ${esc(plan.structure?.preset || "—")}${plan.structure?.layout?.length ? ` · ${plan.structure.layout.length} planned paths` : ""}</div>
      ${plan.sprints ? sprintList(plan, p.tickets || []) : `<ol>${plan.tasks.map(taskItem).join("")}</ol>`}
      <details><summary>Contract</summary><pre class="code">${esc(plan.contract)}</pre></details></div>`
    : `<p class="muted">No plan yet. It is created when you run the loop.</p>`);
  const added = plan && p.plan_reqs ? p.requirements.filter((r) => r.id && !p.plan_reqs.includes(r.id)) : [];
  $("#plan-stale").innerHTML = added.length ? `<p class="small" style="color:var(--warn)">${added.length} requirement(s) were added after
    planning (${added.map((r) => esc(r.id)).join(", ")}). The loop handles them; start over only if they change the architecture.</p>` : "";
}
const taskItem = (t) => `<li>${t.done ? "✅" : "⬜"} ${esc(t.title)} <span class="muted">(${esc(t.requirements.join(", ") || "—")})</span></li>`;
// Once the Scrum Master planned a sprint, its tickets are what the workers build: show them with live status.
const TICKET_ICON = { done: "✅", in_progress: "▶", assigned: "▶", review: "🔍", qa: "🔍", rework: "↻", blocked: "⚠", failed: "✕", cancelled: "–" };
const ticketItem = (t) => `<li class="tk-li ${esc(t.status)}" data-ticket="${esc(t.id)}" data-sprint="${esc(t.sprint)}">${TICKET_ICON[t.status] || "⬜"}
  <span class="mono small">${esc(t.id)}</span> ${esc(t.title)} <span class="muted small">${esc(t.status.replace("_", " "))}${t.type === "bug" ? " · bug" : ""}</span></li>`;
const SPRINT_BADGE = { done: ["pass", "done"], carried: ["fail", "carried over"], active: ["building", "in progress"], todo: ["", "planned"] };
function sprintList(plan, tickets = []) {
  return `<div class="sprints">` + plan.sprints.slice().reverse().map((sp) => {  // newest first
    const [cls, label] = SPRINT_BADGE[sp.status] || SPRINT_BADGE.todo;
    const mine = tickets.filter((t) => t.sprint === sp.id);
    const items = mine.length ? mine.map(ticketItem).join("") : plan.tasks.filter((t) => t.sprint === sp.id).map(taskItem).join("");
    return `<div class="sprint ${esc(sp.status)}"><div class="sprint-head"><b class="mono">${esc(sp.id)}</b> ${esc(sp.goal)}
        <span class="badge ${cls}">${label}${sp.rounds ? ` · ${sp.rounds} round${sp.rounds > 1 ? "s" : ""}` : ""}</span></div>
      ${(sp.stories || []).length ? `<div class="small muted mono">${esc(sp.stories.join(", "))}</div>` : sp.requirements.length ? `<div class="small muted mono">${esc(sp.requirements.join(", "))}</div>` : ""}
      ${sp.carried?.length ? `<div class="small" style="color:var(--bad)">carried over: ${esc(sp.carried.join(", "))}</div>` : ""}
      <div class="small muted">${mine.length ? `tickets (${mine.filter((t) => t.status === "done").length}/${mine.length} done)` : "planned tasks (the Scrum Master turns them into tickets when the sprint starts)"}</div>
      <ol>${items}</ol></div>`;
  }).join("") + `</div>`;
}
document.addEventListener("click", (e) => {  // a ticket in the plan opens it on the board
  const li = e.target.closest("[data-ticket]");
  if (li && li.closest("#plan")) window.openTicket?.(li.dataset.sprint, li.dataset.ticket);
});
// Traceability matrix: one column per verification round ("S1 r2" = sprint S1, QA round 2; "it 5" = hardening).
const roundLabel = (h) => h.label || `it ${h.iteration}`;
function matrixHtml(p, its) {
  return `<table><tr><th>Story</th><th>Req</th><th>Title</th><th>Check</th>${its.map((h) => `<th class="c" title="iteration ${h.iteration}">${esc(roundLabel(h))}</th>`).join("")}<th>Now</th></tr>` +
    p.requirements.map((r) => {
      const cells = its.map((h) => `<td class="c">${h.passed.includes(r.id) ? "✅" : h.failed.includes(r.id) ? "❌" : "·"}</td>`).join("");
      const st = reqStatus(r);
      return `<tr><td class="mono muted">${esc((r.stories || []).join(", ") || "—")}</td><td class="mono">${esc(r.id)}</td><td>${esc(r.title)}${r.kind === "non_functional" ? ` <span class="nfr">NFR</span>` : ""}</td><td class="mono muted">${r.check ? (r.check.command ? "auto" : "review") : "—"}</td>${cells}
        <td>${st ? `<span class="badge ${st}">${st}</span>` : "—"}</td></tr>`;
    }).join("") + gateRows(p, its) + "</table>";
}
// The full history page (#/p/<id>/history): every verification round.
function renderHistory() {
  const p = state.project; if (!p) return;
  const hist = p.history || [];
  setHtml($("#history-matrix"), hist.length ? matrixHtml(p, hist) : `<p class="muted">No verification rounds yet.</p>`);
  $("#history-sum").textContent = `${hist.length} round(s) · newest on the right`;
}
// Project-level gates under the requirements: TESTS · RUN · STRUCTURE · QUALITY.
const GATE_LABEL = { tests: ["TESTS", "unit tests"], run: ["RUN", "start · ready · smoke"], structure: ["STRUCTURE", "layout rules"], quality: ["QUALITY", "quality goals"] };
function gateState(r) { return !r || r.skipped || r.passed == null ? "" : r.passed ? "pass" : "fail"; }
function gateRows(p, its) {
  const g = p.gates || {};
  if (!its.some((h) => h.gates) && !Object.keys(g).length) return "";
  return `<tr class="gate-sep"><td colspan="${its.length + 5}">Gates</td></tr>` + Object.entries(GATE_LABEL).map(([k, [name, what]]) => {
    const cells = its.map((h) => { const v = h.gates?.[k]; return `<td class="c">${v === true ? "✅" : v === false ? "❌" : "·"}</td>`; }).join("");
    const st = gateState(g[k]);
    return `<tr class="gate-row" data-gate="${k}"><td></td><td class="mono">${name}</td><td>${what}</td><td class="mono muted">${k === "structure" || k === "quality" ? esc(g[k]?.gate || "") : "auto"}</td>${cells}
      <td>${st ? `<span class="badge ${st}">${st}</span>` : "—"}</td></tr>`;
  }).join("");
}
document.addEventListener("click", (e) => { if (e.target.closest(".gate-row")) switchTab("quality"); });

function renderEvent(e) {
  if ($("#log-hide-chat").checked && e.session) return "";
  const t = new Date(e.t * 1000).toLocaleTimeString();
  const cls = [e.kind, e.passed === true ? "pass" : e.passed === false ? "fail" : ""].join(" ");
  return `<div class="ev ${cls}"><span class="t">${t}</span>${e.role ? `<span class="r">${esc(e.role)}</span>` : ""}${esc(e.text)}</div>`;
}
async function pollEvents() {
  if (!state.pid) return;
  const { events, offset } = await api(`/api/projects/${state.pid}/events?offset=${state.offset}`);
  state.offset = offset;
  if (!events.length) return;
  const last = [...events].reverse().find((e) => e.role);
  if (last) window.setActivity?.(last);
  if (events.some((e) => e.session) || events.some((e) => e.kind === "chat_done")) {
    state.sessions = await api(`/api/projects/${state.pid}/sessions`).catch(() => state.sessions);
    updateChatBadge();
    if (state.tab === "overview") renderLoop();
    if (state.tab === "chat") loadSessions();
    if (events.some((e) => e.kind === "chat_done")) loadProjects();
  }
  const log = $("#log");
  const atBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 40;
  log.insertAdjacentHTML("beforeend", events.map(renderEvent).join(""));
  while (log.childElementCount > 1500) log.firstElementChild.remove();
  if (atBottom) log.scrollTop = log.scrollHeight;
  if (events.some((e) => ["phase", "iteration", "verdict", "check", "requirements", "plan"].includes(e.kind))) refreshProject();
  if (state.sid && events.some((e) => e.session === state.sid)) loadSession(state.sid);
}
$("#log-hide-chat").onchange = () => { $("#log").innerHTML = ""; state.offset = 0; pollEvents(); };
$("#btn-replan").onclick = guard(async () => {
  if (!confirm("Start over with a new plan?\n\nThe plan, contract and ALL acceptance tests are thrown away and regenerated on the next run. Your code stays.")) return;
  state.project = await api(`/api/projects/${state.pid}/replan`, { method: "POST" }); renderLoop(); renderReqs();
  toast("Plan and checks will be regenerated on the next run");
});

// --------------------------------------------------------------- chat
const CHAT_SECTIONS = [
  { mode: "requirements", title: "Requirements", hint: "The assistant interviews you and writes requirements" },
  { mode: "ask", title: "Ask", hint: "Questions about the code, plan or status (read-only)" },
  { mode: "build", title: "Build", hint: "Interactive coding in the project's sandbox" },
];
const ST_LABEL = { draft: "Draft", working: "Working", waiting: "Waiting for you", done: "Done" };
const stChip = (st) => `<span class="st ${st}">${ST_LABEL[st] || esc(st)}</span>`;
function updateChatBadge() {
  const n = (state.sessions || []).filter((s) => s.status === "waiting").length;
  $("#chat-waiting").hidden = !n; $("#chat-waiting").textContent = n;
}
async function loadSessions() {
  const list = await api(`/api/projects/${state.pid}/sessions`);
  state.sessions = list;
  updateChatBadge();
  const order = { working: 0, waiting: 1, draft: 2, done: 3 };
  const item = (s) => `<li data-id="${esc(s.id)}" class="${s.id === state.sid ? "active" : ""} st-${s.status}">
      <span class="ttl">${esc(s.title)}</span><small>${stChip(s.status)} ${s.count} msg · ${ago(s.updated)}</small></li>`;
  $("#session-list").innerHTML = CHAT_SECTIONS.map((sec) => {
    const items = list.filter((s) => s.mode === sec.mode).sort((a, b) => order[a.status] - order[b.status] || b.updated - a.updated);
    const open = items.filter((s) => s.status !== "done"), done = items.filter((s) => s.status === "done");
    const waiting = open.filter((s) => s.status === "waiting").length;
    return `<section class="chat-sec">
      <div class="chat-sec-head" title="${esc(sec.hint)}"><b>${sec.title}</b>${waiting ? `<span class="count">${waiting}</span>` : ""}
        <span class="spacer"></span><button class="ghost add" data-new-mode="${sec.mode}" title="New ${sec.title.toLowerCase()} chat">+</button></div>
      <ul class="items">${open.map(item).join("") || (done.length ? "" : `<li class="muted small empty-sec" data-new-mode="${sec.mode}">+ ${esc(sec.hint)}</li>`)}</ul>
      ${done.length ? `<details class="done-group"><summary class="muted small">Done (${done.length})</summary><ul class="items">${done.map(item).join("")}</ul></details>` : ""}
    </section>`;
  }).join("");
  $$("#session-list li[data-id]").forEach((li) => li.onclick = () => loadSession(li.dataset.id));
  $$("#session-list [data-new-mode]").forEach((b) => b.onclick = guard(() => newSession(b.dataset.newMode)));
  if (!state.sid) { $("#chat-view").hidden = true; $("#chat-empty").hidden = false; }
}
async function loadSession(sid) {
  const s = await api(`/api/projects/${state.pid}/sessions/${sid}`);
  const changed = state.sid !== sid;
  state.sid = sid; state.session = s;
  $("#chat-empty").hidden = true; $("#chat-view").hidden = false;
  $("#chat-title").textContent = s.title; $("#chat-mode").textContent = s.mode;
  $("#chat-status").className = `st ${s.status}`; $("#chat-status").textContent = ST_LABEL[s.status] || s.status;
  $("#btn-done-session").textContent = s.status === "done" ? "↺ Reopen" : "✓ Mark done";
  const listed = (state.sessions || []).find((x) => x.id === s.id);
  if (listed && listed.status !== s.status) { listed.status = s.status; loadSessions(); }
  const box = $("#messages");
  const atBottom = changed || box.scrollHeight - box.scrollTop - box.clientHeight < 60;
  const results = {};
  s.messages.forEach((m) => { if (m.role === "tool") results[m.tool_call_id] = m.content; });
  if (changed) box._html = null;  // another chat: render fresh
  setHtml(box, s.messages.map((m) => {
    if (m.role === "user") return `<div class="msg user">${esc(m.content)}</div>`;
    if (m.role === "assistant") {
      let h = m.content ? `<div class="msg assistant">${md(m.content)}</div>` : "";
      (m.tool_calls || []).forEach((c) => {
        h += `<details class="tool"><summary>🔧 ${esc(c.function.name)}(${esc(String(c.function.arguments).slice(0, 140))})</summary>
          <pre>${esc(c.function.arguments)}</pre><pre>${esc(results[c.id] ?? "…")}</pre></details>`;
      });
      return h;
    }
    return "";
  }).join("") + (s.busy ? `<div class="typing">working… (local models can be slow)</div>` : ""));
  if (!s.messages.length) setHtml(box, `<div class="muted">${{
    requirements: "Describe what you want to build. I'll ask questions and write the requirements as we go.",
    ask: "Ask anything about the project, code, plan or verification status.",
    build: "Tell me what to change. I'll edit, run and check the code." }[s.mode]}</div>`);
  if (atBottom) box.scrollTop = box.scrollHeight;
  $("#btn-send").disabled = s.busy; $("#btn-chat-stop").hidden = !s.busy;
  if (changed) { loadSessions(); syncHash(); } else $$("#session-list li").forEach((li) => li.classList.toggle("active", li.dataset.id === sid));
  if (!s.busy && s.mode === "requirements") refreshProject();
}
async function newSession(mode) {
  if (state.tab !== "chat") switchTab("chat");
  const s = await api(`/api/projects/${state.pid}/sessions`, { method: "POST", body: { mode } });
  state.sid = null; await loadSessions(); await loadSession(s.id); $("#chat-input").focus();
}
window.newSession = newSession;

$("#chat-form").onsubmit = guard(async (e) => {
  e.preventDefault();
  const text = $("#chat-input").value.trim();
  if (!text || !state.sid) return;
  await api(`/api/projects/${state.pid}/sessions/${state.sid}/message`, { method: "POST", body: { text } });
  $("#chat-input").value = ""; loadSession(state.sid);
});
$("#chat-input").onkeydown = (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) $("#chat-form").requestSubmit(); };
$("#btn-chat-stop").onclick = guard(() => api(`/api/projects/${state.pid}/sessions/${state.sid}/stop`, { method: "POST" }));
$("#btn-done-session").onclick = guard(async () => {
  const done = state.session?.status !== "done";
  await api(`/api/projects/${state.pid}/sessions/${state.sid}`, { method: "PATCH", body: { status: done ? "done" : "open" } });
  toast(done ? "Chat marked done" : "Chat reopened");
  await loadSession(state.sid); await loadSessions(); renderLoop(); loadProjects();
});
$("#btn-del-session").onclick = guard(async () => {
  if (!confirm("Delete this session? (It stays in git history.)")) return;
  await api(`/api/projects/${state.pid}/sessions/${state.sid}`, { method: "DELETE" });
  state.sid = null; loadSessions(); syncHash();
});

// --------------------------------------------------------------- knowledge
// Knowledge = a small notes app: list left, the selected note right; autosave while editing.
const kn = { list: [], cur: null, content: "", editing: false, timer: null, dirty: false };
const noteTitle = (k) => ((k.preview || "").match(/^#\s+(.+)$/m) || [])[1] || k.name.replace(/\.md$/, "").replace(/-/g, " ");
async function loadKnowledge() {
  kn.list = await api(`/api/projects/${state.pid}/knowledge`);
  renderNoteList();
  if (kn.cur && kn.list.some((k) => k.name === kn.cur)) { if (!kn.editing) openNote(kn.cur); }
  else if (kn.list.length && !kn.cur) openNote(kn.list[0].name);
  else if (!kn.list.length) { kn.cur = null; $("#note-pane").innerHTML = `<div class="note-empty muted">No notes yet. Type a title on the left and press Enter to create the first one.</div>`; }
}
function renderNoteList() {
  const q = $("#k-search").value.trim().toLowerCase();
  const rows = kn.list.filter((k) => !q || (k.name + " " + k.preview).toLowerCase().includes(q));
  $("#k-list").innerHTML = rows.map((k) => `<li data-n="${esc(k.name)}" class="${k.name === kn.cur ? "active" : ""}">
      <span class="ttl">${esc(noteTitle(k))}</span><small>${esc(k.preview.replace(/^#.*\n?/, "").replace(/\s+/g, " ").slice(0, 70)) || "empty"}</small></li>`).join("")
    || `<li class="muted small">${q ? "No matches" : "No notes yet"}</li>`;
  $$("#k-list li[data-n]").forEach((li) => li.onclick = guard(async () => { await flushNote(); openNote(li.dataset.n); }));
}
$("#k-search").oninput = renderNoteList;
async function openNote(name, edit = false) {
  const k = await api(`/api/projects/${state.pid}/knowledge/${encodeURIComponent(name)}`);
  Object.assign(kn, { cur: k.name, content: k.content, editing: edit, dirty: false });
  renderNoteList(); renderNote();
}
function renderNote() {
  const title = ((kn.content.match(/^#\s+(.+)$/m) || [])[1]) || kn.cur.replace(/\.md$/, "");
  $("#note-pane").innerHTML = `<div class="note-head">
      <h3>${esc(title)}</h3><span id="note-saved" class="muted small"></span><span class="spacer"></span>
      <div class="seg"><button data-nm="view" class="${kn.editing ? "" : "on"}">Read</button><button data-nm="edit" class="${kn.editing ? "on" : ""}">Edit</button></div>
      <button class="ghost danger" data-nm="del" title="Delete note">Delete</button></div>
    ${kn.editing ? `<textarea id="note-editor" spellcheck="true">${esc(kn.content)}</textarea>
      <div class="muted small">Markdown. Saves automatically · ⌘/Ctrl+S to save now · file: <span class="mono">.loopsmith/knowledge/${esc(kn.cur)}</span></div>`
      : `<div class="md-view note-view">${kn.content.replace(/^#\s+.+\n?/, "").trim() ? md(kn.content.replace(/^#\s+.+\n?/, "")) : `<p class="muted">Empty note. Click Edit.</p>`}</div>`}`;
  $$("#note-pane [data-nm]").forEach((b) => b.onclick = guard(async () => {
    const m = b.dataset.nm;
    if (m === "del") {
      if (!confirm(`Delete "${title}"? (It stays in git history.)`)) return;
      await api(`/api/projects/${state.pid}/knowledge/${encodeURIComponent(kn.cur)}`, { method: "DELETE" });
      kn.cur = null; return loadKnowledge();
    }
    await flushNote(); kn.editing = m === "edit"; renderNote();
    if (kn.editing) $("#note-editor").focus();
  }));
  const ed = $("#note-editor");
  if (ed) {
    ed.oninput = () => { kn.content = ed.value; kn.dirty = true; $("#note-saved").textContent = "editing…"; clearTimeout(kn.timer); kn.timer = setTimeout(flushNote, 900); };
    ed.onkeydown = (e) => { if ((e.metaKey || e.ctrlKey) && e.key === "s") { e.preventDefault(); flushNote(); } };
  }
}
async function flushNote() {
  clearTimeout(kn.timer);
  if (!kn.dirty || !kn.cur) return;
  kn.dirty = false;
  await api(`/api/projects/${state.pid}/knowledge/${encodeURIComponent(kn.cur)}`, { method: "PUT", body: { content: kn.content } });
  const el = $("#note-saved"); if (el) el.textContent = "saved ✓";
  const row = kn.list.find((k) => k.name === kn.cur); if (row) { row.preview = kn.content.slice(0, 160); renderNoteList(); }
}
$("#k-new-form").onsubmit = guard(async (e) => {
  e.preventDefault();
  const title = $("#k-new-title").value.trim(); if (!title) return $("#k-new-title").focus();
  await flushNote();
  const r = await api(`/api/projects/${state.pid}/knowledge/${encodeURIComponent(title)}`, { method: "PUT", body: { content: `# ${title}\n\n` } });
  $("#k-new-title").value = "";
  kn.list = await api(`/api/projects/${state.pid}/knowledge`);
  await openNote(r.name, true);
  const ed = $("#note-editor"); ed.focus(); ed.setSelectionRange(ed.value.length, ed.value.length);
});
window.addEventListener("beforeunload", () => { if (kn.dirty) flushNote(); });

// --------------------------------------------------------------- files
async function loadFiles() {
  const files = await api(`/api/projects/${state.pid}/tree`);
  const root = {};
  files.forEach((f) => { let n = root; const parts = f.split("/"); parts.forEach((p, i) => { n = n[p] ||= (i === parts.length - 1 ? null : {}); }); });
  const render = (node, path, depth) => Object.keys(node).sort((a, b) => (node[a] === null) - (node[b] === null) || a.localeCompare(b)).map((k) => {
    const full = path ? `${path}/${k}` : k;
    if (node[k] === null) return `<div class="tf ${full === state.file ? "active" : ""}" data-f="${esc(full)}" style="padding-left:${depth * 12 + 18}px">${esc(k)}</div>`;
    const open = depth === 0 && !k.startsWith(".") || (state.file || "").startsWith(full + "/");
    return `<details ${open ? "open" : ""}><summary style="padding-left:${depth * 12 + 4}px">${esc(k)}</summary>${render(node[k], full, depth + 1)}</details>`;
  }).join("");
  $("#file-tree").innerHTML = render(root, "", 0) || `<div class="muted small">No files yet.</div>`;
  $$("#file-tree [data-f]").forEach((el) => el.onclick = guard(async () => {
    const r = await api(`/api/projects/${state.pid}/file?path=${encodeURIComponent(el.dataset.f)}`);
    window.showFile(r);
    $$("#file-tree .tf").forEach((x) => x.classList.toggle("active", x === el));
  }));
}
window.openFile = guard(async (path) => {
  if (state.tab !== "code") switchTab("code");
  const r = await api(`/api/projects/${state.pid}/file?path=${encodeURIComponent(path)}`);
  window.showFile(r);
  await loadFiles();
});

// --------------------------------------------------------------- usage
async function loadUsage() {
  const u = await api(`/api/projects/${state.pid}/usage`);
  state.usage = u; state.usageAt = Date.now();
  setTimeout(() => renderSteps("#usage-steps"), 0);
  const t = u.total, cur = u.currency;
  const stat = (v, l) => `<div class="stat"><div class="v">${v}</div><div class="l">${l}</div></div>`;
  const table = (title, obj) => {
    const rows = Object.entries(obj); if (!rows.length) return "";
    return `<h3>${title}</h3><div class="scroll-x"><table><tr><th></th><th class="n">calls</th><th class="n">prompt</th><th class="n">completion</th><th class="n">time</th><th class="n">tok/s</th><th class="n">cost ${esc(cur)}</th></tr>` +
      rows.map(([k, a]) => `<tr><td class="mono">${esc(k)}</td><td class="n">${a.calls}</td><td class="n">${num(a.prompt)}</td><td class="n">${num(a.completion)}</td>
        <td class="n">${(a.ms / 60000).toFixed(1)} min</td><td class="n">${a.tok_per_s}</td><td class="n">${a.cost.total.toFixed(4)}</td></tr>`).join("") + "</table></div>";
  };
  const pr = u.pricing;
  $("#usage").innerHTML = `<div class="stats">
      ${stat(num(t.tokens), "total tokens")}${stat(num(t.prompt), "prompt tokens")}${stat(num(t.completion), "completion tokens")}
      ${stat(t.calls, "LLM calls")}${stat(`${(t.ms / 60000).toFixed(1)} min`, "model time")}${stat(t.tok_per_s, "avg output tok/s")}
      ${stat(`${t.cost.total.toFixed(4)} ${esc(cur)}`, `cost (API ${t.cost.api.toFixed(4)} + energy ${t.cost.energy.toFixed(4)})`)}</div>
    <p class="muted">Pricing: input ${pr.input_per_m}/M, output ${pr.output_per_m}/M, energy ${pr.gpu_watts} W × ${pr.kwh_price} ${esc(cur)}/kWh.
      Set PRICE_INPUT_PER_M, PRICE_OUTPUT_PER_M, GPU_WATTS, KWH_PRICE in the environment.
      ${u.estimated_calls ? `${u.estimated_calls} call(s) had no usage data from the server and were estimated.` : ""}</p>
    ${table("By model", u.by_model || {})}${table("By phase", u.by_phase)}${table("By requirement", u.by_requirement)}${table("By iteration", u.by_iteration)}${table("By chat session", u.by_session)}`;
}

// --------------------------------------------------------------- repo
async function loadRepo() {
  const g = await api(`/api/projects/${state.pid}/git`);
  const r = g.repo;
  $("#repo-info").innerHTML = r.url
    ? `<div><b>Remote:</b> <a href="${esc(r.url.replace(/\.git$/, ""))}" target="_blank" rel="noopener">${esc(r.url)}</a></div>
       <div><b>Branch:</b> <span class="mono">${esc(r.branch)}</span>${r.base && r.base !== r.branch ? ` → base <span class="mono">${esc(r.base)}</span>` : ""}</div>`
    : `<div class="muted">Local-only project (no remote). Requirements, plan, checks, knowledge and sessions are still versioned in the local git repo under <code>.loopsmith/</code>.</div>`;
  $("#auto-push").checked = !!r.auto_push;
  ["#btn-push", "#btn-pull", "#auto-push"].forEach((s) => $(s).disabled = !r.url);
  $("#btn-pr").disabled = !r.url || r.branch === r.base;
  await window.loadGitBrowser?.();
}
const gitAction = (path, label) => guard(async () => {
  const r = await api(`/api/projects/${state.pid}/git/${path}`, { method: "POST" });
  $("#git-out").hidden = false; $("#git-out").textContent = r.output || r.url || "";
  if (r.url) window.open(r.url, "_blank");
  toast(r.ok === false ? `${label} failed` : `${label} done`, r.ok === false); loadRepo();
});
$("#btn-push").onclick = gitAction("push", "Push");
$("#btn-pull").onclick = gitAction("pull", "Pull");
$("#btn-pr").onclick = gitAction("pr", "Pull request");
$("#auto-push").onchange = guard(async (e) => {
  await api(`/api/projects/${state.pid}/meta`, { method: "PUT", body: { auto_push: e.target.checked } }); toast("Saved");
});

// --------------------------------------------------------------- polling
async function tick() {
  try {
    await pollEvents();
    if (state.project?.running) { await refreshProject(); if (state.tab === "overview") renderSteps("#steps"); }
    if (state.session?.busy) await loadSession(state.sid);
  } catch (e) { /* server restarting */ }
}
$("#nav-models").onclick = () => showPage("models");
$("#nav-settings").onclick = () => showPage("settings");
document.addEventListener("click", (e) => { const g = e.target.closest("[data-goto]"); if (g) { e.preventDefault(); showPage(g.dataset.goto); } });
async function boot() {
  await loadProjects().catch(() => {});
  const setup = await api("/api/setup").catch(() => ({ done: true }));
  if (!setup.done && !/^#\/(settings|setup)/.test(location.hash)) showPage("setup");
  else await applyRoute(location.hash);
}
boot(); loadHealth();
setInterval(tick, 1500);
setInterval(loadHealth, 30000);

document.addEventListener("click", (e) => {
  const a = e.target.closest("[data-goto-tab]");
  if (a) { e.preventDefault(); switchTab(a.dataset.gotoTab); }
});
