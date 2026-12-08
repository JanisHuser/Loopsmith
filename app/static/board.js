// Features tab (it replaced the Work tab), three views (tabs above the summary):
//   Features      the default: the active feature, the upcoming features, the unplanned backlog and the completed
//                 features as sections; user stories as rows with their ticket trees underneath (every ticket
//                 belongs to a story; tickets of a feature without stories, like F0, are listed on their own).
//   Board         the tickets (all, or one feature's) in four columns: Ready (backlog, ready, blocked) · In progress
//                 (assigned, in progress) · Review (review, QA) · Done (done, failed, cancelled).
//                 Only top-level tickets are cards; their sub-tasks (any depth) fold out inside the card. While
//                 searching, every matching ticket is a card.
//   Task history  every status change of the tickets in view, newest first.
// A summary bar (counts, progress, verdict) and a toolbar (search, feature, All/Open/Done, new ticket) sit on top.
// A ticket whose dependencies are not done says "waiting for TKT-n": a worker never starts it before they are.
// A ticket opens a detail panel with two tabs: Overview (description, criteria, requirements, sub-tasks, links and
// the comment thread, which also holds the workers' finish reports and QA's findings) and Task history; Edit and More
// (move, link) in the head.
// Uses helpers from app.js ($, $$, esc, state, setHtml, api, guard, toast) and controls.js (clarifications).

const stored = (k, d) => { try { return localStorage.getItem(k) || d; } catch (e) { return d; } };
const board = { feature: "", picked: false, pid: "", open: "", filter: "all", q: "", kids: new Set(), shut: new Set(),
  view: { backlog: "features" }[stored("board-view", "features")] || stored("board-view", "features"),  // older name
  dtab: "overview", editing: "" };
const COLUMNS = [[["backlog", "ready", "blocked"], "Ready", "ready"], [["assigned", "in_progress", "reopened"], "In progress", "in progress"],
  [["review", "qa"], "Review", "in review"], [["done", "failed", "cancelled"], "Done", "done"]];
const TERMINAL = ["done", "failed", "cancelled"];
const WORKING = ["assigned", "in_progress", "reopened"];
const TICKET_TYPES = ["task", "story", "chore", "bug"];
const TK_STATUS = { backlog: "Backlog", ready: "Ready", assigned: "Assigned", in_progress: "In progress", review: "Review",
  qa: "In QA", done: "Done", blocked: "Blocked", failed: "Failed", cancelled: "Cancelled", reopened: "Back to backlog" };
const STATUS_TONE = { done: "ok", reopened: "warn", review: "warn", qa: "warn", failed: "bad", blocked: "bad",
  in_progress: "run", assigned: "run" };
const LINK_LABEL = { relates_to: "relates to", regression_of: "regression of", caused_by: "caused by", duplicates: "duplicates" };
const LINK_BACK = { relates_to: "relates to", regression_of: "has regression", caused_by: "causes", duplicates: "duplicated by" };

// ---- the ticket tree (parent links; any type, any depth)
const kidsOf = (all, id) => all.filter((x) => x.parent === id);
function descOf(all, id, seen = new Set([id])) {
  return kidsOf(all, id).filter((c) => !seen.has(c.id) && seen.add(c.id)).flatMap((c) => [c, ...descOf(all, c.id, seen)]);
}
function upOf(all, t) {  // root first
  const out = [], seen = new Set([t.id]);
  for (let x = t; x.parent && !seen.has(x.parent);) { seen.add(x.parent); x = all.find((y) => y.id === x.parent); if (!x) break; out.unshift(x); }
  return out;
}
const topOnly = (list) => { const ids = new Set(list.map((t) => t.id)); return list.filter((t) => !ids.has(t.parent)); };
const stLabel = (t) => TK_STATUS[t.status] || t.status;
const pill = (t) => `<span class="wk-pill ${STATUS_TONE[t.status] || ""}">${esc(stLabel(t))}</span>`;
const typeTag = (type) => `<span class="wk-type t-${esc(type)}">${esc(type.toUpperCase())}</span>`;
const roleOf = (by) => String(by || "").split(":")[0];
const when = (s) => new Date(s * 1000).toLocaleString([], { dateStyle: "short", timeStyle: "short" });
const tkClock = (s) => new Date(s * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
function subRows(all, t, level = 0, seen = new Set([t.id])) {
  return kidsOf(all, t.id).filter((c) => !seen.has(c.id) && seen.add(c.id)).map((c) => `<div class="tk-sub ${c.id === board.open ? "sel" : ""}" data-tid="${esc(c.id)}" tabindex="0" role="button" style="--lvl:${level}">
      <span class="mono small muted">${esc(c.id)}</span><span class="grow">${esc(c.title)}</span>${pill(c)}</div>${subRows(all, c, level + 1, seen)}`).join("");
}
function matching(list) {
  const q = board.q.trim().toLowerCase();
  if (!q) return list;
  return list.filter((t) => `${t.id} ${t.title} ${t.description} ${t.requirements.join(" ")}`.toLowerCase().includes(q));
}

function showFeature(id) { board.feature = id; board.picked = true; setView("board"); window.switchTab?.("features"); renderBoard(); }
function setView(v) {
  board.view = v;
  try { localStorage.setItem("board-view", v); } catch (e) { /* storage blocked: keep it for this page */ }
}

function renderBoard(countOnly = false) {
  const p = state.project; if (!p) return;
  const tickets = p.tickets || [];
  const open = tickets.filter((t) => !TERMINAL.includes(t.status)).length;
  $("#board-count").hidden = !open; $("#board-count").textContent = open;
  if (countOnly) return;
  if (board.pid !== p.id) Object.assign(board, { feature: "", picked: false, pid: p.id, open: "", editing: "" });
  const features = p.plan?.features || [];
  if (board.feature && !features.some((s) => s.id === board.feature)) board.feature = "";
  setHtml($("#board-questions"), window.clarificationsHtml?.(p) || "");
  window.bindClarifications?.("#board-questions");
  $$("#board-views [data-view]").forEach((b) => {
    b.classList.toggle("active", b.dataset.view === board.view); b.setAttribute("aria-selected", b.dataset.view === board.view);
  });
  const sp = features.find((s) => s.id === board.feature);  // none: all work items
  const scoped = sp ? tickets.filter((t) => t.feature === sp.id) : tickets;
  renderSummary(p, scoped, sp);
  renderToolbar(features);
  if (!features.length && !tickets.length) {
    setHtml($("#board"), `<p class="muted small">No tickets yet. The Scrum Master plans them when the loop runs.</p>`);
  } else if (board.view === "features") renderFeatures(p, features, tickets);
  else if (board.view === "history") renderTicketHistory(p, matching(scoped));
  else renderColumns(p, scoped, sp);
  renderDrawer(p);
}

// ---- summary bar and toolbar
function renderSummary(p, mine, sp) {
  const n = (f) => mine.filter(f).length;
  const done = n((t) => t.status === "done"), working = n((t) => WORKING.includes(t.status));
  const review = n((t) => ["review", "qa"].includes(t.status)), reopened = n((t) => t.reopens);
  const openBugs = n((t) => t.type === "bug" && !TERMINAL.includes(t.status));
  const pct = mine.length ? Math.round(done / mine.length * 100) : 0;
  const reqs = sp ? p.requirements.filter((r) => sp.requirements.includes(r.id)) : p.requirements;
  const ok = reqs.filter((r) => r.result?.passed).length;
  const verdict = !reqs.length ? "" : ok === reqs.length ? `<span class="wk-verdict ok">All requirements verified</span>`
    : `<span class="wk-verdict ${ok ? "warn" : ""}">${ok} of ${reqs.length} requirements verified</span>`;
  const metric = (v, label, cls = "") => `<div class="wk-metric ${cls}"><strong>${v}</strong><span>${label}</span></div>`;
  const spState = sp && ({ done: ["ok", "done"], carried: ["bad", "carried over"], active: ["run", "active"], todo: ["", "planned"] }[sp.status] || ["", sp.status]);
  setHtml($("#board-summary"), `<div class="wk-summary">
    ${sp ? `<div class="wk-feature"><b class="mono">${esc(sp.id)}</b> <span>${esc(sp.goal)}</span> <span class="wk-pill ${spState[0]}">${esc(spState[1])}</span></div>` : ""}
    ${metric(mine.length, "tickets")}${metric(done, "completed")}${metric(working, "in progress")}${review ? metric(review, "in review") : ""}
    ${reopened ? metric(reopened, "reopened by QA", "warn") : ""}${openBugs ? metric(openBugs, "open bugs", "bad") : ""}
    ${sp?.rounds ? metric(sp.rounds, `QA round${sp.rounds > 1 ? "s" : ""}`) : ""}
    <div class="wk-progress" title="${pct}% of the tickets done"><i style="width:${pct}%"></i></div>
    ${verdict}${sp?.carried?.length ? `<span class="wk-verdict bad">not finished: ${esc(sp.carried.join(", "))}</span>` : ""}</div>`);
}

function renderToolbar(features) {
  const label = (x) => `${x.id} · ${x.goal.slice(0, 50)}${x.status === "active" ? " (active)" : x.status === "done" ? " ✓" : ""}`;
  const overview = board.view === "features";
  setHtml($("#board-bar"), overview || !features.length ? "" : `<select id="board-feature-pick" class="wk-select" aria-label="Which feature">
      <option value="">All features</option>${features.map((x) => `<option value="${esc(x.id)}" ${x.id === board.feature ? "selected" : ""}>${esc(label(x))}</option>`).join("")}</select>`);
  $("#board-search").hidden = overview;
  $("#board-filter").hidden = board.view !== "board";
  $$("#board-filter [data-filter]").forEach((b) => b.classList.toggle("active", b.dataset.filter === board.filter));
  const pick = $("#board-feature-pick");
  if (pick) pick.onchange = () => { board.feature = pick.value; board.picked = true; renderBoard(); };
}

// ---- board view: four columns; failed / cancelled tickets end up in Done with their status on the card
function renderColumns(p, mine, sp) {
  const cols = COLUMNS.filter(([sts]) => board.filter === "all" || (board.filter === "done") === sts.includes("done"));
  const shown = board.q.trim() ? matching(mine) : topOnly(mine);
  setHtml($("#board"), `<div class="wk-board cols-${cols.length}">${cols.map(([sts, label, what]) => {
    const list = shown.filter((t) => sts.includes(t.status));
    return `<section class="wk-col"><div class="wk-colhead">${label} <span class="wk-count">${list.length}</span></div>
      ${list.map((t) => card(p, t)).join("") || `<div class="wk-empty">${board.q.trim() ? "No matching tickets" : sp || mine.length ? `No tickets ${what}` : "No tickets yet"}</div>`}</section>`;
  }).join("")}</div>`);
  bindTickets("#board");
  $$("#board [data-kids]").forEach((b) => b.onclick = (e) => {
    e.stopPropagation(); const id = b.dataset.kids;
    if (board.kids.has(id)) board.kids.delete(id); else board.kids.add(id);
    renderBoard();
  });
}

// Priority A (what QA sent back) is taken first; B is the default and not shown on cards.
const prioTag = (t) => t.priority && t.priority !== "B" ? `<span class="wk-prio p-${esc(t.priority)}" title="Priority ${esc(t.priority)}">${esc(t.priority)}</span>` : "";
// Dependencies that are not done yet (its own and its parents': a sub-task waits for what its parent waits for); a
// worker does not start the ticket before they are. A blocked ticket says why (a dependency failed, a cycle).
const unmetOf = (all, t) => [...new Set([t, ...upOf(all, t)].flatMap((x) => x.depends_on || []))]
  .filter((d) => (all.find((x) => x.id === d) || { status: "done" }).status !== "done");
const blockedWhy = (t) => t.status === "blocked" ? [...(t.history || [])].reverse().find((h) => h.status === "blocked")?.note || "" : "";
function waitTag(all, t) {
  if (TERMINAL.includes(t.status)) return "";
  const why = blockedWhy(t), waits = unmetOf(all, t);
  if (/cycle/.test(why)) return `<span class="wk-wait bad" title="${esc(why)}">⚠ ${esc(why)}</span>`;
  return waits.length ? `<span class="wk-wait" title="A worker starts it once these are done">waiting for ${esc(waits.join(", "))}</span>` : "";
}
const storyOf = (p, t) => (p.stories || []).find((s) => s.id === t.story);
const storyTag = (p, t) => t.story ? `<span class="wk-story" title="${esc(storyOf(p, t)?.title || "user story")}">${esc(t.story)}</span>` : "";

function cardFoot(t) {
  if (t.status === "done") return t.reopens ? `<span class="wk-reopen" title="Failed QA ${t.reopens} time(s) before it passed">↻ ${t.reopens}</span>` : `<span class="wk-done">✓ Done</span>`;
  return `<span>${pill(t)}${t.reopens ? ` <span class="wk-reopen" title="QA sent it back to the backlog ${t.reopens} time(s)">↻ ${t.reopens}</span>` : ""}</span>`;
}

function card(p, t) {
  const all = p.tickets || [];
  const desc = descOf(all, t.id), open = board.kids.has(t.id);
  const where = [t.story ? "" : t.requirements.slice(0, 2).join(", ") || roleOf(t.assignee || t.created_by), t.feature].filter(Boolean).join(" · ");
  const notes = (t.comments || []).length;
  const kids = desc.length ? `<button class="wk-kids" data-kids="${esc(t.id)}" aria-expanded="${open}">${open ? "▾" : "▸"}
      ${desc.filter((c) => c.status === "done").length}/${desc.length} sub-tasks</button>${open ? `<div class="tk-subtree">${subRows(all, t)}</div>` : ""}` : "";
  return `<article class="wk-task s-${esc(t.status)} ${t.id === board.open ? "sel" : ""}" data-tid="${esc(t.id)}" tabindex="0" role="button" aria-label="${esc(`${t.id}: ${t.title}`)}">
    <div class="wk-taskhead"><span>${esc(t.id)}${t.parent ? ` <span class="muted" title="sub-task of ${esc(t.parent)}">↳ ${esc(t.parent)}</span>` : ""}</span>${prioTag(t)}${typeTag(t.type)}</div>
    <h3>${esc(t.title)}</h3>${waitTag(all, t)}
    <div class="wk-taskfoot"><span class="wk-where">${storyTag(p, t)}${esc(where)}${t.waiting_on ? ` · waits for ${esc(t.waiting_on)}` : ""}${notes ? ` · 💬 ${notes}` : ""}</span>${cardFoot(t)}</div>${kids}</article>`;
}

function bindTickets(root) {
  $$(`${root} [data-tid]`).forEach((el) => el.onclick = el.onkeydown = (e) => {
    if (e.type === "keydown" && e.key !== "Enter") return;
    e.stopPropagation(); board.open = el.dataset.tid; renderDrawer(state.project);
  });
}

// ---- task history view
// Edits and moves keep the ticket's status in their entry: name them by what happened instead.
const historyLabel = (h) => h.note === "created" ? "Created" : /^edited:/.test(h.note) ? "Edited"
  : /^moved (under|to the top)/.test(h.note) ? "Moved" : TK_STATUS[h.status] || h.status;
function historyItem(h, t) {
  return `<div class="wk-event"><time>${esc(tkClock(h.t))}</time><b>${esc(historyLabel(h))}</b>
    ${t ? ` <a href="#" class="mono" data-tid="${esc(t.id)}">${esc(t.id)}</a> <span class="muted">${esc(t.title)}</span>` : ""}
    <div class="muted">${esc(h.by)}${h.note ? `: ${esc(h.note)}` : ""}</div></div>`;
}

function renderTicketHistory(p, mine) {
  const rows = mine.flatMap((t) => t.history.map((h) => [h, t])).sort((a, b) => b[0].t - a[0].t);
  const days = [];
  for (const [h, t] of rows.slice(0, 400)) {
    const day = new Date(h.t * 1000).toLocaleDateString([], { dateStyle: "medium" });
    if (days.at(-1)?.[0] !== day) days.push([day, []]);
    days.at(-1)[1].push(historyItem(h, t));
  }
  setHtml($("#board"), days.length ? `<div class="wk-history">${days.map(([day, items]) => `<h4 class="bl-group">${esc(day)}</h4>
      <div class="wk-activity">${items.join("")}</div>`).join("")}${rows.length > 400 ? `<p class="muted small">Showing the latest 400 of ${rows.length} changes.</p>` : ""}</div>`
    : `<p class="muted small">${board.q.trim() ? "No matching tickets." : "No ticket activity yet."}</p>`);
  $$("#board [data-tid]").forEach((a) => a.onclick = (e) => { e.preventDefault(); board.open = a.dataset.tid; renderDrawer(state.project); });
}

// ---- features view: features -> user stories -> tickets
const FEATURE_STATE = { active: ["building", "active"], todo: ["", "upcoming"], done: ["pass", "done"], carried: ["fail", "finished with open stories"] };

function storyState(p, st) {
  const rs = p.requirements.filter((r) => st.requirements.includes(r.id));
  if (rs.length && rs.every((r) => r.result?.passed)) return ["pass", "done"];
  if (rs.some((r) => r.result && !r.result.passed)) return ["fail", "failing"];
  return (p.tickets || []).some((t) => t.story === st.id || t.requirements.some((r) => st.requirements.includes(r)))
    ? ["building", "in progress"] : ["", "to do"];
}

function ticketRow(t) {
  const all = state.project?.tickets || [];
  return `<div class="bl-ticket ${t.id === board.open ? "sel" : ""}" data-tid="${esc(t.id)}" tabindex="0" role="button">
    ${typeTag(t.type)}<span class="mono small">${esc(t.id)}</span>
    <span class="grow">${esc(t.title)}</span>${waitTag(all, t)}${t.reopens ? `<span class="wk-reopen small">↻ ${t.reopens}</span>` : ""}${pill(t)}</div>${subRows(all, t)}`;
}

function storyRow(p, st, tickets) {
  const [cls, label] = storyState(p, st);
  // top-level tickets of the feature only: sub-tasks show in their parent's tree
  const mine = topOnly(tickets).filter((t) => t.story === st.id || (!t.story && t.requirements.some((r) => st.requirements.includes(r))));
  return `<div class="bl-story"><div class="bl-row" data-story="${esc(st.id)}" tabindex="0" role="button">
      <span class="mono">${esc(st.id)}</span><b class="grow">${esc(st.title)}</b>
      ${st.ready === false ? `<span class="badge fail" title="${esc((st.missing || []).join(", "))}">needs clarification</span>` : ""}
      <span class="muted small">${esc(st.priority || "must")}</span>
      <span class="pts" title="story points">${st.complexity || "–"}</span>
      <span class="badge ${cls}">${label}</span></div>
    ${mine.length ? `<div class="bl-tickets">${mine.map(ticketRow).join("")}</div>` : ""}</div>`;
}

function featureSection(p, x, tickets) {
  const sts = (p.stories || []).filter((st) => (x.stories || []).includes(st.id));
  const mine = tickets.filter((t) => t.feature === x.id);
  const done = mine.filter((t) => t.status === "done").length;
  const pts = sts.reduce((a, st) => a + (st.complexity || 0), 0);
  const [cls, label] = FEATURE_STATE[x.status] || FEATURE_STATE.todo;
  const shut = board.shut.has(x.id) || (x.status === "done" && !board.shut.has(`open:${x.id}`));
  // Without stories (older plans, the architecture) the feature's own tickets / requirements are the rows.
  const loose = topOnly(mine).filter((t) => !sts.some((st) => t.story === st.id || (!t.story && t.requirements.some((r) => st.requirements.includes(r)))));
  const body = sts.map((st) => storyRow(p, st, mine)).join("")
    + (loose.length ? `<div class="bl-story"><div class="bl-row muted small">${sts.length ? "Technical" : "Tickets"}</div><div class="bl-tickets">${loose.map(ticketRow).join("")}</div></div>` : "")
    || `<p class="muted small">${x.requirements.length ? `Requirements: ${esc(x.requirements.join(", "))} · tickets are planned when the feature starts.` : "Planned when the feature starts."}</p>`;
  return `<section class="bl-feature ${esc(x.status)}">
    <div class="bl-head" data-toggle="${esc(x.id)}"><span class="caret">${shut ? "▸" : "▾"}</span>
      <b class="mono">${esc(x.id)}</b><span class="grow">${esc(x.goal)}</span>
      <span class="muted small">${sts.length} stories · ${pts} pts · ${mine.length ? `${done}/${mine.length} tickets` : "not planned"}</span>
      <span class="badge ${cls}">${label}</span>
      ${x.status === "carried" || x.status === "done" ? `<button class="ghost small" data-reopen="${esc(x.id)}" title="Make it the active feature again: its open tickets are built and QA-checked before the next feature">Reopen</button>` : ""}
      <button class="ghost small" data-board="${esc(x.id)}">Board →</button></div>
    ${mine.length ? `<div class="progress"><div style="width:${Math.round(done / mine.length * 100)}%"></div></div>` : ""}
    ${shut ? "" : `<div class="bl-body">${body}</div>`}</section>`;
}

function renderFeatures(p, features, tickets) {
  const planned = new Set(features.flatMap((x) => x.stories || []));
  const inFeature = new Set(features.flatMap((x) => x.requirements));
  const backlogStories = (p.stories || []).filter((st) => !planned.has(st.id));
  const backlogReqs = p.requirements.filter((r) => !inFeature.has(r.id) && !(r.stories || []).length);
  const active = features.filter((x) => x.status === "active");
  const upcoming = features.filter((x) => x.status === "todo");
  const finished = features.filter((x) => x.status === "done" || x.status === "carried").reverse();  // newest first
  const backlog = `<section class="bl-feature backlog"><div class="bl-head"><span class="caret"></span><b>Backlog</b>
      <span class="grow muted small">not in a feature; the next run plans a new feature for them</span>
      <span class="muted small">${backlogStories.length} stories${backlogReqs.length ? ` · ${backlogReqs.length} requirements` : ""}</span></div>
    <div class="bl-body">${backlogStories.map((st) => storyRow(p, st, [])).join("")
      + backlogReqs.map((r) => `<div class="bl-story"><div class="bl-row" data-req="${esc(r.id)}" tabindex="0" role="button"><span class="mono">${esc(r.id)}</span><span class="grow">${esc(r.title)}</span><span class="muted small">requirement</span></div></div>`).join("")
      || `<p class="muted small">Empty: every story is planned.</p>`}</div></section>`;
  const head = (t) => `<h4 class="bl-group">${t}</h4>`;
  setHtml($("#board"), `<div class="backlog">
    ${active.length ? head("Active feature") + active.map((x) => featureSection(p, x, tickets)).join("") : ""}
    ${upcoming.length ? head("Upcoming features") + upcoming.map((x) => featureSection(p, x, tickets)).join("") : ""}
    ${head("Product backlog")}${backlog}
    ${finished.length ? head("Completed features") + finished.map((x) => featureSection(p, x, tickets)).join("") : ""}</div>`);
  $$("#board [data-toggle]").forEach((h) => h.onclick = (e) => {
    if (e.target.closest("[data-board], [data-reopen]")) return;
    const id = h.dataset.toggle, x = features.find((y) => y.id === id);
    const shut = board.shut.has(id) || (x.status === "done" && !board.shut.has(`open:${id}`));
    if (x.status === "done") { if (shut) board.shut.add(`open:${id}`); else board.shut.delete(`open:${id}`); }
    else if (shut) board.shut.delete(id); else board.shut.add(id);
    renderBoard();
  });
  $$("#board [data-board]").forEach((b) => b.onclick = () => showFeature(b.dataset.board));
  $$("#board [data-reopen]").forEach((b) => b.onclick = guard(async () => {
    const sid = b.dataset.reopen;
    if (!confirm(`Reopen feature ${sid}? It becomes the active feature again; continue the loop to build and QA its open tickets.`)) return;
    state.project = await api(`/api/projects/${state.pid}/features/${sid}/reopen`, { method: "POST" });
    toast(`Feature ${sid} reopened: continue the loop`); renderBoard();
  }));
  bindTickets("#board");
  $$("#board [data-story]").forEach((el) => el.onclick = () => window.openReq?.(el.dataset.story));
  $$("#board [data-req]").forEach((el) => el.onclick = () => window.openReq?.(el.dataset.req));
}

// ---- ticket detail panel
// A QA finding (QA's comment, kind "finding") holds the whole fix instruction; the thread leads with a title and the
// gist (reviewer evidence, or the failing check and the end of its output).
function findingGist(f) {
  const lines = String(f.text || "").split("\n").map((s) => s.trim()).filter(Boolean);
  const title = f.key.startsWith("gate:") ? `The ${f.key.slice(5)} gate fails`
    : /needs review/.test(lines[0] || "") ? `${f.key} needs review` : `${f.key} failed verification`;
  const evidence = lines.find((l) => l.startsWith("Reviewer evidence:"));
  const check = lines.findIndex((l) => /^Acceptance check .* exit \d+/.test(l));
  let gist = lines[0] || "";
  if (evidence && evidence.length > 20) gist = evidence.replace("Reviewer evidence:", "").trim();
  else if (check >= 0) {
    const out = [];
    for (const l of lines.slice(check + 1)) { if (/^(Reviewer|WARNING|Re-run)/.test(l)) break; out.push(l); }
    gist = `${lines[check].replace(/\. Output \(tail\):$/, "")}${out.length ? `: ${out.slice(-3).join(" ")}` : ""}`;
  }
  return { title, gist: gist.length > 320 ? `${gist.slice(0, 317)}…` : gist };
}

const COMMENT_KIND = { report: "finish report", finding: "QA finding" };

function commentBody(c) {
  if (c.kind === "finding") {
    const m = /^QA round (\d+): (\S+) FAILS\.\n?([\s\S]*)$/.exec(c.text);
    const text = m ? m[3] : c.text;
    const g = findingGist({ key: m ? m[2] : "QA", text });
    return `<div class="wk-qa"><strong>${m ? `Round ${m[1]} · ` : ""}${esc(g.title)}</strong><p>${esc(g.gist)}</p>
      <details><summary class="small">Full finding</summary><pre class="tk-desc">${esc(text)}</pre></details></div>`;
  }
  if (c.kind === "report") return `<div class="wk-report">${esc(c.text.replace(/^Report: /, ""))}</div>`;
  return `<p>${esc(c.text)}</p>`;
}

function author(by) {
  if (by === "user") return ["you", "YOU", "me"];
  const role = roleOf(by);
  const ini = role.split(/[-_ ]+/).filter(Boolean).map((x) => x[0]).join("").slice(0, 2).toUpperCase() || "?";
  return [role, ini, role.startsWith("fixer") || role === "qa" ? "qa" : ""];
}

function reqCard(p, rid) {
  const r = p.requirements.find((x) => x.id === rid);
  if (!r) return "";
  const st = (p.stories || []).find((s) => (s.requirements || []).includes(rid));
  const res = r.result;
  const [tone, label] = !res ? ["", "Not verified"] : res.passed ? ["ok", "Verified"]
    : res.outcome === "NEEDS_REVIEW" ? ["warn", "Needs review"] : ["bad", "Failing"];
  return `<div class="wk-req" data-req="${esc(rid)}" role="button" tabindex="0"><span class="wk-type">${esc(rid)}</span>
    <div class="grow"><b>${esc(r.title)}</b>${st ? `<small>${esc(st.id)} · ${esc(st.title)}</small>` : ""}</div><span class="wk-pill ${tone}">${label}</span></div>`;
}

// The ticket's feature's stories first, then the others (a bug may serve an earlier feature's story).
function storyChoices(p, t) {
  const own = (p.plan?.features || []).find((x) => x.id === t.feature)?.stories || [];
  const sts = [...(p.stories || [])].sort((a, b) => !own.includes(a.id) - !own.includes(b.id));
  return sts.map((s) => `<option value="${esc(s.id)}" ${s.id === t.story ? "selected" : ""}>${esc(s.id)} · ${esc(s.title.slice(0, 60))}</option>`).join("");
}

function detailOverview(p, t) {
  const all = p.tickets || [];
  const desc = descOf(all, t.id);
  const verified = t.requirements.length && t.requirements.every((rid) => p.requirements.find((r) => r.id === rid)?.result?.passed);
  const links = [
    ...t.depends_on.map((id) => ["blocked by", id, ""]),
    ...all.filter((x) => x.depends_on.includes(t.id)).map((x) => ["blocks", x.id, ""]),
    ...(t.links || []).map((l) => [LINK_LABEL[l.type] || l.type, l.ticket, `${l.type}|${l.ticket}`]),
    ...all.flatMap((x) => (x.links || []).filter((l) => l.ticket === t.id).map((l) => [LINK_BACK[l.type] || l.type, x.id, ""]))];
  const section = (title, body, side = "") => `<section class="wk-section"><div class="wk-sectiontitle">${title}${side ? ` <span>${side}</span>` : ""}</div>${body}</section>`;
  const edit = board.editing === t.id ? `<form class="wk-edit" id="tk-edit">
      <label>Title<input name="title" value="${esc(t.title)}" required></label>
      <label>Type<select name="type">${TICKET_TYPES.map((x) => `<option ${x === t.type ? "selected" : ""}>${x}</option>`).join("")}</select></label>
      ${(p.stories || []).length ? `<label>User story<select name="story">${t.story ? "" : `<option value="">(none)</option>`}${storyChoices(p, t)}</select></label>` : ""}
      <label>Description<textarea name="description" rows="5">${esc(t.description)}</textarea></label>
      <label>Acceptance criteria <span class="muted">(one per line)</span><textarea name="acceptance" rows="3">${esc(t.acceptance.join("\n"))}</textarea></label>
      <div class="row gap"><button type="submit" class="btn primary">Save</button><button type="button" class="btn" data-edit-cancel>Cancel</button></div></form>` : "";
  return edit + (edit ? "" : section("Description", t.description ? `<p class="wk-text">${esc(t.description)}</p>` : `<p class="muted small">No description.</p>`)
    + (t.acceptance.length ? section("Acceptance criteria", `<ul class="wk-criteria ${verified ? "ok" : ""}">${t.acceptance.map((a) => `<li>${esc(a)}</li>`).join("")}</ul>`,
      `${verified ? t.acceptance.length : 0} / ${t.acceptance.length} verified`) : ""))
    + (t.requirements.length ? section(t.requirements.length > 1 ? "Requirements" : "Requirement", t.requirements.map((rid) => reqCard(p, rid)).join("")) : "")
    + section("Sub-tasks", `${desc.length ? `<div class="tk-subtree">${subRows(all, t)}</div>` : `<p class="muted small">None: a worker builds this ticket itself.</p>`}
        <details class="wk-add"><summary class="btn">＋ Add sub-task</summary><div class="row gap tk-form"><input id="tk-sub-title" placeholder="Sub-task title" aria-label="New sub-task title">
          <select id="tk-sub-type" aria-label="Sub-task type">${TICKET_TYPES.map((x) => `<option>${x}</option>`).join("")}</select>
          <button class="btn" id="tk-sub-add">Add</button></div></details>`,
      desc.length ? `${desc.filter((c) => c.status === "done").length} / ${desc.length} completed` : "")
    + (links.length ? section("Links", `<ul class="tk-links">${links.map(([label, id, key]) => { const x = all.find((y) => y.id === id);
        return `<li><span class="muted">${esc(label)}</span> <a href="#" class="mono" data-tk-open="${esc(id)}">${esc(id)}</a>${x ? ` <span class="grow">${esc(x.title)}</span> ${pill(x)}` : ""}
        ${key ? `<button class="ghost small" data-unlink="${esc(key)}" title="Remove this link" aria-label="Remove this link">✕</button>` : ""}</li>`; }).join("")}</ul>`) : "")
    + section("Comments", `${(t.comments || []).map((c) => { const [name, ini, cls] = author(c.by);
        return `<div class="wk-comment"><div class="wk-avatar ${cls}" title="${esc(c.by)}">${esc(ini)}</div><div class="grow"><div class="wk-cby">${esc(name)} <span>· ${esc(when(c.t))}${COMMENT_KIND[c.kind] ? ` · ${COMMENT_KIND[c.kind]}` : ""}</span></div>
          ${commentBody(c)}</div></div>`; }).join("") || `<p class="muted small">No comments yet. Workers read the thread, answer here and post their finish report; QA posts what it finds.</p>`}
        <textarea id="tk-comment" rows="2" placeholder="Add a comment… (the next agent on this ticket reads it)" aria-label="Comment"></textarea>
        <button class="btn" id="tk-comment-add">Add comment</button>`, (t.comments || []).length || "");
}

function detailHistory(t) {
  return `<section class="wk-section"><div class="wk-sectiontitle">Task history <span>${t.history.length} changes</span></div>
    <div class="wk-activity">${t.history.slice().reverse().map((h) => historyItem(h)).join("")}</div></section>`;
}

function renderDrawer(p) {
  const all = p.tickets || [];
  const t = all.find((x) => x.id === board.open);
  const dr = $("#ticket-drawer");
  $$("#board [data-tid]").forEach((c) => c.classList.toggle("sel", c.dataset.tid === board.open));
  if (!t) { dr.classList.remove("open"); dr.setAttribute("aria-hidden", "true"); dr.inert = true; dr.dataset.tid = ""; return; }
  dr.classList.add("open"); dr.setAttribute("aria-hidden", "false"); dr.inert = false;
  const other = dr.dataset.tid !== t.id;  // another ticket starts at the top of the overview
  dr.dataset.tid = t.id;
  if (other) { dr._html = null; board.dtab = "overview"; if (board.editing !== t.id) board.editing = ""; }
  const up = upOf(all, t);
  const tabs = [["overview", "Overview"], ["history", "Task history"]];
  const st = storyOf(p, t);
  const meta = [`Feature ${esc(t.feature)}`, t.story ? `Story <a href="#" class="mono" data-story-open="${esc(t.story)}" title="${esc(st?.title || "")}">${esc(t.story)}</a>${st ? ` ${esc(st.title)}` : ""}` : "", `Priority ${esc(t.priority || "B")}`, `Created by ${esc(t.created_by)}`, t.assignee ? `Assigned to ${esc(t.assignee)}` : "",
    t.reopens ? `<span class="wk-reopen">Failed QA ${t.reopens} time${t.reopens > 1 ? "s" : ""}</span>` : "",
    TERMINAL.includes(t.status) ? "" : blockedWhy(t) ? `<span class="wk-wait bad">${esc(blockedWhy(t))}</span>`
      : unmetOf(all, t).length ? `<span class="wk-wait">waiting for ${esc(unmetOf(all, t).join(", "))}</span>` : "",
    t.attempts ? `${t.attempts} attempt(s)` : "", t.waiting_on ? `waits for ${esc(t.waiting_on)}` : "",
    t.branch ? `Branch <code class="mono" title="The git branch this ticket's work is done on">${esc(t.branch)}</code>` : ""].filter(Boolean).join(" &nbsp;·&nbsp; ");
  setHtml(dr, `<div class="wk-dhead">
      <div class="wk-dtop"><span>${esc(t.id)}</span>${typeTag(t.type)}${pill(t)}<button class="wk-close" data-close aria-label="Close">×</button></div>
      ${up.length ? `<div class="wk-crumbs">${up.map((a) => `<a href="#" class="mono" data-tk-open="${esc(a.id)}" title="${esc(a.title)}">${esc(a.id)}</a>`).join(" › ")} › ${esc(t.id)}</div>` : ""}
      <h2>${esc(t.title)}</h2><div class="wk-dmeta">${meta}</div>
      <div class="wk-dactions">${giveButton(p, t)}<button class="btn" data-edit>${board.editing === t.id ? "Editing…" : "Edit ticket"}</button>
        <details class="wk-more"><summary class="btn">More ⌄</summary><div class="wk-menu">
          <label class="small muted" for="tk-parent">Move under</label>
          <div class="row gap"><input id="tk-parent" value="${esc(t.parent || "")}" placeholder="TKT-n (empty: top level)"><button class="btn" id="tk-parent-set">Move</button></div>
          <label class="small muted" for="tk-deps">Depends on <span>(direct prerequisites only)</span></label>
          <div class="row gap"><input id="tk-deps" value="${esc((t.depends_on || []).join(", "))}" placeholder="TKT-n, TKT-m"><button class="btn" id="tk-deps-set">Set</button></div>
          <label class="small muted" for="tk-prio">Priority</label>
          <div class="row gap"><select id="tk-prio">${["A", "B", "C"].map((x) => `<option ${x === (t.priority || "B") ? "selected" : ""}>${x}</option>`).join("")}</select><button class="btn" id="tk-prio-set">Set</button></div>
          <label class="small muted" for="tk-link-to">Link to</label>
          <div class="row gap"><select id="tk-link-type" aria-label="Link type">${Object.entries(LINK_LABEL).map(([k, v]) => `<option value="${k}">${v}</option>`).join("")}</select>
            <input id="tk-link-to" placeholder="TKT-n"><button class="btn" id="tk-link-add">Link</button></div>
          <button class="btn" data-copy>Copy ID</button></div></details></div></div>
    <div class="wk-dtabs" role="tablist">${tabs.map(([k, v]) => `<button role="tab" data-dtab="${k}" class="${board.dtab === k ? "active" : ""}" aria-selected="${board.dtab === k}">${v}</button>`).join("")}</div>
    <div class="wk-dbody">${board.dtab === "history" ? detailHistory(t) : detailOverview(p, t)}</div>`);
  if (other) $(".wk-dbody", dr).scrollTop = 0;
  bindDrawer(dr, t);
}

// A worker builds the ticket now, outside the feature loop; the instructions become a comment it answers.
function giveButton(p, t) {
  const busy = ["assigned", "in_progress"].includes(t.status) && p.running;
  if (busy) return `<span class="wk-pill run">Worker on it</span>`;
  const why = p.running ? "A job is running for this project: stop it first"
    : kidsOf(p.tickets || [], t.id).some((c) => c.status !== "cancelled") ? "Has sub-tasks: give those to the worker"
    : !(p.plan?.features || []).some((s) => s.id === t.feature) ? "Run the loop once to plan the project"
    : unmetOf(p.tickets || [], t).length ? `Depends on ${unmetOf(p.tickets || [], t).join(", ")}, not done yet`
    : (p.tickets || []).some((x) => x.feature === t.feature && x.id !== t.id && ["review", "qa"].includes(x.status)) ? "Another ticket of this feature waits for QA" : "";
  return `<details class="wk-more wk-give"><summary class="btn primary${why ? " disabled" : ""}" ${why ? `title="${esc(why)}" aria-disabled="true"` : ""}>▶ Give to worker</summary>
    ${why ? "" : `<div class="wk-menu"><label class="small muted" for="tk-give-note">Instructions for the worker <span>(optional, posted as a comment)</span></label>
      <textarea id="tk-give-note" rows="4" placeholder="e.g. Keep the public API unchanged; add a test for the empty input."></textarea>
      <button class="btn primary" id="tk-give">Start the worker</button>
      <p class="muted small">The worker builds this ticket now on its feature's branch. QA checks it right after: on a pass it is done (and reaches development with its feature, or right away once the feature has ended); on a fail it goes back to the backlog with priority A and QA's findings as comments.</p></div>`}</details>`;
}

function bindDrawer(dr, t) {
  const base = `/api/projects/${state.pid}/tickets/${encodeURIComponent(t.id)}`;
  const send = (path, body, method = "POST", after) => guard(async () => {
    state.project = await api(path, { method, body }); after?.(); renderBoard();
  })();
  const on = (sel, fn) => { const el = $(sel, dr); if (el) el.onclick = fn; };
  on("[data-close]", () => { board.open = ""; board.editing = ""; renderBoard(); });
  // Not data-goto: the global handler in app.js reads that as a page name and would leave the project.
  $$("[data-tk-open]", dr).forEach((a) => a.onclick = (e) => { e.preventDefault(); board.open = a.dataset.tkOpen; renderBoard(); });
  $$(".tk-sub[data-tid]", dr).forEach((el) => el.onclick = () => { board.open = el.dataset.tid; renderBoard(); });
  $$("[data-dtab]", dr).forEach((b) => b.onclick = (e) => { e.preventDefault(); board.dtab = b.dataset.dtab; dr._html = null; renderDrawer(state.project); $(".wk-dbody", dr).scrollTop = 0; });
  $$(".wk-req[data-req]", dr).forEach((el) => el.onclick = () => window.openReq?.(el.dataset.req));
  $$("[data-story-open]", dr).forEach((a) => a.onclick = (e) => { e.preventDefault(); window.openReq?.(a.dataset.storyOpen); });
  on("[data-edit]", () => { board.editing = board.editing === t.id ? "" : t.id; board.dtab = "overview"; renderDrawer(state.project); $("#tk-edit [name=title]", dr)?.focus(); });
  on("[data-edit-cancel]", () => { board.editing = ""; renderDrawer(state.project); });
  const form = $("#tk-edit", dr);
  if (form) form.onsubmit = (e) => {
    e.preventDefault();
    const f = new FormData(form);
    send(base, { title: f.get("title"), type: f.get("type"), description: f.get("description"), story: f.get("story") || null,
      acceptance: String(f.get("acceptance")).split("\n").map((s) => s.trim()).filter(Boolean) }, "PATCH", () => { board.editing = ""; });
  };
  on("#tk-sub-add", () => {
    const title = $("#tk-sub-title", dr).value.trim(); if (!title) return;
    send(`/api/projects/${state.pid}/tickets`, { title, type: $("#tk-sub-type", dr).value, parent: t.id });
    $("#tk-sub-title", dr).value = "";
  });
  on("#tk-link-add", () => {
    const to = $("#tk-link-to", dr).value.trim().toUpperCase(); if (!to) return;
    send(`${base}/links`, { type: $("#tk-link-type", dr).value, ticket: to });
  });
  $$("[data-unlink]", dr).forEach((b) => b.onclick = () => {
    const [type, ticket] = b.dataset.unlink.split("|"); send(`${base}/links/remove`, { type, ticket });
  });
  on("#tk-parent-set", () => send(`${base}/parent`, { parent: $("#tk-parent", dr).value.trim().toUpperCase() }, "PUT"));
  on("#tk-deps-set", () => send(`${base}/depends`, { depends_on: $("#tk-deps", dr).value.split(/[\s,]+/).map((x) => x.trim().toUpperCase()).filter(Boolean) }, "PUT"));
  on("#tk-prio-set", () => send(`${base}/priority`, { priority: $("#tk-prio", dr).value }, "PUT"));
  on("[data-copy]", () => copyText(t.id, `${t.id} copied`));
  const give = $(".wk-give > summary", dr);
  if (give?.getAttribute("aria-disabled")) give.onclick = (e) => { e.preventDefault(); toast(give.title); };
  on("#tk-give", () => send(`${base}/work`, { note: $("#tk-give-note", dr).value.trim() }, "POST", () => toast(`${t.id}: worker started`)));
  on("#tk-comment-add", () => {
    const text = $("#tk-comment", dr).value.trim(); if (!text) return;
    $("#tk-comment", dr).value = "";
    send(`${base}/comments`, { text });
  });
}

document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && board.open && !e.target.closest?.("input, textarea, select")) { board.open = ""; board.editing = ""; renderBoard(); }
});
$$("#board-filter [data-filter]").forEach((b) => b.onclick = () => { board.filter = b.dataset.filter; renderBoard(); });
$$("#board-views [data-view]").forEach((b) => b.onclick = () => { setView(b.dataset.view); renderBoard(); });
$("#board-search").oninput = (e) => { board.q = e.target.value; renderBoard(); };
$("#board-new").onclick = guard(async () => {
  const title = prompt("Title of the new ticket"); if (!title?.trim()) return;
  state.project = await api(`/api/projects/${state.pid}/tickets`, { method: "POST", body: { title, feature: board.view === "board" ? board.feature : "" } });
  board.open = state.project.tickets.at(-1)?.id || ""; board.editing = board.open;  // straight into the details
  renderBoard();
});
function openTicket(feature, id) { board.open = id; showFeature(feature); }
window.openTicket = openTicket;
window.renderBoard = renderBoard;
window.showFeature = showFeature;
