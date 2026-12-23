// The Requirements tab: the requirement files with what you agree (reqfiles.js), and where every agreed requirement
// stands, what needs attention first, with one of them open beside the table. They are written in a chat.
// Uses helpers from app.js ($, $$, esc, setHtml, reqState, workingReq, paneHead), agents.js and lanes.js.

const rv = { pid: null, cur: null, filter: "all" };
const RV_FILTERS = [["all", "All"], ["fail", "Failing"], ["running", "Running"], ["pass", "Verified"], ["pending", "Not verified"]];
const RV_ORDER = ["fail", "running", "partial", "pass", "locked", "writing", "none"];

// ---- what the checks of a requirement say
// The tests inside the output of a locked check (pytest, node --test, unittest): {ok, bad, passed: [names],
// failed: [{name, why}]}, or null when the output is of another kind.
function parseTests(output) {
  const text = (output || "").replace(/\x1b\[[\d;]*m/g, "");
  const all = (re) => [...text.matchAll(re)], uniq = (xs) => [...new Map(xs.map((x) => [x.name || x, x])).values()];
  const sum = all(/^=*\s*((?:\d+ [a-z]+,? ?)+) in [\d.]+s.*$/gm).pop()?.[1];
  if (sum && /passed|failed|error/.test(sum)) {
    const n = (word) => +(sum.match(new RegExp(`(\\d+) ${word}`)) || [])[1] || 0;
    return { ok: n("passed"), bad: n("failed") + n("error"), passed: [],
      failed: uniq(all(/^(?:FAILED|ERROR) (\S+?)(?: - (.*))?$/gm).map((m) => ({ name: m[1].split("::").pop(), why: m[2] || "" }))) };
  }
  const node = (word) => all(new RegExp(`^(?:#|ℹ) ${word} (\\d+)$`, "gm")).pop()?.[1];
  if (node("pass") !== undefined) {
    const names = (mark) => uniq(all(new RegExp(`^\\s*(?:${mark}) (.+?)(?: \\([\\d.]+ms\\))?$`, "gm")).map((m) => m[1]).filter((x) => x !== "failing tests:"));
    return { ok: +node("pass"), bad: +(node("fail") || 0), passed: names("ok \\d+ -|✔"), failed: names("not ok \\d+ -|✖").map((name) => ({ name, why: "" })) };
  }
  const ran = text.match(/^Ran (\d+) tests?/m);
  if (!ran) return null;
  const bad = [...(text.match(/^FAILED \((.*)\)/m)?.[1] || "").matchAll(/(?:failures|errors)=(\d+)/g)].reduce((a, m) => a + +m[1], 0);
  return { ok: Math.max(0, +ran[1] - bad), bad, passed: [], failed: uniq(all(/^(?:FAIL|ERROR): (\S+)/gm).map((m) => ({ name: m[1], why: "" }))) };
}
// "test_plan_persists[a]" reads as "Plan persists"; a name that already is a sentence stays.
function testTitle(name) {
  if (/\s/.test(name)) return name;
  const words = name.replace(/^test_?/i, "").replace(/\[.*$/, "").replace(/_+/g, " ").trim();
  return words ? words[0].toUpperCase() + words.slice(1) : name;
}
const lastLine = (s) => (s || "").trim().split("\n").pop().slice(0, 200);

// All checks of a requirement as far as they ran, the locked test's own tests and the reviewer's verdict:
// {ok, bad, total, fails: [{name, detail, more, test}], passes: [names]}.
function reqChecks(r) {
  const { check, verdict } = r.result || {}, out = { ok: 0, bad: 0, fails: [], passes: [] };
  if (check) {
    const t = parseTests(check.output) || { ok: 0, bad: 0, passed: [], failed: [] };
    const more = (check.output || "").slice(-2500);
    out.ok = t.ok || (check.passed ? 1 : 0);
    out.bad = check.passed ? 0 : Math.max(1, t.bad);
    out.passes = t.passed.length ? t.passed.map(testTitle) : out.ok ? [t.ok ? `${t.ok} test${t.ok === 1 ? "" : "s"} of the locked check` : "Locked test"] : [];
    if (!check.passed) {
      out.fails = t.failed.map((f) => ({ name: testTitle(f.name), detail: [f.name, f.why].filter(Boolean).join(" · "), more, test: f.name }));
      if (!out.fails.length) out.fails = [{ name: out.bad > 1 ? `${out.bad} tests fail` : "Locked test", detail: lastLine(check.output) || `exit ${check.exit}`, more }];
    }
  }
  if (verdict) {
    if (verdict.passed) { out.ok += 1; out.passes.push("Independent review"); }
    else { out.bad += 1; out.fails.push({ name: "Independent review", detail: verdict.evidence || "", more: verdict.fix_instructions ? `Fix: ${verdict.fix_instructions}` : "", prose: true }); }
  }
  return { ...out, total: out.ok + out.bad };
}

// ---- where a requirement stands
const mentions = (text, id) => new RegExp(`\\b${id}\\b`).test(text || "");
// {kind: one of RV_ORDER, text: the line under its name}.
function reqStanding(p, r) {
  const busy = p.running ? Object.entries(lanesOf(p)).find(([, w]) => mentions(w.detail, r.id)) : null;
  const f = busy && featuresOf(p).find((x) => x.id === busy[0]);
  if (busy?.[1].step === "write_tests") return { kind: "writing", text: `QA writing checks in ${busy[0]}` };
  if (f) return { kind: "running", text: `${agentLabel(laneStage(p, f).agent || "verifier")} running in ${f.id}` };
  const st = reqState(r, workingReq());
  if (st === "working") return { kind: "running", text: "Being worked on now" };
  if (st === "fail") { const n = reqChecks(r).bad; return { kind: "fail", text: `Failing${n ? ` · ${n} check${n === 1 ? "" : "s"}` : ""}` }; }
  if (st === "pass") {
    const lanes = lanesOfReq(p, r.id), over = lanes.filter((x) => laneStage(p, x).at >= AT.end), ahead = lanes.filter((x) => !over.includes(x));
    const ids = (xs) => xs.map((x) => x.id).join(", ");
    return over.length && ahead.length ? { kind: "partial", text: `Verified in ${ids(over)} · pending in ${ids(ahead)}` } : { kind: "pass", text: "Verified" };
  }
  if (r.check?.command) return { kind: "locked", text: "Checks locked · not run yet" };
  return r.verification === "review" ? { kind: "locked", text: "Judged by the Reviewer · not run yet" } : { kind: "none", text: "No test yet" };
}
const rvMatch = (key, kind) => key === "all" || key === kind || (key === "pending" && ["partial", "locked", "writing", "none"].includes(kind));

// ---- the table
function rvChecksCell(r, st) {
  const c = reqChecks(r), pct = (n) => c.total ? n / c.total * 100 : 0, ahead = !c.total && st.kind === "locked";
  const text = c.total ? `${c.ok} / ${c.total} pass` : st.kind === "writing" ? "being written" : ahead ? "not run yet" : "none yet";
  return `<span class="rq-checks"><span class="rq-track ${c.total || ahead ? "" : "none"}"><i class="ok" style="width:${pct(c.ok)}%"></i><i class="bad" style="width:${pct(c.bad)}%"></i></span><small>${text}</small></span>`;
}
function rvLanes(p, r) {
  const fs = lanesOfReq(p, r.id);
  if (!fs.length) return `<span class="rq-none">not planned</span>`;
  return fs.map((f) => `<button class="lane-chip" data-lane="${esc(f.id)}" title="${esc(`${f.id} is at ${laneStage(p, f).label}`)}">${laneSquare(p, f)}${esc(f.id)} <em>${esc(laneStage(p, f).label)}</em></button>`).join("");
}
function rvRow(p, r, st) {
  return `<div class="rq-row ${r.id === rv.cur ? "active" : ""} st-${st.kind}" data-id="${esc(r.id)}" role="button" tabindex="0">
    <b class="rq-id">${esc(r.id)}</b>
    <span class="rq-what"><span class="rq-name">${esc(r.title)}</span><em>${esc(st.text)}</em></span>
    <span class="rq-lanes">${rvLanes(p, r)}</span>${rvChecksCell(r, st)}</div>`;
}

// ---- the open requirement
// The ticket that repairs a failing check: the open one that names its test, else the newest open one for the requirement.
function ticketFor(p, r, fail) {
  const open = (p.tickets || []).filter((t) => (t.requirements || []).includes(r.id) && !["done", "cancelled"].includes(t.status));
  return (fail.test && open.find((t) => `${t.title} ${t.description}`.includes(fail.test))) || open[open.length - 1];
}
const RV_CROSS = `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg>`;
const RV_TICK = `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12l5 5L20 7"/></svg>`;
function rvFail(p, r, c) {
  const t = ticketFor(p, r, c);
  const line = `${RV_CROSS}<div><strong>${esc(c.name)}</strong>${c.detail ? `<span class="${c.prose ? "" : "mono"}">${esc(c.detail)}</span>` : ""}</div>${
    t ? `<button class="rd-tk" data-ticket="${esc(t.id)}" data-feature="${esc(t.feature)}" title="${esc(t.title)}">${esc(t.id)}</button>` : ""}`;
  return c.more ? `<details class="rd-fail"><summary class="rd-check bad" title="Show the output">${line}</summary><pre>${esc(c.more)}</pre></details>` : `<div class="rd-check bad">${line}</div>`;
}
// The stubs that serve a requirement: what its entry points (the plan's links) reach over their calls.
function reqStubs(p, r) {
  const { stubs = {}, links = {}, calls = {} } = p.stub_plan || {}, names = [r.id, r.file], seen = new Set();
  const todo = Object.keys(links).filter((e) => links[e].some((x) => names.includes(x)));
  while (todo.length) { const n = todo.pop(); if (seen.has(n)) continue; seen.add(n); todo.push(...(calls[n] || [])); }
  return [...seen].filter((n) => stubs[n]).sort().map((name) => ({ name, ...stubs[name] }));
}
function rvStubs(p, r) {
  const all = reqStubs(p, r), filled = all.filter((s) => s.state === "filled").length;
  return all.length ? `<div class="rd-sec"><div class="cap-row"><span class="cap">Signatures</span><span class="rd-sum"><b class="ok">${filled}</b> of ${all.length} filled</span></div>
      ${all.map((s) => `<details class="rd-good"><summary><span class="mono">${esc(stubShort(s.name))}</span> <em>${esc(s.state)}</em></summary><pre>${esc(s.signature)}</pre></details>`).join("")}</div>` : "";
}
function rvPaneHtml(p, r) {
  const st = reqStanding(p, r), c = reqChecks(r), tone = { fail: "fail", pass: "pass", running: "working" }[st.kind] || "open";
  const lanes = lanesOfReq(p, r.id).map((f) => {
    const at = laneStage(p, f);
    return `<button class="rd-lane" data-lane="${esc(f.id)}"><b>${esc(f.id)}</b><span>${esc(laneName(f))}</span>${at.agent ? agentAvatar(at.agent, "xs") : ""}
      <em class="${at.agent ? `ag ag-${agentKey(at.agent)}` : ""}">${esc(at.label)}${f.rounds ? ` · round ${f.rounds}` : ""}</em></button>`;
  }).join("") || `<p>No lane yet: it gets one when the loop runs.</p>`;
  const locked = r.check?.command ? `<span class="rd-lock" title="Checks are locked: the Builder cannot change them">${LOCK_ICON}Locked by QA</span>` : "";
  return paneHead(r.id, r.title, tone, st.text, r.description ? `<p>${esc(r.description)}</p>` : "", locked)
    + `<div class="rd-sec"><span class="cap">Examples</span><ul class="rd-crit">${(r.acceptance_criteria || []).map((x) => `<li>${esc(x)}</li>`).join("")}</ul></div>
    <div class="rd-sec"><span class="cap">In lane</span>${lanes}</div>${rvStubs(p, r)}
    <div class="rd-sec"><div class="cap-row"><span class="cap">Acceptance checks</span>${c.total ? `<span class="rd-sum"><b class="ok">${c.ok}</b> pass · <b class="bad">${c.bad}</b> fail</span>` : ""}</div>
      ${c.fails.map((x) => rvFail(p, r, x)).join("")}
      ${c.ok ? `<details class="rd-good"><summary>${RV_TICK}${c.ok} passing check${c.ok === 1 ? "" : "s"}</summary><ul>${c.passes.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></details>` : ""}
      ${c.total ? "" : `<p>${esc(st.kind === "none" ? "QA writes the checks before any code." : st.text)}</p>`}</div>
    <div class="rd-foot"><button class="hbtn primary" data-rv="ask">Ask about this</button>${
      r.check?.command ? `<button class="hbtn" data-rv="dispute">Dispute a check</button>` : ""}</div>`;
}
// A new chat about a requirement, with a first line the user can change before sending it.
async function askAbout(text) {
  await newSession("ask");
  $("#chat-input").value = text; $("#chat-input").focus();
}

function bindRequirements(list) {
  const ticket = (b) => b.onclick = (e) => { e.preventDefault(); e.stopPropagation(); window.openTicket?.(b.dataset.ticket); };
  $$("#rv-filter [data-filter]").forEach((b) => b.onclick = () => { rv.filter = b.dataset.filter; renderRequirements(); });
  $$("#rv-list [data-id]").forEach((el) => {
    el.onclick = () => { rv.cur = el.dataset.id; renderRequirements(); };
    el.onkeydown = (e) => { if (e.target === el && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); el.click(); } };
  });
  $$("#rv-list [data-lane], #rv-pane [data-lane]").forEach((b) => b.onclick = (e) => { e.stopPropagation(); openLane(b.dataset.lane); });
  $$("#rv-pane [data-ticket]").forEach(ticket);
  $$("#rv-pane [data-rv]").forEach((b) => b.onclick = guard(() => {
    const r = list.find((x) => x.id === rv.cur);
    return askAbout(b.dataset.rv === "ask" ? `About ${r.id} (${r.title}): ` : `I think the locked check of ${r.id} (${r.title}) is wrong, because `);
  }));
  const chat = $("#rv-list [data-go-chat]"); if (chat) chat.onclick = () => newSession("requirements");
}

function renderRequirements() {
  const p = state.project; if (!p) return;
  const list = p.requirements;
  if (rv.pid !== p.id) Object.assign(rv, { pid: p.id, cur: null, filter: "all" });
  const st = Object.fromEntries(list.map((r) => [r.id, reqStanding(p, r)]));
  const rank = (r) => RV_ORDER.indexOf(st[r.id].kind);
  const shown = list.filter((r) => rvMatch(rv.filter, st[r.id].kind)).sort((a, b) => rank(a) - rank(b));
  // One requirement is always open: the one that was picked, else the first, which needs attention most.
  if (shown.length && !shown.some((r) => r.id === rv.cur)) rv.cur = shown[0].id;
  const cur = list.find((r) => r.id === rv.cur);
  setHtml($("#rv-filter"), RV_FILTERS.map(([k, label]) =>
    `<button class="${rv.filter === k ? "on" : ""}" data-filter="${k}" aria-pressed="${rv.filter === k}">${label} <span>${list.filter((r) => rvMatch(k, st[r.id].kind)).length}</span></button>`).join(""));
  setHtml($("#rv-list"), list.length ? `<div class="rq-table"><div>
      <div class="rq-head"><span>ID</span><span>Requirement</span><span>In lane</span><span>Checks</span></div>
      ${shown.map((r) => rvRow(p, r, st[r.id])).join("") || `<p class="rq-empty">No requirement is in this state.</p>`}</div></div>`
    : `<div class="rq-start"><strong>Nothing is agreed yet</strong><p>In a chat, @requirements asks what the product must do and writes it down. A story you agree here is built.</p>
      <div class="title-actions"><button class="hbtn primary" data-go-chat>Chat about the requirements</button></div></div>`);
  const pane = $("#rv-pane");
  $("#rv-detail").hidden = !cur;
  if (cur) {
    if (pane.dataset.req !== cur.id) pane._html = null;  // another requirement: nothing unfolded from the last one
    if (pane._html === null) pane.innerHTML = "";
    setHtml(pane, rvPaneHtml(p, cur));
    pane.dataset.req = cur.id;
  }
  bindRequirements(list);
  if (state.tab === "requirements") { window.renderPhone?.(); window.loadReqFiles?.(); }
}
function showRequirement(id) {
  if (isPhone()) return showPhoneReq(id);
  rv.cur = id; rv.filter = "all";
  if (state.tab !== "requirements") switchTab("requirements"); else renderRequirements();
}
$("#btn-write-req").onclick = guard(() => newSession("requirements"));
Object.assign(window, { renderRequirements, showRequirement });
