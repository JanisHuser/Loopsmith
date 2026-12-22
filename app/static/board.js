// What the lanes (lanes.js, lanepanel.js) share about tickets, and a ticket's own panel, which opens over any
// tab: a head with the ID, type, status, Give to worker and ⋯ (copy), the title and description editing in place, a
// property grid (the priority picks from a menu) and a banner for what matters now (failed QA, blocked); two tabs
// below: Overview (description, criteria, requirements and the comment thread, newest first, which also holds the
// workers' finish reports and QA's findings) and Task history; a comment box stays at the bottom.
// Uses helpers from app.js ($, $$, esc, state, setHtml, api, guard, toast) and controls.js (clarifications).

const board = { pid: "", open: "", dtab: "overview", editing: "", focusTitle: "" };
const TERMINAL = ["done", "failed", "cancelled"];
const TK_STATUS = { ready: "Ready", in_progress: "In progress", review: "Review", qa: "In QA", done: "Done", blocked: "Blocked",
  failed: "Failed", cancelled: "Cancelled" };
const STATUS_TONE = { done: "ok", review: "warn", qa: "warn", failed: "bad", blocked: "bad", in_progress: "run" };
const stLabel = (t) => TK_STATUS[t.status] || t.status;
const pill = (t) => `<span class="wk-pill ${STATUS_TONE[t.status] || ""}">${esc(stLabel(t))}</span>`;
const typeTag = (type) => `<span class="wk-type t-${esc(type)}">${esc(type.toUpperCase())}</span>`;
const when = (s) => new Date(s * 1000).toLocaleString([], { dateStyle: "short", timeStyle: "short" });
const tkClock = (s) => new Date(s * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
// The story being built right now, in its own clone and sandbox: feature id -> {step, detail, since, status}.
const lanesOf = (p) => (p.running ? p.lanes || {} : {});
// The feature's own sandbox (app/workspace/sandbox.py name()).
const sandboxOf = (p, sid) => `loopsmith-sbx-${p.id}-${sid.toLowerCase()}`.slice(0, 58);

// Draws the lane map and the open ticket again; panelOnly: just the ticket, while another tab shows.
function renderBoard(panelOnly = false) {
  const p = state.project; if (!p) return;
  if (board.pid !== p.id) Object.assign(board, { pid: p.id, open: "", editing: "" });
  if (!panelOnly) window.renderLaneMap?.(p);
  renderDrawer(p);
}

// Why nothing works on a feature right now.
function laneWhy(p, f) {
  if (f.status === "done") return "Done: merged into development.";
  if (f.status === "carried") return `Finished with open work${f.carried?.length ? ` (${f.carried.join(", ")})` : ""}: merged into development.`;
  const queued = p.queued_lanes?.[f.id];
  if (queued) return `${queued[0].toUpperCase()}${queued.slice(1)}.`;  // its job waits in the queue: why (workqueue.note)
  if (f.status === "active") return p.running ? "Waiting for a free worker." : p.halted === f.id ? "The build stopped here." : "Stopped part-way: the next run continues it.";
  const first = (p.plan?.features || []).find((s) => !["done", "carried"].includes(s.status));
  if (first && first.id !== f.id) return `Starts once ${first.id} has ended: stories are built one after the other.`;
  return "Starts with the next run.";
}

// Why a blocked ticket is blocked.
const blockedWhy = (t) => t.status === "blocked" ? [...(t.history || [])].reverse().find((h) => h.status === "blocked")?.note || "" : "";
// ---- task history
// Edits keep the ticket's status in their entry: name them by what happened instead.
const historyLabel = (h) => h.note === "created" ? "Created" : /^edited:/.test(h.note) ? "Edited" : TK_STATUS[h.status] || h.status;
const historyItem = (h) => `<div class="wk-event"><time>${esc(tkClock(h.t))}</time><b>${esc(historyLabel(h))}</b>
    <div class="muted">${esc(h.by)}${h.note ? `: ${esc(h.note)}` : ""}</div></div>`;

// ---- ticket detail panel
const PRIO = { A: ["High", "bad"], B: ["Medium", "warn"], C: ["Low", ""] };
const COMMENT_TAG = { report: ["Finish report", "report"], finding: ["QA fail", "fail"] };
const ICO_COPY = `<svg width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6"><rect x="5" y="5" width="9" height="9" rx="2"/><path d="M11 5V3.5A1.5 1.5 0 0 0 9.5 2h-6A1.5 1.5 0 0 0 2 3.5v6A1.5 1.5 0 0 0 3.5 11H5"/></svg>`;
const ICO_BRANCH = `<svg width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6"><circle cx="4" cy="3.5" r="1.5"/><circle cx="4" cy="12.5" r="1.5"/><circle cx="12" cy="5.5" r="1.5"/><path d="M4 5v6M12 7c0 3-4 2.5-6.5 4.5"/></svg>`;
const cap1 = (s) => s ? s[0].toUpperCase() + s.slice(1) : s;

// A QA finding (QA's comment, kind "finding") holds the whole fix instruction. It reads as a headline, one line of
// context and the log the failure left (app log, check output), when there is one.
function parseFinding(text) {
  const m = /^QA (?:\(([^)]*)\): FAIL\.|round (\d+): (\S+) FAILS\.)\n?([\s\S]*)$/.exec(text || "");
  const label = m ? (m[1] || `round ${m[2]}`) : "";
  const body = m ? m[4] : text || "";
  const lines = body.split("\n").map((s) => s.trim()).filter(Boolean);
  const run = body.match(/^run: FAIL: (.*)$/m), tests = body.match(/^tests: FAIL \((.*)\)$/m);
  const check = body.match(/^Acceptance check `([^`]*)` exit (\d+)/m);
  const req = body.match(/^Requirement (\S+) FAILS verification/m);
  const evidence = body.match(/^Reviewer evidence: (.+)$/m);
  let head = lines[0] || "QA failed", sub = "";
  if (run) { head = cap1(run[1].replace(/ \(`[^`]*`\)$/, "")); sub = (run[1].match(/\(`([^`]*)`\)$/) || [])[1] ? `Ready check: ${run[1].match(/\(`([^`]*)`\)$/)[1]}` : ""; }
  else if (tests) { head = "Unit tests fail"; sub = tests[1]; }
  else if (req) {
    const what = (body.match(new RegExp(`^\\s*${req[1].replace(/[^\w-]/g, "")} \\[\\w+\\] (.+)$`, "m")) || [])[1];
    head = `${req[1]}${what ? ` · ${what}` : ""} fails verification`; sub = check ? `Check \`${check[1]}\` exited ${check[2]}` : "";
  }
  else if (m && m[3]) head = m[3].startsWith("gate:") ? `The ${m[3].slice(5)} gate fails` : `${m[3]} fails verification`;
  if (evidence && evidence[1].length > 20) sub = evidence[1];
  if (!sub && lines.length > 1 && !run && !tests) sub = lines[1];
  const cut = (s) => s.split(/\n(?=Reviewer |WARNING|Re-run |Find out why|Fix the code)/)[0].trim();
  const logAt = body.search(/^(app log \(tail\)|smoke output):$/m);
  let log = "";
  if (run) log = cut(body.slice(Math.max(0, logAt))).replace(/^smoke output:\n\s*\n?app log \(tail\):/m, "app log (tail):");
  else if (tests) log = cut(body.slice(body.indexOf(tests[0]) + tests[0].length));
  else if (check) log = cut(body.slice(body.indexOf(check[0])).split("\n").slice(1).join("\n"));
  return { label, head, sub: sub.length > 320 ? `${sub.slice(0, 317)}…` : sub, log: log.trim(), body };
}

// Error lines stand out; an HTTP 4xx/5xx status at the end of an access-log line is marked on its own.
const logHtml = (s) => esc(s).split("\n").map((l) => /error|fail|exception|traceback/i.test(l) ? `<span class="err">${l}</span>`
  : /\b[45]\d\d(?: [A-Z][\w-]*)+\s*$/.test(l) ? l.replace(/\b([45]\d\d(?: [A-Z][\w-]*)+)\s*$/, `<span class="err">$1</span>`)
    : /^(app log|smoke output|INFO:)/.test(l) ? `<span class="dim">${l}</span>` : l).join("\n");
function logBlock(title, text, big) {
  const n = text.split("\n").length;
  return `<div class="td-log ${big ? "" : "short"}"><div class="td-log-h">${esc(title)}${n > 8 ? ` · ${n} lines` : ""}<span class="spacer"></span>
      <button class="td-btn ghost sm" data-copy-log>Copy</button></div><pre>${logHtml(text)}</pre>
    ${n > 8 ? `<details class="td-log-more"><summary></summary></details>` : ""}</div>`;
}

// A worker's finish report: the summary, then "Files changed:", "Open issues:", … as short lists.
function reportHtml(text) {
  const parts = text.replace(/^Report: /, "").split(/\n\s*\n/).map((x) => x.trim()).filter(Boolean);
  const stats = [];
  const html = parts.map((x) => {
    const [first, ...rest] = x.split("\n");
    const tr = first.match(/^Test results: (.*)$/);
    if (tr) {
      const bad = /fail|error/i.test(tr[1]) && !/0 fail/i.test(tr[1]);
      stats.push(`<span class="td-stat ${bad ? "warn" : ""}">${bad ? "" : "✓ "}Tests: ${esc(tr[1].slice(0, 60))}</span>`);
      return `<p><b>Test results:</b> ${esc(tr[1])}</p>`;
    }
    if (/:$/.test(first) && rest.length && rest.every((l) => /^- /.test(l))) {
      const items = rest.map((l) => l.slice(2));
      if (/open issues/i.test(first)) stats.push(`<span class="td-stat warn">${items.length} open issue${items.length > 1 ? "s" : ""}</span>`);
      if (/files changed/i.test(first)) stats.push(`<span class="td-stat plain">${items.length} file${items.length > 1 ? "s" : ""} changed</span>`);
      return `<h5>${esc(first.slice(0, -1))}</h5><ul>${items.map((i) => `<li>${esc(i)}</li>`).join("")}</ul>`;
    }
    return `<p>${esc(x)}</p>`;
  }).join("");
  return { html, stats: stats.join(""), long: text.length > 380 };
}

function commentHtml(c) {
  const [tag, tone] = COMMENT_TAG[c.kind] || [];
  let body;
  if (c.kind === "finding") {
    const f = parseFinding(c.text);
    body = `<div class="td-card fail"><div class="td-card-in"><div class="headline">${esc(f.head)}</div>${f.sub ? `<div class="sub">${esc(f.sub)}</div>` : ""}</div>
      ${f.log ? logBlock("Log (tail)", f.log) : ""}
      <details class="td-full"><summary>Full finding</summary><pre>${esc(f.body)}</pre></details></div>`;
  } else if (c.kind === "report") {
    const r = reportHtml(c.text);
    body = `<div class="td-card"><div class="td-card-in">${r.stats ? `<div class="td-stats">${r.stats}</div>` : ""}
      <div class="td-report-body ${r.long ? "clamp" : ""}">${r.html}</div>${r.long ? `<details class="td-more"><summary></summary></details>` : ""}</div></div>`;
  } else body = `<p class="td-text">${esc(c.text)}</p>`;
  const sub = c.kind === "finding" ? parseFinding(c.text).label : "";
  return `<li id="td-c-${esc(c.id)}">${authorAvatar(c.by, "lg")}<div class="td-tl-body">
    <div class="who" title="${esc(c.by)}">${authorName(c.by)} <span class="muted">· ${esc(when(c.t))}${sub ? ` · ${esc(sub)}` : ""}</span>${tag ? `<span class="td-tag ${tone}">${tag}</span>` : ""}</div>
    ${body}</div></li>`;
}

// Who wrote or holds something on a ticket: you, or an agent in its own look (agents.js).
const authorAvatar = (by, size) => by === "user" ? `<span class="td-ava ${size}" aria-hidden="true">YOU</span>` : agentAvatar(by, size);
const authorName = (by) => by === "user" ? "you" : agentNameHtml(by);

function reqCard(p, rid) {
  const r = p.requirements.find((x) => x.id === rid);
  if (!r) return "";
  const st = featuresOf(p).find((f) => f.requirements.includes(rid));
  const res = r.result;
  const [tone, label] = !res ? ["", "Not verified"] : res.passed ? ["ok", "Verified"]
    : res.outcome === "NEEDS_REVIEW" ? ["warn", "Needs review"] : ["bad", "Failing"];
  return `<div class="wk-req" data-req="${esc(rid)}" role="button" tabindex="0"><span class="wk-type">${esc(rid)}</span>
    <div class="grow"><b>${esc(r.title)}</b>${st ? `<small>${esc(st.id)} · ${esc(st.goal)}</small>` : ""}</div><span class="wk-pill ${tone}">${label}</span></div>`;
}

// What matters right now, above the tabs: failed QA (with the latest finding) or blocked.
function drawerBanner(p, t, busy) {
  if (TERMINAL.includes(t.status) && t.status !== "failed") return "";
  const findings = (t.comments || []).filter((c) => c.kind === "finding");
  if (t.reopens || t.status === "failed") {
    const last = findings.at(-1), f = last ? parseFinding(last.text) : null;
    const n = t.reopens || findings.length;
    const runs = `<div class="td-runs" title="QA runs on this ticket">${"<i></i>".repeat(Math.min(n, 12))}${busy ? `<i class="live"></i><span>Worker on it again</span>` : ""}</div>`;
    return `<div class="td-banner bad" role="status"><span class="td-banner-icon">!</span><div class="grow">
        <b>${t.status === "failed" ? `Gave up after failing QA ${n} time${n > 1 ? "s" : ""}` : `Failed QA ${n} time${n > 1 ? "s" : ""}`}${f ? ` — ${esc(f.head)}` : ""}</b>
        ${f?.sub ? `<p>${esc(f.sub)}</p>` : ""}${runs}</div>
      ${last ? `<button class="td-btn" data-jump="td-c-${esc(last.id)}">View finding</button>` : ""}</div>`;
  }
  const why = blockedWhy(t);
  return why ? `<div class="td-banner bad" role="status"><span class="td-banner-icon">!</span><div class="grow"><b>Blocked</b><p>${esc(why)}</p></div></div>` : "";
}

function detailOverview(p, t) {
  const verified = t.requirements.length && t.requirements.every((rid) => p.requirements.find((r) => r.id === rid)?.result?.passed);
  const sec = (title, body, side = "", id = "") => `<section class="td-sec"${id ? ` id="${id}"` : ""}><div class="td-sec-h">${title}<span class="spacer"></span>${side}</div>${body}</section>`;
  const editing = board.editing === t.id;
  const comments = (t.comments || []).slice().reverse();
  return sec("Description", editing ? `<div class="td-desc-edit"><textarea id="tk-desc" rows="7" aria-label="Description">${esc(t.description)}</textarea>
        <div class="td-inline-actions"><button class="td-btn primary" id="tk-desc-save">Save</button><button class="td-btn ghost" id="tk-desc-cancel">Cancel</button>
        <span class="muted small">⌘↵ to save · Esc to cancel</span></div></div>`
      : `<div class="td-prose td-editable" id="tk-desc-view" title="Click to edit" role="button" tabindex="0">${t.description ? esc(t.description).split(/\n{2,}/).map((x) => `<p>${x}</p>`).join("")
        : `<p class="muted">No description. Click to add one.</p>`}</div>`)
    + sec("Acceptance criteria", `<ul class="td-crit ${verified ? "ok" : ""}">${t.acceptance.map((a, i) => `<li><span>${esc(a)}</span><button class="td-x" data-crit-del="${i}" aria-label="Remove">✕</button></li>`).join("")}</ul>
        ${t.acceptance.length ? "" : `<div class="td-empty">No criteria yet: QA has nothing explicit to check beyond the gates.</div>`}
        <input class="td-crit-add" id="tk-crit" placeholder="＋ Add a criterion and press Enter" aria-label="New acceptance criterion">`,
      t.acceptance.length ? `<span class="td-count">${verified ? t.acceptance.length : 0} / ${t.acceptance.length} verified</span>` : "")
    + (t.requirements.length ? sec(t.requirements.length > 1 ? "Requirements" : "Requirement", t.requirements.map((rid) => reqCard(p, rid)).join("")) : "")
    + sec(`Comments ${comments.length ? `<span class="td-count">${comments.length}</span>` : ""}`,
      comments.length ? `<ol class="td-tl">${comments.map(commentHtml).join("")}</ol>`
        : `<div class="td-empty">No comments yet. Workers read the thread, answer here and post their finish report; QA posts what it finds.</div>`,
      `<button class="td-btn ghost sm" data-jump-compose>＋ Add comment</button>`);
}

function detailHistory(t) {
  return `<section class="td-sec"><div class="td-sec-h">Task history<span class="spacer"></span><span class="td-count">${t.history.length} changes</span></div>
    <div class="wk-activity">${t.history.slice().reverse().map((h) => historyItem(h)).join("")}</div></section>`;
}

function propsHtml(p, t) {
  const [pl, pt] = PRIO[t.priority || "B"] || PRIO.B;
  const feat = (p.plan?.features || []).find((x) => x.id === t.feature);
  return `<dl class="td-props">
    <dt>Story</dt><dd>${t.feature ? `<a href="#" class="td-prop-link" data-feature-open="${esc(t.feature)}" title="${esc(feat?.goal || "")}">${esc(t.feature)}${feat ? ` · ${esc(feat.goal.slice(0, 40))}` : ""}</a>` : ""}</dd>
    <dt>Priority</dt><dd><details class="td-pop"><summary class="td-prop-btn"><span class="td-prio ${pt}">${esc(t.priority || "B")}</span>${pl}<span class="caret">▾</span></summary>
      <div class="td-menu">${Object.entries(PRIO).map(([k, [l, tone]]) => `<button data-prio="${k}"><span class="td-prio ${tone}">${k}</span>${l}</button>`).join("")}</div></details></dd>
    <dt>Assignee</dt><dd>${t.assignee ? `${authorAvatar(t.assignee, "sm")}${authorName(t.assignee)}` : `<span class="muted">Nobody yet</span>`}</dd>
    <dt>Reporter</dt><dd>${authorAvatar(t.created_by, "sm")}${authorName(t.created_by)}</dd>
    ${t.branch ? `<dt>Branch</dt><dd class="wide"><button class="td-branch" data-copy-text="${esc(t.branch)}" title="${esc(t.branch)}: click to copy">${ICO_BRANCH}<span>${esc(t.branch.replace(/^loopsmith-ai\//, ""))}</span></button></dd>` : ""}
    ${t.attempts || t.waiting_on ? `<dt>Worker</dt><dd class="wide muted">${[t.attempts ? `${t.attempts} attempt${t.attempts > 1 ? "s" : ""}` : "", t.waiting_on ? `waits for ${esc(t.waiting_on)}` : ""].filter(Boolean).join(" · ")}</dd>` : ""}
  </dl>`;
}

function renderDrawer(p) {
  const all = p.tickets || [];
  const t = all.find((x) => x.id === board.open);
  const dr = $("#ticket-drawer");
  if (!t) { dr.classList.remove("open"); dr.setAttribute("aria-hidden", "true"); dr.inert = true; dr.dataset.tid = ""; return; }
  dr.classList.add("open"); dr.setAttribute("aria-hidden", "false"); dr.inert = false;
  const other = dr.dataset.tid !== t.id;  // another ticket starts at the top of the overview
  if (!other && document.activeElement?.isContentEditable && dr.contains(document.activeElement)) return;  // title being edited
  dr.dataset.tid = t.id;
  if (other) { dr._html = null; board.dtab = "overview"; if (board.editing !== t.id) board.editing = ""; }
  dr.setAttribute("aria-label", `Ticket ${t.id}`);
  const busy = t.status === "in_progress" && p.running;
  const n = (t.comments || []).length;
  setHtml(dr, `<header class="td-head">
      <div class="td-bar">
        <button class="td-id" data-copy-text="${esc(t.id)}" title="Copy ID">${esc(t.id)} ${ICO_COPY}</button>
        <span class="td-chip t-${esc(t.type)}">${esc(t.type.toUpperCase())}</span>
        ${busy ? `<span class="td-chip run" title="A worker is building this ticket right now">Worker on it</span>` : pill(t)}
        <span class="spacer"></span>
        ${busy ? "" : giveButton(p, t)}
        <details class="td-pop"><summary class="td-btn ghost icon" aria-label="More actions" title="More actions">⋯</summary>
          <div class="td-menu right">
            <button data-copy-text="${esc(t.id)}">Copy ID</button>
            ${t.branch ? `<button data-copy-text="${esc(t.branch)}">Copy branch name</button>` : ""}</div></details>
        <button class="td-btn ghost icon" data-close aria-label="Close" title="Close (Esc)">✕</button>
      </div>
      <h2 class="td-title" contenteditable="true" spellcheck="false" role="textbox" aria-label="Title">${esc(t.title)}</h2>
      ${propsHtml(p, t)}
      ${drawerBanner(p, t, busy)}
      <nav class="td-tabs" role="tablist">
        <button role="tab" data-dtab="overview" class="${board.dtab === "overview" ? "active" : ""}" aria-selected="${board.dtab === "overview"}">Overview${n ? ` <span class="td-count">${n}</span>` : ""}</button>
        <button role="tab" data-dtab="history" class="${board.dtab === "history" ? "active" : ""}" aria-selected="${board.dtab === "history"}">Task history</button></nav>
    </header>
    <div class="td-body">${board.dtab === "history" ? detailHistory(t) : detailOverview(p, t)}</div>
    <div class="td-composer"><div class="td-composer-box">
      <textarea id="tk-comment" rows="1" placeholder="Leave a note for the next agent on this ticket…" aria-label="Comment"></textarea>
      <div class="td-composer-foot">The next agent reads this before starting<span class="spacer"></span><kbd>⌘ ↵</kbd>
        <button class="td-btn primary" id="tk-comment-add">Comment</button></div></div></div>`);
  if (other) dr.scrollTop = 0;
  bindDrawer(dr, t);
  if (board.focusTitle === t.id) {
    board.focusTitle = "";
    const h = $(".td-title", dr); h.focus(); getSelection().selectAllChildren(h);
  }
}

// A worker builds the ticket now, outside the story loop; the instructions become a comment it answers. While the
// story is built, a waiting or failed ticket joins its lane instead (app/loop/actions.py _into_lane).
const JOINS = ["failed", "ready", "blocked"];
function giveButton(p, t) {
  const running = lanesOf(p)[t.feature];
  const why = running ? (JOINS.includes(t.status) ? "" : `${t.feature} is being built right now and ${t.id} is ${t.status}`)
    : !(p.plan?.features || []).some((s) => s.id === t.feature) ? "Run the loop once to plan the project"
    : (p.tickets || []).some((x) => x.feature === t.feature && x.id !== t.id && ["review", "qa"].includes(x.status)) ? "Another ticket of this story waits for QA" : "";
  return `<details class="td-pop wk-give"><summary class="td-btn primary${why ? " disabled" : ""}" ${why ? `title="${esc(why)}" aria-disabled="true"` : ""}>▶ Give to worker</summary>
    ${why ? "" : `<div class="td-menu right form"><label class="small muted" for="tk-give-note">Instructions for the worker <span>(optional, posted as a comment)</span></label>
      <textarea id="tk-give-note" rows="4" placeholder="e.g. Keep the public API unchanged; add a test for the empty input."></textarea>
      <button class="td-btn primary" id="tk-give">${running ? "Put it into the lane" : "Start the worker"}</button>
      <p class="muted small">${running ? `${esc(t.feature)} is being built: the ticket joins its lane with priority A${t.status === "failed" ? " and a new failure budget" : ""}, and the next free worker takes it. QA checks it as usual.` : "The worker builds this ticket now on its story's branch. QA checks it right after: on a pass it is done (and reaches development with its story, or right away once the feature has ended); on a fail it goes back to the backlog with priority A and QA's findings as comments."}</p></div>`}</details>`;
}

function bindDrawer(dr, t) {
  const base = `/api/projects/${state.pid}/tickets/${encodeURIComponent(t.id)}`;
  const send = (path, body, method = "POST", after) => guard(async () => {
    state.project = await api(path, { method, body }); after?.(); renderBoard();
  })();
  const edit = (body, after) => send(base, body, "PATCH", after);
  const on = (sel, fn) => { const el = $(sel, dr); if (el) el.onclick = fn; };
  const closePops = () => $$(".td-pop[open]", dr).forEach((d) => { d.open = false; });
  on("[data-close]", () => { board.open = ""; board.editing = ""; renderBoard(); });
  $$("[data-dtab]", dr).forEach((b) => b.onclick = (e) => { e.preventDefault(); board.dtab = b.dataset.dtab; dr._html = null; renderDrawer(state.project); dr.scrollTop = 0; });
  $$(".wk-req[data-req]", dr).forEach((el) => el.onclick = () => window.openReq?.(el.dataset.req));
  $$("[data-feature-open]", dr).forEach((a) => a.onclick = (e) => { e.preventDefault(); openLane(a.dataset.featureOpen); });
  $$("[data-copy-text]", dr).forEach((b) => b.onclick = () => { closePops(); copyText(b.dataset.copyText, `${b.dataset.copyText} copied`); });
  $$("[data-copy-log]", dr).forEach((b) => b.onclick = () => copyText(b.closest(".td-log").querySelector("pre").innerText, "Log copied"));
  // one popover at a time
  $$(".td-pop", dr).forEach((d) => d.addEventListener("toggle", () => { if (d.open) $$(".td-pop[open]", dr).forEach((x) => { if (x !== d) x.open = false; }); }));
  $$("[data-prio]", dr).forEach((b) => b.onclick = () => { closePops(); if (b.dataset.prio !== (t.priority || "B")) edit({ priority: b.dataset.prio }); });
  // title: edits in place; Enter saves, Esc restores
  const title = $(".td-title", dr);
  title.onkeydown = (e) => {
    if (e.key === "Enter") { e.preventDefault(); title.blur(); }
    if (e.key === "Escape") { e.stopPropagation(); title.textContent = t.title; title.blur(); }
  };
  title.onblur = () => {
    const v = title.textContent.replace(/\s+/g, " ").trim();
    if (!v) { title.textContent = t.title; return; }
    if (v !== t.title) edit({ title: v }, () => toast("Title saved"));
  };
  // description
  const openDesc = () => { board.editing = t.id; dr._html = null; renderDrawer(state.project); const ta = $("#tk-desc", dr); ta?.focus(); ta?.setSelectionRange(ta.value.length, ta.value.length); };
  on("#tk-desc-view", openDesc);
  const dv = $("#tk-desc-view", dr); if (dv) dv.onkeydown = (e) => { if (e.key === "Enter") openDesc(); };
  const closeDesc = () => { board.editing = ""; renderDrawer(state.project); };
  const saveDesc = () => { const v = $("#tk-desc", dr).value; if (v.trim() === t.description.trim()) closeDesc(); else edit({ description: v }, () => { board.editing = ""; }); };
  on("#tk-desc-save", saveDesc);
  on("#tk-desc-cancel", closeDesc);
  const ta = $("#tk-desc", dr);
  if (ta) ta.onkeydown = (e) => {
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); saveDesc(); }
    if (e.key === "Escape") { e.stopPropagation(); closeDesc(); }
  };
  // acceptance criteria
  const crit = $("#tk-crit", dr);
  if (crit) crit.onkeydown = (e) => {
    if (e.key !== "Enter" || !crit.value.trim()) return;
    e.preventDefault();
    const v = crit.value.trim(); crit.value = "";
    edit({ acceptance: [...t.acceptance, v] });
  };
  $$("[data-crit-del]", dr).forEach((b) => b.onclick = () => edit({ acceptance: t.acceptance.filter((_, i) => i !== +b.dataset.critDel) }));
  // banner, comments, composer
  $$("[data-jump]", dr).forEach((b) => b.onclick = () => {
    board.dtab = "overview"; renderDrawer(state.project);
    const el = document.getElementById(b.dataset.jump);
    if (el) { el.scrollIntoView({ behavior: "smooth", block: "start" }); el.classList.add("flash"); setTimeout(() => el.classList.remove("flash"), 1200); }
  });
  on("[data-jump-compose]", () => $("#tk-comment", dr).focus());
  const give = $(".wk-give > summary", dr);
  if (give?.getAttribute("aria-disabled")) give.onclick = (e) => { e.preventDefault(); toast(give.title); };
  on("#tk-give", () => {
    const joins = Boolean(lanesOf(state.project)[t.feature]);
    send(`${base}/work`, { note: $("#tk-give-note", dr).value.trim() }, "POST",
      () => toast(joins ? `${t.id}: back in ${t.feature}'s lane` : `${t.id}: worker started`));
  });
  const box = $("#tk-comment", dr);
  const grow = () => { box.style.height = "auto"; box.style.height = `${Math.min(box.scrollHeight, 160)}px`; };
  if (box.value) grow();
  box.oninput = grow;
  const post = () => {
    const text = box.value.trim(); if (!text) return;
    box.value = ""; box.style.height = "";
    send(`${base}/comments`, { text }, "POST", () => toast("Comment added"));
  };
  on("#tk-comment-add", post);
  box.onkeydown = (e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); post(); } };
}

document.addEventListener("click", (e) => {  // a click outside a drawer popover closes it
  if (!e.target.closest?.(".td-pop")) $$("#ticket-drawer .td-pop[open]").forEach((d) => { d.open = false; });
});
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape" || !board.open || e.target.closest?.("input, textarea, select, [contenteditable]")) return;
  const pop = $("#ticket-drawer .td-pop[open]");
  if (pop) { pop.open = false; return; }
  board.open = ""; board.editing = ""; renderBoard();
});
// A new ticket of a story; its panel opens right away for the details.
async function newTicket(feature) {
  const title = prompt("Title of the new ticket"); if (!title?.trim()) return;
  state.project = await api(`/api/projects/${state.pid}/tickets`, { method: "POST", body: { title, feature } });
  board.open = state.project.tickets.at(-1)?.id || ""; board.editing = board.open; board.focusTitle = board.open;
  renderBoard();
}
// The ticket opens over the tab you are on.
function openTicket(id) { board.open = id; renderBoard(); }
Object.assign(window, { openTicket, newTicket, renderBoard });
