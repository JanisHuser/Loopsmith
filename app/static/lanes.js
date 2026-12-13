// The lane map on the Lanes tab: every feature is a lane that runs left to right from its acceptance tests over its
// tickets to the merge. The chip shows the agent that works on it right now; the box in the middle holds its tickets
// (waiting, in Build, at the Gate, in Review, done). Requirements no feature covers stand in a row underneath.
// laneStage() is the one place that says where a feature stands: the Requirements, Code and Sandboxes tabs use it too.
// Uses helpers from app.js ($, $$, esc, setHtml, reqState, workingReq), agents.js and board.js (lanesOf, laneWhy, unmetOf).

// The stages of a lane in the order the loop runs them (app/loop/features.py): [label, the agent that owns it].
const LANE_STAGES = [["Tests", "qa"], ["Plan", "scrum"], ["Tickets", ""], ["Gates", "verifier"], ["Review", "qa"], ["Merge", "merge"]];
const LANE_WORK = { build: ["Build", "builder"], gate: ["Gate", "verifier"], review: ["Review", "reviewer"] };
const GATE_STEPS = ["setup", "environment", "prod_check", "unit_tests", "acceptance_tests", "static_analysis", "run_app"];
const AT = { tests: 0, plan: 1, tickets: 2, gates: 3, review: 4, merge: 5, end: 6 };

// Which of Build, Gate and Review a ticket is in: QA first runs the checks (Gate), then judges the work (Review).
function ticketCol(t, lane) {
  if (t.status === "review") return "gate";
  if (t.status !== "qa") return "build";
  return lane?.step === "review" && !/^QA: checking/.test(lane.detail || "") ? "review" : "gate";
}

// Where feature f stands: {at: index in LANE_STAGES (-1 planned, 6 over), label, agent: who works on it now or "", col}.
function laneStage(p, f) {
  if (f.status === "done") return { at: AT.end, label: "Done", agent: "" };
  if (f.status === "carried") return { at: AT.end, label: "Carried over", agent: "" };
  const w = lanesOf(p)[f.id], mine = (p.tickets || []).filter((t) => t.feature === f.id);
  const cur = mine.find((t) => ["assigned", "in_progress", "review", "qa"].includes(t.status));
  const stage = (at) => ({ at, label: LANE_STAGES[at][0], agent: w ? LANE_STAGES[at][1] : "" });
  if (!w) {
    if (f.status === "todo") return { at: -1, label: "Planned", agent: "" };
    const open = mine.some((t) => !["done", "cancelled"].includes(t.status));
    return stage(mine.length ? (open ? AT.tickets : AT.gates) : AT.tests);
  }
  if (w.step === "write_tests") return stage(AT.tests);
  if (w.step === "feature_planning") return stage(AT.plan);
  if (w.step === "merge") return stage(AT.merge);
  if (cur || ["worker", "fixer"].includes(w.step)) {
    const col = cur ? ticketCol(cur, w) : "build";
    return { at: AT.tickets, label: LANE_WORK[col][0], agent: LANE_WORK[col][1], col };
  }
  if (!mine.length) return stage(AT.tests);
  return stage(GATE_STEPS.includes(w.step) ? AT.gates : AT.review);
}
// The lane's colour square: the agent at work, or an empty one.
const laneSquare = (p, f) => { const a = laneStage(p, f).agent; return `<i class="sq ${a ? `ag-${agentKey(a)}` : f.status === "done" ? "ok" : ""}"></i>`; };
const featuresOf = (p) => p.plan?.features || [];
const lanesOfReq = (p, id) => featuresOf(p).filter((f) => f.requirements.includes(id));

// What a requirement's chip says: its state (requirements.js) in a word, or how many of its checks pass.
function reqChipState(p, r) {
  const { kind } = reqStanding(p, r), c = reqChecks(r);
  if (kind === "writing") return ["writing", "writing"];
  if (c.total) return [kind === "partial" ? "pass" : kind, `${c.ok} / ${c.total}`];
  return { running: ["running", "checking"], pass: ["pass", "verified"], partial: ["pass", "verified"], fail: ["fail", "failing"],
    locked: ["locked", r.check?.command ? "locked" : "to review"] }[kind] || ["none", "no test"];
}
function reqChip(p, r, named = false) {
  const [st, text] = reqChipState(p, r);
  return `<button class="lm-req ${st}" data-req="${esc(r.id)}" title="${esc(`${r.id} · ${r.title} · ${reqLine(r)}`)}"><b>${esc(r.id)}</b>${
    named ? `<span>${esc(r.title)}</span>` : ""}<em>${esc(text)}</em></button>`;
}

function stageCell(i, st) {
  const [name, owner] = LANE_STAGES[i], done = st.at > i, now = st.at === i, here = now && st.agent;
  const cls = `lm-stage ag-${owner} ${st.at >= i ? "in" : ""} ${done ? "out" : ""} ${i === 0 ? "first" : i === 5 ? "last" : ""}`;
  return `<div class="${cls}">${here
    ? `<span class="lm-chip ag-${agentKey(st.agent)}" role="img" aria-label="${esc(`${name}: ${agentLabel(st.agent)} works here`)}"><i class="halo"></i>${agentAvatar(st.agent, "lm")}</span>`
    : `<span class="lm-dot ${done ? "done" : now ? "open" : ""}" role="img" aria-label="${name}: ${done ? "done" : now ? "next" : "ahead"}"></span>`}</div>`;
}

const ticketPill = (t, agent) => `<button class="lm-tk ${agent ? `ag-${agent}` : ["reopened", "failed"].includes(t.status) ? "back" : "idle"}" data-ticket="${esc(t.id)}" data-feature="${esc(t.feature)}" title="${esc(t.title)}">${
  agent ? agentAvatar(agent, "xs") : ""}${esc(t.id)}${t.reopens ? `<em title="Sent back ${t.reopens} time(s)">↺${t.reopens}</em>` : ""}</button>`;

function ticketBox(p, f, st) {
  const mine = (p.tickets || []).filter((t) => t.feature === f.id), w = lanesOf(p)[f.id];
  const next = mine.filter((t) => ["backlog", "ready", "blocked"].includes(t.status));
  const back = mine.filter((t) => ["reopened", "failed"].includes(t.status)), done = mine.filter((t) => t.status === "done").length;
  const busy = mine.filter((t) => ["assigned", "in_progress", "review", "qa"].includes(t.status));
  const waits = next.filter((t) => t.status === "blocked" || unmetOf(p.tickets, t).length).length;
  const [note, tone] = st.at === AT.tests && w ? ["tests first", ""] : st.at === AT.plan ? ["being planned", ""]
    : back.length ? [`${back.length} sent back`, "bad"] : waits ? [`${waits} waiting`, "warn"] : next.length ? ["ready", ""] : ["", ""];
  const cells = { build: "", gate: "", review: "" };
  busy.forEach((t) => { const col = ticketCol(t, w); cells[col] += ticketPill(t, w ? LANE_WORK[col][1] : ""); });
  const room = busy.length ? 1 : 2;
  cells.build += back.slice(0, room).map((t) => ticketPill(t, "")).join("") + (back.length > room ? `<span class="lm-more">+${back.length - room}</span>` : "");
  const inBox = st.at === AT.tickets && st.agent;
  return `<div class="lm-box ${st.at >= AT.tickets ? "in" : ""} ${inBox ? `now ag-${agentKey(st.agent)}` : ""}">
    <div class="lm-n"><b class="${next.length ? "" : "zero"}">${next.length || "–"}</b><span class="${tone}">${note}</span></div>
    ${Object.values(cells).map((c) => `<div class="lm-cell">${c}</div>`).join("")}
    <div class="lm-n sep"><b class="${done ? "" : "zero"}">${done}</b><span>done</span></div></div>`;
}

function laneRow(p, f, reqs) {
  const st = laneStage(p, f), mine = f.requirements.map((id) => reqs[id]).filter(Boolean);
  const round = f.rounds ? ` · QA round ${f.rounds}` : "";
  return `<div class="lm-row ${st.at === AT.end ? "over" : ""}">
    <div class="lm-feat"><button class="lm-goal" data-lane="${esc(f.id)}" title="${esc([`${f.goal} · ${st.label}${round}`, st.at < AT.end && !st.agent ? laneWhy(p, f) : "", "Show its tickets"].filter(Boolean).join("\n"))}"><b>${esc(f.id)}</b><span>${esc(f.goal)}</span></button>
      <div class="lm-reqs">${mine.slice(0, 2).map((r) => reqChip(p, r)).join("")}${mine.length > 2 ? `<span class="lm-more" title="${esc(mine.slice(2).map((r) => r.id).join(", "))}">+${mine.length - 2}</span>` : ""}</div></div>
    ${stageCell(0, st)}${stageCell(1, st)}${ticketBox(p, f, st)}${stageCell(3, st)}${stageCell(4, st)}${stageCell(5, st)}</div>`;
}

const LANE_HEADS = [["Tests", "qa"], ["Plan", "scrum"], ["Up next", ""], ["Build", "builder"], ["Gate", "verifier"], ["Review", "reviewer"], ["Done", ""],
  ["Gates", "verifier"], ["Review", "qa"], ["Merge", "merge"]];
function crossRow(p, list) {
  return list.length ? `<div class="lm-cross"><div><b>Cross-cutting</b><span>Checked at every feature’s Gates</span></div><div>${
    list.map((r) => reqChip(p, r, true)).join("")}</div></div>` : "";
}
function renderLaneMap(p) {
  const fs = featuresOf(p), reqs = Object.fromEntries(p.requirements.map((r) => [r.id, r]));
  const head = `<div class="lm-head"><span class="cap">Feature</span>${LANE_HEADS.map(([n, a]) =>
    `<span class="${a ? "" : "plain"}"${a ? ` title="${esc(agentLabel(a))}"` : ""}>${a ? `<i class="sq ag-${a}"></i>` : ""}${n}</span>`).join("")}</div>`;
  const rows = fs.map((f) => laneRow(p, f, reqs)).join("")
    || `<div class="lm-empty"><strong>No lanes yet.</strong> The Architect splits the requirements into features when the loop runs; each feature becomes a lane.</div>`;
  if (!setHtml($("#lane-map"), head + rows
    + crossRow(p, p.requirements.filter((r) => !lanesOfReq(p, r.id).length && !(r.stories || []).length)))) return;
  $$("#lane-map [data-req]").forEach((b) => b.onclick = () => window.openReq(b.dataset.req));
  $$("#lane-map [data-ticket]").forEach((b) => b.onclick = () => window.openTicket?.(b.dataset.feature, b.dataset.ticket));
  $$("#lane-map [data-lane]").forEach((b) => b.onclick = () => window.showFeature?.(b.dataset.lane));
}
// From a lane chip on another tab: the Lanes tab with that lane in view.
function openLane(id) {
  switchTab("features");
  const row = $(`#lane-map [data-lane="${CSS.escape(id)}"]`);
  if (row) { row.scrollIntoView({ block: "center" }); row.focus(); }
}
Object.assign(window, { renderLaneMap, laneStage, openLane });
