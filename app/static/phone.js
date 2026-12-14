// The phone layout (up to 760 px wide): a head per screen, the tab bar at the bottom, and the screens that differ from
// the desktop page instead of only narrowing it: Projects, the lanes as cards, one lane, the requirements in groups
// with a sheet for the open one. Chat and Sandboxes reuse the desktop markup (style.css, "phone").
// The Projects screen is also what the logo opens on a tablet, where the sidebar is only a rail.
// Uses helpers from app.js ($, $$, esc, api, guard, state, setHtml, dur), agents.js, lanes.js and requirements.js.

const PHONE = matchMedia("(max-width: 760px)");
const HOME = matchMedia("(max-width: 1200px)");  // where the sidebar is a rail or gone
const isPhone = () => PHONE.matches;
const ph = { pid: null, lane: null, more: false, done: false, filter: "all", req: null };
const svgIcon = (d, w = 2.2) => `<svg class="mi" viewBox="0 0 24 24" aria-hidden="true" style="stroke-width:${w}"><path d="${d}"/></svg>`;
const IC = { back: "M15 6l-6 6 6 6", go: "M9 6l6 6-6 6", plus: "M12 5v14M5 12h14", list: "M4 6h16M4 12h16M4 18h10", down: "M6 9l6 6 6-6",
  close: "M6 6l12 12M18 6L6 18", tick: "M5 12l5 5L20 7", cross: "M7 7l10 10M17 7L7 17", clock: "M12 7v5l3 2", lock: "M8 11h8v7H8zM10 11V9a2 2 0 0 1 4 0v2", bang: "M12 8v5M12 16h.01",
  logo: "M17 2l4 4-4 4M3 11V9a3 3 0 0 1 3-3h15M7 22l-4-4 4-4M21 13v2a3 3 0 0 1-3 3H3" };
const PH_TABS = [["features", "Lanes", "M4 6h16M4 12h16M4 18h16M8 4v4M14 10v4M10 16v4"],
  ["requirements", "Reqs", "M9 6h11M9 12h11M9 18h11M4 6l1 1 2-2M4 12l1 1 2-2M4 18l1 1 2-2", "#req-count", "bad"],
  ["chat", "Chat", "M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.4A8 8 0 1 1 21 12z", "#chat-waiting", "wait"],
  ["demo", "Sandbox", "M3 4h18v12H3zM8 20h8M12 16v4"]];
const PH_MORE = [["code", "Code"], ["exploitation", "Exploitation"], ["stories", "Stories"], ["guidance", "Guidance"], ["quality", "Quality"], ["usage", "Usage"]];

// ---- the sheet that slides up from the bottom: a requirement, or the actions behind a title
function openSheet(html, label) {
  const d = $("#m-sheet");
  d.setAttribute("aria-label", label);
  const body = $("#m-sheet-body"); body._html = null;
  setHtml(body, `<i class="m-grip"></i>${html}`);
  if (!d.open) d.showModal();
  $$("[data-close]", d).forEach((b) => b.onclick = closeSheet);
  return body;
}
function closeSheet() { if ($("#m-sheet").open) $("#m-sheet").close(); }
$("#m-sheet").onclick = (e) => { if (e.target === e.currentTarget) closeSheet(); };
$("#m-sheet").onclose = () => { ph.req = null; };
// A list of actions: [label, what it does, tone].
function openMenu(title, items) {
  const body = openSheet(`<h2>${esc(title)}</h2><div class="m-rows">${items.map(([label, , tone], i) =>
    `<button class="${tone || ""}" data-i="${i}"><span>${esc(label)}</span>${tone ? "" : svgIcon(IC.go)}</button>`).join("")}</div>`, title);
  $$("[data-i]", body).forEach((b) => b.onclick = () => { closeSheet(); items[+b.dataset.i][1](); });
}

// ---- the head of a project screen: back, what you look at (its name opens what has no tab), one action
function phoneHead(p) {
  const q = $("#workers-busy").textContent.trim(), st = $("#loop-status");
  const act = (id) => { const b = $(id); return b.hidden ? "" : `<button class="hbtn ${b.classList.contains("primary") ? "primary" : ""}" data-press="${id}" ${b.disabled ? "disabled" : ""}>${esc(b.textContent)}</button>`; };
  const name = { title: esc(p.name), menu: "pages" };
  if (state.tab === "features") {
    const f = phoneLane(p);
    if (f) return { title: `<b class="mono">${esc(f.id)}</b> · ${esc(laneName(f))}`, sub: laneSub(p, f), back: "lane" };
    return { ...name, sub: `<span class="${esc(st.className)}">${st.innerHTML}</span>${q ? `<span> · ${esc(q)}</span>` : ""}`, act: act("#btn-stop") || act("#btn-build") };
  }
  if (state.tab === "requirements") return { title: "Requirements", sub: esc(p.name), menu: "pages", act: `<button class="m-sq" data-press="#btn-change" aria-label="Request a change">${svgIcon(IC.plus)}</button>` };
  if (state.tab === "chat" && state.sid && state.session) return { title: esc(state.session.title), sub: $("#chat-refs").innerHTML || esc(p.name), menu: "chat",
    act: `<button class="m-sq" data-chats aria-label="All chats">${svgIcon(IC.list)}</button>` };
  if (state.tab === "chat") return { title: "Chat", sub: esc(p.name), menu: "pages" };
  if (state.tab === "demo") { const d = demo.data; return { title: "Sandboxes", sub: d ? `${d.in_use}${d.limit ? ` of ${d.limit}` : ""} in use, over all projects` : esc(p.name), menu: "pages" }; }
  return { title: esc((PH_MORE.find(([k]) => k === state.tab) || ["", p.name])[1]), sub: esc(p.name), menu: "pages" };
}
function renderPhone() {
  const p = state.project;
  if (!isPhone() || !p || state.page !== "project") return;
  if (ph.pid !== p.id) Object.assign(ph, { pid: p.id, lane: ph.pid ? null : ph.lane, more: false, done: false, filter: "all", req: null });
  const h = phoneHead(p), inner = `<h1>${h.title}</h1>${h.menu ? svgIcon(IC.down, 2.4) : ""}`;
  if (setHtml($("#m-head"), `<button class="m-back" data-back="${h.back || "home"}" aria-label="${h.back ? "Back to lanes" : "All projects"}">${svgIcon(IC.back)}</button>
      <div class="m-title">${h.menu ? `<button data-menu="${h.menu}">${inner}</button>` : inner}<div class="m-sub">${h.sub}</div></div>${h.act || ""}`)) bindHead();
  setHtml($("#ph-tabs"), PH_TABS.map(([k, label, icon, badge, tone]) => {
    const n = badge && !$(badge).hidden ? $(badge).textContent : "", on = k === state.tab;
    return `<button data-ptab="${k}" ${on ? 'aria-current="page"' : ""}>${svgIcon(icon, on ? 2.3 : 1.8)}${label}${n ? `<i class="${tone}">${esc(n)}</i>` : ""}</button>`;
  }).join(""));
  if (state.tab === "features") renderPhoneLanes(p);
  if (state.tab === "requirements") renderPhoneReqs(p);
}
function bindHead() {
  const head = $("#m-head"), on = (sel, fn) => $$(sel, head).forEach((b) => b.onclick = () => fn(b));
  on("[data-back]", (b) => b.dataset.back === "lane" ? showPhoneLane(null) : showPage("empty"));
  on("[data-press]", (b) => $(b.dataset.press).click());
  on("[data-chats]", () => { state.sid = null; state.session = null; loadSessions(); syncHash(); renderPhone(); });
  on("[data-lane]", (b) => openLane(b.dataset.lane));
  on("[data-req]", (b) => openReq(b.dataset.req));
  on("[data-menu]", (b) => b.dataset.menu === "chat" ? chatMenu() : openMenu(state.project.name, [...PH_MORE.map(([k, label]) => [label, () => switchTab(k)]), ["Full log", () => $("#log-open").click()]]));
}
// What the conversation's head and composer offer on the desktop.
function chatMenu() {
  const press = (id, label, tone) => $(id).hidden ? [] : [[label || $(id).textContent, () => $(id).click(), tone]];
  openMenu(state.session.title, [...press("#btn-start-impl"), ...press("#btn-chat-attach", "Attach a file"), ...press("#btn-done-session"), ["New chat", () => $("#btn-new-chat").click()], ...press("#btn-del-session", "", "danger")]);
}
$("#ph-tabs").onclick = (e) => {
  const b = e.target.closest("[data-ptab]"); if (!b) return;
  if (b.dataset.ptab === state.tab && state.tab === "features" && ph.lane) return showPhoneLane(null);
  if (b.dataset.ptab === "features") ph.lane = null;
  switchTab(b.dataset.ptab);
};

// ---- Projects
async function renderHome() {
  if (!HOME.matches) return;
  // Asking for the servers calls each of them, so that happens once per page load.
  if (ph.servers === undefined) { ph.servers = null; api("/api/models/servers").then((m) => { ph.servers = m.servers.length; renderHome(); }).catch(() => {}); }
  const all = await api("/api/projects").catch(() => null), n = ph.servers;
  if (!all || state.page !== "empty") return;
  const list = all.filter((p) => !p.archived), old = all.filter((p) => p.archived);
  const meta = (p) => [p.waiting || ["needs_attention", "error", "awaiting_approval"].includes(p.status) ? "needs you"
    : statusTone(p.status) === "run" ? "running" : (STATUS_LABEL[p.status] || p.status).toLowerCase(), p.lanes ? `${p.lanes} lane${p.lanes === 1 ? "" : "s"}` : ""].filter(Boolean).join(" · ");
  const row = (x) => `<span class="mp-line"><i class="sq ${x.by ? `ag-${agentKey(x.by) || "none"}` : x.tone}"></i><span>${x.by ? `${esc(agentLabel(x.by))} ` : ""}${esc(x.text)}</span></span>`;
  setHtml($("#m-home"), `<header class="m-head"><span class="brand-mark">${svgIcon(IC.logo)}</span><h1>Projects</h1><button class="m-sq" data-new aria-label="New project">${svgIcon(IC.plus)}</button></header>
    <div class="m-col">${list.map((p) => `<button class="mp-card" data-id="${esc(p.id)}"><span class="mp-top"><span class="sdot ${p.waiting ? "wait" : statusTone(p.status)}"></span><b>${esc(p.name)}</b><small>${esc(meta(p))}</small></span>${(p.lines || []).map(row).join("")}</button>`).join("")
        || `<div class="mp-card"><b>No projects yet</b><span class="mp-line">Describe an idea and the team turns it into software.</span><button class="hbtn primary" data-new>Create your first project</button></div>`}
      ${old.length ? `<details class="mp-old"><summary class="cap">Archived · ${old.length}</summary><div class="m-rows">${old.map((p) => `<button data-id="${esc(p.id)}"><span>${esc(p.name)}</span>${svgIcon(IC.go)}</button>`).join("")}</div></details>` : ""}
      <span class="cap">Workspace</span><div class="m-rows">
        <button data-goto="models"><span>Models</span>${n ? `<small>${n} server${n === 1 ? "" : "s"}</small>` : ""}${svgIcon(IC.go)}</button>
        <button data-goto="settings"><span>Settings</span>${svgIcon(IC.go)}</button>
        <button data-goto="debug"><span>Debug</span>${svgIcon(IC.go)}</button></div></div>`);
  $$("#m-home [data-id]").forEach((b) => b.onclick = guard(async () => { ph.lane = null; state.tab = "features"; await openProject(b.dataset.id); }));
  $$("#m-home [data-new]").forEach((b) => b.onclick = () => openNew());
}
$(".brand").onclick = () => showPage("empty");
setInterval(() => { if (state.page === "empty" && !document.hidden) renderHome(); }, 5000);
// The workspace pages have no project around them: a way back to Projects stands in their head.
$$(".page-head, .np-head").forEach((h) => {
  h.insertAdjacentHTML("afterbegin", `<button class="m-back" aria-label="All projects">${svgIcon(IC.back)}</button>`);
  h.firstElementChild.onclick = () => showPage("empty");
});

// ---- Lanes as cards
const phoneLane = (p) => featuresOf(p).find((f) => f.id === ph.lane);
const laneSteps = (st) => `<div class="mc-steps">${LANE_STAGES.map((_, i) => stageCell(i, st)).join("")}</div>`;
// Where a lane is, in the words of its agent: ["Scrum", "Planning the feature"].
function laneWhere(p, f, st) {
  if (st.at === AT.end || !st.agent) return laneWhy(p, f);
  if (st.at === AT.tickets) return st.label;
  return ["Planning the feature", "Writing acceptance tests", "", "Acceptance gate", "Feature review", "Merging into development"][st.at];
}
function laneCounts(p, f, st) {
  const { mine, done } = laneTickets(p, f);
  return mine.length ? `${done.length} / ${mine.length}` : st.at === AT.plan && st.agent ? "being planned" : st.at === AT.end ? "done" : "planned";
}
function ticketBar(p, f, st) {
  const { mine, next, back, stuck, busy, done } = laneTickets(p, f);
  if (!mine.length) return "";
  const all = done.length === mine.length, col = st.label.replace("Tickets", "work");
  const text = all ? `All ${mine.length} ticket${mine.length === 1 ? "" : "s"} done` : st.at === AT.tests ? `Tickets start after the tests are locked · ${next.length} next`
    : [stuck.length ? `${stuck.length} need${stuck.length === 1 ? "s" : ""} you` : "", busy.length ? `${busy.length} in ${col}` : "", back.length ? `${back.length} sent back` : "", next.length ? `${next.length} next` : ""].filter(Boolean).join(" · ");
  const part = (n, cls) => n ? `<i class="${cls}" style="flex:${n}"></i>` : "";
  return `<div class="mc-tickets"><span class="mc-bar">${part(done.length, "done")}${part(busy.length, `busy ag-${agentKey(st.agent) || "builder"}`)}${part(back.length + stuck.length, "back")}${part(next.length, "next")}</span><small>${esc(text)}</small></div>`;
}
function laneCard(p, f) {
  const st = laneStage(p, f), w = lanesOf(p)[f.id], { busy, stuck } = laneTickets(p, f);
  const reqs = p.requirements.filter((r) => f.requirements.includes(r.id) && !isCross(p, r));
  return `<article class="mc" data-lane="${esc(f.id)}">
    <button class="mc-head" data-lane="${esc(f.id)}"><b>${esc(f.id)}</b><span>${esc(laneName(f))}</span><small>${esc(laneCounts(p, f, st))}</small></button>
    ${laneSteps(st)}${ticketBar(p, f, st)}
    <div class="mc-where">${st.agent ? agentNameHtml(st.agent) : ""}<span>${esc(laneWhere(p, f, st))}</span>${busy.map((t) => ticketPill(t, LANE_WORK[ticketCol(t, w)][1], !!w)).join("")}${stuck.map((t) => ticketPill(t, "", false, ticketNeed(p, t))).join("")}</div>
    ${reqs.length ? `<div class="mc-reqs">${reqs.map((r) => reqChip(p, r)).join("")}</div>` : ""}</article>`;
}
function crossCard(p) {
  const list = p.requirements.filter((r) => isCross(p, r)), bad = list.filter((r) => reqStanding(p, r).kind === "fail").length;
  return list.length ? `<button class="mc mc-cross" data-cross><span><b>Cross-cutting</b><small>${list.length} requirement${list.length === 1 ? "" : "s"}${bad ? ` · <em>${bad} failing</em>` : ""} · checked at the Gates</small></span>${svgIcon(IC.go)}</button>` : "";
}
function renderPhoneLanes(p) {
  const f = phoneLane(p), box = $("#m-lanes");
  const html = f ? laneDetail(p, f) : (featuresOf(p).map((x) => laneCard(p, x)).join("")
    || `<div class="mc"><b>No lanes yet</b><small>The Architect splits the requirements into features when the loop runs; each feature becomes a lane.</small></div>`) + crossCard(p);
  if (!setHtml(box, html)) return;
  const on = (sel, fn) => $$(sel, box).forEach((b) => b.onclick = (e) => { e.stopPropagation(); fn(b); });
  on("[data-lane]", (b) => showPhoneLane(b.dataset.lane));
  on("[data-ticket]", (b) => window.openTicket?.(b.dataset.ticket));
  on("[data-req]", (b) => openReq(b.dataset.req));
  on("[data-cross]", () => switchTab("requirements"));
  on("[data-watch]", (b) => { switchTab("demo"); demo.sel = b.dataset.watch; loadDemo(); });
  on("[data-more]", () => { ph.more = !ph.more; renderPhone(); });
  on("[data-done]", () => { ph.done = !ph.done; renderPhone(); });
  on("[data-reopen]", guard((b) => reopenLane(b.dataset.reopen)));
  on("[data-ask]", guard((b) => askAbout(`About lane ${b.dataset.ask}: `)));
}
function showPhoneLane(id) {
  Object.assign(ph, { lane: id, more: false, done: false });
  closeSheet();
  if (state.tab !== "features") switchTab("features"); else { renderPhone(); syncHash(); }
  $("#tab-features").scrollTop = 0;
}

// ---- one lane: its steps, what is in work, what comes next, what is done
function laneSub(p, f) {
  const { mine, done } = laneTickets(p, f);
  return [f.rounds ? `QA round ${f.rounds}` : "", mine.length ? `${done.length} of ${mine.length} tickets done` : laneStage(p, f).label].filter(Boolean).join(" · ");
}
const backTag = (t) => t.reopens ? `<span class="ml-back" title="Sent back ${t.reopens} time(s)">↺ ${t.reopens}</span>` : "";
const bugTag = (t) => t.type === "bug" ? `<span class="ml-bug">BUG</span>` : "";
const openAttr = (t) => `data-ticket="${esc(t.id)}" data-feature="${esc(t.feature)}"`;
const workSince = (w) => w?.since ? ` · ${dur(Math.max(0, Date.now() / 1000 - w.since))}` : "";
function busyTicket(p, t, w) {
  const [label, agent] = LANE_WORK[ticketCol(t, w)], kids = (p.tickets || []).filter((x) => x.parent === t.id);
  const subs = kids.map((x) => `<li class="${x.status === "done" ? "done" : ["reopened", "failed"].includes(x.status) ? "bad" : ""}">${esc(x.title)}${["reopened", "failed"].includes(x.status) ? " <b>sent back</b>" : ""}</li>`).join("");
  return `<article class="ml-now ag-${agent}"><button class="ml-tk" ${openAttr(t)}><span class="ml-line">${agentAvatar(agent)}<b class="mono">${esc(t.id)}</b>${bugTag(t)}<em>${label} · ${esc(agentLabel(agent))}${esc(workSince(w))}</em>${backTag(t)}</span>
    <strong>${esc(t.title)}</strong></button>${subs ? `<ul>${subs}</ul>` : ""}<button class="hbtn" data-watch="${esc(t.feature)}:dev">Watch sandbox</button></article>`;
}
function laneDetail(p, f) {
  const st = laneStage(p, f), w = lanesOf(p)[f.id], { next, back, stuck, busy, done } = laneTickets(p, f);
  const work = stuck.map((t) => { const need = ticketNeed(p, t); return `<button class="ml-sent stuck" ${openAttr(t)}><span class="ml-line"><b class="mono">${esc(t.id)}</b>${bugTag(t)}<em>${esc(need.text)}</em>${backTag(t)}</span><strong>${esc(t.title)}</strong>
        <small>${esc(need.ask ? need.ask.question : `${cap1(need.note)}: open it and give it to a worker.`)}</small></button>`; }).join("")
    + busy.map((t) => busyTicket(p, t, w)).join("")
    + (!busy.length && st.agent ? `<article class="ml-now ag-${agentKey(st.agent)}"><span class="ml-line">${agentAvatar(st.agent)}<em>${esc(agentLabel(st.agent))}${esc(workSince(w))}</em></span><strong>${esc(laneWhere(p, f, st))}</strong><button class="hbtn" data-watch="${esc(f.id)}:dev">Watch sandbox</button></article>` : "")
    + back.map((t) => `<button class="ml-sent" ${openAttr(t)}><span class="ml-line"><b class="mono">${esc(t.id)}</b>${bugTag(t)}<em>Sent back by QA · Build</em>${backTag(t)}</span><strong>${esc(t.title)}</strong>
        <small>Waits for the Builder${busy.length ? ` after ${esc(busy[0].id)}` : ""}.</small></button>`).join("");
  const tag = (t) => { const un = unmetOf(p.tickets, t); return un.length ? ["wait", `waits for ${un[0]}`] : t.status === "blocked" ? ["wait", "waits for you"] : t.status === "ready" ? ["ready", "ready"] : ["", "backlog"]; };
  const rest = next.length - 4, shown = ph.more ? next : next.slice(0, 4), reqs = p.requirements.filter((r) => f.requirements.includes(r.id) && !isCross(p, r));
  const sec = (title, html) => `<section><h2 class="cap">${title}</h2>${html}</section>`;
  return `<div class="ml-steps">${laneSteps(st)}<div>${LANE_STAGES.map(([n], i) => `<span class="${i === st.at ? "on" : ""}">${n}</span>`).join("")}</div></div>
    ${work ? sec(`In work · ${busy.length + back.length + stuck.length || 1}`, work) : `<p class="ml-why">${esc(laneWhy(p, f))}</p>`}
    ${next.length ? sec(`Up next · ${next.length}`, `<div class="m-rows">${shown.map((t) => { const [cls, text] = tag(t); return `<button ${openAttr(t)}><b class="mono">${esc(t.id)}</b><span>${esc(t.title)}</span><i class="${cls}">${esc(text)}</i></button>`; }).join("")}
      ${rest > 0 ? `<button class="m-more" data-more>${ph.more ? "Show less" : `${rest} more`}</button>` : ""}</div>`) : ""}
    ${done.length ? `<button class="ml-done" data-done aria-expanded="${ph.done}">${svgIcon(IC.tick, 3)}<span>${done.length} done</span><small>${esc(done[0].id)}${done.length > 1 ? ` – ${esc(done.at(-1).id)}` : ""}</small></button>
      ${ph.done ? `<div class="ml-ids">${done.map((t) => `<button ${openAttr(t)} title="${esc(t.title)}">${esc(t.id)}</button>`).join("")}</div>` : ""}` : ""}
    <div class="ml-foot">${reqs.map((r) => reqChip(p, r)).join("")}<span class="spacer"></span>${isEnded(f) ? `<button class="hbtn" data-reopen="${esc(f.id)}">Reopen</button>` : ""}<button class="hbtn primary" data-ask="${esc(f.id)}">Ask about ${esc(f.id)}</button></div>`;
}

// ---- Requirements in groups
const RG = [["fail", "Failing", ["fail"]], ["running", "Running", ["running"]], ["open", "Not verified", ["partial", "locked", "writing", "none"]], ["pass", "Verified", ["pass"]]];
const RG_ICON = { fail: "cross", running: "clock", partial: "lock", locked: "lock", writing: "bang", none: "bang", pass: "tick" };
const reqGroup = (kind) => RG.find(([, , kinds]) => kinds.includes(kind))[0];
function reqCount(p, r, st) {
  const c = reqChecks(r);
  if (st.kind === "partial") { const fs = lanesOfReq(p, r.id); return `${fs.filter((f) => laneStage(p, f).at >= AT.end).length} of ${fs.length}`; }
  return c.total ? `${c.ok}/${c.total}` : { writing: "writing", none: "no test", locked: "locked", running: "checking" }[st.kind] || "";
}
const reqLanes = (p, r) => lanesOfReq(p, r.id).map((f) => `<span class="mr-lane">${laneSquare(p, f)}${esc(f.id)}</span>`).join("")
  || `<span class="mr-lane">${isCross(p, r) ? `<i class="sq all"></i>all lanes` : "not planned"}</span>`;
function renderPhoneReqs(p) {
  const st = Object.fromEntries(p.requirements.map((r) => [r.id, reqStanding(p, r)])), box = $("#m-reqs");
  const groups = RG.map(([k, name]) => [k, name, p.requirements.filter((r) => reqGroup(st[r.id].kind) === k).sort((a, b) => RV_ORDER.indexOf(st[a.id].kind) - RV_ORDER.indexOf(st[b.id].kind))]);
  const n = Object.fromEntries(groups.map(([k, , rs]) => [k, rs.length]));
  const row = (r) => `<button class="mr-row ${st[r.id].kind}" data-rid="${esc(r.id)}"><span class="mr-icon">${svgIcon(IC[RG_ICON[st[r.id].kind]], 3)}</span><span class="mr-what"><span><b>${esc(r.title)}</b><em>${esc(reqCount(p, r, st[r.id]))}</em></span>
    <small><span class="mono">${esc(r.id)}</span>${reqLanes(p, r)}</small></span></button>`;
  const html = !p.requirements.length ? $("#rv-list").innerHTML : `<div class="mr-sum"><p><b>${n.pass}</b> of ${p.requirements.length} verified</p>
      <div class="mr-bar" role="img" aria-label="${n.pass} verified, ${n.running} running, ${n.fail} failing, ${n.open} not verified">${["pass", "running", "fail", "open"].filter((k) => n[k]).map((k) => `<i class="${k}" style="flex:${n[k]}"></i>`).join("")}</div>
      <div class="mr-filter">${groups.map(([k, name, rs]) => `<button class="${k}" data-group="${k}" aria-pressed="${ph.filter === k}"><b>${rs.length}</b>${name}</button>`).join("")}</div></div>
    ${groups.filter(([k, , rs]) => rs.length && ["all", k].includes(ph.filter)).map(([k, name, rs]) => `<section><h2 class="cap ${k}">${name} · ${rs.length}</h2><div class="mr-list">${rs.map(row).join("")}</div></section>`).join("")}`;
  if (setHtml(box, html)) {
    $$("[data-rid]", box).forEach((b) => b.onclick = () => showPhoneReq(b.dataset.rid));
    $$("[data-group]", box).forEach((b) => b.onclick = () => { ph.filter = ph.filter === b.dataset.group ? "all" : b.dataset.group; renderPhone(); });
    const chat = $("[data-go-chat]", box), draft = $("[data-go-draft]", box);
    if (chat) chat.onclick = () => newSession("requirements");
    if (draft) draft.onclick = () => $("#btn-draft").click();
  }
  if (ph.req && $("#m-sheet").open) drawReq(p);
}
function reqSheet(p, r) {
  const st = reqStanding(p, r), c = reqChecks(r), k = reqGroup(st.kind);
  const lanes = lanesOfReq(p, r.id).map((f) => { const at = laneStage(p, f); return `<button data-lane="${esc(f.id)}">${laneSquare(p, f)}<b class="mono">${esc(f.id)}</b><span>${esc(at.label)}</span></button>`; }).join("")
    || `<p>${isCross(p, r) ? "All lanes: it belongs to no single story." : "Not planned into a feature yet."}</p>`;
  const fail = (x) => { const t = ticketFor(p, r, x); return `<div class="ms-fail">${svgIcon(IC.close, 2.8)}<span><b>${esc(x.name)}</b><small class="${x.prose ? "" : "mono"}">${esc([t?.id, x.detail].filter(Boolean).join(" · "))}</small></span></div>`; };
  const note = !c.total ? (st.kind === "none" ? "QA writes the checks before any code." : st.text) : !c.bad ? `All ${c.ok} check${c.ok === 1 ? "" : "s"} pass.` : c.ok ? `${c.ok} other check${c.ok === 1 ? "" : "s"} pass${c.ok === 1 ? "es" : ""}.` : "";
  return `<div class="ms-top"><span class="mono">${esc(r.id)}</span><span class="ms-st ${k}">${RG.find(([g]) => g === k)[1]}</span><span class="spacer"></span><button class="ms-x" data-close aria-label="Close details">${svgIcon(IC.close, 2.6)}</button></div>
    <h2>${esc(r.title)}</h2>${r.description ? `<p>${esc(r.description)}</p>` : ""}
    <section class="ms-lanes"><span class="cap">In lanes</span>${lanes}</section>
    <section><span class="cap">Acceptance checks${c.total ? ` · ${c.ok}/${c.total}` : ""}</span>${c.fails.map(fail).join("")}<p>${esc([note, r.check?.command ? "Locked by QA." : ""].filter(Boolean).join(" "))}</p></section>
    <div class="ms-foot"><button class="hbtn primary" data-about="ask">Ask about this</button>${c.bad && r.check?.command ? `<button class="hbtn" data-about="dispute">Dispute</button>` : ""}</div>`;
}
function drawReq(p) {
  const r = p.requirements.find((x) => x.id === ph.req); if (!r) return closeSheet();
  const html = reqSheet(p, r);
  if ($("#m-sheet").open && $("#m-sheet-body")._html === `<i class="m-grip"></i>${html}`) return;
  const body = openSheet(html, `${r.id} details`);
  $$("[data-lane]", body).forEach((b) => b.onclick = () => showPhoneLane(b.dataset.lane));
  $$("[data-about]", body).forEach((b) => b.onclick = guard(() => { closeSheet();
    return askAbout(b.dataset.about === "ask" ? `About ${r.id} (${r.title}): ` : `I think the locked check of ${r.id} (${r.title}) is wrong, because `); }));
}
function showPhoneReq(id) {
  if (state.tab !== "requirements") switchTab("requirements");
  ph.req = id; drawReq(state.project);
}

// ---- Chat: the agent's question that blocks a lane stands above the conversation
function renderChatAsks(p) {
  const html = isPhone() && p ? window.clarificationsHtml({ ...p, clarifications: (p.clarifications || []).filter((c) => c.status === "open").slice(0, 1) }, "top-") : "";
  if (!setHtml($("#chat-asks"), html) || !html) return;
  window.bindClarifications("#chat-asks");
  $("#chat-asks details").open = true;  // its answer field is what the card is for
}

// Crossing the breakpoint (turning a tablet, resizing the window) draws the other layout.
HOME.onchange = () => { if (state.page === "empty") renderHome(); };
PHONE.onchange = () => { closeSheet(); renderPhone(); renderChatAsks(state.project); };
Object.assign(window, { isPhone, renderPhone, renderHome, renderChatAsks, showPhoneLane, showPhoneReq });
