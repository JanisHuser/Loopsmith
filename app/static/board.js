// Board tab: the sprint's tickets along the task lifecycle
// BACKLOG -> READY -> ASSIGNED -> IN_PROGRESS -> REVIEW -> QA -> DONE (+ REWORK, BLOCKED, FAILED, CANCELLED).
// Uses helpers from app.js ($, esc, state).

const board = { sprint: "", picked: false, pid: "" };
const COLUMNS = [[["backlog", "ready"], "Backlog · Ready"], [["assigned", "in_progress"], "In progress"],
  [["review", "qa"], "Review · QA"], [["rework", "blocked", "failed", "cancelled"], "Rework · Blocked · Failed"],
  [["done"], "Done"]];
const TERMINAL = ["done", "failed", "cancelled"];

function defaultSprint(p) {
  const sp = p.plan?.sprints || [];
  const withTickets = (id) => (p.tickets || []).some((t) => t.sprint === id);
  return (sp.find((s) => s.status === "active") || [...sp].reverse().find((s) => withTickets(s.id)) || sp[0] || {}).id || "";
}

function renderBoard(countOnly = false) {
  const p = state.project; if (!p) return;
  const tickets = p.tickets || [];
  const open = tickets.filter((t) => !TERMINAL.includes(t.status)).length;
  $("#board-count").hidden = !open; $("#board-count").textContent = open;
  if (countOnly) return;
  if (board.pid !== p.id) Object.assign(board, { sprint: "", picked: false, pid: p.id });
  const sprints = p.plan?.sprints || [];
  if (!sprints.length) {
    $("#board-sprint").innerHTML = ""; $("#board-goal").textContent = "";
    $("#board").innerHTML = `<p class="muted">No sprints. Tickets are used in the sprint build mode (Settings → Loop → Build mode) for new plans.</p>`;
    return;
  }
  if (!board.picked || !sprints.some((s) => s.id === board.sprint)) board.sprint = defaultSprint(p);
  $("#board-sprint").innerHTML = sprints.map((s) => {
    const n = tickets.filter((t) => t.sprint === s.id).length;
    return `<option value="${esc(s.id)}" ${s.id === board.sprint ? "selected" : ""}>${esc(s.id)} · ${esc(s.goal)} (${n})</option>`;
  }).join("");
  const sp = sprints.find((s) => s.id === board.sprint) || {};
  $("#board-goal").textContent = `${sp.status || ""}${sp.requirements?.length ? ` · ${sp.requirements.join(", ")}` : ""}${sp.rounds ? ` · ${sp.rounds} verification round(s)` : ""}`;
  const mine = tickets.filter((t) => t.sprint === board.sprint);
  if (!mine.length) { $("#board").innerHTML = `<p class="muted">No tickets yet: the Scrum Master plans this sprint when it starts.</p>`; return; }
  const openIds = new Set([...document.querySelectorAll("#board details[open]")].map((d) => d.dataset.id));
  $("#board").innerHTML = COLUMNS.map(([sts, label]) => {
    const cards = mine.filter((t) => sts.includes(t.status));
    return `<div class="bcol"><div class="bcol-head">${label} <span class="muted">${cards.length}</span></div>${cards.map((t) => ticketCard(t, openIds)).join("")}</div>`;
  }).join("");
}

function ticketCard(t, openIds) {
  const last = t.history[t.history.length - 1] || {};
  return `<details class="ticket ${esc(t.type)}" data-id="${esc(t.id)}" ${openIds.has(t.id) ? "open" : ""}>
    <summary><div class="tk-top"><span class="mono small">${esc(t.id)}</span><span><span class="tk-st ${esc(t.status)}">${esc(t.status.replace("_", " "))}</span> <span class="tk-type ${esc(t.type)}">${esc(t.type)}</span></span></div>
      <div class="tk-title">${esc(t.title)}</div>
      <div class="small muted">${t.requirements.length ? esc(t.requirements.join(", ")) : ""}${t.depends_on.length ? ` · after ${esc(t.depends_on.join(", "))}` : ""}${t.assignee ? ` · ${esc(t.assignee)}` : ""}</div></summary>
    ${t.description ? `<pre class="tk-desc">${esc(t.description)}</pre>` : ""}
    ${t.report?.summary ? `<div class="small"><b>Worker report</b><pre class="tk-desc">${esc(t.report.summary)}</pre></div>` : ""}
    ${t.acceptance.length ? `<div class="small"><b>Done when</b><ul>${t.acceptance.map((a) => `<li>${esc(a)}</li>`).join("")}</ul></div>` : ""}
    <ol class="tk-hist small muted">${t.history.map((h) => `<li>${new Date(h.t * 1000).toLocaleTimeString()} · ${esc(h.status)} · ${esc(h.by)}${h.note ? `: ${esc(h.note)}` : ""}</li>`).join("")}</ol>
    <div class="small muted">last: ${esc(last.status || "")} by ${esc(last.by || "")}</div>
  </details>`;
}

$("#board-sprint").onchange = (e) => { board.sprint = e.target.value; board.picked = true; renderBoard(); };
window.renderBoard = renderBoard;
