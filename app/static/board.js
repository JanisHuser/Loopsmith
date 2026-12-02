// Board tab, two views:
//   Backlog       the active sprint, the upcoming sprints, the unplanned backlog and the completed sprints as
//                 sections; user stories as rows with their tickets underneath.
//   Sprint board  one sprint across the task lifecycle columns
//                 BACKLOG -> READY -> ASSIGNED -> IN_PROGRESS -> REVIEW -> QA -> DONE (+ BLOCKED, REWORK, FAILED,
//                 CANCELLED), swimlanes per user story plus a technical lane.
// A ticket opens a drawer with the full ticket.
// Uses helpers from app.js ($, $$, esc, state) and overview.js (clarificationsHtml, bindClarifications).

const board = { sprint: "", picked: false, pid: "", open: "", view: (() => { try { return localStorage.getItem("board-view") || "board"; } catch (e) { return "board"; } })(), shut: new Set() };
const COLUMNS = [[["backlog", "ready"], "Backlog · Ready"], [["assigned", "in_progress"], "In progress"],
  [["review", "qa"], "Review · QA"], [["blocked", "rework", "failed", "cancelled"], "Blocked · Rework"], [["done"], "Done"]];
const TERMINAL = ["done", "failed", "cancelled"];

function defaultSprint(p) {
  const sp = p.plan?.sprints || [];
  const withTickets = (id) => (p.tickets || []).some((t) => t.sprint === id);
  return (sp.find((s) => s.status === "active") || [...sp].reverse().find((s) => withTickets(s.id)) || sp[0] || {}).id || "";
}

function showSprint(id) { board.sprint = id; board.picked = true; setView("board"); window.switchTab?.("board"); renderBoard(); }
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
  if (board.pid !== p.id) Object.assign(board, { sprint: "", picked: false, pid: p.id, open: "" });
  const sprints = p.plan?.sprints || [];
  setHtml($("#board-questions"), window.clarificationsHtml?.(p) || "");
  window.bindClarifications?.("#board-questions");
  if (!sprints.length) {
    setHtml($("#board-bar"), ""); setHtml($("#board-head"), "");
    setHtml($("#board"), `<p class="muted">No sprints. The board is used by the sprint build mode (Settings → Loop → Build mode) for new plans.</p>`);
    return;
  }
  if (!board.picked || !sprints.some((s) => s.id === board.sprint)) board.sprint = defaultSprint(p);
  renderBar(sprints);
  if (board.view === "backlog") {
    setHtml($("#board-head"), "");
    renderBacklog(p, sprints, tickets);
    renderDrawer(p);
    return;
  }
  const sp = sprints.find((s) => s.id === board.sprint);
  const mine = tickets.filter((t) => t.sprint === sp.id);
  renderSprintHead(p, sp, mine);
  if (!mine.length) {
    setHtml($("#board"), `<p class="muted">No tickets yet: the Scrum Master plans this sprint when it starts.</p>`);
  } else {
    renderLanes(p, sp, mine);
  }
  renderDrawer(p);
}

function renderBar(sprints) {
  const label = (x) => `${x.id} · ${x.goal.slice(0, 50)}${x.status === "active" ? " (active)" : x.status === "done" ? " ✓" : ""}`;
  setHtml($("#board-bar"), `<div class="seg"><button data-view="board" class="${board.view === "board" ? "on" : ""}">Sprint board</button>
      <button data-view="backlog" class="${board.view === "backlog" ? "on" : ""}">Backlog</button></div>
    ${board.view === "board" ? `<select id="board-sprint-pick">${sprints.map((x) => `<option value="${esc(x.id)}" ${x.id === board.sprint ? "selected" : ""}>${esc(label(x))}</option>`).join("")}</select>` : ""}`);
  $$("#board-bar [data-view]").forEach((b) => b.onclick = () => { setView(b.dataset.view); renderBoard(); });
  const pick = $("#board-sprint-pick");
  if (pick) pick.onchange = () => { board.sprint = pick.value; board.picked = true; renderBoard(); };
}

// ---- backlog view
const SPRINT_STATE = { active: ["building", "active"], todo: ["", "upcoming"], done: ["pass", "done"], carried: ["fail", "finished with open stories"] };

function storyState(p, st) {
  const rs = p.requirements.filter((r) => st.requirements.includes(r.id));
  if (rs.length && rs.every((r) => r.result?.passed)) return ["pass", "done"];
  if (rs.some((r) => r.result && !r.result.passed)) return ["fail", "failing"];
  return (p.tickets || []).some((t) => t.story === st.id || t.requirements.some((r) => st.requirements.includes(r)))
    ? ["building", "in progress"] : ["", "to do"];
}

function ticketRow(t) {
  return `<div class="bl-ticket ${t.id === board.open ? "sel" : ""}" data-tid="${esc(t.id)}" tabindex="0" role="button">
    <span class="tk-type ${esc(t.type)}">${esc(t.type)}</span><span class="mono small">${esc(t.id)}</span>
    <span class="grow">${esc(t.title)}</span><span class="tk-st ${esc(t.status)}">${esc(t.status.replace("_", " "))}</span></div>`;
}

function storyRow(p, st, tickets) {
  const [cls, label] = storyState(p, st);
  const mine = tickets.filter((t) => t.story === st.id || (!t.story && t.requirements.some((r) => st.requirements.includes(r))));
  return `<div class="bl-story"><div class="bl-row" data-story="${esc(st.id)}" tabindex="0" role="button">
      <span class="mono">${esc(st.id)}</span><b class="grow">${esc(st.title)}</b>
      ${st.ready === false ? `<span class="badge fail" title="${esc((st.missing || []).join(", "))}">needs clarification</span>` : ""}
      <span class="muted small">${esc(st.priority || "must")}</span>
      <span class="pts" title="story points">${st.complexity || "–"}</span>
      <span class="badge ${cls}">${label}</span></div>
    ${mine.length ? `<div class="bl-tickets">${mine.map(ticketRow).join("")}</div>` : ""}</div>`;
}

function sprintSection(p, x, tickets) {
  const sts = (p.stories || []).filter((st) => (x.stories || []).includes(st.id));
  const mine = tickets.filter((t) => t.sprint === x.id);
  const done = mine.filter((t) => t.status === "done").length;
  const pts = sts.reduce((a, st) => a + (st.complexity || 0), 0);
  const [cls, label] = SPRINT_STATE[x.status] || SPRINT_STATE.todo;
  const shut = board.shut.has(x.id) || (x.status === "done" && !board.shut.has(`open:${x.id}`));
  // Without stories (older plans, the architecture sprint) the sprint's own tickets / requirements are the rows.
  const loose = mine.filter((t) => !sts.some((st) => t.story === st.id || (!t.story && t.requirements.some((r) => st.requirements.includes(r)))));
  const body = sts.map((st) => storyRow(p, st, mine)).join("")
    + (loose.length ? `<div class="bl-story"><div class="bl-row muted small">${sts.length ? "Technical" : "Tickets"}</div><div class="bl-tickets">${loose.map(ticketRow).join("")}</div></div>` : "")
    || `<p class="muted small">${x.requirements.length ? `Requirements: ${esc(x.requirements.join(", "))} · tickets are planned when the sprint starts.` : "Planned when the sprint starts."}</p>`;
  return `<section class="bl-sprint ${esc(x.status)}">
    <div class="bl-head" data-toggle="${esc(x.id)}"><span class="caret">${shut ? "▸" : "▾"}</span>
      <b class="mono">${esc(x.id)}</b><span class="grow">${esc(x.goal)}</span>
      <span class="muted small">${sts.length} stories · ${pts} pts · ${mine.length ? `${done}/${mine.length} tickets` : "not planned"}</span>
      <span class="badge ${cls}">${label}</span>
      ${x.status === "carried" || x.status === "done" ? `<button class="ghost small" data-reopen="${esc(x.id)}" title="Make it the active sprint again: verify and fix it before the next sprint">Reopen</button>` : ""}
      <button class="ghost small" data-board="${esc(x.id)}">Board →</button></div>
    ${mine.length ? `<div class="progress"><div style="width:${Math.round(done / mine.length * 100)}%"></div></div>` : ""}
    ${shut ? "" : `<div class="bl-body">${body}</div>`}</section>`;
}

function renderBacklog(p, sprints, tickets) {
  const planned = new Set(sprints.flatMap((x) => x.stories || []));
  const inSprint = new Set(sprints.flatMap((x) => x.requirements));
  const backlogStories = (p.stories || []).filter((st) => !planned.has(st.id));
  const backlogReqs = p.requirements.filter((r) => !inSprint.has(r.id) && !(r.stories || []).length);
  const active = sprints.filter((x) => x.status === "active");
  const upcoming = sprints.filter((x) => x.status === "todo");
  const finished = sprints.filter((x) => x.status === "done" || x.status === "carried").reverse();  // newest first
  const backlog = `<section class="bl-sprint backlog"><div class="bl-head"><span class="caret"></span><b>Backlog</b>
      <span class="grow muted small">not planned into a sprint yet; the next run puts new stories into a sprint of their own</span>
      <span class="muted small">${backlogStories.length} stories${backlogReqs.length ? ` · ${backlogReqs.length} requirements` : ""}</span></div>
    <div class="bl-body">${backlogStories.map((st) => storyRow(p, st, [])).join("")
      + backlogReqs.map((r) => `<div class="bl-story"><div class="bl-row" data-req="${esc(r.id)}" tabindex="0" role="button"><span class="mono">${esc(r.id)}</span><span class="grow">${esc(r.title)}</span><span class="muted small">requirement</span></div></div>`).join("")
      || `<p class="muted small">Empty: every story is planned.</p>`}</div></section>`;
  const head = (t) => `<h4 class="bl-group">${t}</h4>`;
  setHtml($("#board"), `<div class="backlog">
    ${active.length ? head("Active sprint") + active.map((x) => sprintSection(p, x, tickets)).join("") : ""}
    ${upcoming.length ? head("Upcoming sprints") + upcoming.map((x) => sprintSection(p, x, tickets)).join("") : ""}
    ${head("Product backlog")}${backlog}
    ${finished.length ? head("Completed sprints") + finished.map((x) => sprintSection(p, x, tickets)).join("") : ""}</div>`);
  $$("#board [data-toggle]").forEach((h) => h.onclick = (e) => {
    if (e.target.closest("[data-board], [data-reopen]")) return;
    const id = h.dataset.toggle, x = sprints.find((y) => y.id === id);
    const shut = board.shut.has(id) || (x.status === "done" && !board.shut.has(`open:${id}`));
    if (x.status === "done") { if (shut) board.shut.add(`open:${id}`); else board.shut.delete(`open:${id}`); }
    else if (shut) board.shut.delete(id); else board.shut.add(id);
    renderBoard();
  });
  $$("#board [data-board]").forEach((b) => b.onclick = () => showSprint(b.dataset.board));
  $$("#board [data-reopen]").forEach((b) => b.onclick = guard(async () => {
    const sid = b.dataset.reopen;
    if (!confirm(`Reopen sprint ${sid}? It becomes the active sprint again; continue the loop to verify and fix it.`)) return;
    state.project = await api(`/api/projects/${state.pid}/sprints/${sid}/reopen`, { method: "POST" });
    toast(`Sprint ${sid} reopened: continue the loop`); renderBoard();
  }));
  $$("#board [data-tid]").forEach((el) => el.onclick = () => { board.open = el.dataset.tid; renderDrawer(state.project); });
  $$("#board [data-story]").forEach((el) => el.onclick = () => window.openReq?.(el.dataset.story));
  $$("#board [data-req]").forEach((el) => el.onclick = () => window.openReq?.(el.dataset.req));
}

function renderSprintHead(p, sp, mine) {
  const done = mine.filter((t) => t.status === "done").length;
  const bugs = mine.filter((t) => t.type === "bug");
  const openBugs = bugs.filter((t) => !TERMINAL.includes(t.status)).length;
  const pct = mine.length ? Math.round(done / mine.length * 100) : 0;
  const st = { done: "done", carried: "finished with open stories", active: "in progress", todo: "planned" }[sp.status] || sp.status;
  setHtml($("#board-head"), `<div class="bh-top"><h3><span class="mono">${esc(sp.id)}</span> ${esc(sp.goal)}</h3>
      <span class="badge ${sp.status === "done" ? "pass" : sp.status === "carried" ? "fail" : sp.status === "active" ? "building" : ""}">${esc(st)}</span></div>
    <div class="progress"><div style="width:${pct}%"></div></div>
    <div class="small muted">${done}/${mine.length} tickets done · ${bugs.length} bug(s), ${openBugs} open · ${sp.rounds || 0} QA round(s)
      ${sp.carried?.length ? ` · <span style="color:var(--bad)">not finished: ${esc(sp.carried.join(", "))}</span>` : ""}</div>`);
}

// A lane is a user story (or, for sprints planned without stories, a requirement); "" is the technical lane.
function laneTitle(p, id) {
  if (!id) return { title: "Technical", sub: "architecture, setup and tasks without a story", st: "" };
  const st = (p.stories || []).find((x) => x.id === id);
  if (st) {
    const rs = p.requirements.filter((r) => st.requirements.includes(r.id));
    const out = rs.length && rs.every((r) => r.result?.passed) ? "PASS" : rs.some((r) => r.result && !r.result.passed) ? "FAIL" : "";
    return { title: `${id} ${st.title}`, sub: `${st.requirements.join(", ")}${st.story?.as_a ? ` · As a ${st.story.as_a}, I want ${st.story.i_want}` : ""}`, st: out };
  }
  const r = p.requirements.find((x) => x.id === id);
  const out = r?.result ? (r.result.outcome || (r.result.passed ? "PASS" : "FAIL")) : "";
  return { title: `${id} ${r ? r.title : ""}`, sub: "", st: out };
}

function renderLanes(p, sp, mine) {
  const sts = (p.stories || []).filter((x) => (sp.stories || []).includes(x.id));
  let lanes, laneOf;
  if (sts.length) {  // swimlanes per user story: by the ticket's story, else by its requirements
    lanes = sts.map((x) => x.id);
    laneOf = (t) => (lanes.includes(t.story) ? t.story : sts.find((x) => t.requirements.some((r) => x.requirements.includes(r)))?.id) || "";
  } else {
    lanes = [...sp.requirements];
    mine.forEach((t) => t.requirements.forEach((r) => { if (!lanes.includes(r)) lanes.push(r); }));
    laneOf = (t) => t.requirements.find((r) => lanes.includes(r)) || "";
  }
  const rows = [...lanes, ""].filter((id) => mine.some((t) => laneOf(t) === id) || (id && lanes.includes(id)));
  const head = `<div class="sb-corner"></div>` + COLUMNS.map(([sts, label]) =>
    `<div class="sb-colhead">${label} <span class="muted">${mine.filter((t) => sts.includes(t.status)).length}</span></div>`).join("");
  const body = rows.map((rid) => {
    const lt = laneTitle(p, rid);
    const cells = COLUMNS.map(([sts]) => `<div class="sb-cell">${mine.filter((t) => laneOf(t) === rid && sts.includes(t.status))
      .map(card).join("")}</div>`).join("");
    return `<div class="sb-lane"><b>${esc(lt.title)}</b>${lt.st ? `<span class="badge ${lt.st === "PASS" ? "pass" : lt.st === "FAIL" ? "fail" : ""}">${esc(lt.st.replace("_", " "))}</span>` : ""}
      <small>${esc(lt.sub)}</small></div>${cells}`;
  }).join("");
  setHtml($("#board"), `<div class="sboard">${head}${body}</div>`);
  $$("#board [data-tid]").forEach((el) => el.onclick = () => { board.open = el.dataset.tid; renderDrawer(state.project); });
}

function card(t) {
  return `<div class="tcard ${esc(t.type)} ${t.id === board.open ? "sel" : ""}" data-tid="${esc(t.id)}" tabindex="0" role="button">
    <div class="tk-top"><span class="mono small">${esc(t.id)}</span><span class="tk-st ${esc(t.status)}">${esc(t.status.replace("_", " "))}</span></div>
    <div class="tk-title">${esc(t.title)}</div>
    <div class="small muted"><span class="tk-type ${esc(t.type)}">${esc(t.type)}</span>${t.assignee ? ` ${esc(t.assignee)}` : ""}${t.waiting_on ? ` · waits for ${esc(t.waiting_on)}` : ""}</div></div>`;
}

function renderDrawer(p) {
  const t = (p.tickets || []).find((x) => x.id === board.open);
  const dr = $("#ticket-drawer");
  if (!t) { dr.hidden = true; return; }
  dr.hidden = false;
  const other = dr.dataset.tid !== t.id;  // another ticket starts at the top; the same one keeps its scroll
  dr.dataset.tid = t.id;
  if (other) { dr._html = null; dr.scrollTop = 0; }
  const rep = t.report || {};
  const list = (title, xs) => xs?.length ? `<h4>${title}</h4><ul>${xs.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : "";
  setHtml(dr, `<div class="row gap"><span class="mono">${esc(t.id)}</span><span class="tk-type ${esc(t.type)}">${esc(t.type)}</span>
      <span class="tk-st ${esc(t.status)}">${esc(t.status.replace("_", " "))}</span><span class="spacer"></span><button class="ghost" data-close>✕</button></div>
    <h3>${esc(t.title)}</h3>
    <div class="small muted">${esc(t.sprint)}${t.requirements.length ? ` · ${esc(t.requirements.join(", "))}` : ""}${t.depends_on.length ? ` · after ${esc(t.depends_on.join(", "))}` : ""}
      · created by ${esc(t.created_by)}${t.assignee ? ` · ${esc(t.assignee)}` : ""}${t.attempts ? ` · ${t.attempts} attempt(s)` : ""}</div>
    ${t.description ? `<h4>Description</h4><pre class="tk-desc">${esc(t.description)}</pre>` : ""}
    ${list("Done when", t.acceptance)}
    ${rep.summary ? `<h4>Worker report</h4><pre class="tk-desc">${esc(rep.summary)}</pre>` : ""}
    ${list("Files changed", rep.files_changed)}${list("Tests run", rep.tests_run)}
    ${rep.test_results ? `<h4>Test results</h4><p class="small">${esc(rep.test_results)}</p>` : ""}
    ${list("Known limitations", rep.known_limitations)}${list("Open issues", rep.open_issues)}
    <h4>History</h4><ol class="tk-hist small">${t.history.map((h) => `<li><span class="muted">${new Date(h.t * 1000).toLocaleTimeString()}</span>
      <b>${esc(h.status.replace("_", " "))}</b> · ${esc(h.by)}${h.note ? `: ${esc(h.note)}` : ""}</li>`).join("")}</ol>`);
  $("[data-close]", dr).onclick = () => { board.open = ""; renderBoard(); };
  $$("#board [data-tid]").forEach((c) => c.classList.toggle("sel", c.dataset.tid === board.open));
}

document.addEventListener("keydown", (e) => { if (e.key === "Escape" && board.open) { board.open = ""; renderBoard(); } });
function openTicket(sprint, id) { board.open = id; showSprint(sprint); }
window.openTicket = openTicket;
window.renderBoard = renderBoard;
window.showSprint = showSprint;
