// The lane map on the Lanes tab: every feature is a lane that runs left to right from its plan and acceptance
// tests over its tickets to the merge. The chip shows the agent that works on it right now; the box in the middle holds its tickets
// (waiting, in Build, at the Gate, in Review, done). Requirements no feature covers stand in a row underneath.
// laneStage() is the one place that says where a feature stands: the Requirements, Code and Sandboxes tabs use it too.
// A ticket that waits for the user (ticketNeed: its retry limit is reached, or an agent asked a question about it) is
// the map's error state: it always shows, in Build, red with a pulsing edge.
// A row opens its lane in the side bar, a ticket opens there too (lanepanel.js); the rest of the map turns grey.
// Uses helpers from app.js ($, $$, esc, setHtml, reqState, workingReq), agents.js and board.js (lanesOf, laneWhy, unmetOf).

// The stages of a lane in the order the loop runs them (app/loop/features.py): [label, the agent that owns it].
const LANE_STAGES = [["Plan", "scrum"], ["Tests", "qa"], ["Tickets", "builder"], ["Gates", "verifier"], ["Review", "qa"], ["Merge", "merge"]];
const LANE_WORK = { build: ["Build", "builder"], gate: ["Gate", "verifier"], review: ["Review", "reviewer"] };
const GATE_STEPS = ["setup", "environment", "prod_check", "unit_tests", "acceptance_tests", "static_analysis", "run_app"];
const AT = { plan: 0, tests: 1, tickets: 2, gates: 3, review: 4, merge: 5, end: 6 };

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
  // Planned, but a requirement still waits for its acceptance test: QA writes those before the first ticket is taken.
  const untested = mine.length && mine.every((t) => ["backlog", "ready", "blocked"].includes(t.status))
    && p.requirements.some((r) => f.requirements.includes(r.id) && r.verification === "automated" && !r.check);
  if (!w) {
    if (f.status === "todo") return { at: -1, label: "Planned", agent: "" };
    const open = mine.some((t) => !["done", "cancelled"].includes(t.status));
    return stage(!mine.length ? AT.plan : untested ? AT.tests : open ? AT.tickets : AT.gates);
  }
  if (w.step === "write_tests") return stage(AT.tests);
  if (w.step === "feature_planning") return stage(AT.plan);
  if (w.step === "merge") return stage(AT.merge);
  // The supervisor and a plan repair come between two attempts at a ticket, "tickets" between two tickets: the lane is
  // still building.
  if (cur || ["worker", "fixer", "supervisor", "plan_repair", "tickets"].includes(w.step)) {
    const col = cur ? ticketCol(cur, w) : "build";
    return { at: AT.tickets, label: LANE_WORK[col][0], agent: LANE_WORK[col][1], col };
  }
  if (!mine.length) return stage(AT.plan);
  if (untested) return stage(AT.tests);
  return stage(GATE_STEPS.includes(w.step) ? AT.gates : AT.review);
}
// The lane's colour square: the agent at work, or an empty one.
const laneSquare = (p, f) => { const a = laneStage(p, f).agent; return `<i class="sq ${a ? `ag-${agentKey(a)}` : f.status === "done" ? "ok" : ""}"></i>`; };
const featuresOf = (p) => p.plan?.features || [];
// Cross-cutting requirements belong to no story. The plan files them under the last feature, which checks them first;
// they are no goal of that lane, so they get a row of their own and no lane.
const isCross = (p, r) => !(r.stories || []).length && ((p.stories || []).some((s) => (s.requirements || []).length)
  || !featuresOf(p).some((f) => f.requirements.includes(r.id)));
const lanesOfReq = (p, id) => {
  const r = p.requirements.find((x) => x.id === id);
  return r && isCross(p, r) ? [] : featuresOf(p).filter((f) => f.requirements.includes(id));
};
// A lane's name: the goal up to its explanation ("Recipe Management: Core recipe CRUD" is "Recipe Management").
const laneName = (f) => f.goal.split(/:\s|\s[–—-]\s|\s\(/)[0].trim() || f.goal;
// What a ticket needs from the user, or null: {text, note, ask: the open question}. A FAILED ticket used up its retries
// or its failure budget (app/project/tickets.py): nothing happens to it until the user gives it to a worker.
function ticketNeed(p, t) {
  if (t.status === "failed") {
    const n = Math.max(1, (t.failures || []).length - (t.granted || 0) || t.reopens || t.attempts || 0);
    return { text: "Retry limit reached · waiting for you", note: `stuck after ${n} ${n === 1 ? "try" : "tries"} · needs you` };
  }
  const ask = (p.clarifications || []).find((c) => c.kind === "ticket" && c.ref === t.id && c.status === "open");
  return ask ? { text: "An agent asked you a question", note: "waits for your answer", ask } : null;
}
// Sent back by QA and waiting for the Builder.
const isBack = (t) => t.status === "reopened" || (t.reopens && ["backlog", "ready"].includes(t.status));
// The tickets of a lane by where they stand. What QA sent back goes to the backlog again and keeps its `reopens`.
function laneTickets(p, f) {
  const mine = (p.tickets || []).filter((t) => t.feature === f.id), stuck = mine.filter((t) => ticketNeed(p, t));
  const of = (...st) => mine.filter((t) => st.includes(t.status) && !stuck.includes(t));
  const open = of("backlog", "ready", "blocked", "reopened"), next = open.filter((t) => !isBack(t));
  return { mine, stuck, next, back: open.filter(isBack), done: of("done"), busy: of("assigned", "in_progress", "review", "qa"),
    waits: next.filter((t) => t.status === "blocked" || unmetOf(p.tickets, t).length).length };
}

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

// A ticket in a lane: in the look of the agent that has it (pulsing while it works), red while it waits for the Builder
// after QA sent it back, red with a pulsing edge when it waits for the user (need).
function ticketPill(t, agent, live = false, need = null) {
  const why = need ? need.text : t.reopens ? `Sent back ${t.reopens} time${t.reopens === 1 ? "" : "s"}` : "";
  const cls = need ? "stuck" : agent ? `ag-${agent}${live ? " live" : ""}` : "back";
  const mute = lv.ticket && lv.lane === t.feature && lv.ticket !== t.id ? " mute" : "";
  return `<button class="lm-tk ${cls}${mute}" data-ticket="${esc(t.id)}" data-feature="${esc(t.feature)}" title="${esc([t.title, why].filter(Boolean).join("\n"))}"${
    need ? ` aria-label="${esc(`${t.id}: ${need.text}`)}"` : ""}>${agentAvatar(agent || "builder", "xs")}${esc(t.id)}</button>`;
}

function ticketBox(p, f, st) {
  const { next, back, stuck, busy, waits, done: { length: done } } = laneTickets(p, f), w = lanesOf(p)[f.id];
  const cells = { build: "", gate: "", review: "" };
  busy.forEach((t) => { const col = ticketCol(t, w); cells[col] += ticketPill(t, LANE_WORK[col][1], !!w); });
  // What waits for the user always stands in Build; what was sent back only while nothing else does, else it waits in
  // line with the others.
  cells.build += stuck.slice(0, 1).map((t) => ticketPill(t, "", false, ticketNeed(p, t))).join("");
  const shown = cells.build ? [] : back.slice(0, 1), hidden = Math.max(0, stuck.length - 1);
  const ahead = next.length + back.length - shown.length + hidden;
  cells.build += shown.map((t) => ticketPill(t, "")).join("");
  const [note, tone] = st.at === AT.tests ? ["tests first", ""] : st.at === AT.plan && w ? ["being planned", ""]
    : hidden ? [`+${hidden} need${hidden === 1 ? "s" : ""} you`, "bad"] : back.length > shown.length ? [`${back.length - shown.length} sent back`, "bad"] : waits ? [`${waits} waiting`, "warn"] : next.length ? ["ready", ""] : ["", ""];
  const inBox = st.at === AT.tickets && st.agent;
  return `<div class="lm-box ${st.at >= AT.tickets ? "in" : ""} ${inBox ? `now ag-${agentKey(st.agent)}` : ""}">
    <div class="lm-n"><b class="${ahead ? "" : "zero"}">${ahead || "–"}</b><span class="${tone}">${note}</span></div>
    ${Object.values(cells).map((c) => `<div class="lm-cell">${c}</div>`).join("")}
    <div class="lm-n sep"><b class="${done ? "" : "zero"}">${done}</b><span>done</span></div></div>`;
}

function laneRow(p, f, reqs) {
  const st = laneStage(p, f), mine = f.requirements.map((id) => reqs[id]).filter((r) => r && !isCross(p, r));
  const round = f.rounds ? ` · QA round ${f.rounds}` : "";
  const focus = lv.lane === f.id ? "on" : lv.lane ? "mute" : "";
  return `<div class="lm-row ${focus}" data-row="${esc(f.id)}">
    <div class="lm-feat"><button class="lm-goal" data-lane="${esc(f.id)}" title="${esc([`${f.goal} · ${st.label}${round}`, st.at < AT.end && !st.agent ? laneWhy(p, f) : "", "Show its current work"].filter(Boolean).join("\n"))}"><b>${esc(f.id)}</b><span>${esc(laneName(f))}</span></button>
      <div class="lm-reqs">${mine.slice(0, 2).map((r) => reqChip(p, r)).join("")}${mine.length > 2 ? `<span class="lm-more" title="${esc(mine.slice(2).map((r) => r.id).join(", "))}">+${mine.length - 2}</span>` : ""}</div></div>
    ${stageCell(0, st)}${stageCell(1, st)}${ticketBox(p, f, st)}${stageCell(3, st)}${stageCell(4, st)}${stageCell(5, st)}</div>`;
}

const LANE_HEADS = [["Plan", "scrum"], ["Tests", "qa"], ["Up next", ""], ["Build", "builder"], ["Gate", "verifier"], ["Review", "reviewer"], ["Done", ""],
  ["Gates", "verifier"], ["Review", "qa"], ["Merge", "merge"]];
function crossRow(p, list) {
  const own = featuresOf(p).filter((f) => list.some((r) => f.requirements.includes(r.id))).map((f) => f.id);
  return list.length ? `<div class="lm-cross"><div><b>Cross-cutting</b><span>Checked at ${own.length ? `${esc(own.join(", "))}’s Gates` : "every feature’s Gates"}</span></div><div>${
    list.map((r) => reqChip(p, r, true)).join("")}</div></div>` : "";
}
function renderLaneMap(p) {
  renderLaneViews(p);
  const fs = featuresOf(p), reqs = Object.fromEntries(p.requirements.map((r) => [r.id, r]));
  const head = `<div class="lm-head"><span class="cap">Feature</span>${LANE_HEADS.map(([n, a]) =>
    `<span class="${a ? "" : "plain"}"${a ? ` title="${esc(agentLabel(a))}"` : ""}>${a ? `<i class="sq ag-${a}"></i>` : ""}${n}</span>`).join("")}</div>`;
  const rows = fs.map((f) => laneRow(p, f, reqs)).join("")
    || `<div class="lm-empty"><strong>No lanes yet.</strong> The Architect splits the requirements into features when the loop runs; each feature becomes a lane.</div>`;
  if (!setHtml($("#lane-map"), head + rows
    + crossRow(p, p.requirements.filter((r) => isCross(p, r))))) return;
  const on = (sel, fn) => $$(`#lane-map ${sel}`).forEach((b) => b.onclick = (e) => { e.stopPropagation(); fn(b.dataset); });
  on("[data-req]", (d) => window.openReq(d.req));
  on("[data-ticket]", (d) => showLane(d.feature, d.ticket));
  on("[data-lane]", (d) => showLane(d.lane));
  on("[data-row]", (d) => showLane(d.row));
}
// A lane chip on another tab leads here: on a phone to the lane's own screen (phone.js), else it opens in the side bar.
function openLane(id) {
  if (isPhone()) return showPhoneLane(id);
  switchTab("features");
  showLane(id);
  $(`#lane-map [data-lane="${CSS.escape(id)}"]`)?.scrollIntoView({ block: "center" });
}
Object.assign(window, { renderLaneMap, laneStage, openLane });
