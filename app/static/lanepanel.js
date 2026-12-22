// One lane, or one of its tickets, opened from the lane map (lanes.js):
//   the side bar    beside the map: the lane's stages, what its agent does now, what waits for the user, the current
//                   ticket with its checks, the latest activity, all its stubs and tickets; or one ticket (step,
//                   agent, checks, activity). The other lanes turn grey meanwhile.
//   the full view   instead of the map (#/p/<id>/features/<lane>): the same lane with the chosen ticket in the middle
//                   (summary or raw log of its agents) and all its tickets grouped at the side.
// Editing a ticket and giving it to a worker stay in the ticket's own panel (board.js), which opens on top.
// The phone has its own lane screen (phone.js). Uses helpers from app.js ($, $$, esc, api, guard, toast, state, dur,
// clock, setHtml), agents.js, board.js, lanes.js, phone.js (svgIcon, IC), controls.js (ORCH_STEPS, openAsk) and
// requirements.js (askAbout).

const lv = { pid: null, lane: "", ticket: "", full: false, view: "sum" };
const laneOf = (p) => featuresOf(p).find((f) => f.id === lv.lane);
const lpDocked = () => state.page === "project" && state.tab === "features" && !lv.full && !!lv.lane && !isPhone();

// ---- what a ticket says about itself
// Where it stands: {step, agent, live, tone, note}. tone: stuck (needs the user) | back | busy | wait | ready | done | "".
function ticketAt(p, t) {
  const w = lanesOf(p)[t.feature], need = ticketNeed(p, t);
  if (need) return { step: "Build", agent: "", tone: "stuck", note: need.note, need };
  if (["done", "cancelled"].includes(t.status)) return { step: "Done", agent: "", tone: "done", note: stLabel(t).toLowerCase() };
  if (["in_progress", "review", "qa"].includes(t.status)) {
    const [step, agent] = LANE_WORK[ticketCol(t, w)];
    return { step, agent, live: !!w, tone: "busy", note: w ? `${agentLabel(agent)} working` : "stopped part-way" };
  }
  if (isBack(t)) return { step: "Build", agent: "", tone: "back", note: "sent back by QA" };
  if (t.status === "blocked") return { step: "Up next", agent: "", tone: "wait", note: blockedWhy(t) || "blocked" };
  return { step: "Up next", agent: "", tone: "ready", note: "ready" };
}

// What QA checks on a ticket, in its order (app/loop/ticket_qa.py), and which step of the loop runs it.
const TK_CHECKS = [["tests", "Unit tests", ["setup", "unit_tests"]], ["accept", "Acceptance", ["acceptance_tests", "dispute"]],
  ["run", "Run", ["run_app", "prod_check"]], ["review", "Review", ["review"]]];
const findingCheck = (text) => /unit tests FAIL|\btests: FAIL/.test(text) ? "tests" : /run phase|\brun: FAIL/.test(text) ? "run"
  : /Acceptance check `|^Requirement \S+ FAILS/m.test(text) ? "accept" : "review";
// The findings of QA's last round: the last ones in the thread, posted together.
function lastRound(t) {
  const all = (t.comments || []).filter((c) => c.kind === "finding"), last = all.at(-1);
  return last ? all.filter((c) => last.t - c.t < 5) : [];
}
// Each check as [key, name, state, note]; state: pass | fail | run | wait. Only what the ticket's records prove: a
// check that failed in the last round stays failed until QA runs it again, a pass shows once QA goes on to the review.
function ticketChecks(p, t) {
  if (t.status === "done") return TK_CHECKS.map(([k, name]) => [k, name, "pass", ""]);
  const w = lanesOf(p)[t.feature], qa = t.status === "qa" && w, reviewing = qa && ticketCol(t, w) === "review";
  const failed = new Set(t.reopens || t.status === "failed" ? lastRound(t).map((c) => findingCheck(c.text)) : []);
  return TK_CHECKS.map(([k, name, steps]) => {
    if (reviewing) return k === "review" ? [k, name, "run", "now"] : [k, name, "pass", ""];
    if (qa && k !== "review" && steps.includes(w.step)) return [k, name, "run", "now"];
    if (qa) return [k, name, "wait", "in this round"];
    return failed.has(k) ? [k, name, "fail", "last round"] : [k, name, "wait", "after the build"];
  });
}
const CHECK_WORD = { pass: "PASS", fail: "FAIL", run: "RUNNING", wait: "WAITING" };
// The tests that failed last, by name (the ticket's failures keep them: tickets.failure_keys).
const failingTests = (t) => ["done", "cancelled"].includes(t.status) ? []
  : ((t.failures || []).at(-1)?.keys || []).filter((k) => k.includes("::")).map((k) => k.split("::").pop());

// ---- activity: the ticket's history and its thread as one list, newest first
const clip = (s, n = 260) => s.length > n ? `${s.slice(0, n - 1)}…` : s;
function commentItem(c) {
  if (c.kind === "finding") {
    const f = parseFinding(c.text);
    return { kind: "sent back", bad: true, text: [f.head, f.sub].filter(Boolean).join(": ") };
  }
  const text = c.text.replace(/^(Report|Checkpoint):\s*/, "").split(/\n\s*\n/)[0];
  return { kind: { report: "finished", checkpoint: "checkpoint", diagnosis: "diagnosis" }[c.kind] || "note", text };
}
function historyItemOf(h) {
  if (h.note === "created") return { kind: "created", text: "Created the ticket." };
  if (/^edited:/.test(h.note || "")) return null;
  if (h.status === "in_progress") return { kind: "started", text: h.note || "Took the ticket." };
  if (h.status === "ready" && /retr(y|ies)/.test(h.note || "")) return { kind: "retry", bad: true, text: h.note };
  const kind = { qa: "checks", done: "done", failed: "gave up", blocked: "blocked", cancelled: "cancelled" }[h.status];
  return kind ? { kind, bad: ["failed", "blocked"].includes(h.status), text: h.note || kind } : null;  // the rest follows from the thread
}
// A step's comment and its status change often carry the same time. The rows are listed in the order they happened (the
// ticket is created, its comment is written, its status changes), which the stable sort keeps for equal times.
function ticketLog(t) {
  const [created = [], ...changes] = (t.history || []).map((h) => [h, historyItemOf(h)]);
  const rows = [created, ...(t.comments || []).map((c) => [c, commentItem(c)]), ...changes];
  return rows.filter(([, it]) => it).map(([x, it]) => ({ ...it, t: x.t, by: x.by, id: t.id, text: clip(it.text) }))
    .reverse().sort((a, b) => b.t - a.t);
}
function laneLog(p, f, n) {
  const own = activity.items.filter((e) => e.target === f.id).map((e) => ({ t: e.t, by: e.agent, kind: "lane", text: e.text }));
  const work = laneTickets(p, f).mine.flatMap(ticketLog).map((e) => ({ ...e, text: `${e.id}: ${e.text}` }));
  return [...work, ...own].sort((a, b) => b.t - a.t).slice(0, n);
}
const today = (t) => new Date(t * 1000).toDateString() === new Date().toDateString();
const logTime = (t) => today(t) ? clock(t) : new Date(t * 1000).toLocaleDateString([], { month: "short", day: "numeric" });
const logHtmlOf = (items) => items.length ? `<ol class="lp-log">${items.map((e) => `<li class="ag-${agentKey(e.by) || "none"}"><time>${esc(logTime(e.t))}</time><i></i>
    <div><span>${agentNameHtml(e.by)} · <span class="${e.bad ? "bad" : ""}">${esc(e.kind)}</span></span><p>${esc(e.text)}</p></div></li>`).join("")}</ol>`
  : `<p class="lp-none">Nothing happened here yet.</p>`;

// ---- parts both views use
const lpClose = `<button class="lp-x" data-lp="close" aria-label="Close" title="Close (Esc)">${svgIcon(IC.close, 2.6)}</button>`;
const laneReqs = (p, f) => p.requirements.filter((r) => f.requirements.includes(r.id)).map((r) => reqChip(p, r)).join("");
// Counts up on its own (the ticker below), so the view is not drawn again every second.
const sinceHtml = (w) => w?.since ? `<span data-since="${w.since}">${esc(dur(Date.now() / 1000 - w.since))}</span>` : "";
const listOf = (ts) => ts.map((t) => t.id).join(", ");
function stageNote(p, f, st, i) {
  if (st.at > i) return "done";
  if (st.at !== i) return "";
  const { busy, back, stuck } = laneTickets(p, f), { all, filled } = laneStubs(p, f);
  if (i === AT.build) return [all.length ? `${filled.length} of ${all.length} stubs` : "", busy.length ? `${busy.length} in work` : "", back.length ? `${back.length} sent back` : "", stuck.length ? `${stuck.length} need${stuck.length === 1 ? "s" : ""} you` : ""].filter(Boolean).join(" · ");
  return st.agent ? `${agentLabel(st.agent)} working` : "next";
}
const stagesHtml = (p, f, st, notes) => `<ol class="lp-stages ${notes ? "wide" : ""}" aria-label="Stages">${LANE_STAGES.map(([, owner], i) => {
  const now = st.at === i, done = st.at > i, agent = now && st.agent ? agentKey(st.agent) : owner, note = notes ? stageNote(p, f, st, i) : "";
  return `<li class="ag-${agent} ${now ? `now ${st.agent ? "live" : ""}` : done ? "done" : ""}" ${now ? 'aria-current="step"' : ""}><span class="lm-dot ${done ? "done" : now ? "open" : ""}"></span>${LANE_STAGES[i][0]}${
    note ? `<small>${esc(note)}</small>` : done ? `<span class="sr">done</span>` : ""}</li>`;
}).join("")}</ol>`;

// What happens in the lane right now: its agent at work, or why nobody works on it.
function nowHtml(p, f, st, actions = "") {
  const w = lanesOf(p)[f.id], { stuck } = laneTickets(p, f);
  const [label, stepAgent] = (w && ORCH_STEPS[w.step]) || [], agent = st.agent || stepAgent;
  if (!w || !agent) {
    const why = stuck.length && st.at < AT.end ? `${listOf(stuck)} ${stuck.length === 1 ? "waits" : "wait"} for you. ${laneWhy(p, f)}` : w?.detail || laneWhy(p, f);
    return `<div class="lp-now ${stuck.length ? "bad" : "idle"}"><div><span class="cap">${st.at === AT.end ? "Ended" : w ? "Now" : "Nobody works on it"}</span><strong>${esc(why)}</strong></div>${actions}</div>`;
  }
  return `<div class="lp-now ag-${agentKey(agent)}">${agentAvatar(agent, "xl")}<div><span class="cap"><i class="lp-live"></i>Now · ${esc(agentLabel(agent))}${w.since ? ` · ${sinceHtml(w)}` : ""}</span>
      <strong>${esc(w.detail || label)}</strong><small class="mono" title="${esc([sandboxOf(p, f.id), f.branch].filter(Boolean).join("\n"))}">${esc([sandboxOf(p, f.id), f.branch].filter(Boolean).join(" · "))}</small></div>${actions}</div>`;
}

// The error state: why the ticket waits for the user, what failed last, and the way out.
function needHtml(t, need) {
  const last = lastRound(t).at(-1), f = !need.ask && last ? parseFinding(last.text) : null, fails = (t.failures || []).at(-1);
  const why = need.ask ? need.ask.question : f ? [f.head, f.sub].filter(Boolean).join(": ") : fails?.summary || blockedWhy(t) || [...(t.history || [])].reverse().find((h) => h.status === "failed")?.note || "";
  return `<div class="lp-need" role="status"><b>${esc(need.text)}</b>${why ? `<p>${esc(clip(why, 320))}</p>` : ""}
    <button class="hbtn primary small" ${need.ask ? `data-lp="answer:${esc(need.ask.id)}">Answer` : `data-lp="edit:${esc(t.id)}" title="Opens the ticket: ▶ Give to worker starts a new try, with your instructions">Give to a worker…`}</button></div>`;
}
// The stubs of a story, what needs the user first; one opens to its signature, its test, its tries and its last failure.
const STUB_TONE = { filled: "done", now: "busy", stuck: "stuck", open: "" };
function stubRow(s, k) {
  const note = { filled: s.filled_step > 1 ? `filled at try ${s.filled_step}` : "filled", now: `now: ${stubTry(s)}`, stuck: "needs you" }[k]
    || (s.state === "blocked" ? s.why || "waits for another" : !s.check ? "no test yet" : s.step ? `after ${stubTry(s)}` : "next");
  const part = (title, text) => text ? `<span class="cap">${title}</span><pre>${esc(text)}</pre>` : "";
  return `<details class="lp-stub ${STUB_TONE[k]} ${k === "now" ? "ag-builder" : ""}" name="${esc(s.name)}"><summary><i></i><b>${esc(stubShort(s.name))}</b><span>${esc(s.file || s.name.split(":")[0])}</span><small>${esc(note)}</small></summary>
    ${part("Signature", s.signature)}${part("Its locked test", s.check)}${part("Last failure", s.failure)}</details>`;
}
function stubsHtml(p, f) {
  const g = laneStubs(p, f);
  if (!g.all.length) return "";
  const rows = [...g.stuck.map((s) => stubRow(s, "stuck")), ...(g.now ? [stubRow(g.now, "now")] : []), ...g.open.map((s) => stubRow(s, "open")), ...g.filled.map((s) => stubRow(s, "filled"))];
  return `<section><h3 class="cap">Stubs · ${g.filled.length} of ${g.all.length} filled${g.stuck.length ? ` · ${g.stuck.length} need${g.stuck.length === 1 ? "s" : ""} you` : ""}</h3>${
    g.stuck.length ? `<p class="lp-none">No step filled ${g.stuck.length === 1 ? "it" : "them"}. Change the requirement or the design in a chat, then continue the loop: ${g.stuck.length === 1 ? "it starts" : "they start"} again from the first step.</p>` : ""}<div class="lp-rows">${rows.join("")}</div></section>`;
}
const checksHtml = (p, t) => `<ul class="lp-checks">${ticketChecks(p, t).map(([, name, st, note]) =>
  `<li class="${st}"><em>${CHECK_WORD[st]}</em><b>${name}</b><small>${esc(note)}</small></li>`).join("")}</ul>${
  failingTests(t).length ? `<ul class="lp-fails">${failingTests(t).slice(0, 6).map((n) => `<li>${svgIcon(IC.close, 3)}${esc(n)}</li>`).join("")}</ul>` : ""}`;
const atChip = (at) => `<span class="lp-at ${at.tone} ${at.agent ? `ag-${at.agent}` : ""}">${esc(at.note)}</span>`;

// An ended lane can be taken up again for the tickets that are open in it.
const isEnded = (f) => ["done", "skipped"].includes(f.status);
const reopenButton = (f) => isEnded(f) ? `<button class="hbtn" data-lp="reopen:${esc(f.id)}" title="Take this story up again: what is open in it is built and checked">Reopen</button>` : "";
// A story that is not done can be designed anew: what was built of it is thrown away.
const restartButton = (f) => !["done", "todo"].includes(f.status) && f.id !== "F0" ? `<button class="hbtn" data-lp="restart:${esc(f.id)}" title="Throw the design of this story away. Its requirements stay">Design anew</button>` : "";
async function restartLane(id) {
  if (!confirm(`Design ${id} anew? Everything built for it is thrown away: its branch, its stubs, their tests and its tickets. Its requirements stay.`)) return;
  state.project = await api(`/api/projects/${state.pid}/features/${encodeURIComponent(id)}/restart`, { method: "POST" });
  toast(`${id} is designed anew with the next build`); refreshProject(true);
}
async function reopenLane(id) {
  const done = featuresOf(state.project).find((f) => f.id === id)?.status === "done";
  const remark = prompt(done ? `What is to change in ${id}? It becomes a ticket of the story, built and checked before the stories after it.`
    : `Reopen ${id}? It is built before the stories after it. What should its agents know (optional)?`, "");
  if (remark === null) return;
  state.project = await api(`/api/projects/${state.pid}/features/${encodeURIComponent(id)}/reopen`, { method: "POST", body: { remark } });
  toast(`${id} reopened: continue the loop`); refreshProject(true);
}

// ---- the side bar: a lane
function currentTicket(p, t) {
  const at = ticketAt(p, t);
  return `<article class="lp-card ${at.need ? "stuck" : ""}"><button class="lp-card-open" data-lp="ticket:${esc(t.id)}"><span class="lp-line"><b class="mono">${esc(t.id)}</b>${typeTag(t.type)}${at.need ? `<em>${esc(at.note)}</em>` : ""}<span class="spacer"></span><span class="lp-link">Details ›</span></span>
      <strong>${esc(t.title)}</strong></button>
    ${at.need ? needHtml(t, at.need) : checksHtml(p, t)}</article>`;
}
function ticketRowLp(p, t) {
  const at = ticketAt(p, t);
  return `<button class="lp-row ${at.tone} ${at.agent ? `ag-${at.agent}` : ""}" data-lp="ticket:${esc(t.id)}" title="${esc(`${t.title} · ${at.note}`)}"><i></i><b>${esc(t.id)}</b><span>${esc(t.title)}</span><small>${
    esc({ stuck: "needs you", back: "sent back", wait: "waiting", busy: at.step }[at.tone] || at.note)}</small></button>`;
}
const LP_ROWS = 12;
function lanePanel(p, f) {
  const st = laneStage(p, f), { mine, stuck, busy, back, next, done } = laneTickets(p, f), w = lanesOf(p)[f.id];
  const rows = [...stuck, ...busy, ...back, ...next, ...done], sec = (title, html) => `<section><h3 class="cap">${title}</h3>${html}</section>`;
  return `<header class="lp-head"><b class="mono">${esc(f.id)}</b><h2 title="${esc(f.goal)}">${esc(laneName(f))}</h2>${lpClose}</header>
    <div class="lp-body">${laneReqs(p, f) ? `<div class="lp-reqs">${laneReqs(p, f)}</div>` : ""}${stagesHtml(p, f, st, false)}${nowHtml(p, f, st)}
      ${stuck.length ? sec(`Needs you · ${stuck.length}`, stuck.slice(0, 3).map((t) => currentTicket(p, t)).join("")) : ""}
      ${busy.length ? sec("Current ticket", currentTicket(p, busy[0])) : ""}
      ${sec("Latest activity", logHtmlOf(laneLog(p, f, 4)))}
      ${stubsHtml(p, f)}
      ${sec(mine.length ? `Tickets · ${done.length} of ${mine.length} done` : "Tickets", mine.length
        ? `<div class="lp-rows">${rows.slice(0, LP_ROWS).map((t) => ticketRowLp(p, t)).join("")}</div>${rows.length > LP_ROWS ? `<p class="lp-more">+ ${rows.length - LP_ROWS} more in the full view</p>` : ""}`
        : `<p class="lp-none">None: tickets are only for what no stub can stand for, and for what the gates find.</p>`)}</div>
    <footer class="lp-foot">${w ? `<button class="hbtn" data-lp="watch:${esc(f.id)}">Watch sandbox</button><button class="hbtn" data-lp="pause:${esc(f.id)}">Pause lane</button>` : reopenButton(f) + restartButton(f)}
      <span class="spacer"></span><button class="hbtn primary" data-lp="full:${esc(f.id)}">Open full view</button></footer>`;
}

// ---- the side bar: a ticket
function ticketPanel(p, f, t) {
  const at = ticketAt(p, t), sec = (title, html) => `<section><h3 class="cap">${title}</h3>${html}</section>`;
  const agent = at.agent ? `${agentAvatar(at.agent, "sm")}${agentNameHtml(at.agent)}` : at.tone === "back" ? "Waiting for the Builder" : at.need ? "Waiting for you" : "–";
  return `<header class="lp-head"><button class="lp-back" data-lp="lane:${esc(f.id)}" aria-label="Back to ${esc(f.id)}">${svgIcon(IC.back, 2.6)}${esc(f.id)}</button><b class="mono">${esc(t.id)}</b>${typeTag(t.type)}${atChip(at.need ? { ...at, note: "needs you" } : at)}<span class="spacer"></span>${lpClose}</header>
    <div class="lp-body"><h2 class="lp-title">${esc(t.title)}</h2>${at.need ? needHtml(t, at.need) : ""}
      <dl class="lp-props"><dt>Lane</dt><dd>${esc(`${f.id} · ${laneName(f)}`)}</dd><dt>Step</dt><dd>${esc(at.step)}</dd><dt>Agent</dt><dd>${agent}</dd>
        ${t.reopens ? `<dt>Sent back</dt><dd>${t.reopens} time${t.reopens === 1 ? "" : "s"} by QA</dd>` : ""}
        <dt>Requirement</dt><dd>${t.requirements.map((r) => `<a href="#" class="mono" data-lp="req:${esc(r)}">${esc(r)}</a>`).join(" ") || "–"}</dd></dl>
      ${sec("Checks on this ticket", checksHtml(p, t))}
      ${sec("Activity", logHtmlOf(ticketLog(t).slice(0, 12)))}</div>
    <footer class="lp-foot">${lanesOf(p)[f.id] ? `<button class="hbtn" data-lp="watch:${esc(f.id)}">Watch sandbox</button>` : ""}<button class="hbtn" data-lp="diff:${esc(f.id)}">See diff</button>
      <button class="hbtn" data-lp="edit:${esc(t.id)}" title="Its description, criteria and comments">Edit</button><span class="spacer"></span><button class="hbtn primary" data-lp="ask:${esc(t.id)}">Ask in chat</button></footer>`;
}

// ---- the full view
const LF_GROUPS = [["stuck", "Needs you", "bad"], ["busy", "In progress", ""], ["back", "Needs rework", "bad"], ["next", "Up next", "idle"], ["done", "Done", "ok"]];
function laneSwitch(p, f) {
  return `<nav class="lf-switch" aria-label="Switch lane">${featuresOf(p).map((x) => {
    const { mine, done, stuck } = laneTickets(p, x);
    return `<button data-lp="full:${esc(x.id)}" ${x.id === f.id ? 'aria-current="page"' : ""} title="${esc(`${x.id} · ${laneName(x)} · ${laneStage(p, x).label}${stuck.length ? ` · ${listOf(stuck)} needs you` : ""}`)}">${
      stuck.length ? `<i class="sq lf-bad"></i>` : laneSquare(p, x)}${esc(x.id)}<small>${mine.length ? `${done.length}/${mine.length}` : "–"}</small></button>`;
  }).join("")}</nav>`;
}
function ticketArticle(p, f, t, current) {
  const at = ticketAt(p, t), raw = lv.view === "raw";
  const events = raw ? activity.raw.filter((e) => e.role.endsWith(`:${t.id}`)).slice(-400) : [];
  const meta = [`${f.id} · ${laneName(f)}`, t.requirements.join(", ") || "no requirement", t.reopens ? `sent back ${t.reopens}×` : ""].filter(Boolean).join(" · ");
  const tab = (k, label) => `<button role="tab" aria-selected="${lv.view === k}" data-lp="view:${k}">${label}</button>`;
  return `<article class="lf-ticket ${at.need ? "stuck" : ""}" aria-label="${esc(t.id)}">
    <header><div class="lp-line"><b class="mono">${esc(t.id)}</b>${typeTag(t.type)}${atChip(at)}<span class="spacer"></span>
        ${current && current.id !== t.id ? `<button class="hbtn small" data-lp="ticket:">Back to current work</button>` : ""}
        <button class="hbtn small" data-lp="edit:${esc(t.id)}">Edit</button><button class="hbtn small" data-lp="diff:${esc(f.id)}">See diff</button><button class="hbtn small primary" data-lp="ask:${esc(t.id)}">Ask in chat</button></div>
      <h3>${esc(t.title)}</h3><small>${esc(meta)}</small>${at.need ? needHtml(t, at.need) : ""}</header>
    <div class="lf-two"><section><h4 class="cap">Checks on this ticket</h4>${checksHtml(p, t)}</section></div>
    <div class="lf-act"><h4 class="cap">Activity</h4><div class="lf-seg" role="tablist" aria-label="Activity view">${tab("sum", "Summary")}${tab("raw", "Raw log")}</div><span class="spacer"></span>${at.live ? `<span class="lf-live"><i class="lp-live"></i>live</span>` : ""}</div>
    ${!raw ? `<div class="lf-log">${logHtmlOf(ticketLog(t))}</div>` : events.length
      ? `<pre class="lf-raw">${events.map((e) => `<span><time>${esc(tkClock(e.t))}</time>  <b class="r-${agentKey(e.role) || "none"}">${esc(agentLabel(e.role).toLowerCase().padEnd(9))}</b> ${esc(clip(e.text || "", 600))}</span>`).join("\n")}</pre>`
      : `<p class="lp-none lf-log">No agent of this ticket is in the latest events. The full log is in the menu of the project’s name.</p>`}</article>`;
}
function laneFull(p, f) {
  const st = laneStage(p, f), lt = laneTickets(p, f), { mine, stuck, busy, back, next, done } = lt, w = lanesOf(p)[f.id];
  const current = busy[0] || stuck[0] || back[0] || next[0] || done.at(-1), t = mine.find((x) => x.id === lv.ticket) || current;
  const card = (x) => { const at = ticketAt(p, x);
    return `<button class="lf-tk ${at.tone} ${at.agent ? `ag-${at.agent}` : ""}" data-lp="ticket:${esc(x.id)}" aria-pressed="${x.id === t?.id}"><span class="lp-line">${at.agent ? agentAvatar(at.agent, "sm") : ""}<b class="mono">${esc(x.id)}</b>${typeTag(x.type)}</span><strong>${esc(x.title)}</strong><small>${esc(at.note)}</small></button>`; };
  const groups = LF_GROUPS.filter(([k]) => lt[k].length).map(([k, name, tone]) =>
    `<section><h4 class="cap"><span class="ov-dot ${tone || "run"}"></span>${name} · ${lt[k].length}</h4>${lt[k].map(card).join("")}</section>`).join("");
  const actions = w ? `<div class="lf-do"><button class="hbtn" data-lp="watch:${esc(f.id)}">Watch sandbox</button><button class="hbtn" data-lp="pause:${esc(f.id)}">Pause lane</button></div>` : `<div class="lf-do">${reopenButton(f)}${restartButton(f)}</div>`;
  return `<header class="lf-head"><div class="lp-line"><button class="hbtn small" data-lp="map">${svgIcon(IC.back, 2.6)}All lanes</button><b class="mono">${esc(f.id)}</b><h2 title="${esc(f.goal)}">${esc(laneName(f))}</h2>${laneReqs(p, f)}<span class="spacer"></span>${laneSwitch(p, f)}</div>
      ${stagesHtml(p, f, st, true)}</header>
    <div class="lf-cols"><div class="lf-main">${nowHtml(p, f, st, actions)}${stubsHtml(p, f)}${t ? ticketArticle(p, f, t, current) : ""}</div>
    <aside class="lf-side" aria-label="Tickets in this lane"><header><b>Tickets</b><small>${done.length} of ${mine.length} done</small><span class="spacer"></span><button class="hbtn small" data-lp="new:${esc(f.id)}">New ticket</button></header>
      <div class="lf-pct"><i style="width:${mine.length ? Math.round(100 * done.length / mine.length) : 0}%"></i></div><div class="lf-groups">${groups || `<p class="lp-none">Nothing here yet.</p>`}</div></aside></div>`;
}

// ---- drawing and moving around
// The page's frame: the side bar beside it, the projects as a rail of initials (on tablets always).
function syncShell() {
  const on = lpDocked(), was = !$("#lane-panel").hidden;
  $("#lane-panel").hidden = !on;
  document.body.classList.toggle("docked", on);
  document.body.classList.toggle("rail", !isPhone() && (HOME.matches || on));
  if (on && !was) $("#lane-panel").focus({ preventScroll: true });
}
// Called with every redraw of the lane map (lanes.js), before the map itself.
function renderLaneViews(p) {
  if (lv.pid !== p.id) Object.assign(lv, { pid: p.id, lane: "", ticket: "", full: false, view: "sum" });
  const f = laneOf(p);
  if (!f) Object.assign(lv, { lane: "", ticket: "", full: false });
  const t = f && (p.tickets || []).find((x) => x.id === lv.ticket && x.feature === f.id);
  if (!t) lv.ticket = "";
  const full = lv.full && !isPhone();
  $("#lane-full").hidden = !full; $("#tab-features > .lm-scroll").hidden = full;
  if (full) setHtml($("#lane-full"), laneFull(p, f));
  else if (f) setHtml($("#lane-panel"), t ? ticketPanel(p, f, t) : lanePanel(p, f));
  syncShell();
}
function moveTo(to) {
  Object.assign(lv, to);
  if (!state.project) return;
  window.renderBoard?.();
  if (!lv.full) $("#lane-panel").scrollTop = 0;
  syncHash();
}
const showLane = (id, ticket = "") => moveTo({ lane: id, ticket, full: false });
// One lane in full, or the map again ("").
const showLaneFull = (id) => { if (id !== (lv.full ? lv.lane : "")) moveTo({ lane: id, ticket: id === lv.lane ? lv.ticket : "", full: !!id }); };
const fullLane = () => lv.full ? lv.lane : null;

async function pauseLane(id) {
  if (!confirm(`Pause ${id}? Its worker stops, and nothing new starts until you continue the loop.`)) return;
  await api(`/api/projects/${state.pid}/sandboxes/lanes/${encodeURIComponent(id)}/stop`, { method: "POST" });
  toast(`${id} is stopping. Continue the loop to go on.`); refreshProject();
}
// A ticket is asked about by its ID and title, a lane by its ID.
const LP_DO = {
  close: () => moveTo({ lane: "", ticket: "" }),
  map: () => moveTo({ lane: "", ticket: "", full: false }),
  lane: (id) => showLane(id),
  ticket: (id) => moveTo({ ticket: id }),
  full: (id) => moveTo({ lane: id, ticket: id === lv.lane ? lv.ticket : "", full: true }),
  view: (k) => moveTo({ view: k }),
  req: (id) => window.openReq(id),
  edit: (id) => window.openTicket(id),
  answer: (id) => openAsk(id),
  pause: (id) => pauseLane(id),
  reopen: (id) => reopenLane(id),
  restart: (id) => restartLane(id),
  ask: (id) => { const t = state.project.tickets.find((x) => x.id === id); return askAbout(`About ${id} (${t?.title || ""}): `); },
  watch: (id) => { switchTab("demo"); demo.sel = `${id}:dev`; loadDemo(); },
  diff: (id) => { const f = featuresOf(state.project).find((x) => x.id === id);  // an ended lane's code is in the main workspace
    Object.assign(cx, { wsPid: state.pid, ws: f?.status === "active" ? id : "" }); setCodeSide("history"); switchTab("code"); },
  new: (id) => newTicket(id),
};
// One listener per view: their content is drawn again on every change.
["#lane-panel", "#lane-full"].forEach((root) => $(root).addEventListener("click", guard(async (e) => {
  const b = e.target.closest("[data-lp], [data-req]");
  if (!b) return;
  e.preventDefault();
  if (b.dataset.req) return window.openReq(b.dataset.req);
  const [act, arg] = b.dataset.lp.split(/:(.*)/s);
  await LP_DO[act](arg || "");
})));
// Esc goes one step back: from a ticket to its lane, from the lane to the map. A ticket's own panel (board.js) and
// dialogs close first.
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape" || board.open || !lpDocked() || $("dialog[open]") || e.target.closest?.("input, textarea, select")) return;
  moveTo(lv.ticket ? { ticket: "" } : { lane: "" });
}, true);
setInterval(() => $$("#lane-panel [data-since], #lane-full [data-since]").forEach((x) => { x.textContent = dur(Date.now() / 1000 - x.dataset.since); }), 1000);
Object.assign(window, { renderLaneViews, showLane, showLaneFull, fullLane, syncShell });
