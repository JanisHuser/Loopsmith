// Code tab, History: the branches (each with the colour of the agent in its lane) and the files the open commit changed on
// the left; the commit with its message, trailers (Tests, Agent) and diffs, unified or side by side, on the right, and
// under it the branch's commits by day (Loopsmith's bookkeeping commits fold into one row unless shown), with filters
// and search. j / k step through the commits.
// Uses helpers from app.js ($, $$, esc, api, guard, state, copyText), agents.js, lanes.js (laneStage, laneSquare) and
// code.js (cx, cxIcon, cxStore).

const gitb = { branch: "", sha: "", pid: "", branches: [], commits: [], devSet: null, q: "", filter: "all", open: new Set(),
  showAuto: cxStore.get("code-auto", "0") === "1", diff: cxStore.get("code-diff", "unified"), commit: null };
const gitUrl = (p, q = "") => cxUrl(`/api/projects/${state.pid}/git/${p}${q ? `?${q}` : ""}`);

// Commit kinds: a ticket's work (TKT-n: …), a merge, Loopsmith's own saves (bookkeeping) and everything else.
const AUTO = /^(save before|manual save|bookkeeping|.*: bookkeeping$|edit (requirements|user stories|product concept)|session[ :]|loopsmith: initialise|analysis:|plan \+ contract|environment:|guidance:|(im|ex)port (from|to) |update project settings|verification (report|results)|acceptance checks|notes:|mockup:|comment on |ticket added:|clarification |approval requested|quality: baseline|feature \S+ (reopened|skipped)|feature \S+: |all \d+ requirements verified|dispute review|connect GitHub|TKT-\d+ |TKT-\d+: (passed|failed) QA$|\S+ (approved|rejected)$|.*: ended$)/i;
function commitKind(c) {
  if (c.merge || /^Merge /.test(c.subject)) return "merge";
  if (AUTO.test(c.subject)) return "auto";
  if (/^TKT-\d+:/.test(c.subject)) return "ticket";
  return c.author && c.author !== "Loopsmith" ? "human" : "ticket";  // an agent's work (fixes, iterations) counts as ticket work
}
const ticketOf = (s) => (s.match(/^(TKT-\d+):\s*/) || [])[1];
const stripTicket = (s) => s.replace(/^TKT-\d+:\s*/, "");
function shortRef(r) {
  r = r.replace(/^tag: /, "");
  const m = r.match(/^(origin\/)?(?:loopsmith-ai\/)?(feature|sprint|ticket|iteration)-(\d+)(?:\/(.*))?$/);
  if (m) return { label: `${m[1] || ""}${m[2]}-${m[3]}`, rest: m[4] || "", cls: m[1] ? "remote" : "feat" };
  if (r === "development") return { label: r, rest: "", cls: "dev" };
  if (r === "HEAD") return { label: r, rest: "", cls: "head" };
  if (r.startsWith("origin/")) return { label: r.length > 28 ? `${r.slice(0, 26)}…` : r, rest: "", cls: "remote" };
  return { label: r, rest: "", cls: "" };
}
const refChip = (r) => { const s = shortRef(r); return `<span class="cx-ref ${s.cls}" title="${esc(r)}">${esc(s.label)}</span>`; };
function dayOf(t) {
  if (!t) return "Older";
  const d = new Date(t * 1000), now = new Date(), today = new Date(now.getFullYear(), now.getMonth(), now.getDate()) / 1000;
  if (Date.now() / 1000 - t < 3600) return "Last hour";
  if (t >= today) return "Today";
  if (t >= today - 86400) return "Yesterday";
  if (t >= today - 6 * 86400) return d.toLocaleDateString([], { weekday: "long" });
  return d.toLocaleDateString([], { dateStyle: "medium" });
}

function resetGitBrowser() {  // another project or another checkout (cx.ws)
  Object.assign(gitb, { branch: "", sha: "", pid: state.pid, open: new Set(), devSet: null, commit: null });
}

async function loadGitBrowser() {
  if (!state.pid) return;
  if (gitb.pid !== state.pid) resetGitBrowser();
  const list = await api(gitUrl("branches"));
  gitb.branches = list;
  if (!list.length) {
    $("#git-branch").innerHTML = `<div class="cx-empty">No branches yet.</div>`; $("#cx-changed-card").hidden = true;
    $("#git-commits").innerHTML = "";
    $("#git-commit-view").innerHTML = `<div class="cx-empty">No commits yet.</div>`;
    return;
  }
  if (!list.some((b) => b.name === gitb.branch)) gitb.branch = (list.find((b) => b.current) || list[0]).name;
  await loadGitLog();
}

// The agent behind a commit: its Agent trailer when the commit is open, else what its kind says.
function commitAgent(c, trailers = []) {
  const by = (trailers.find(([k]) => /^agent$/i.test(k)) || [])[1];
  if (by && agentKey(by)) return by;
  if (c.kind === "merge") return "merge";
  if (c.kind === "human") return "";
  if (c.kind === "auto") return /QA$|verification/.test(c.subject) ? "qa" : /^plan \+ contract|^analysis:/.test(c.subject) ? "architect" : "";
  return "builder";
}

function renderBranches() {
  const p = state.project;
  $("#git-branch").innerHTML = gitb.branches.map((x) => {
    const s = shortRef(x.name), f = featuresOf(p).find((y) => y.branch === x.name), st = f && laneStage(p, f);
    const meta = f ? `${f.id} · ${st.label}` : x.current ? "checked out" : x.when;
    return `<button data-branch="${esc(x.name)}" class="${x.name === gitb.branch ? `on ${st?.agent ? `ag-${agentKey(st.agent)}` : ""}` : ""}" title="${esc(`${x.name} · ${x.when}`)}">
      ${f ? laneSquare(p, f) : `<i class="sq ${x.name === "development" || x.name === "main" ? "trunk" : ""}"></i>`}<span>${esc(s.label)}${s.rest ? `/${esc(s.rest)}` : ""}</span><em>${esc(meta)}</em></button>`;
  }).join("");
  $$("#git-branch [data-branch]").forEach((el) => el.onclick = guard(async () => {
    gitb.branch = el.dataset.branch; gitb.sha = ""; gitb.open.clear(); await loadGitLog();
  }));
}

async function loadGitLog() {
  renderBranches();
  // In a feature's clone the commits are compared with main's development as the clone last fetched it.
  const base = (cx.wsList.find((w) => w.id === cx.ws) || {}).base || (gitb.branches.some((x) => x.name === "development") ? "development" : "");
  const [commits, dev] = await Promise.all([api(gitUrl("log", `ref=${encodeURIComponent(gitb.branch)}`)),
    base && gitb.branch !== base ? api(gitUrl("log", `ref=${encodeURIComponent(base)}`)).catch(() => []) : null]);
  gitb.commits = commits.map((c) => ({ ...c, kind: commitKind(c) }));
  const ahead = dev ? gitb.commits.filter((c) => !new Set(dev.map((d) => d.hash)).has(c.hash) && c.kind !== "auto").length : 0;
  $("#cx-ahead").hidden = !ahead;
  $("#cx-ahead").innerHTML = ahead ? `${ahead} ahead of development` : "";
  renderGitList();
  if (!gitb.commits.some((c) => c.hash === gitb.sha) && gitb.commits.length) await openCommit(gitb.commits[0].hash, false);
}

function visibleCommits() {
  const q = gitb.q.trim().toLowerCase();
  return gitb.commits.filter((c) => {
    if (q) return c.subject.toLowerCase().includes(q) || c.hash.startsWith(q) || c.refs.some((r) => r.toLowerCase().includes(q));
    if (gitb.filter === "ticket") return c.kind === "ticket";
    if (gitb.filter === "human") return c.kind === "human" || c.kind === "merge" && c.author !== "Loopsmith";
    return true;
  });
}

function commitRow(c) {
  const t = c.kind === "ticket" ? ticketOf(c.subject) : "", by = commitAgent(c);
  return `<div class="cx-row t-${c.kind} ${c.hash === gitb.sha ? "active" : ""}" data-sha="${esc(c.hash)}" role="button" tabindex="0">
    <i class="sq ${by ? `ag-${agentKey(by)}` : ""}"></i><span class="subj">${t ? `<b>${esc(t)}</b> ${esc(stripTicket(c.subject))}` : esc(c.subject)}</span>
    ${c.refs.map(refChip).join("")}<span class="who">${by ? agentNameHtml(by) : esc(c.author || "")}</span><span class="when">${esc(c.when)}</span><span class="sha">${esc(c.short)}</span></div>`;
}

function renderGitList() {
  const list = visibleCommits();
  const fold = !gitb.showAuto && !gitb.q && gitb.filter === "all";
  const out = [];
  let lastDay = null, run = [];
  const flush = () => {  // a run of bookkeeping commits: those with a ref or the selected one stay, the rest fold
    let seg = [];
    const close = () => {
      if (seg.length === 1 || seg.length && gitb.open.has(seg[0].hash)) seg.forEach((c) => out.push({ c }));
      else if (seg.length) out.push({ fold: seg[0].hash, n: seg.length, names: [...new Set(seg.map((c) => c.subject.replace(/:.*$/, "").replace(/ before .*/, " before…")))].slice(0, 3) });
      seg = [];
    };
    for (const c of run) { if (c.hash === gitb.sha || c.refs.length) { close(); out.push({ c }); } else seg.push(c); }
    close(); run = [];
  };
  for (const c of list) {
    const d = dayOf(c.t);
    if (d !== lastDay) { flush(); out.push({ day: d }); lastDay = d; }
    if (fold && c.kind === "auto") run.push(c); else { flush(); out.push({ c }); }
  }
  flush();
  if (!list.length) { $("#git-commits").innerHTML = `<div class="cx-empty">${gitb.q ? `No commits match “${esc(gitb.q)}”.` : "No commits of this kind."}</div>`; return; }
  $("#git-commits").innerHTML = out.map((x) => {
    if (x.day) return `<div class="cx-day">${esc(x.day)}</div>`;
    if (x.fold) return `<div class="cx-fold" data-fold="${esc(x.fold)}" role="button" tabindex="0"><div class="txt">${cxIcon("chev")}<span><b>${x.n} bookkeeping commits</b> · ${esc(x.names.join(", "))}</span></div></div>`;
    return commitRow(x.c);
  }).join("");
  $$("#git-commits [data-sha]").forEach((el) => el.onclick = guard(() => openCommit(el.dataset.sha)));
  $$("#git-commits [role=button]").forEach((el) => el.onkeydown = (e) => { if (e.key === "Enter") el.click(); });
  $$("#git-commits [data-fold]").forEach((el) => el.onclick = () => { gitb.open.add(el.dataset.fold); renderGitList(); });
}

function stepCommit(d) {
  const shas = $$("#git-commits .cx-row").map((el) => el.dataset.sha);
  const n = shas[Math.min(shas.length - 1, Math.max(0, shas.indexOf(gitb.sha) + d))];
  if (n && n !== gitb.sha) guard(() => openCommit(n))();
}

// ---- the commit
function parseBody(body) {
  const trailers = [], text = [];
  for (const l of (body || "").trim().split("\n")) {
    const m = l.match(/^(Tests|Agent|Ticket|Co-Authored-By):\s*(.*)$/i);
    if (m) trailers.push([m[1], m[2]]); else text.push(l);
  }
  const paras = text.join("\n").split(/\n\s*\n/).map((p) => p.trim()).filter(Boolean);
  return { paras, trailers };
}
function blocks(a, d) {
  const t = a + d; if (!t) return "";
  const na = Math.round(a / t * 5), nd = Math.min(5 - na, Math.round(d / t * 5));
  return `<span class="cx-blocks">${"<i class='a'></i>".repeat(na)}${"<i class='d'></i>".repeat(nd)}${"<i></i>".repeat(5 - na - nd)}</span>`;
}
const splitPath = (p) => { const i = p.lastIndexOf("/"); return i < 0 ? ["", p] : [p.slice(0, i + 1), p.slice(i + 1)]; };
const fid = (p) => p.replace(/[^\w]/g, "_");
const isInternal = (p) => p.startsWith(".loopsmith/");

async function openCommit(sha, scroll = true) {
  gitb.sha = sha;
  if (scroll) { window.showCodePane?.("commit"); $("#main").scrollTo({ top: 0, behavior: "smooth" }); }  // a commit the user picks; not the first one loaded behind the Files view
  $$("#git-commits .cx-row").forEach((el) => el.classList.toggle("active", el.dataset.sha === sha));
  const c = await api(gitUrl(`commit/${sha}`));
  if (gitb.sha !== sha) return;  // another commit was picked meanwhile
  gitb.commit = c;
  renderCommit();
}

function trailerHtml(trailers) {
  return trailers.map(([k, v]) => {
    if (/^tests$/i.test(k)) {
      const bad = /fail|error/i.test(v) && !/\b0 fail/i.test(v);
      return `<span class="cx-tr ${bad ? "fail" : "pass"}" title="${esc(v)}">${cxIcon(bad ? "x" : "check")}Tests: ${esc(v.length > 60 ? `${v.slice(0, 58)}…` : v)}</span>`;
    }
    if (/^agent$/i.test(k)) return `<span class="cx-tr">${cxIcon("bot")}${esc(v)}</span>`;
    return `<span class="cx-tr">${esc(k)}: ${esc(v)}</span>`;
  }).join("");
}

function renderCommit() {
  const c = gitb.commit; if (!c) return;
  const row = gitb.commits.find((x) => x.hash === c.hash);
  const kind = row?.kind || commitKind({ ...c, author: c.author });
  const { paras, trailers } = parseBody(c.body);
  const t = kind === "ticket" ? ticketOf(c.subject) : "";
  const code = c.files.filter((f) => !isInternal(f.path)), internal = c.files.filter((f) => isInternal(f.path));
  const long = paras.join(" ").length > 260;
  const by = commitAgent({ ...c, kind }, trailers);
  $("#cx-changed-card").hidden = !c.files.length;
  $("#cx-changed-title").textContent = `Files changed in ${t || c.hash.slice(0, 7)}`;
  $("#cx-changed").innerHTML = fileGroup("Code", code, "", false) + fileGroup("Loopsmith data", internal, "Sessions, tickets and plan state written by the loop.", code.length > 0);
  $("#git-commit-view").innerHTML = `
  <div class="cx-card cx-ch">
    <div class="cx-ch-top">${agentAvatar(by || c.author, "lg")}
      <div class="cx-ch-t"><h2>${esc(t ? stripTicket(c.subject) : c.subject)}</h2>
        <div class="cx-ch-meta">${by ? agentNameHtml(by) : `<b>${esc(c.author)}</b>`}${t ? `<a href="#" data-ticket="${esc(t)}" title="Open ticket">${esc(t)}</a>` : ""}<span title="${esc(c.date)}">${esc(c.when)}</span>
          <button class="cx-sha" id="cx-copy-sha" title="Copy full SHA">${esc(c.hash.slice(0, 7))}</button>
          ${c.parents.length ? `<span>${c.parents.length > 1 ? "parents" : "parent"} ${c.parents.map((p) => `<a href="#" class="mono" data-goto-sha="${esc(p)}">${esc(p.slice(0, 7))}</a>`).join(" + ")}</span>` : ""}</div></div>
      ${kind === "merge" ? `<span class="cx-tr">Merge</span>` : kind === "auto" ? `<span class="cx-tr">Bookkeeping</span>` : ""}${(row?.refs || []).map(refChip).join("")}
      <div class="nav"><button class="cx-btn sm ghost" id="cx-prev" title="Newer (k)" aria-label="Newer commit">${cxIcon("up")}</button><button class="cx-btn sm ghost" id="cx-next" title="Older (j)" aria-label="Older commit">${cxIcon("down")}</button></div>
    </div>
    ${trailers.length || paras.length || c.merge ? `<div class="cx-ch-body">${trailers.length ? `<div class="cx-trailers">${trailerHtml(trailers)}</div>` : ""}
    ${paras.length ? `<div class="cx-msg ${long ? "clamp" : ""}" id="cx-msg">${paras.map((p) => `<p>${esc(p)}</p>`).join("")}</div>${long ? `<button class="cx-more" id="cx-more-msg">Show full message</button>` : ""}` : ""}
    ${c.merge ? `<p class="muted small">Changes this merge brought in, against its first parent <span class="mono">${esc(c.parents[0].slice(0, 7))}</span>.</p>` : ""}</div>` : ""}
  </div>
  <div class="cx-stats"><span>${c.files.length} file${c.files.length === 1 ? "" : "s"}</span>
    <span class="a-n">+${c.add}</span><span class="d-n">−${c.del}</span><span class="spacer"></span>
    ${c.files.length ? `<button class="cx-btn sm ghost" id="cx-toggle-all">Collapse all</button>
    <div class="cx-seg" id="cx-diffview">
      <button data-v="unified" class="${gitb.diff === "unified" ? "on" : ""}">Unified</button>
      <button data-v="split" class="${gitb.diff === "split" ? "on" : ""}">Split</button></div>` : ""}</div>
  <div class="cx-diffs">${[...code, ...internal].map((f) => diffFile(f, isInternal(f.path), c.files.length > 12)).join("") || `<div class="cx-card cx-empty">No file changes.</div>`}</div>`;
  const view = $("#git-commit-view"), tree = $("#cx-changed");
  $("#cx-prev").onclick = () => stepCommit(-1); $("#cx-next").onclick = () => stepCommit(1);
  $("#cx-copy-sha").onclick = () => copyText(c.hash, "SHA copied");
  $$("[data-goto-sha]", view).forEach((a) => a.onclick = (e) => { e.preventDefault(); guard(() => openCommit(a.dataset.gotoSha))(); });
  $$("[data-ticket]", view).forEach((a) => a.onclick = (e) => {
    e.preventDefault();
    const tk = (state.project?.tickets || []).find((x) => x.id === a.dataset.ticket);
    if (tk) window.openTicket?.(tk.feature, tk.id); else toast(`${a.dataset.ticket} is not on the board`, true);
  });
  $("#cx-more-msg")?.addEventListener("click", (e) => { const m = $("#cx-msg").classList.toggle("clamp"); e.target.textContent = m ? "Show full message" : "Show less"; });
  $$("#cx-diffview [data-v]").forEach((b) => b.onclick = () => { gitb.diff = b.dataset.v; cxStore.set("code-diff", gitb.diff); renderCommit(); });
  $$(".cx-fgroup > button", tree).forEach((b) => b.onclick = () => b.parentElement.classList.toggle("closed"));
  $$(".cx-fi", tree).forEach((el) => {
    el.onclick = () => {
      const df = document.getElementById(`df-${el.dataset.id}`); df.classList.remove("collapsed");
      $$(".cx-fi", tree).forEach((x) => x.classList.toggle("on", x === el));
      df.scrollIntoView({ behavior: "smooth", block: "start" });
    };
    el.onkeydown = (e) => { if (e.key === "Enter") el.click(); };
  });
  $$(".cx-df-h .tw", view).forEach((b) => b.onclick = () => b.closest(".cx-df").classList.toggle("collapsed"));
  $$("[data-openfile]", view).forEach((a) => a.onclick = (e) => { e.preventDefault(); window.openFile(a.dataset.openfile); });
  const all = $("#cx-toggle-all");
  if (all) all.onclick = () => {
    const dfs = $$(".cx-df", view), collapse = dfs.some((x) => !x.classList.contains("collapsed"));
    dfs.forEach((x) => x.classList.toggle("collapsed", collapse)); all.textContent = collapse ? "Expand all" : "Collapse all";
  };
}

function fileGroup(title, files, hint, closed) {
  if (!files.length) return "";
  return `<div class="cx-fgroup ${closed ? "closed" : ""}"><button>${cxIcon("chev")}${title} <span class="n">${files.length}</span></button>
    ${hint ? `<div class="hint">${hint}</div>` : ""}
    <div class="cx-fitems">${files.map((f) => `<div class="cx-fi" data-id="${fid(f.path)}" title="${esc(f.path)}" role="button" tabindex="0"><span class="cx-st ${esc(f.status)}">${esc(f.status)}</span>
      <span class="nm"><bdi>${esc(f.path)}</bdi></span><span class="n"><span class="a-n">+${f.add}</span> <span class="d-n">−${f.del}</span></span></div>`).join("")}</div></div>`;
}

function diffFile(f, internal, many) {
  const [dir, name] = splitPath(f.path);
  const renamed = f.old_path && f.old_path !== f.path ? `<span class="dir">${esc(f.old_path)} → </span>` : "";
  return `<div class="cx-df ${internal || many ? "collapsed" : ""}" id="df-${fid(f.path)}">
    <div class="cx-df-h"><button class="tw" title="Collapse">${cxIcon("chev")}</button><span class="cx-st ${esc(f.status)}">${esc(f.status)}</span>
      <span class="p">${renamed}<span class="dir">${esc(dir)}</span>${esc(name)}</span>
      ${internal ? `<span class="badge">loop data</span>` : ""}
      <span class="a-n">+${f.add}</span><span class="d-n">−${f.del}</span>${blocks(f.add, f.del)}
      ${f.status !== "D" ? `<a href="#" data-openfile="${esc(f.path)}">View file</a>` : ""}</div>
    <div class="cx-df-b ${gitb.diff}">${patchHtml(f)}</div></div>`;
}

// A file's patch as rows: [kind, old line, new line, text] with kind "", "add", "del" or "hunk".
function patchRows(patch) {
  let o = 0, n = 0, inHunk = false;
  const rows = [];
  for (const line of patch.split("\n")) {
    const h = line.match(/^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/);
    if (h) { o = +h[1]; n = +h[2]; inHunk = true; rows.push(["hunk", "", "", line]); continue; }
    if (!inHunk || line.startsWith("\\")) continue;
    const t = line[0];
    if (t === "+") rows.push(["add", "", n++, line.slice(1)]);
    else if (t === "-") rows.push(["del", o++, "", line.slice(1)]);
    else if (t === " ") rows.push(["", o++, n++, line.slice(1)]);
  }
  return rows;
}

function patchHtml(f) {
  if (f.binary) return `<div class="note">Binary file.</div>`;
  if (!f.patch) return `<div class="note">${f.truncated ? "Diff too large to show." : "No content changes."}</div>`;
  const rows = patchRows(f.patch);
  if (!rows.length) return `<div class="note">No content changes (mode or rename only).</div>`;
  const more = f.truncated ? `<div class="note">Diff cut here (too large).</div>` : "";
  return (gitb.diff === "split" ? splitTable(rows) : unifiedTable(rows)) + more;
}
function unifiedTable(rows) {
  return `<table>${rows.map(([t, o, n, txt]) => t === "hunk"
    ? `<tr class="hunk"><td class="ln"></td><td class="ln"></td><td class="sg"></td><td>${esc(txt)}</td></tr>`
    : `<tr class="${t}"><td class="ln">${o}</td><td class="ln">${n}</td><td class="sg">${t === "add" ? "+" : t === "del" ? "−" : ""}</td><td>${esc(txt)}</td></tr>`).join("")}</table>`;
}
function splitTable(rows) {
  const out = []; let dels = [], adds = [];
  const cell = (r, side) => r ? `<td class="ln ${side}">${side === "d" ? r[1] : r[2]}</td><td class="code ${side}">${esc(r[3])}</td>` : `<td class="ln e"></td><td class="code e"></td>`;
  const flush = () => {
    for (let i = 0; i < Math.max(dels.length, adds.length); i++) out.push(`<tr>${cell(dels[i], "d")}${cell(adds[i], "a")}</tr>`);
    dels = []; adds = [];
  };
  for (const r of rows) {
    if (r[0] === "del") { if (adds.length) flush(); dels.push(r); continue; }
    if (r[0] === "add") { adds.push(r); continue; }
    flush();
    if (r[0] === "hunk") out.push(`<tr class="hunk"><td class="ln"></td><td colspan="3">${esc(r[3])}</td></tr>`);
    else out.push(`<tr><td class="ln">${r[1]}</td><td class="code">${esc(r[3])}</td><td class="ln">${r[2]}</td><td class="code">${esc(r[3])}</td></tr>`);
  }
  flush();
  return `<table><colgroup><col class="lnc"><col><col class="lnc"><col></colgroup>${out.join("")}</table>`;
}

$("#cx-q").oninput = (e) => { gitb.q = e.target.value; renderGitList(); };
$$("[data-cxf]").forEach((b) => b.onclick = () => {
  gitb.filter = b.dataset.cxf; $$("[data-cxf]").forEach((x) => x.classList.toggle("on", x === b)); renderGitList();
});
$("#cx-show-auto").checked = gitb.showAuto;
$("#cx-show-auto").onchange = (e) => { gitb.showAuto = e.target.checked; cxStore.set("code-auto", gitb.showAuto ? "1" : "0"); renderGitList(); };
window.showCommit = (sha) => guard(() => openCommit(sha))();  // another name: a function declaration is window.<name>
window.stepCommit = stepCommit;
window.loadGitBrowser = loadGitBrowser;
window.resetGitBrowser = resetGitBrowser;
