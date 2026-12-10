// Overview tab: four numbers (requirements, tickets, quality gates, loop), the features in order (marking those
// being built right now), and a readable
// activity list beside the board (board.js). The raw log with every tool call opens in a dialog.
// Uses helpers from app.js ($, $$, esc, state, setHtml, clock) and board.js (showFeature).

const ovPct = (n, d) => d ? Math.round(n / d * 100) : 0;
const ovPlural = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

function statCard(label, value, of, fill, tone, note) {
  return `<div class="ov-stat"><span class="ov-stat-label">${label}</span>
    <span class="ov-stat-value">${value}<span> ${of}</span></span>
    <div class="ov-bar"><i class="${tone}" style="width:${fill}%"></i></div>
    <span class="ov-stat-note">${note}</span></div>`;
}

function statsHtml(p) {
  const reqs = p.requirements || [], tickets = p.tickets || [];
  const passed = reqs.filter((r) => r.result?.passed).length;
  const failing = reqs.filter((r) => r.result && !r.result.passed).length;
  const untested = reqs.filter((r) => !r.result && !r.check?.command && r.verification !== "review").length;
  const done = tickets.filter((t) => t.status === "done").length;
  const rework = tickets.filter((t) => ["reopened", "failed"].includes(t.status)).length;
  const blocked = tickets.filter((t) => t.status === "blocked").length;
  const gates = Object.entries(p.gates || {}).filter(([, g]) => g && !g.skipped && g.passed != null);
  const okGates = gates.filter(([, g]) => g.passed).length;
  const bad = gates.filter(([, g]) => !g.passed).map(([k]) => k);
  const rounds = (p.history || []).length, max = p.max_iterations;
  const join = (bits, none) => bits.filter(Boolean).join(" · ") || none;
  return statCard("Requirements verified", passed, `/ ${reqs.length}`, ovPct(passed, reqs.length), "ok",
    join([failing && `${failing} failing review`, untested && `${untested} without a test yet`], reqs.length ? "all verified" : "no requirements yet"))
    + statCard("Tickets done", done, `/ ${tickets.length}`, ovPct(done, tickets.length), "run",
      join([rework && `${rework} need${rework === 1 ? "s" : ""} rework`, blocked && `${blocked} blocked`], tickets.length ? "nothing held up" : "planned when the loop runs"))
    + statCard("Quality gates", okGates, `/ ${gates.length}`, ovPct(okGates, gates.length), "ok",
      bad.length ? `${bad.map((k) => k[0].toUpperCase() + k.slice(1)).join(", ")} gate${bad.length === 1 ? "" : "s"} failing` : gates.length ? "all passing" : "checked after the first build")
    + statCard("Loop", p.iteration || 0, max ? `/ ${max} iterations` : "iterations", max ? ovPct(p.iteration || 0, max) : 0, "idle",
      rounds ? `${ovPlural(rounds, "verification round")} so far` : "not run yet");
}

const FEAT_LABEL = { done: "done", active: "active", todo: "planned", carried: "finished with open stories" };
function featuresHtml(p) {
  const fs = p.plan?.features || [];
  if (!fs.length) return "";
  const active = fs.filter((x) => x.status === "active"), todo = fs.filter((x) => x.status === "todo");
  const lanes = p.running ? p.lanes || {} : {};  // features being built right now, each in its own clone and sandbox
  const building = Object.keys(lanes).length;
  const sub = [active.length && `${active.map((x) => x.id).join(", ")} active`, building && `${building} building now`, todo.length && `${ovPlural(todo.length, "feature")} planned`,
    fs.filter((x) => x.status === "done").length && `${fs.filter((x) => x.status === "done").length} done`].filter(Boolean).join(" · ");
  return `<div class="ov-card-head"><h2>Features</h2><span class="ov-sub">${esc(sub)}</span></div>
    <ol class="ov-track">${fs.map((x) => {
      const st = FEAT_LABEL[x.status] || x.status;
      const round = x.status === "active" && x.rounds ? ` · round ${x.rounds}` : "";
      const w = lanes[x.id] ? " · building" : "";
      return `<li><button class="ov-feat ${esc(x.status)}" data-feature="${esc(x.id)}" title="Open ${esc(x.id)}'s board">
        <span class="ov-feat-st">${esc(x.id)} · ${esc(st)}${round}${esc(w)}</span><span class="ov-feat-title">${esc(x.goal)}</span></button></li>`;
    }).join("")}</ol>`;
}

function renderOverview(p) {
  setHtml($("#ov-stats"), statsHtml(p));
  const feats = featuresHtml(p);
  $("#ov-features").hidden = !feats;
  if (setHtml($("#ov-features"), feats)) $$("#ov-features [data-feature]").forEach((b) => b.onclick = () => window.showFeature?.(b.dataset.feature));
}

// ---- activity: what happened, in words. Tool calls and their results stay in the full log.
const QUIET = new Set(["tool", "tool_result", "queue", "setup", "summary"]);
const KIND_AGENT = { check: "verifier", verdict: "reviewer", gate: "qa", dispute: "qa", warn: "qa", info: "qa", concept: "thinker",
  requirements: "realist", plan: "architect", feature: "scrum", iteration: "loop", phase: "loop", error: "loop", clarification: "agent" };
const TARGET = /\b(?:REQ|TKT|US|CLR)-\d+\b|\bF\d+\b/;
const activity = { items: [] };

function activityItem(e) {
  if (QUIET.has(e.kind) || !e.text) return null;
  let agent = "", target = "", text = String(e.text).trim();
  const by = text.match(/^(TKT-\d+) · ([a-z]+)(?::[\w-]+)?: ([\s\S]*)$/);  // comments: "TKT-1 · builder:TKT-1: …"
  if (by) [, target, agent, text] = by;
  else if (e.role) [agent, target = ""] = String(e.role).split(":");
  agent = agent || KIND_AGENT[e.kind] || "loop";
  target = target || e.req || (text.match(TARGET) || [])[0] || "";
  if (target && text.startsWith(target)) text = text.slice(target.length).replace(/^[\s:·]+/, "");
  return { t: e.t, agent, target, text: text.split("\n")[0].slice(0, 220), kind: e.kind, passed: e.passed };
}

function addActivity(events) {
  for (const e of events) {
    if (e.session && $("#log-hide-chat").checked) continue;
    const it = activityItem(e);
    const last = activity.items.at(-1);
    if (it && !(last && last.text === it.text && last.target === it.target)) activity.items.push(it);
  }
  activity.items = activity.items.slice(-60);
  renderActivity();
}

function renderActivity() {
  const rows = activity.items.slice(-14).reverse();
  setHtml($("#ov-events"), rows.map((e) => `<li class="${e.passed === false ? "bad" : ""}"><time>${esc(clock(e.t))}</time>
      <div><span class="ov-who"><b class="ag ag-${esc(e.agent)}">${esc(e.agent)}</b> ${e.target ? `<span>${esc(e.target)}</span>` : ""}</span>
      <span class="ov-what">${esc(e.text)}</span></div></li>`).join("") || `<li class="ov-none">Nothing yet. Run the loop and the agents report here.</li>`);
}

function resetActivity() { activity.items = []; renderActivity(); }

$("#log-open").onclick = (e) => { e.preventDefault(); $("#log-dlg").showModal(); const log = $("#log"); log.scrollTop = log.scrollHeight; };
$("#log-close").onclick = () => $("#log-dlg").close();
$("#log-dlg").addEventListener("click", (e) => { if (e.target === $("#log-dlg")) $("#log-dlg").close(); });  // the backdrop
Object.assign(window, { renderOverview, addActivity, resetActivity });
