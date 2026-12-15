// Loopsmith UI — vanilla JS, no build step.
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const state = { pid: null, project: null, tab: "features", openReqs: new Set(), offset: 0, events: [], sid: null, session: null,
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

// Copy text to the clipboard. navigator.clipboard needs a secure context (https or localhost); when Loopsmith is
// opened over plain http from another machine, fall back to a hidden textarea and execCommand.
async function copyText(text, label = "Copied") {
  try {
    if (!navigator.clipboard) throw new Error("no clipboard API");
    await navigator.clipboard.writeText(text);
  } catch (e) {
    const ta = document.createElement("textarea");
    ta.value = text; ta.setAttribute("readonly", ""); ta.style.cssText = "position:fixed;top:0;left:0;opacity:0";
    document.body.appendChild(ta); ta.select();
    const ok = document.execCommand("copy");
    ta.remove();
    if (!ok) { toast("Copy failed: the browser blocked clipboard access", true); return false; }
  }
  toast(label);
  return true;
}

// Tiny markdown: code fences, inline code, bold, headings, lists, paragraphs, and the project's own screenshots
// (![alt](screenshots/<name>.png), posted by the Implementation chat).
function md(src) {
  const parts = String(src || "").split(/```[\w-]*\n?/);
  return parts.map((p, i) => {
    if (i % 2) return `<pre><code>${esc(p)}</code></pre>`;
    return esc(p).replace(/!\[([^\]]*)\]\(screenshots\/(shot-[\w-]+\.png)\)/g, (_, alt, name) => {
      const src = `/api/projects/${encodeURIComponent(state.pid)}/screenshots/${name}`;
      return `<a href="${src}" target="_blank" rel="noopener"><img class="chat-shot" src="${src}" alt="${alt}" loading="lazy"></a>`;
    }).replace(/`([^`]+)`/g, "<code>$1</code>").replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>")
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
  if (f.type === "bool") return `<label class="switch"><span>${value ? "On" : "Off"}</span><input type="checkbox" role="switch" ${k} ${value ? "checked" : ""} aria-label="${esc(f.label || f.key)}"><i></i></label>`;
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
  const all = await api("/api/projects");
  const list = all.filter((p) => !p.archived), archived = all.filter((p) => p.archived);
  $("#archived-box").hidden = !archived.length;
  $("#archived-count").textContent = archived.length ? `(${archived.length})` : "";
  $("#archived-list").innerHTML = archived.map((p) =>
    `<li data-id="${esc(p.id)}" class="${p.id === state.pid ? "active" : ""}" title="${esc(p.name)}">${esc(p.name)}</li>`).join("");
  $$("#archived-list li[data-id]").forEach((li) => li.onclick = () => openProject(li.dataset.id));
  $("#project-list").innerHTML = list.map((p) =>
    `<li data-id="${esc(p.id)}" class="${p.id === state.pid ? "active" : ""}" title="${esc(`${p.name} · ${p.status}`)}">
       <b class="pini">${esc(p.name.trim()[0] || "?")}</b><span class="sdot ${p.waiting ? "wait" : statusTone(p.status)}"></span><span class="pname">${esc(p.name)}</span>
       <small class="project-meta" title="${p.waiting ? `${p.waiting} thing(s) waiting for your input` : esc(p.total ? `${p.passed} of ${p.total} requirements verified` : p.status)}">${
         p.waiting || ["needs_attention", "error", "awaiting_approval"].includes(p.status) ? "needs you"
           : statusTone(p.status) === "run" ? "running" : esc((STATUS_LABEL[p.status] || p.status).toLowerCase())}</small></li>`).join("")
    || `<li class="muted small">${archived.length ? "No active projects" : "No projects yet"}</li>`;
  $$("#project-list li[data-id]").forEach((li) => li.onclick = () => openProject(li.dataset.id));
}

// --------------------------------------------------------------- routing
// Every view has a URL, so reload, back/forward and bookmarks work:
//   #/p/<project>/<tab>[/<session>]   #/p/<project>/mockups/<mockup> (the studio over the chat)
//   #/p/<project>/features/<lane> (one lane in full)
//   #/models/<host|ollama>   #/settings   #/setup   #/new   #/
function currentHash() {
  if (state.page === "project" && state.pid) {
    const studio = window.mockupName?.();
    if (studio) return `#/p/${encodeURIComponent(state.pid)}/mockups/${encodeURIComponent(studio)}`;
    const sub = state.tab === "chat" ? state.sid : state.tab === "features" ? (window.isPhone?.() ? ph.lane : window.fullLane?.()) : null;
    return `#/p/${encodeURIComponent(state.pid)}/${state.tab}` + (sub ? `/${encodeURIComponent(sub)}` : "");
  }
  if (state.page === "models") return `#/models/${typeof ms !== "undefined" ? ms.tab : "host"}`;
  if (state.page === "settings") return "#/settings";
  if (state.page === "debug") return "#/debug";
  if (state.page === "setup") return "#/setup";
  if (state.page === "new") return "#/new";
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
    if (parts[0] !== "p" && window.mockupName?.()) await window.openMockup?.(null);  // the studio is a project view
    if (parts[0] === "p" && parts[1]) {
      let [, pid, tab = "features", sid] = parts;
      const studio = tab === "mockups" ? sid || null : null;  // a mockup opens in the studio over the chat
      if (tab === "mockups") sid = null;
      tab = TAB_ALIAS[tab] || tab;  // old URLs
      if (pid !== state.pid || state.page !== "project") {
        state.tab = tab;
        try { await openProject(pid); } catch (e) { toast(`Project not found: ${pid}`, true); showPage("empty"); return; }
      } else if (tab !== state.tab) switchTab(tab);
      if (tab === "features") { if (window.isPhone?.()) window.showPhoneLane(sid || null); else window.showLaneFull?.(sid || ""); }
      if (tab === "chat") {
        if (sid && sid !== state.sid) await loadSession(sid).catch(() => toast("Chat session not found", true));
        if (!sid && !studio && state.sid) { state.sid = null; state.session = null; loadSessions(); }
      }
      if (studio || window.mockupName?.()) await window.openMockup?.(studio);
    } else if (parts[0] === "models") {
      showPage("models");
      if (parts[1] && window.switchModelTab) window.switchModelTab(parts[1]);
    } else if (["settings", "setup", "debug", "new"].includes(parts[0])) {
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
  if (page !== "project") window.closeDemo?.();  // drop the live desktop's VNC connection
  state.page = page;
  $("#empty").hidden = $("#m-home").hidden = page !== "empty";
  $("#project").hidden = page !== "project";
  $("#models-page").hidden = page !== "models";
  $("#settings-page").hidden = page !== "settings";
  $("#setup-page").hidden = page !== "setup";
  $("#debug-page").hidden = page !== "debug";
  $("#new-page").hidden = page !== "new";
  $("#sidebar").hidden = page === "setup";  // the wizard stands alone
  $("#btn-new").classList.toggle("active", page === "new");
  $("#nav-models").classList.toggle("active", page === "models");
  $("#nav-settings").classList.toggle("active", page === "settings");
  $("#nav-debug").classList.toggle("active", page === "debug");
  if (page !== "project") $$("#project-list li").forEach((li) => li.classList.remove("active"));
  if (page === "models") window.loadModelsPage?.();
  if (page === "settings") window.loadSettings?.();
  if (page === "setup") window.startWizard?.();
  if (page === "debug") window.loadDebugPage?.();
  if (page === "new") startNew();
  if (page === "empty") window.renderHome?.();
  window.syncShell?.();
  syncHash();
}
async function loadHealth() {
  const h = await api("/api/health").catch(() => null);
  if (!h) return;
  const dot = (ok) => `<span class="sdot ${ok ? "ok" : "bad"}"></span>`;
  $("#health").innerHTML =
    (h.llm.ok ? "" : `<div class="health-row" title="${esc(`LLM unreachable: ${h.llm.error || h.llm.base_url}`)}">Model${dot(false)}<span class="hv">unreachable</span></div>`)
    + `<div class="health-row" title="GitHub">GitHub${h.github.configured && !h.github.login ? dot(false) : ""}<span class="hv">${h.github.configured ? esc(h.github.login || "error") : "no token"}</span></div>`;
  state.health = h;
}

// --------------------------------------------------------------- new project
function openNew() { showPage("new"); }
// What the team does with the idea, in the order it happens.
const NEXT_STEPS = [["thinker", "Thinker", "Turns your idea into user stories and requirements with you in Chat."],
  ["realist", "Realist", "Challenges them until they are buildable on your models."],
  ["architect", "Architect and Scrum", "Plan the walking skeleton and split the work into features: your first lanes."],
  ["qa", "QA", "Locks the acceptance checks before the first line of code."]];
// Where "Build and attack" and "Attack only" differ from that.
const ATTACK_STEP = ["exploiter", "Exploiter", "Attacks a copy of each finished feature in a sandbox without a network. What it breaks goes back to the workers."];
const AUDIT_STEPS = [["architect", "Analyst", "Reads the repository: what the app does, how it starts, what it promises."],
  ["devops", "DevOps", "Installs it in an isolated sandbox and gets it running."],
  ["exploiter", "Exploiter", "Attacks it there, without a network, and proves every bug with a script."],
  ["reviewer", "Reviewer", "Decides which of them are real defects. You get the list; no code is changed or pushed."]];
const EMPTY_STEP = ["honeypot", "Honeypot", "The project starts empty. Tell @honeypot what to attack: it installs it in a sandbox, proves it runs and saves it. Or copy the app's code into the project's folder."];
function syncWork() {
  const f = $("#form-new"), only = f.work.value === "only";
  const empty = ["none", "new"].includes(f.mode.value);  // the repo starts without code: it is added later
  const steps = only ? (empty ? [EMPTY_STEP, ...AUDIT_STEPS] : AUDIT_STEPS)
    : f.work.value === "off" ? NEXT_STEPS : [...NEXT_STEPS, ATTACK_STEP];
  $("#np-next").innerHTML = steps.map(([a, who, text]) => `<li class="ag-${a}"><i></i><div><b class="ag">${who}</b><span>${text}</span></div></li>`).join("");
  $("#btn-create").textContent = createLabel();
  syncRepoMode();
}
const createLabel = () => {
  const f = $("#form-new");
  return f.work.value !== "only" ? "Create and start chat" : ["none", "new"].includes(f.mode.value) ? "Create" : "Create and attack";
};
function startNew() {
  $("#form-new").reset(); syncWork();
  const gh = state.health?.github;
  $("#np-owner").textContent = `${gh?.owner || gh?.login ? `${gh.owner || gh.login}/` : ""}loopsmith-`;
  $("#form-new").name.focus();
}
function syncRepoMode() {
  const m = $("#form-new").mode.value;
  $$("#form-new [data-mode]").forEach((d) => d.hidden = !d.dataset.mode.split(" ").includes(m));
}
$("#btn-new").onclick = openNew;
$("#np-cancel").onclick = () => { if (state.pid) showProject(); else showPage("empty"); };
function showProject() { showPage("project"); loadProjects(); switchTab(state.tab); }
$$("#form-new [name=mode]").forEach((r) => r.onchange = syncWork);
$$("#form-new [name=work]").forEach((r) => r.onchange = syncWork);
$("#form-new").onsubmit = guard(async (e) => {
  e.preventDefault();
  const f = e.target;
  $("#btn-create").disabled = true; $("#btn-create").textContent = "Creating…";
  try {
    const p = await api("/api/projects", { method: "POST", body: {
      name: f.name.value, description: f.description.value, exploiter: f.work.value,
      repo: { mode: f.mode.value, name: f.repo_name.value, url: f.url.value, branch: f.branch.value, private: f.private.checked,
        fresh: f.fresh.checked } } });
    await openProject(p.id);
    if (p.exploiter === "only" && ["none", "new"].includes(p.repo.mode)) await newSession("honeypot");  // nothing to attack yet
    else if (p.exploiter === "only") switchTab("exploitation");
    else if (!p.requirements.length) switchTab("chat");
  } finally { $("#btn-create").disabled = false; $("#btn-create").textContent = createLabel(); }
});

// --------------------------------------------------------------- project
async function openProject(pid) {
  await api(`/api/projects/${encodeURIComponent(pid)}`);  // throws if it does not exist
  Object.assign(state, { pid, offset: 0, events: [], sid: null, session: null, kName: null });
  Object.assign(rq, { cur: null, editing: false, dirty: false });
  Object.assign(state, { usage: null, usageAt: 0 });
  $("#log").innerHTML = "";
  window.resetActivity?.();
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
  renderControls(p);
  if (full || !rq.editing) renderReqs(); else window.renderRequirements?.();
  window.renderConcept?.();
  window.renderLifecycle?.();
  window.renderChanges?.(p);
  if (full) renderMeta();
  window.renderGuidanceRows?.(p);
  if (full || statusChanged || ["features", "quality", "code"].includes(state.tab)) renderLoop();
  if (state.tab === "history") renderHistory();
  window.renderBoard?.(state.tab !== "features");
  if (state.tab === "chat") renderWaiting(state.sessions || []);
  if (state.tab === "exploitation") window.loadExploitation?.(false);
  window.renderPhone?.();
  if (statusChanged) loadProjects();
}

// Status of a project: the sidebar dot and the project head's status.
const STATUS_LABEL = { analysis: "Analysing code", building: "Building", planning: "Planning", testing: "Testing", verifying: "Verifying",
  requirements: "Requirements", awaiting_approval: "Waiting for you", needs_attention: "Needs attention", done: "Done",
  error: "Error", stopped: "Stopped", draft: "Draft", idle: "Idle" };
const statusTone = (s) => ["done"].includes(s) ? "ok" : ["needs_attention", "error"].includes(s) ? "bad"
  : s === "awaiting_approval" ? "wait" : ["analysis", "building", "planning", "testing", "verifying", "requirements"].includes(s) ? "run" : "idle";
function renderControls(p) {
  $("#proj-name").textContent = p.name;
  $("#btn-build").disabled = p.running || p.archived || (!p.requirements.length && p.exploiter !== "only");
  $("#archived-banner").hidden = !p.archived;
  $("#btn-archive").hidden = !!p.archived;
  if (p.archived) $("#archived-box").open = true;
  $("#btn-build").textContent = p.exploiter === "only" ? (p.attacks ? "Attack again" : "Attack") : p.status === "done" || p.iteration ? "Continue loop" : "Run loop";
  $("#btn-stop").hidden = !p.running;
  $("#btn-build").hidden = p.running;
  window.renderLoopStatus?.(p);
  const n = p.requirements.filter((r) => reqStanding(p, r).kind === "fail").length;
  $("#req-count").hidden = !n; $("#req-count").textContent = n;
  updateChatBadge();
}

// Archive keeps everything and hides the project from the list; removing it wipes it from this machine.
async function setArchived(archived) {
  state.project = await api(`/api/projects/${state.pid}/archived`, { method: "PUT", body: { archived } });
  renderControls(state.project);
  await loadProjects();
  toast(archived ? "Project archived" : "Project restored");
}
$("#btn-archive").onclick = guard(() => setArchived(true));
$("#btn-restore").onclick = guard(() => setArchived(false));
$("#btn-delete-project").onclick = guard(async () => {
  const name = state.project.name;
  const typed = prompt(`Delete "${name}" permanently?\n\nThe workspace, chats, events and usage are removed from this machine. `
    + `A GitHub repository is not touched: requirements and chats already pushed there come back if you import it again `
    + `(tick "Start fresh" when importing to leave them out). This cannot be undone.\n\nType the project name to confirm:`);
  if (typed === null) return;
  if (typed.trim() !== name) { toast("The name did not match; nothing was deleted", true); return; }
  await api(`/api/projects/${encodeURIComponent(state.pid)}`, { method: "DELETE" });
  Object.assign(state, { pid: null, project: null, sid: null, session: null });
  showPage("empty");
  syncHash();
  await loadProjects();
  toast(`Deleted ${name}`);
});

// --------------------------------------------------------------- tabs
// Older tab names (and URLs) land on the tab that took their content over. The Work tab became the Lanes tab (its id is "features").
const TAB_ALIAS = { lanes: "features", work: "features", overview: "features", loop: "features", board: "features", tickets: "features", sprints: "features", reqs: "requirements", conversations: "chat", mockups: "chat",
  knowledge: "code", files: "code", repo: "code", desktop: "demo", app: "demo", sandboxes: "demo" };
function switchTab(tab) {
  tab = TAB_ALIAS[tab] || tab;
  if (!document.getElementById(`tab-${tab}`)?.matches(".tab")) tab = "features";  // a link to a tab that does not exist
  if (state.tab === "demo" && tab !== "demo") window.closeDemo?.();
  state.tab = tab;
  $$("#tabs button, #tab-more [data-tab]").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
  const more = $(`#tab-more [data-tab="${tab}"]`);  // Stories, Guidance, Quality and Usage sit in the menu of the project's name
  $("#tab-more").classList.toggle("active", !!more);
  $("#tab-more-cur").textContent = more ? `· ${more.textContent}` : "";
  $("#tab-more").open = false;
  $$(".tab").forEach((t) => t.hidden = t.id !== `tab-${tab}`);
  ({ history: renderHistory, features: () => { window.renderBoard?.(); renderLoop(); },
     requirements: () => window.renderRequirements?.(), stories: renderReqs, chat: () => { loadSessions(); window.loadMockupList?.(); },
     code: () => { window.loadCodeWorkspaces().then(() => { loadFiles(); loadRepo(); }); loadSandbox(); renderLoop(); }, usage: loadUsage, demo: () => window.loadDemo?.(), exploitation: () => window.loadExploitation?.(),
     guidance: () => { window.loadGuidance?.(); window.renderGuidanceRows?.(state.project); },
     quality: () => { window.loadQuality?.(); renderLoop(); } }[tab] || (() => {}))();
  window.renderPhone?.();
  window.syncShell?.();
  syncHash();
}
$$("#tabs button, #tab-more [data-tab]").forEach((b) => b.onclick = () => switchTab(b.dataset.tab));
document.addEventListener("click", (e) => { if (!$("#tab-more").contains(e.target)) $("#tab-more").open = false; });
$("#loop-status").onclick = () => switchTab("features");  // its banner says what the loop waits for

$("#btn-build").onclick = guard(async () => {
  await flushReq();
  await api(`/api/projects/${state.pid}/build`, { method: "POST" });
  if (state.project?.exploiter === "only") { toast("Attack started"); switchTab("exploitation"); }
  else { toast("Loop started"); switchTab("features"); }
  refreshProject();
});
$("#btn-stop").onclick = guard(async () => {
  await api(`/api/projects/${state.pid}/stop`, { method: "POST" }); toast("Stopping after the current step…");
});

// --------------------------------------------------------------- requirements
function renderMeta() {
  const p = state.project;
  $("#p-desc").value = p.description || "";
  $("#p-answers").value = p.answers || "";
  $("#p-notes").value = (p.notes || []).join("\n");
  const questions = p.concept?.open_questions || [];  // Thinker and Realist; answered ones leave the concept
  $("#questions").innerHTML = (questions.length
    ? `<div class="muted">Open questions (Thinker / Realist):</div><ul>${questions.map((q) => `<li>${esc(q)}</li>`).join("")}</ul>
      <button type="button" class="btn small" data-discuss>Answer in chat</button>` : "")
    + (p.concerns?.length ? `<div class="muted">Realist concerns:</div><ul>${p.concerns.map((q) => `<li>${esc(q)}</li>`).join("")}</ul>` : "");
  const discuss = $("#questions [data-discuss]");
  if (discuss) discuss.onclick = guard(() => discussOpenQuestions());
}
function reqStatus(r) { return r.result ? (r.result.passed ? "pass" : "fail") : ""; }
function workingReq() {
  const p = state.project;
  if (!p?.running) return null;
  const detail = [p.phase_detail, ...Object.values(p.lanes || {}).map((l) => l.detail)].join(" ");
  return (detail.match(/REQ-\d+/) || [])[0];
}
function reqLine(r) {
  const res = r.result;
  if (!res) return r.verification === "review" ? "judged by reviewer" : r.check?.command ? "test written · not verified yet" : "no test yet";
  if (res.passed) return `verified in iteration ${res.iteration}`;
  if (res.check && !res.check.passed) return `test fails (exit ${res.check.exit})`;
  return "reviewer: not met";
}
const REQ_ST = { pass: ["Verified", "done"], fail: ["Failing", "fail"], working: ["Working", "working"], "": ["Not verified", "draft"] };

// The Stories tab: user stories with the concept beside them; a row opens its detail there.
// Edits save automatically.
const rq = { cur: null, editing: false, timer: null, dirty: false };
function setHtmlKeepScroll(el, html) {
  const top = el.scrollTop;
  el.innerHTML = html;
  el.scrollTop = top;
}
// Live views re-render on every poll. Only touch the DOM when the HTML changed, and then keep what the reader is
// doing: scroll positions, opened <details>, typed text, focus and caret. Returns whether it re-rendered.
// Fields and <details> are matched by id, else by class and position, so one that appears or goes away does not
// pass its state on to its neighbours.
function stateKeys(list) {
  const seen = {};
  return list.map((x) => {
    if (x.id) return `#${x.id}`;
    const k = `${x.tagName}.${x.className}.${x.name || ""}`;
    seen[k] = (seen[k] || 0) + 1;
    return `${k}:${seen[k]}`;
  });
}
function setHtml(el, html) {
  if (!el || el._html === html) return false;
  const all = (sel) => [...el.querySelectorAll(sel)];
  const SCROLLERS = "pre, .tk-desc, .scroll-x, .note-view, ol, ul";
  const top = el.scrollTop, scrolls = all(SCROLLERS).map((x) => [x.scrollTop, x.scrollLeft]);
  const details = all("details"), open = new Map(stateKeys(details).map((k, i) => [k, details[i].open]));
  const fields = all("input, textarea, select"), keys = stateKeys(fields);
  const values = new Map(keys.map((k, i) => [k, fields[i].value]));
  const fi = fields.indexOf(document.activeElement), focus = fi >= 0 ? keys[fi] : null;
  const caret = fi >= 0 && "selectionStart" in fields[fi] ? [fields[fi].selectionStart, fields[fi].selectionEnd] : null;
  el.innerHTML = html; el._html = html;
  el.scrollTop = top;
  all(SCROLLERS).forEach((x, i) => { if (scrolls[i]) [x.scrollTop, x.scrollLeft] = scrolls[i]; });
  const nd = all("details");
  stateKeys(nd).forEach((k, i) => { if (open.has(k)) nd[i].open = open.get(k); });
  const nf = all("input, textarea, select");
  stateKeys(nf).forEach((k, i) => {
    const x = nf[i], v = values.get(k);
    if (v !== undefined && v !== "" && x.type !== "checkbox" && x.type !== "radio") x.value = v;
    if (k === focus) { x.focus(); if (caret) try { x.setSelectionRange(...caret); } catch (e) { /* not a text field */ } }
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
// A requirement's status in the list: verified, failing, being checked now, or not verified (with or without a test).
function reqState(r, working) {
  if (r.id === working) return "working";
  const st = reqStatus(r);
  return st || (r.check?.command || r.verification === "review" ? "open" : "untested");
}
const RQ_PILL = { pass: "Verified", fail: "Failing", working: "Running", open: "Not verified", untested: "No test yet" };
// A requirement on the Stories tab: only those no story covers get a row of their own.
function looseReqHtml(r, working) {
  const st = reqState(r, working);
  return `<div class="rq-row by-story ${r.id === rq.cur ? "active" : ""} ${st}" data-id="${esc(r.id)}" role="button" tabindex="0">
    <b class="rq-id">${esc(r.id)}</b><span class="rq-what"><span class="rq-name">${esc(r.title)}</span><em>${RQ_PILL[st]}</em></span>
    <span class="rq-stories wide">cross-cutting</span><span></span></div>`;
}
function storyRowHtml(p, st, byId, working) {
  const mine = st.requirements.map((id) => byId[id]).filter(Boolean), ok = mine.filter((r) => r.result?.passed).length;
  const bad = mine.filter((r) => r.result && !r.result.passed).length, pct = (n) => mine.length ? n / mine.length * 100 : 0;
  const state_ = storyStatus(st, p.requirements, working);
  return `<div class="rq-row by-story ${st.id === rq.cur ? "active" : ""} ${state_}" data-id="${esc(st.id)}" role="button" tabindex="0">
    <b class="rq-id">${esc(st.id)}</b>
    <span class="rq-what"><span class="rq-name">${esc(st.title)}</span><em>${st.ready === false ? "Needs clarification" : REQ_ST[state_][0]}</em></span>
    <span class="rq-stories wide">${mine.map((r) => `<a href="#" data-id="${esc(r.id)}">${esc(r.id)}</a>`).join(" ") || "no requirements yet"}</span>
    <span class="rq-checks"><span class="rq-track ${mine.length ? "" : "none"}"><i class="ok" style="width:${pct(ok)}%"></i><i class="bad" style="width:${pct(bad)}%"></i></span>
      <small>${ok} / ${mine.length} verified</small></span></div>`;
}

// The Stories tab: the stories, then the requirements no story covers. The Requirements tab (requirements.js) reads the
// same project, so it is drawn along.
function renderReqs() {
  const p = state.project, reqs = p.requirements, sts = p.stories || [], working = workingReq();
  $("#btn-draft").hidden = !!sts.length;  // drafting writes stories from the description: only useful before there are any
  $("#btn-refine").hidden = !sts.length;
  if (rq.cur && ![...sts, ...reqs].some((x) => x.id === rq.cur)) rq.cur = null;
  const byId = Object.fromEntries(reqs.map((r) => [r.id, r])), loose = reqs.filter((r) => !(r.stories || []).length);
  setHtml($("#req-list"), sts.length || reqs.length ? `<div class="rq-table"><div>
      <div class="rq-head by-story"><span>ID</span><span>User story</span><span>Requirements</span><span>Verified</span></div>
      ${sts.map((x) => storyRowHtml(p, x, byId, working)).join("")}${loose.map((r) => looseReqHtml(r, working)).join("")}</div></div>`
    : `<div class="rq-start"><strong>No user stories yet</strong><p>Describe the product in a chat with the Thinker, add a story yourself, or draft stories from the project description.</p>
      <div class="title-actions"><button class="hbtn primary" data-go-chat>Chat with the Thinker</button><button class="hbtn" data-go-draft>Draft from description</button></div></div>`);
  $$("#req-list [data-id]").forEach((a) => {
    a.onclick = guard(async (e) => {
      e.preventDefault(); e.stopPropagation();
      await flushReq(); await window.flushStories?.(); rq.cur = a.dataset.id; rq.editing = false; renderReqs();
    });
    if (a.tagName === "DIV") a.onkeydown = (e) => { if (e.target === a && (e.key === "Enter" || e.key === " ")) a.click(); };
  });
  const chat = $("#req-list [data-go-chat]"); if (chat) chat.onclick = () => newSession("requirements");
  const draft = $("#req-list [data-go-draft]"); if (draft) draft.onclick = () => $("#btn-draft").click();
  $("#req-detail").hidden = !rq.cur;
  $("#concept-box").hidden = !!rq.cur;
  $("#req-layout").classList.toggle("has-detail", !!rq.cur);
  if (!rq.editing && rq.cur) renderReqPane();
  window.renderRequirements?.();
}
const LOCK_ICON = `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 11h12v10H6zM8 11V7a4 4 0 0 1 8 0v4"/></svg>`;
// The head of an open requirement or story: its id, its state, what it is locked by, then the title.
function paneHead(id, title, st, label, text, locked = "") {
  return `<div class="rd-head"><div class="rd-top"><span class="rd-id">${esc(id)}</span><span class="rd-st ${st}">${esc(label)}</span><span id="req-saved" class="muted small"></span>
      <span class="spacer"></span>${locked}</div><h2>${esc(title)}</h2>${text}</div>`;
}
function renderReqPane() {
  const p = state.project;
  const story = (p.stories || []).find((x) => x.id === rq.cur);
  if (story && window.renderStoryPane) return window.renderStoryPane(story);
  const r = p.requirements.find((x) => x.id === rq.cur);
  if (!r) return;
  const st = reqState(r, workingReq()), label = RQ_PILL[st];
  const locked = r.check?.command ? `<span class="rd-lock" title="The test is locked: the Builder cannot change it">${LOCK_ICON}Locked by QA</span>` : "";
  const stories = (r.stories || []).map((id) => `<a href="#" data-open="${esc(id)}" class="mono">${esc(id)}</a>`).join(", ");
  const head = paneHead(r.id, r.title, st, label, rq.editing ? "" : `${r.description ? `<p>${esc(r.description)}</p>` : ""}
    <p class="rd-meta">${r.kind === "non_functional" ? "Non-functional" : "Functional"} · priority ${esc(r.priority)}${stories ? ` · part of ${stories}` : ""}</p>`, locked);
  let body;
  if (!rq.editing) {
    body = `<div class="rd-sec"><span class="cap">Acceptance criteria</span><ul class="rd-crit">${(r.acceptance_criteria || []).map((c) => `<li>${esc(c)}</li>`).join("") || "<li>None yet: add them in Edit.</li>"}</ul></div>
      <div class="rd-foot"><button class="hbtn primary" data-rm="edit">Edit</button><button class="hbtn" data-rm="checks">See its checks</button></div>`;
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
      <p class="muted small">Saves automatically. A changed requirement gets a new test on the next run.</p>
    </div><div class="rd-foot"><button class="hbtn primary" data-rm="view">Done</button><span class="spacer"></span><button class="hbtn danger" data-rm="del">Delete</button></div>`;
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
    if (m === "checks") return window.showRequirement(r.id);
    if (m === "del") {
      if (!confirm(`Delete ${r.id} "${r.title}"?`)) return;
      state.project.requirements = state.project.requirements.filter((x) => x.id !== r.id);
      rq.cur = null; rq.dirty = true; await flushReq(); return renderReqs();
    }
    await flushReq(); rq.editing = m === "edit"; renderReqPane();
    if (rq.editing) $("#req-pane [data-f=title]")?.focus();
  }));
  $$("#req-pane [data-open]").forEach((a) => a.onclick = (e) => { e.preventDefault(); openStory(a.dataset.open); });
  $$("#req-pane [data-f]").forEach((el) => el.oninput = el.onchange = () => {
    r[el.dataset.f] = el.dataset.f === "acceptance_criteria" ? el.value.split("\n").map((s) => s.trim()).filter(Boolean) : el.value;
    rq.dirty = true; $("#req-saved").textContent = "editing…";
    clearTimeout(rq.timer); rq.timer = setTimeout(flushReq, 1200);
    if (el.dataset.f === "title") $$(`#req-list [data-id="${CSS.escape(r.id)}"] .rq-name`).forEach((x) => { x.firstChild.textContent = el.value; });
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
// Open a story or a requirement on the Stories tab, where it can be edited.
function openStory(id) {
  if (state.tab !== "stories") switchTab("stories");
  rq.cur = id; rq.editing = false; renderReqs();
  $("#req-detail").scrollIntoView({ behavior: "smooth", block: "nearest" });
}
// A link to a requirement or story from elsewhere: a requirement opens on the Requirements tab, a story on Stories.
function openReq(id) {
  if (state.project?.requirements.some((r) => r.id === id)) window.showRequirement(id); else openStory(id);
}
// Request a change: a card above the requirements.
function toggleChangeBox(open = $("#change-box").hidden) {
  $("#change-box").hidden = !open;
  $("#btn-change").setAttribute("aria-expanded", open);
  if (open) $("#change-text").focus();
}
$("#req-close").onclick = guard(async () => { await flushReq(); await window.flushStories?.(); rq.cur = null; rq.editing = false; renderReqs(); });
$("#btn-change").onclick = () => toggleChangeBox();
$("#btn-add-story").onclick = () => { $("#req-new-form").hidden = false; $("#req-new-title").focus(); };
$("#req-new-cancel").onclick = () => { $("#req-new-form").hidden = true; $("#req-new-title").value = ""; };
Object.assign(window, { openReq, openStory });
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
$("#btn-save-meta").onclick = guard(async () => {
  await saveMeta(false);
  $("#desc-box").hidden = true;
  window.renderGuidanceRows?.(state.project);
});

// --------------------------------------------------------------- loop
async function loadSandbox() {
  const s = await api(`/api/projects/${state.pid}/sandbox`).catch(() => null);
  if (!s) return;
  const running = s.state === "running";
  $("#sandbox-bar").innerHTML = s.sandboxed
    ? `<div class="row gap"><span class="badge ${running ? "pass" : ""}">${esc(s.state)}</span><span class="spacer"></span>
         ${running ? `<button class="ghost" data-sbx="stop">Stop</button>` : `<button class="ghost" data-sbx="start">Start</button>`}
         <button class="ghost" data-sbx="reset" title="Remove the containers (installed packages, caches). Project files stay.">Reset</button>
         <button class="ghost" data-sbx="rebuild" title="Reset, and drop the provisioned images so the playbooks run again">Rebuild image</button></div>
       ${(s.sandboxes || []).length ? `<div class="small muted">${s.sandboxes.map((b) => `<div class="mono">${esc(b.name)} · ${esc(b.state)}${b.env ? ` · ${esc(b.env)}` : " · base image"}</div>`).join("")}</div>` : ""}
       ${s.provisioner ? `<div class="small muted">created with ${esc(s.provisioner)}; cached images: ${(s.images || []).length ? s.images.map((t) => `<span class="mono">${esc(t)}</span>`).join(", ") : "none yet"}</div>` : ""}
       <div class="env-row small"><b>Environment</b>
         ${state.project?.environment ? `<span class="badge ${state.project.environment.status === "ready" ? "pass" : "fail"}">${esc(state.project.environment.status)}</span>
           <span class="muted" title="${esc(state.project.environment.summary || "")}">set up by the DevOps agent${state.project.environment.script ? ` · <span class="mono">${esc(state.project.environment.script)}</span>` : ""}</span>`
           : `<span class="muted">not set up yet: the DevOps agent prepares it after planning</span>`}
         <button class="ghost small" data-sbx="environment" title="Let the DevOps agent check and set up the sandbox again">Reconfigure</button></div>
       ${Object.entries(state.project?.environment?.prod || {}).map(([box, c]) => `<div class="env-row small"><b>Prod check</b>
         <span class="badge ${c.status === "ok" || c.status === "fixed" ? "pass" : c.status === "code" ? "" : "fail"}">${esc(c.status)}</span>
         <span class="muted" title="${esc((c.summary ? c.summary + "\n\n" : "") + (c.detail || ""))}">${esc(box)}: ${esc({ ok: "the app starts in a fresh prod sandbox", fixed: "DevOps fixed the prod playbooks", code: "the app does not start in dev either (QA's)", failed: "the app does not start in prod; DevOps could not fix it" }[c.status] || "")}</span></div>`).join("")}
       <div class="muted" style="margin-top:6px">Own container <span class="mono">${esc(s.name)}</span> · ${esc(String(s.cpus))} CPU · ${esc(s.memory)} RAM.
         Sees only this project; tests are read-only.</div>`
    : `<span class="muted">⚠ Commands run inside the Loopsmith container. Enable per-project sandboxes in Settings.</span>`;
  $$("#sandbox-bar [data-sbx]").forEach((b) => b.onclick = guard(async () => {
    if (b.dataset.sbx === "environment") {
      await api(`/api/projects/${state.pid}/environment`, { method: "POST" });
      toast("The DevOps agent is setting up the sandbox"); return refreshProject();
    }
    if (b.dataset.sbx === "reset" && !confirm("Reset the sandboxes? Caches and anything installed by hand are removed; project files stay, and new containers start from the provisioned image.")) return;
    if (b.dataset.sbx === "rebuild" && !confirm("Rebuild the sandbox image? The containers and the cached images are removed; the next start applies the Ansible playbooks again.")) return;
    await api(`/api/projects/${state.pid}/sandbox/${b.dataset.sbx}`, { method: "POST" }); loadSandbox();
  }));
}

// Execution history (Usage tab): per-step tokens and real time, newest first, with search and a status filter.
const stepsView = { filter: "all" };
function renderSteps(sel) {
  const u = state.usage; if (!u || !$(sel)) return;
  const steps = u.steps || [], p = state.project, now = Date.now() / 1000;
  const live = p?.running && steps.length && now - steps[steps.length - 1].end < 120;
  const all = steps.slice().reverse().map((s, i) => ({ ...s, running: Boolean(live && i === 0) }));
  const q = ($("#steps-search")?.value || "").trim().toLowerCase();
  const rows = all.filter((s) => (stepsView.filter === "all" || (stepsView.filter === "running") === s.running)
    && `${s.label} ${s.phase} ${s.iteration ?? ""} ${s.model || ""}`.toLowerCase().includes(q));
  $("#steps-total").textContent = all.length ? `${rows.length} of ${all.length} steps` : "";
  if (!all.length) { setHtml($(sel), `<p class="usage-empty">No loop steps yet.</p>`); return; }
  setHtml($(sel), `<table class="usage-table usage-steps"><thead><tr><th>Step</th><th class="n">Iteration</th><th class="n">Calls</th>
      <th>Tokens (in / out)</th><th class="n">Model time</th><th class="n">Elapsed</th><th class="n">Started</th></tr></thead><tbody>` +
    rows.map((s) => `<tr><td><span class="usage-step">${esc(s.label)}</span>${s.running ? `<span class="usage-pill">Running</span>` : ""}
        ${s.model ? `<div class="usage-step-model">${esc(s.model)}</div>` : ""}</td>
        <td class="n">${s.iteration ?? "–"}</td><td class="n">${s.calls}</td><td>${ktok(s.prompt)} / ${ktok(s.completion)}</td>
        <td class="n">${dur(s.ms / 1000)}</td><td class="n">${dur(s.running ? now - s.start : s.wall_s)}</td><td class="n">${clock(s.start)}</td></tr>`).join("") +
    `</tbody></table>${rows.length ? "" : `<p class="usage-empty">No matching steps.</p>`}`);
}
$("#steps-search")?.addEventListener("input", () => renderSteps("#usage-steps"));
$$("[data-steps-filter]").forEach((b) => b.onclick = () => {
  stepsView.filter = b.dataset.stepsFilter;
  $$("[data-steps-filter]").forEach((x) => x.classList.toggle("active", x === b));
  renderSteps("#usage-steps");
});

function renderLoop() {
  const p = state.project; if (!p) return;
  window.renderPipeline?.(p, state.sessions);
  const hist = p.history || [];
  const LATEST = 3;  // the Quality tab shows the latest rounds; the full history has its own page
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
      ${plan.features ? featureList(plan, p.tickets || []) : `<ol>${plan.tasks.map(taskItem).join("")}</ol>`}
      <details><summary>Contract</summary><pre class="code">${esc(plan.contract)}</pre></details></div>`
    : `<p class="muted">No plan yet. It is created when you run the loop.</p>`);
  const added = plan && p.plan_reqs ? p.requirements.filter((r) => r.id && !p.plan_reqs.includes(r.id)) : [];
  $("#plan-stale").innerHTML = added.length ? `<p class="small" style="color:var(--warn)">${added.length} requirement(s) were added after
    planning (${added.map((r) => esc(r.id)).join(", ")}). The loop handles them; start over only if they change the architecture.</p>` : "";
}
const taskItem = (t) => `<li>${t.done ? "✅" : "⬜"} ${esc(t.title)} <span class="muted">(${esc(t.requirements.join(", ") || "—")})</span></li>`;
// Once the Scrum Master planned a feature, its tickets are what the workers build: show them with live status.
const TICKET_ICON = { done: "✅", in_progress: "▶", assigned: "▶", review: "🔍", qa: "🔍", reopened: "↻", blocked: "⚠", failed: "✕", cancelled: "–" };
const ticketItem = (t) => `<li class="tk-li ${esc(t.status)}" data-ticket="${esc(t.id)}" data-feature="${esc(t.feature)}">${TICKET_ICON[t.status] || "⬜"}
  <span class="mono small">${esc(t.id)}</span> ${esc(t.title)} <span class="muted small">${esc(t.status.replace("_", " "))}${t.type === "bug" ? " · bug" : ""}${t.parent ? ` · under ${esc(t.parent)}` : ""}</span></li>`;
const FEATURE_BADGE = { done: ["pass", "done"], carried: ["fail", "carried over"], active: ["building", "in progress"], todo: ["", "planned"] };
function featureList(plan, tickets = []) {
  return `<div class="features">` + plan.features.slice().reverse().map((sp) => {  // newest first
    const [cls, label] = FEATURE_BADGE[sp.status] || FEATURE_BADGE.todo;
    const mine = tickets.filter((t) => t.feature === sp.id);
    const items = mine.length ? mine.map(ticketItem).join("") : plan.tasks.filter((t) => t.feature === sp.id).map(taskItem).join("");
    return `<div class="feature ${esc(sp.status)}"><div class="feature-head"><b class="mono">${esc(sp.id)}</b> ${esc(sp.goal)}${(sp.after || []).length ? ` <span class="muted small">after ${esc(sp.after.join(", "))}</span>` : ""}
        <span class="badge ${cls}">${label}${sp.rounds ? ` · ${sp.rounds} round${sp.rounds > 1 ? "s" : ""}` : ""}</span></div>
      ${(sp.stories || []).length ? `<div class="small muted mono">${esc(sp.stories.join(", "))}</div>` : sp.requirements.length ? `<div class="small muted mono">${esc(sp.requirements.join(", "))}</div>` : ""}
      ${sp.carried?.length ? `<div class="small" style="color:var(--bad)">carried over: ${esc(sp.carried.join(", "))}</div>` : ""}
      <div class="small muted">${mine.length ? `tickets (${mine.filter((t) => t.status === "done").length}/${mine.length} done)` : "planned tasks (the Scrum Master turns them into tickets when the feature starts)"}</div>
      <ol>${items}</ol></div>`;
  }).join("") + `</div>`;
}
document.addEventListener("click", (e) => {  // a ticket in the plan opens its panel
  const li = e.target.closest("[data-ticket]");
  if (li && li.closest("#plan")) window.openTicket?.(li.dataset.ticket);
});
// Traceability matrix: one column per verification round ("F1 r2" = feature F1, QA round 2; "TKT-3 QA" = QA of one ticket; "it 5" = hardening).
const roundLabel = (h) => h.label || `it ${h.iteration}`;
function matrixHtml(p, its) {
  return `<table class="data-table matrix"><tr><th>Story</th><th>Req</th><th>Title</th><th>Check</th>${its.map((h) => `<th class="c" title="iteration ${h.iteration}">${esc(roundLabel(h))}</th>`).join("")}<th>Now</th></tr>` +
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
    if (state.tab === "features") renderLoop();
    if (state.tab === "chat") loadSessions();
    if (events.some((e) => e.kind === "chat_done")) loadProjects();
  }
  window.addActivity?.(events);
  const log = $("#log");
  const atBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 40;
  log.insertAdjacentHTML("beforeend", events.map(renderEvent).join(""));
  while (log.childElementCount > 1500) log.firstElementChild.remove();
  if (atBottom) log.scrollTop = log.scrollHeight;
  if (events.some((e) => ["phase", "iteration", "verdict", "check", "requirements", "plan"].includes(e.kind))) refreshProject();
  if (state.sid && events.some((e) => e.session === state.sid)) loadSession(state.sid);
  if (events.some((e) => e.kind === "mockup" || e.kind === "chat_done")) window.mockupEvents?.(events);
}
$("#log-hide-chat").onchange = () => { $("#log").innerHTML = ""; window.resetActivity?.(); state.offset = 0; pollEvents(); };
$("#btn-replan").onclick = guard(async () => {
  if (!confirm("Start over with a new plan?\n\nThe plan, contract and ALL acceptance tests are thrown away and regenerated on the next run. Your code stays.")) return;
  state.project = await api(`/api/projects/${state.pid}/replan`, { method: "POST" }); renderLoop(); renderReqs();
  toast("Plan and checks will be regenerated on the next run");
});

// --------------------------------------------------------------- chat
// One chat talks to the whole team: @name hands it to an agent (app/agents/chat.py AGENTS), who answers until
// another one is named. A chat's mode is the agent that answers now.
let CHAT_AGENTS = [
  { name: "thinker", mode: "requirements", hint: "shapes the idea into a product concept and user stories" },
  { name: "realist", mode: "realist", hint: "challenges the user stories and requirements and resolves concerns with you" },
  { name: "analyst", mode: "ask", hint: "answers questions about the code, plan and status; changes nothing" },
  { name: "builder", mode: "build", hint: "changes and runs the code in the sandbox" },
  { name: "designer", mode: "mockup", hint: "draws UI mockups and revises them from your markups" },
  { name: "honeypot", mode: "honeypot", hint: "sets up the honeypot the exploiter attacks: what is installed and started in its sandbox" },
  { name: "reporter", mode: "implementation", hint: "reports the progress of the build loop" },
];
api("/api/chat-agents").then((a) => { if (a.length) CHAT_AGENTS = a; }).catch(() => {});
const agentName = (mode) => (CHAT_AGENTS.find((a) => a.mode === mode) || {}).name || mode;
// A user message with its @agents and #files marked (the text is escaped first).
function mentionHtml(text, files) {
  let h = esc(text);
  const names = CHAT_AGENTS.map((a) => a.name).join("|");
  h = h.replace(new RegExp(`(^|[^\\w@.])@(${names})\\b`, "gi"), '$1<span class="mention">@$2</span>');
  for (const f of files || []) h = h.split(`#${esc(f.name)}`).join(`<span class="mention">#${esc(f.name)}</span>`);
  return h;
}
// Why a message waits in the chat's queue ("loop": saved by an older version, sent when the loop finishes).
const QUEUE_WAIT = { busy: "after the current answer", question: "with your answers to the questions", loop: "when the build loop finishes" };
// A message the server held back (the chat is answering, or a question card is open) says so instead of vanishing.
function queuedToast(r) {
  if (!r?.queued) return;
  toast(r.reason === "change" ? `Queued as change request ${r.change}: the running loop applies it at its next step`
    : `Queued: sent ${QUEUE_WAIT[r.reason] || "later"}`);
}
window.queuedToast = queuedToast;
const ST_LABEL = { draft: "Draft", queued: "Queued", working: "Working", blocked: "Questions for you", waiting: "Waiting for you", idle: "Nothing open", done: "Done" };
const WAITS = ["waiting", "blocked"];  // statuses that wait for the user
function updateChatBadge() {
  const n = (state.sessions || []).filter((s) => WAITS.includes(s.status)).length
    + (window.openClarifications?.(state.project) || []).filter((c) => c.status === "open").length;
  $("#chat-waiting").hidden = !n; $("#chat-waiting").textContent = n;
}
async function loadSessions() {
  const list = await api(`/api/projects/${state.pid}/sessions`);
  state.sessions = list;
  updateChatBadge();
  renderWaiting(list);
  const what = (s) => `${s.mode === "implementation" && s.status === "draft" ? "Progress" : ST_LABEL[s.status] || s.status}${s.queued ? ` · ${s.queued} queued` : ""} · ${agentLabel(agentName(s.mode))} · ${ago(s.updated)}`;
  const item = (s) => `<li data-id="${esc(s.id)}" class="chat-thread ${s.id === state.sid ? "active" : ""} st-${s.status}" role="button" tabindex="0">
      <span class="ttl">${esc(s.title)}</span><small>${["working", "queued"].includes(s.status) ? `<i class="live"></i>` : ""}${esc(what(s))}</small></li>`;
  // The chats, newest first; those that wait for you stand above (renderWaiting), the finished ones fold away.
  const items = [...list].filter((s) => !WAITS.includes(s.status)).sort((a, b) => b.updated - a.updated);
  const open = items.filter((s) => s.status !== "done"), done = items.filter((s) => s.status === "done");
  setHtml($("#session-list"), `<span class="cap">Chats</span><ul class="threads">${open.map(item).join("")
      || `<li class="chat-thread hint" data-new-chat>${list.length ? "No other open chats." : `Start a chat and @mention an agent: ${CHAT_AGENTS.map((a) => `@${esc(a.name)}`).join(", ")}.`}</li>`}</ul>
    ${done.length ? `<details id="chats-done" class="chats-done"><summary>Done (${done.length})</summary><ul class="threads">${done.map(item).join("")}</ul></details>` : ""}`);
  $$("#session-list li[data-id]").forEach((li) => {
    li.onclick = () => loadSession(li.dataset.id);
    li.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); li.click(); } };
  });
  $$("#session-list [data-new-chat]").forEach((b) => b.onclick = guard(() => newSession()));
  if (!state.sid) { $("#chat-view").hidden = true; $("#chat-empty").hidden = false; }
  $("#tab-chat").classList.toggle("in-chat", !!state.sid);  // a phone shows the list or the conversation
  window.renderPhone?.();
}
// "Waiting for you": the agents' questions with their answer forms (controls.js), then the chats that need a reply.
function renderWaiting(list) {
  window.renderChatAsks?.(state.project);
  const chats = list.filter((s) => WAITS.includes(s.status)).sort((a, b) => b.updated - a.updated);
  const html = (window.clarificationsHtml?.(state.project) || "") + chats.map((s) => `<button class="ask open ${s.id === state.sid ? "active" : ""}" data-chat="${esc(s.id)}">
      ${agentAvatar(agentName(s.mode))}<span><em>${s.status === "blocked" ? "Questions" : "Your reply"} · chat</em><strong>${esc(s.title)}</strong></span></button>`).join("");
  if (!setHtml($("#waiting-list"), html ? `<span class="cap">Waiting for you</span>${html}` : "")) return;
  $$("#waiting-list [data-chat]").forEach((b) => b.onclick = () => loadSession(b.dataset.chat));
  window.bindClarifications?.("#waiting-list");
}
// What the conversation is about: the tickets and requirements you named in it, and the lanes they belong to.
function renderChatRefs(s) {
  const p = state.project, text = [s.title, ...s.messages.filter((m) => m.role === "user").map((m) => m.content)].join(" ");
  const ids = [...new Set(text.match(/\b(?:REQ|TKT)-\d+\b|\bF\d+\b/g) || [])];
  const reqs = p.requirements.filter((r) => ids.includes(r.id)).slice(0, 2);
  const tickets = (p.tickets || []).filter((t) => ids.includes(t.id));
  const lanes = featuresOf(p).filter((f) => ids.includes(f.id) || tickets.some((t) => t.feature === f.id)
    || reqs.some((r) => f.requirements.includes(r.id))).slice(0, 2);
  setHtml($("#chat-refs"), lanes.map((f) => `<button class="lane-chip" data-lane="${esc(f.id)}" title="${esc(f.goal)}">${laneSquare(p, f)}${esc(f.id)}</button>`).join("")
    + reqs.map((r) => `<button class="lane-chip req ${reqStatus(r)}" data-req="${esc(r.id)}" title="${esc(r.title)}">${esc(r.id)}</button>`).join(""));
  $$("#chat-refs [data-lane]").forEach((b) => b.onclick = () => openLane(b.dataset.lane));
  $$("#chat-refs [data-req]").forEach((b) => b.onclick = () => openReq(b.dataset.req));
}
async function loadSession(sid) {
  const s = await api(`/api/projects/${state.pid}/sessions/${sid}`);
  const changed = state.sid !== sid;
  state.sid = sid; state.session = s;
  $("#chat-empty").hidden = true; $("#chat-view").hidden = false;
  $("#chat-title").textContent = s.title; $("#chat-title").title = s.title;
  setHtml($("#chat-mode"), `<i class="sq ag-${agentKey(agentName(s.mode)) || "none"}"></i>${esc(agentLabel(agentName(s.mode)))}`);
  renderChatRefs(s);
  $("#tab-chat").classList.add("in-chat");
  window.renderPhone?.();
  $("#btn-done-session").textContent = s.status === "done" ? "Reopen" : "Mark as done";
  $("#btn-start-impl").hidden = s.mode !== "requirements";
  $("#btn-start-impl").disabled = !!state.project?.running;
  const listed = (state.sessions || []).find((x) => x.id === s.id);
  if (listed && listed.status !== s.status) { listed.status = s.status; loadSessions(); }
  const box = $("#messages");
  const atBottom = changed || box.scrollHeight - box.scrollTop - box.clientHeight < 60;
  if (changed) { box._html = null; clearAttachments(); }  // another chat: render fresh, nothing carried over
  const busyLine = s.status === "queued" ? `<div class="typing">queued: ${esc(s.queue_note || "waiting for a worker")}</div>`
    : s.busy ? `<div class="typing">working… (local models can be slow)</div>` : "";
  setHtml(box, chatHtml(s) + (s.question && !s.busy ? questionCard(s.question, agentName(s.mode)) : "") + busyLine
    + (s.queue || []).map((q) => `<article class="message user queued"><div class="message-author">You · queued, sent ${esc(QUEUE_WAIT[q.reason] || "later")}
      <button class="btn small ghost" data-unqueue="${esc(q.id)}" title="Take this message back">✕ Cancel</button></div><div class="message-body">${mentionHtml(q.text, q.files)}</div>${fileLinks(q.files)}</article>`).join(""));
  $$("#messages [data-unqueue]").forEach((b) => b.onclick = guard(async () => {
    await api(`/api/projects/${state.pid}/sessions/${state.sid}/queue/${b.dataset.unqueue}`, { method: "DELETE" });
    toast("Queued message cancelled"); loadSession(state.sid);
  }));
  if (!s.messages.length && !(s.queue || []).length) setHtml(box, `<div class="muted chat-intro"><p>@${esc(agentName(s.mode))} answers first. Talk to another agent by naming it with @:</p>
    <ul>${CHAT_AGENTS.filter((a) => a.mode !== "implementation" || s.mode === "implementation").map((a) => `<li>${agentAvatar(a.name)}<span><b class="ag ag-${agentKey(a.name) || "none"}">@${esc(a.name)}</b> ${esc(a.hint)}</span></li>`).join("")}</ul>
    <p>Link an uploaded file with #, or attach one with 📎.</p></div>`);
  if (atBottom) box.scrollTop = box.scrollHeight;
  const blocked = !!s.question && !s.busy;  // a question card holds this chat until it is answered or skipped
  const held = s.busy ? "after the current answer" : blocked ? "with your answers to the questions"
    : state.project?.running && s.mode === "requirements" ? "as a change request for the running loop" : "";
  $("#btn-send").textContent = held ? "Queue" : "Send";
  $("#btn-send").title = held ? `Your message is sent ${held}` : "";
  $("#btn-chat-stop").hidden = !s.busy;
  $("#btn-chat-stop").textContent = s.status === "queued" ? "Remove from queue" : "Stop";
  $("#chat-input").placeholder = blocked ? "Answer the questions above (or skip them); a message here goes along with your answers."
    : s.mode === "mockup" && !s.messages.length ? "Describe the screen for @designer: what it is for, who uses it, what is on it…"
    : s.mode === "honeypot" && !s.messages.length ? "Tell @honeypot what the exploiter should attack, e.g. WordPress 4.7 with a seeded admin account…"
    : isPhone() ? "Ask, or use @ for an agent" : "Ask, or give an instruction. Use @ to address an agent.";
  window.showChatMockup?.(s);
  if (changed) { loadSessions(); syncHash(); }
  if (!s.busy && s.mode === "requirements") refreshProject();
}
// The conversation: user messages stand alone; consecutive assistant messages from one agent form a turn (avatar,
// name, then its text). Tool calls in a row fold into one activity line ("Used 5 tools") that opens to the calls;
// a short line the agent wrote just before calling a tool goes inside it as a step note, longer text stays visible.
function chatHtml(s) {
  const results = {};
  s.messages.forEach((m) => { if (m.role === "tool") results[m.tool_call_id] = m.content; });
  const out = [];
  let turn = null;
  const flush = () => { if (turn) out.push(turnHtml(turn, results, s.busy)); turn = null; };
  s.messages.forEach((m) => {
    if (m.role === "user") {
      flush();
      out.push(m.answers ? answeredCard(m.answers)
        : `<article class="message user"><div class="message-author">You</div>${m.content ? `<div class="message-body">${mentionHtml(m.content, m.files)}</div>` : ""}${fileLinks(m.files)}</article>`);
    } else if (m.role === "assistant") {
      const agent = m.agent || agentName(s.mode);
      if (!turn || turn.agent !== agent) { flush(); turn = { agent, parts: [] }; }
      const calls = (m.tool_calls || []).filter((c) => c.function.name !== "ask_user");  // ask_user is the question card
      const text = (m.content || "").trim();
      if (text) turn.parts.push(calls.length && !text.includes("\n") && text.length <= 300 ? { note: text } : { text });
      calls.forEach((call) => turn.parts.push({ call }));
    }
  });
  flush();
  return out.join("");
}
function turnHtml(turn, results, busy) {
  const body = [];
  let group = [];
  const close = (last) => { if (group.length) body.push(activityHtml(group, results, busy && last)); group = []; };
  turn.parts.forEach((p) => {
    if (p.text) { close(false); body.push(`<article class="message assistant"><div class="message-author">@${esc(turn.agent)}</div>${md(p.text)}</article>`); }
    else group.push(p);
  });
  close(true);
  return `<div class="turn">${agentAvatar(turn.agent)}
    <div class="turn-main"><div class="turn-name">${agentNameHtml(turn.agent)}</div>${body.join("")}</div></div>`;
}
const ACT_LABEL = {
  update_concept: "Updated the concept", upsert_story: "Saved a story", upsert_requirement: "Saved a requirement",
  read_file: "Read a file", list_files: "Listed files", search: "Searched the code", write_file: "Wrote a file",
  edit_file: "Edited a file", run_command: "Ran a command", save_mockup: "Saved a mockup", read_mockup: "Read a mockup",
  resolve_concern: "Resolved a concern", raise_concern: "Raised a concern", rescore_stories: "Started the rescoring",
};
// The one-line hint after a call's name: the path, pattern or title it worked on, else the fields it set.
function callArg(raw) {
  let a;
  try { a = JSON.parse(raw); } catch { return String(raw); }
  if (!a || typeof a !== "object") return String(raw);
  const key = ["path", "pattern", "query", "command", "title", "name", "id"].find((k) => typeof a[k] === "string");
  if (key) return a[key];
  const keys = Object.keys(a);
  return keys.length === 1 && typeof a[keys[0]] === "string" ? a[keys[0]] : keys.join(", ");
}
function activityHtml(parts, results, live) {
  const calls = parts.filter((p) => p.call).map((p) => p.call);
  const running = live && calls.some((c) => !(c.id in results));
  const name = calls.length ? calls[calls.length - 1].function.name : "";
  const label = running ? `Running ${name}…` : calls.length === 1 ? ACT_LABEL[name] || `Used ${name}` : `Used ${calls.length} tools`;
  const steps = parts.map((p) => p.note ? `<div class="step-note">${esc(p.note)}</div>`
    : `<details class="call"><summary><span class="call-name">${esc(p.call.function.name)}</span><span class="call-arg">${esc(callArg(p.call.function.arguments))}</span></summary>
      <pre>${esc(p.call.function.arguments)}</pre><pre class="res">${esc(results[p.call.id] ?? "…")}</pre></details>`).join("");
  // the class stays "act" while running so setHtml keeps an opened group open when it finishes
  return `<details class="act"><summary>${running ? `<span class="act-spin" aria-hidden="true"></span>` : ""}<span class="act-label">${esc(label)}</span><span class="act-chev">›</span></summary>
    <div class="ls-steps">${steps}</div></details>`;
}
// Question cards: the assistant asked with ask_user; the chat is blocked until the card is answered or skipped.
// Kinds: one → radio buttons, many → checkboxes, text → a text field. Choice questions take an "Other" answer too.
function questionCard(card, agent) {
  const items = card.items || [];
  const field = (q) => {
    if (q.kind === "text") return `<textarea class="qa-text" name="${esc(q.id)}" id="${esc(q.id)}-text" rows="2" placeholder="Your answer"></textarea>`;
    const type = q.kind === "many" ? "checkbox" : "radio";
    return `<div class="qa-opts">${q.options.map((o, i) => `<label class="qa-opt"><input type="${type}" name="${esc(q.id)}" value="${esc(o)}" id="${esc(q.id)}-${i}"><span>${esc(o)}</span></label>`).join("")}
      <input class="qa-other" id="${esc(q.id)}-other" placeholder="Other…" aria-label="Other answer"></div>`;
  };
  return `<section class="qa pending" aria-label="Questions from the assistant">
    <div class="qa-head"><span class="qa-pulse"></span><b>Questions</b> · ${agentAvatar(agent, "sm")} ${agentNameHtml(agent)} is waiting for you<span class="qa-need">Needs input</span></div>
    ${items[0]?.intro ? `<p class="qa-intro">${esc(items[0].intro)}</p>` : ""}
    <form>${items.map((q) => `<div class="qa-item" role="group" aria-label="${esc(q.text)}" data-q="${esc(q.id)}"><div class="qa-q">${esc(q.text)}${q.kind === "many" ? ` <span class="qa-kind">pick any</span>` : ""}</div>${field(q)}</div>`).join("")}
      <div class="qa-foot"><small><span class="qa-n">0</span> of ${items.length} answered · unanswered ones are skipped</small>
        <button type="button" data-q-skip>Skip</button>
        <button class="go" type="submit">Send answers</button></div></form></section>`;
}
function answeredCard(a) {
  const given = a.given || {};
  const answer = (v) => (Array.isArray(v) ? v.join(", ") : v) || "—";
  const rows = (a.items || []).map((q) => `<div class="qa-item"><div class="qa-q">${esc(q.text)}</div><div class="qa-a">${esc(answer(given[q.id]))}</div></div>`).join("");
  const n = (a.items || []).filter((q) => (Array.isArray(given[q.id]) ? given[q.id].length : given[q.id])).length;
  return `<section class="qa${a.skipped ? " skipped" : ""}" aria-label="Your answers to the questions">
    <div class="qa-head"><span class="qa-ok">${a.skipped ? "–" : "✓"}</span><b>Questions</b> · ${a.skipped ? "skipped" : `${n} answered`}</div>
    ${a.skipped ? "" : rows}</section>`;
}
function readQuestionCard(form) {
  const out = {};
  form.querySelectorAll(".qa-item").forEach((fs) => {
    const picked = [...fs.querySelectorAll("input:checked")].map((x) => x.value);
    const other = fs.querySelector(".qa-other")?.value.trim() || "";
    const text = fs.querySelector(".qa-text");
    if (text) out[fs.dataset.q] = text.value.trim();
    else if (fs.querySelector("input[type=checkbox]")) out[fs.dataset.q] = other ? [...picked, other] : picked;
    else out[fs.dataset.q] = other || picked[0] || "";
  });
  return out;
}
// The card's foot counts the questions answered so far.
function updateQuestionProgress(card) {
  const answers = Object.values(readQuestionCard(card.querySelector("form")));
  const el = card.querySelector(".qa-n");
  if (el) el.textContent = answers.filter((v) => (Array.isArray(v) ? v.length : v)).length;
}
async function answerCard(body) {
  const sid = state.sid;
  await api(`/api/projects/${state.pid}/sessions/${sid}/answer`, { method: "POST", body });
  if (state.sid === sid) loadSession(sid);
}
document.addEventListener("submit", (e) => {
  const form = e.target.closest(".qa.pending form");
  if (!form) return;
  e.preventDefault();
  guard(() => answerCard({ answers: readQuestionCard(form) }))();
});
document.addEventListener("click", (e) => {
  if (e.target.closest("[data-q-skip]")) guard(() => answerCard({ skip: true }))();
});
// An "Other" answer to a one-choice question replaces the picked option, and picking an option clears it.
document.addEventListener("input", (e) => {
  const fs = e.target.closest(".qa.pending .qa-item");
  if (!fs) return;
  const other = fs.querySelector(".qa-other");
  if (e.target === other) other.classList.toggle("filled", !!other.value.trim());
  if (!fs.querySelector("input[type=checkbox]")) {
    if (e.target === other && other.value) fs.querySelectorAll("input[type=radio]").forEach((x) => { x.checked = false; });
    if (e.target.matches("input[type=radio]") && other) { other.value = ""; other.classList.remove("filled"); }
  }
  updateQuestionProgress(fs.closest(".qa"));
});
async function newSession(mode = "requirements") {
  if (state.tab !== "chat") switchTab("chat");
  const s = await api(`/api/projects/${state.pid}/sessions`, { method: "POST", body: { mode } });
  state.sid = null; await loadSessions(); await loadSession(s.id); $("#chat-input").focus();
}
window.newSession = newSession;
// Open questions are answered in a Requirements chat: the latest open one, or a new one. The Thinker sees
// the concept's open questions in its context; the composer gets a starter line the user can send or change.
async function discussOpenQuestions(opening = "Let's go through the open questions.") {
  if (state.tab !== "chat") switchTab("chat");
  const sessions = await api(`/api/projects/${state.pid}/sessions`);
  const open = sessions.filter((s) => s.mode === "requirements" && s.status !== "done").sort((a, b) => b.updated - a.updated)[0];
  if (open) { state.sid = null; await loadSessions(); await loadSession(open.id); } else await newSession("requirements");
  const input = $("#chat-input");
  if (!input.value.trim()) input.value = opening;
  input.focus();
}
window.discussOpenQuestions = discussOpenQuestions;

$("#chat-form").onsubmit = guard(async (e) => {
  e.preventDefault();
  const text = $("#chat-input").value.trim();
  if (!state.sid || (!text && !attach.names.length)) return;
  if (attach.uploading) { toast("Wait until the files are uploaded", true); return; }
  const r = await api(`/api/projects/${state.pid}/sessions/${state.sid}/message`, { method: "POST", body: { text, files: attach.names } });
  $("#chat-input").value = ""; clearAttachments(); queuedToast(r); loadSession(state.sid);
});
// Enter sends, Shift+Enter adds a line (not while an input method is composing). While the @ picker is open, the
// arrow keys move in it, Enter or Tab links the file and Escape closes it.
$("#chat-input").onkeydown = (e) => {
  if (pickerKey(e)) return;
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); $("#chat-form").requestSubmit(); }
};

// ----------------------------------------------------------------------------- chat files
// Uploads form one pool per project (.loopsmith/sessions/files/, app/chat/files.py). A message links the files
// attached to it; typing # links a file uploaded before, in this chat or another one.
const attach = { names: [], uploading: 0, files: null, picker: { items: [], at: -1, active: 0 } };
const fileUrl = (name) => `/api/projects/${state.pid}/chat-files/${encodeURIComponent(name)}`;
const fmtSize = (n) => n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(1)} KB` : `${(n / 1048576).toFixed(1)} MB`;
function fileLinks(files) {
  if (!files || !files.length) return "";
  return `<div class="file-chips">${files.map((f) => `<a class="file-chip" href="${fileUrl(f.name)}" title="Download ${esc(f.name)}">📎 <span>${esc(f.name)}</span>
    <span class="subtle">${fmtSize(f.size || 0)}</span></a>`).join("")}</div>`;
}
function renderAttachments() {
  const box = $("#chat-attach");
  box.hidden = !attach.names.length && !attach.uploading;
  box.innerHTML = attach.names.map((n) => `<span class="file-chip">📎 <span>${esc(n)}</span>
    <button type="button" data-unlink="${esc(n)}" title="Don't link this file" aria-label="Remove ${esc(n)}">✕</button></span>`).join("")
    + (attach.uploading ? `<span class="file-chip uploading">uploading ${attach.uploading} file(s)…</span>` : "");
  $$("#chat-attach [data-unlink]").forEach((b) => b.onclick = () => {
    attach.names = attach.names.filter((n) => n !== b.dataset.unlink); renderAttachments();
  });
}
function clearAttachments() { attach.names = []; attach.files = null; renderAttachments(); closePicker(); }
function linkFile(name) { if (!attach.names.includes(name)) attach.names.push(name); renderAttachments(); }
async function uploadFiles(list) {
  const pid = state.pid;
  for (const f of list) {
    attach.uploading++; renderAttachments();
    try {
      const r = await fetch(`/api/projects/${pid}/chat-files?name=${encodeURIComponent(f.name)}`, { method: "POST", body: f });
      const data = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(`${f.name}: ${data.detail || `HTTP ${r.status}`}`);
      attach.files = null;  // the @ picker reloads the list
      if (state.pid === pid) linkFile(data.name);
    } catch (e) { toast(e.message, true); } finally { attach.uploading--; renderAttachments(); }
  }
}
$("#btn-chat-attach").onclick = () => $("#chat-file").click();
$("#chat-file").onchange = (e) => { uploadFiles([...e.target.files]); e.target.value = ""; };
$("#chat-form").addEventListener("dragover", (e) => { if (e.dataTransfer?.types.includes("Files")) { e.preventDefault(); $("#chat-form").classList.add("dragover"); } });
$("#chat-form").addEventListener("dragleave", (e) => { if (!$("#chat-form").contains(e.relatedTarget)) $("#chat-form").classList.remove("dragover"); });
$("#chat-form").addEventListener("drop", (e) => {
  $("#chat-form").classList.remove("dragover");
  if (!e.dataTransfer?.files.length) return;
  e.preventDefault(); uploadFiles([...e.dataTransfer.files]);
});
$("#chat-input").addEventListener("paste", (e) => {
  const files = [...(e.clipboardData?.files || [])];
  if (files.length) { e.preventDefault(); uploadFiles(files); }
});
// The picker: the word before the caret starting with @ lists the agents, with # the uploaded files.
function mentionAtCaret() {
  const input = $("#chat-input");
  const before = input.value.slice(0, input.selectionStart);
  const m = before.match(/(?:^|\s)([@#])([^\s@#]*)$/);
  return m ? { start: before.length - m[2].length - 1, mark: m[1], query: m[2] } : null;
}
function closePicker() { attach.picker.at = -1; $("#file-picker").hidden = true; }
async function pickerItems(m) {
  const q = m.query.toLowerCase();
  if (m.mark === "@") {
    return CHAT_AGENTS.filter((a) => a.name.startsWith(q))
      .map((a) => ({ text: a.name, label: `@${a.name}`, side: a.hint, kind: "agent" }));
  }
  if (!attach.files) attach.files = await api(`/api/projects/${state.pid}/chat-files`).catch(() => []);
  return attach.files.filter((f) => f.name.toLowerCase().includes(q)).slice(0, 10)
    .map((f) => ({ text: f.name, label: `📎 ${f.name}`, side: fmtSize(f.size), kind: "file" }));
}
async function updatePicker() {
  const m = mentionAtCaret();
  if (!m || !state.pid) { closePicker(); return; }
  const items = await pickerItems(m);
  if (attach.picker.at !== m.start) attach.picker.active = 0;
  Object.assign(attach.picker, { items, at: m.start, active: Math.min(attach.picker.active, Math.max(items.length - 1, 0)) });
  const ul = $("#file-picker");
  const empty = m.mark === "@" ? "No agent matches" : attach.files.length ? "No uploaded file matches" : "No files uploaded yet: use 📎 Attach";
  ul.innerHTML = `<li class="pick-head">${m.mark === "@" ? "Talk to an agent" : "Link an uploaded file"}</li>`
    + (items.length ? items.map((it, i) => `<li role="option" data-pick="${i}" class="${i === attach.picker.active ? "active" : ""}" aria-selected="${i === attach.picker.active}">
      <span class="pick-name">${it.kind === "agent" ? agentAvatar(it.text, "sm") : ""}${esc(it.label)}</span><span class="subtle">${esc(it.side)}</span></li>`).join("") : `<li class="pick-none">${empty}</li>`);
  ul.hidden = false;
  $$("#file-picker [data-pick]").forEach((li) => li.onmousedown = (e) => { e.preventDefault(); pickItem(+li.dataset.pick); });
}
function pickItem(i) {
  const it = attach.picker.items[i];
  const m = mentionAtCaret();
  if (!it || !m) return;
  const input = $("#chat-input");
  const caret = input.selectionStart;
  input.value = `${input.value.slice(0, m.start)}${m.mark}${it.text} ${input.value.slice(caret)}`;
  const pos = m.start + it.text.length + 2;
  input.setSelectionRange(pos, pos);
  if (it.kind === "file") linkFile(it.text);
  closePicker(); input.focus();
}
function pickerKey(e) {
  if ($("#file-picker").hidden || e.isComposing) return false;
  const n = attach.picker.items.length;
  if (e.key === "Escape") { closePicker(); e.preventDefault(); return true; }
  if (!n) return false;
  if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    attach.picker.active = (attach.picker.active + (e.key === "ArrowDown" ? 1 : n - 1)) % n;
    e.preventDefault(); updatePicker(); return true;
  }
  if (e.key === "Enter" || e.key === "Tab") { e.preventDefault(); pickItem(attach.picker.active); return true; }
  return false;
}
$("#chat-input").addEventListener("input", () => { updatePicker(); });
$("#chat-input").addEventListener("click", () => { updatePicker(); });
$("#chat-input").addEventListener("blur", () => setTimeout(closePicker, 150));
$("#btn-new-chat").onclick = guard(() => newSession());
$("#btn-chat-stop").onclick = guard(() => api(`/api/projects/${state.pid}/sessions/${state.sid}/stop`, { method: "POST" }));
// Start implementation from a requirements chat: the loop is queued and its progress goes to a new chat.
$("#btn-start-impl").onclick = guard(async () => {
  if (!confirm("Start implementing the current user stories?\n\nThe build loop is queued and reports in a new chat (@reporter).")) return;
  const s = await api(`/api/projects/${state.pid}/implementation`, { method: "POST" });
  toast("Implementation started");
  state.sid = null; await loadSessions(); await loadSession(s.id); refreshProject();
});
$("#btn-done-session").onclick = guard(async () => {
  const done = state.session?.status !== "done";
  await api(`/api/projects/${state.pid}/sessions/${state.sid}`, { method: "PATCH", body: { status: done ? "done" : "open" } });
  toast(done ? "Chat marked done" : "Chat reopened");
  await loadSession(state.sid); await loadSessions(); renderLoop(); loadProjects();
});
$("#btn-del-session").onclick = guard(async () => {
  if (!confirm("Delete this chat?\n\nIt is removed from Loopsmith and from the project's git history (local branches). This cannot be undone.")) return;
  const r = await api(`/api/projects/${state.pid}/sessions/${state.sid}`, { method: "DELETE" });
  toast(r.history === "kept" ? `Chat deleted, but it stays in the git history: ${r.note}` : "Chat deleted", r.history === "kept");
  state.sid = null; loadSessions(); syncHash();
});
// The ⋯ menu in the chat head closes on a pick or a click elsewhere.
document.addEventListener("click", (e) => {
  const more = $("#chat-more");
  if (more.open && (!more.contains(e.target) || e.target.closest(".ch-menu button"))) more.open = false;
});


// --------------------------------------------------------------- files
async function loadFiles() {
  window.renderCodeTree(await api(cxUrl(`/api/projects/${state.pid}/tree`)));
}
window.loadFiles = loadFiles;
window.openFile = guard(async (path) => {
  if (state.tab !== "code") switchTab("code");
  const r = await api(cxUrl(`/api/projects/${state.pid}/file?path=${encodeURIComponent(path)}`));
  await loadFiles();  // the tree may have a new file (a new note)
  window.showFile(r);
});

// --------------------------------------------------------------- usage
// Usage: totals as metric cards, one breakdown table at a time (by agent, requirement, …), steps below.
const USAGE_VIEWS = [["by_phase", "By agent", "Agent"], ["by_tool", "By tool", "Tool"], ["by_requirement", "By requirement", "Requirement"], ["by_model", "By model", "Model"],
  ["by_iteration", "By iteration", "Iteration"], ["by_session", "By chat", "Chat"]];
const usageView = { cur: "by_phase", agent: "" };
const cap = (k) => k.charAt(0).toUpperCase() + k.slice(1);
async function loadUsage() {
  const u = await api(`/api/projects/${state.pid}/usage`);
  state.usage = u; state.usageAt = Date.now();
  renderUsage();
  setTimeout(() => renderSteps("#usage-steps"), 0);
}
$("#btn-usage-reset")?.addEventListener("click", guard(async () => {
  if (!confirm("Reset the usage statistics of this project?\n\nEvery recorded model call and tool call (tokens, time, "
    + "cost, steps) is deleted; this cannot be undone. The project itself is not touched.")) return;
  state.usage = await api(`/api/projects/${state.pid}/usage/reset`, { method: "POST" });
  state.usageAt = Date.now();
  renderUsage(); renderSteps("#usage-steps");
  toast("Usage statistics reset");
}));
function renderUsage() {
  const u = state.usage; if (!u) return;
  const t = u.total, cur = u.currency, pr = u.pricing;
  const views = USAGE_VIEWS.filter(([k]) => Object.keys(u[k] || {}).length);
  if (!views.some(([k]) => k === usageView.cur) && views.length) usageView.cur = views[0][0];
  const [key, , head] = views.find(([k]) => k === usageView.cur) || USAGE_VIEWS[0];
  const rows = Object.entries(u[key] || {});
  const sum = (f) => rows.reduce((n, [, a]) => n + f(a), 0);
  const metric = (v, l) => `<article class="surface metric"><strong>${v}</strong><span>${l}</span></article>`;
  const min = (ms) => `${(ms / 60000).toFixed(1)} min`;
  const models = Object.keys(u.by_model || {});
  $("#usage-model").textContent = models.join(", ");
  $("#usage-model").hidden = !models.length;
  setHtml($("#usage"), `<div class="usage-summary">
      ${metric(ktok(t.tokens), "Total tokens")}${metric(num(t.calls), "LLM calls")}${metric(min(t.ms), "Model time")}
      ${metric(`${t.cost.total.toFixed(4)} ${esc(cur)}`, "Estimated cost")}</div>
    <div class="usage-meta"><span>${ktok(t.prompt)} prompt · ${ktok(t.completion)} completion tokens</span>
      <span>${t.tok_per_s} average output tokens/sec</span></div>
    <section class="surface usage-panel">
      <div class="usage-panel-head"><h2>Usage breakdown</h2>
        ${views.length > 1 ? `<div class="usage-seg" role="tablist" aria-label="Usage breakdown">${views.map(([k, label]) =>
          `<button role="tab" aria-selected="${k === key}" data-usage-view="${k}" class="${k === key ? "active" : ""}">${label}</button>`).join("")}</div>` : ""}</div>
      ${key === "by_tool" ? toolTable(u) : rows.length ? `<div class="usage-table-wrap"><table class="usage-table usage-breakdown">
        <thead><tr><th>${head}</th><th class="n">Calls</th><th class="n">Prompt tokens</th><th class="n">Completion</th><th class="n">Time</th>
          <th class="n">Tokens/sec</th><th class="n">Cost</th></tr></thead>
        <tbody>${rows.map(([k, a]) => `<tr><td class="usage-key">${esc(key === "by_phase" ? cap(k) : k)}</td><td class="n">${num(a.calls)}</td>
          <td class="n">${num(a.prompt)}</td><td class="n">${num(a.completion)}</td><td class="n">${min(a.ms)}</td><td class="n">${a.tok_per_s}</td>
          <td class="n">${a.cost.total.toFixed(4)}</td></tr>`).join("")}</tbody>
        <tfoot><tr><td>Total</td><td class="n">${num(sum((a) => a.calls))}</td><td class="n">${num(sum((a) => a.prompt))}</td>
          <td class="n">${num(sum((a) => a.completion))}</td><td class="n">${min(sum((a) => a.ms))}</td><td class="n">—</td>
          <td class="n">${sum((a) => a.cost.total).toFixed(4)} ${esc(cur)}</td></tr></tfoot></table></div>`
        : `<p class="usage-empty">No model calls yet.</p>`}
      <details class="disclosure"><summary>Cost calculation details</summary>
        <p>Pricing: input ${pr.input_per_m}/M, output ${pr.output_per_m}/M, energy ${pr.gpu_watts} W × ${pr.kwh_price} ${esc(cur)}/kWh
          (API ${t.cost.api.toFixed(4)} + energy ${t.cost.energy.toFixed(4)} ${esc(cur)}). Configure PRICE_INPUT_PER_M, PRICE_OUTPUT_PER_M,
          GPU_WATTS and KWH_PRICE in <a href="#" data-goto="settings">Settings → Cost</a>.
          ${u.estimated_calls ? `${u.estimated_calls} call(s) had no usage data from the server and were estimated.` : ""}</p></details>
    </section>`);
  $$("#usage [data-usage-view]").forEach((b) => b.onclick = () => { usageView.cur = b.dataset.usageView; renderUsage(); });
  const pick = $("#usage-agent");
  if (pick) pick.onchange = () => { usageView.agent = pick.value; renderUsage(); };
}
// By tool: per agent and tool, what its outputs cost in the prompts that sent them again, and the tool calls themselves.
function toolTable(u) {
  const all = u.by_tool || [], agents = [...new Set(all.map((r) => r.agent))];
  if (usageView.agent && !agents.includes(usageView.agent)) usageView.agent = "";
  const rows = all.filter((r) => !usageView.agent || r.agent === usageView.agent);
  const total = (f) => rows.reduce((n, r) => n + f(r), 0);
  const prompt = total((r) => r.prompt) || 1;
  const sec = (ms) => ms >= 60000 ? `${(ms / 60000).toFixed(1)} min` : `${(ms / 1000).toFixed(1)} s`;
  const pct = (v) => `${(100 * v / prompt).toFixed(1)}%`;
  const dash = (r, v) => r.calls ? v : "—";
  return `<div class="usage-tool-head"><label>Agent <select id="usage-agent"><option value="">All agents</option>
      ${agents.map((a) => `<option value="${esc(a)}"${a === usageView.agent ? " selected" : ""}>${esc(agentLabel(a))}</option>`).join("")}</select></label>
      <span class="muted small">Prompt tokens: what each tool's outputs (or the task, or the agent's own replies) took up in the
        agent's model calls: sent again with every later call until trimmed. Output tokens are estimated.</span></div>
    <div class="usage-table-wrap"><table class="usage-table usage-breakdown">
      <thead><tr><th>Agent</th><th>Tool</th><th class="n">Prompt tokens</th><th class="n">Share</th><th class="n">Tool calls</th>
        <th class="n">Errors</th><th class="n">Output tokens</th><th class="n">Tool time</th></tr></thead>
      <tbody>${rows.map((r) => `<tr><td><span class="ag-with">${agentAvatar(r.agent, "sm")}${esc(agentLabel(r.agent))}</span></td><td class="usage-key${r.tool.startsWith("(") ? " muted" : ""}">${esc(r.tool)}</td>
        <td class="n">${num(r.prompt)}</td><td class="n">${pct(r.prompt)}</td><td class="n">${dash(r, num(r.calls))}</td>
        <td class="n">${dash(r, num(r.errors))}</td><td class="n">${dash(r, num(r.output))}</td>
        <td class="n">${dash(r, sec(r.ms))}</td></tr>`).join("")}</tbody>
      <tfoot><tr><td colspan="2">Total</td><td class="n">${num(total((r) => r.prompt))}</td><td class="n">100%</td>
        <td class="n">${num(total((r) => r.calls))}</td><td class="n">${num(total((r) => r.errors))}</td>
        <td class="n">${num(total((r) => r.output))}</td><td class="n">${sec(total((r) => r.ms))}</td></tr></tfoot>
    </table></div>`;
}

// --------------------------------------------------------------- repo
async function loadRepo() {
  const g = await api(`/api/projects/${state.pid}/git`);
  const r = g.repo;
  const slug = (r.url || "").replace(/^https?:\/\/(www\.)?github\.com\//, "").replace(/\.git$/, "");
  $("#repo-info").innerHTML = `${r.url ? `<a href="${esc(r.url.replace(/\.git$/, ""))}" target="_blank" rel="noopener">${esc(slug)}</a>` : `<span>Local repository</span>`}
    <span class="cx-pill" title="The project's working branch">${cxIcon("branch")}${esc(r.branch || "main")}</span>${r.base && r.base !== r.branch ? `<span>→</span><span class="cx-pill">${esc(r.base)}</span>` : ""}`;
  $("#auto-push").checked = !!r.auto_push;
  ["#btn-push", "#btn-pull", "#btn-pr"].forEach((s) => $(s).hidden = !r.url);
  $("#auto-push").closest("label").hidden = !r.url;
  $("#btn-pr").disabled = r.branch === r.base;
  $("#btn-publish").hidden = !!r.url;
  if (r.url) $("#publish-form").hidden = true;
  const gh = state.health?.github;
  $("#btn-publish").disabled = !gh?.ok;
  $("#btn-publish").title = gh?.ok ? "Create a GitHub repository for this project (or reuse one) and push"
    : "Needs a working GitHub token: set GITHUB_TOKEN in Settings";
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
// Local project → GitHub: create loopsmith-<name> (or reuse it if it exists), set it as origin, push.
const repoSlug = (s) => s.toLowerCase().replace(/[^a-z0-9._-]+/g, "-").replace(/^-+|-+$/g, "");
$("#btn-publish").onclick = () => {
  const f = $("#publish-form"); f.hidden = !f.hidden; if (f.hidden) return;
  const gh = state.health?.github;
  $("#publish-owner").textContent = gh?.owner ? `${gh.owner}/` : "";
  $("#publish-name").value = repoSlug(state.project.name).replace(/^loopsmith-?/, "");
  $("#publish-name").focus();
};
$("#publish-cancel").onclick = () => { $("#publish-form").hidden = true; };
$("#publish-form").onsubmit = guard(async (e) => {
  e.preventDefault();
  $("#publish-go").disabled = true;
  try {
    const r = await api(`/api/projects/${state.pid}/git/publish`, { method: "POST",
      body: { name: $("#publish-name").value.trim(), private: $("#publish-private").checked } });
    $("#git-out").hidden = false; $("#git-out").textContent = r.output || "";
    toast(r.ok ? `Pushed to ${r.repo_url.replace(/^https:\/\/github\.com\//, "").replace(/\.git$/, "")}` : "Repository connected, but the push failed", !r.ok);
    state.project = await api(`/api/projects/${state.pid}`);
  } finally { $("#publish-go").disabled = false; }
  loadRepo();
});
$("#auto-push").onchange = guard(async (e) => {
  await api(`/api/projects/${state.pid}/meta`, { method: "PUT", body: { auto_push: e.target.checked } }); toast("Saved");
});

// --------------------------------------------------------------- polling
async function tick() {
  try {
    await pollEvents();
    if (state.project?.running) { await refreshProject(); if (state.tab === "usage" && Date.now() - state.usageAt > 5000) loadUsage(); }
    if (state.session?.busy || state.session?.queue?.length) await loadSession(state.sid);
  } catch (e) { /* server restarting */ }
}
$("#nav-models").onclick = () => showPage("models");
$("#nav-settings").onclick = () => showPage("settings");
$("#nav-debug").onclick = () => showPage("debug");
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
