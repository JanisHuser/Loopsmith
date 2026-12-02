// Board tab: the scrum board of one sprint. Columns follow the task lifecycle
//   BACKLOG -> READY -> ASSIGNED -> IN_PROGRESS -> REVIEW -> QA -> DONE (+ BLOCKED, REWORK, FAILED, CANCELLED);
// rows are swimlanes per user story plus a technical lane. A card opens a drawer with the full ticket.
// Uses helpers from app.js ($, $$, esc, state) and overview.js (clarificationsHtml, bindClarifications).

const board = { sprint: "", picked: false, pid: "", open: "" };
const COLUMNS = [[["backlog", "ready"], "Backlog · Ready"], [["assigned", "in_progress"], "In progress"],
  [["review", "qa"], "Review · QA"], [["blocked", "rework", "failed", "cancelled"], "Blocked · Rework"], [["done"], "Done"]];
const TERMINAL = ["done", "failed", "cancelled"];

function defaultSprint(p) {
  const sp = p.plan?.sprints || [];
  const withTickets = (id) => (p.tickets || []).some((t) => t.sprint === id);
  return (sp.find((s) => s.status === "active") || [...sp].reverse().find((s) => withTickets(s.id)) || sp[0] || {}).id || "";
}

function showSprint(id) { board.sprint = id; board.picked = true; window.switchTab?.("board"); renderBoard(); }

function renderBoard(countOnly = false) {
  const p = state.project; if (!p) return;
  const tickets = p.tickets || [];
  const open = tickets.filter((t) => !TERMINAL.includes(t.status)).length;
  $("#board-count").hidden = !open; $("#board-count").textContent = open;
  if (countOnly) return;
  if (board.pid !== p.id) Object.assign(board, { sprint: "", picked: false, pid: p.id, open: "" });
  const sprints = p.plan?.sprints || [];
  $("#board-questions").innerHTML = window.clarificationsHtml?.(p) || "";
  window.bindClarifications?.("#board-questions");
  if (!sprints.length) {
    $("#board-sprints").innerHTML = ""; $("#board-head").innerHTML = "";
    $("#board").innerHTML = `<p class="muted">No sprints. The board is used by the sprint build mode (Settings → Loop → Build mode) for new plans.</p>`;
    return;
  }
  if (!board.picked || !sprints.some((s) => s.id === board.sprint)) board.sprint = defaultSprint(p);
  renderSprintChips(p, sprints, tickets);
  const sp = sprints.find((s) => s.id === board.sprint);
  const mine = tickets.filter((t) => t.sprint === sp.id);
  renderSprintHead(p, sp, mine);
  if (!mine.length) {
    $("#board").innerHTML = `<p class="muted">No tickets yet: the Scrum Master plans this sprint when it starts.</p>`;
  } else {
    renderLanes(p, sp, mine);
  }
  renderDrawer(p);
}

function renderSprintChips(p, sprints, tickets) {
  $("#board-sprints").innerHTML = sprints.slice().reverse().map((s) => {  // newest first
    const mine = tickets.filter((t) => t.sprint === s.id), done = mine.filter((t) => t.status === "done").length;
    const icon = { done: "✓", carried: "!", active: "▶", todo: "" }[s.status] || "";
    return `<button class="schip ${esc(s.status)} ${s.id === board.sprint ? "cur" : ""}" data-sprint="${esc(s.id)}" title="${esc(s.goal)}">
      <b>${icon} ${esc(s.id)}</b><span>${esc(s.goal.slice(0, 28))}</span><span>${mine.length ? `${done}/${mine.length} done` : "not planned"}</span>
      <i style="width:${mine.length ? Math.round(done / mine.length * 100) : 0}%"></i></button>`;
  }).join("");
  $$("#board-sprints [data-sprint]").forEach((b) => b.onclick = () => showSprint(b.dataset.sprint));
}

function renderSprintHead(p, sp, mine) {
  const done = mine.filter((t) => t.status === "done").length;
  const bugs = mine.filter((t) => t.type === "bug");
  const openBugs = bugs.filter((t) => !TERMINAL.includes(t.status)).length;
  const pct = mine.length ? Math.round(done / mine.length * 100) : 0;
  const st = { done: "done", carried: "finished with open stories", active: "in progress", todo: "planned" }[sp.status] || sp.status;
  $("#board-head").innerHTML = `<div class="bh-top"><h3><span class="mono">${esc(sp.id)}</span> ${esc(sp.goal)}</h3>
      <span class="badge ${sp.status === "done" ? "pass" : sp.status === "carried" ? "fail" : sp.status === "active" ? "building" : ""}">${esc(st)}</span></div>
    <div class="progress"><div style="width:${pct}%"></div></div>
    <div class="small muted">${done}/${mine.length} tickets done · ${bugs.length} bug(s), ${openBugs} open · ${sp.rounds || 0} QA round(s)
      ${sp.carried?.length ? ` · <span style="color:var(--bad)">not finished: ${esc(sp.carried.join(", "))}</span>` : ""}</div>`;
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
  $("#board").innerHTML = `<div class="sboard">${head}${body}</div>`;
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
  const rep = t.report || {};
  const list = (title, xs) => xs?.length ? `<h4>${title}</h4><ul>${xs.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : "";
  dr.innerHTML = `<div class="row gap"><span class="mono">${esc(t.id)}</span><span class="tk-type ${esc(t.type)}">${esc(t.type)}</span>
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
      <b>${esc(h.status.replace("_", " "))}</b> · ${esc(h.by)}${h.note ? `: ${esc(h.note)}` : ""}</li>`).join("")}</ol>`;
  $("[data-close]", dr).onclick = () => { board.open = ""; renderBoard(); };
  $$("#board .tcard").forEach((c) => c.classList.toggle("sel", c.dataset.tid === board.open));
}

document.addEventListener("keydown", (e) => { if (e.key === "Escape" && board.open) { board.open = ""; renderBoard(); } });
function openTicket(sprint, id) { board.open = id; showSprint(sprint); }
window.openTicket = openTicket;
window.renderBoard = renderBoard;
window.showSprint = showSprint;
