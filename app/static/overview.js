// The activity list on the Tickets tab: what happened, in words, beside the tickets (board.js). The raw log with every
// tool call opens in a dialog.
// Uses helpers from app.js ($, esc, setHtml, clock).

// Tool calls and their results stay in the full log.
const QUIET = new Set(["tool", "tool_result", "queue", "setup", "summary"]);
const KIND_AGENT = { check: "verifier", verdict: "reviewer", gate: "verifier", dispute: "qa", warn: "qa", info: "qa", concept: "thinker",
  requirements: "realist", plan: "architect", feature: "scrum", iteration: "loop", phase: "loop", error: "loop", clarification: "agent" };
const TARGET = /\b(?:REQ|TKT|US|CLR)-\d+\b|\bF\d+\b/;
const activity = { items: [], raw: [] };  // raw: the events of agents on a ticket, for a lane's raw log (lanepanel.js)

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
    if (/:TKT-\d+$/.test(e.role || "")) activity.raw.push(e);
    const it = activityItem(e);
    const last = activity.items.at(-1);
    if (it && !(last && last.text === it.text && last.target === it.target)) activity.items.push(it);
  }
  activity.items = activity.items.slice(-60);
  activity.raw = activity.raw.slice(-3000);
  renderActivity();
}

function renderActivity() {
  const rows = activity.items.slice(-14).reverse();
  setHtml($("#ov-events"), rows.map((e) => `<li class="${e.passed === false ? "bad" : ""}"><time>${esc(clock(e.t))}</time>
      <div><span class="ov-who">${agentAvatar(e.agent, "sm")}${agentNameHtml(e.agent)} ${e.target ? `<span>${esc(e.target)}</span>` : ""}</span>
      <span class="ov-what">${esc(e.text)}</span></div></li>`).join("") || `<li class="ov-none">Nothing yet. Run the loop and the agents report here.</li>`);
}

function resetActivity() { activity.items = []; activity.raw = []; renderActivity(); }

$("#log-open").onclick = (e) => { e.preventDefault(); $("#log-dlg").showModal(); const log = $("#log"); log.scrollTop = log.scrollHeight; };
$("#log-close").onclick = () => $("#log-dlg").close();
$("#log-dlg").addEventListener("click", (e) => { if (e.target === $("#log-dlg")) $("#log-dlg").close(); });  // the backdrop
Object.assign(window, { addActivity, resetActivity });
