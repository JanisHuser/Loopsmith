// Repo tab: git browser. Branch picker, commit list, and the selected commit's changes as diffs.
// Uses helpers from app.js ($, $$, esc, api, guard, state).

const gitb = { branch: "", sha: "", pid: "" };
const gitUrl = (p) => `/api/projects/${state.pid}/git/${p}`;

async function loadGitBrowser() {
  if (!state.pid) return;
  if (gitb.pid !== state.pid) Object.assign(gitb, { branch: "", sha: "", pid: state.pid });
  const list = await api(gitUrl("branches"));
  if (!list.length) {
    $("#git-branch").innerHTML = ""; $("#git-commits").innerHTML = `<li class="muted">No commits yet.</li>`;
    return;
  }
  if (!list.some((b) => b.name === gitb.branch)) gitb.branch = (list.find((b) => b.current) || list[0]).name;
  $("#git-branch").innerHTML = list.map((b) =>
    `<option value="${esc(b.name)}" ${b.name === gitb.branch ? "selected" : ""}>${esc(b.name)}${b.current ? " (checked out)" : ""} · ${esc(b.when)}</option>`).join("");
  await loadGitLog();
}

function refBadge(r) {
  const name = r.replace(/^tag: /, "");
  const kind = (name.match(/^(?:origin\/)?(?:loopsmith-ai\/)?(feature|sprint|ticket|iteration)-\d+(?:\/|$)/) || [])[1];
  const cls = name === "development" ? "dev" : { feature: "sp", sprint: "sp", ticket: "tk", iteration: "it" }[kind] || "";
  return `<span class="gref ${cls}">${esc(name)}</span>`;
}

async function loadGitLog() {
  const commits = await api(`${gitUrl("log")}?ref=${encodeURIComponent(gitb.branch)}`);
  $("#git-commits").innerHTML = commits.map((c) => `<li data-sha="${c.hash}" class="${c.merge ? "merge" : ""} ${c.hash === gitb.sha ? "active" : ""}">
      <span class="s">${c.merge ? "⑂ " : ""}${esc(c.subject)}</span>
      <small>${c.refs.map(refBadge).join("")}${esc(c.short)} · ${esc(c.when)}</small></li>`).join("");
  $$("#git-commits [data-sha]").forEach((li) => li.onclick = guard(() => showCommit(li.dataset.sha)));
  if (!commits.some((c) => c.hash === gitb.sha) && commits.length) await showCommit(commits[0].hash);
}

async function showCommit(sha) {
  gitb.sha = sha;
  window.showCodePane?.("commit");
  $$("#git-commits [data-sha]").forEach((li) => li.classList.toggle("active", li.dataset.sha === sha));
  const c = await api(gitUrl(`commit/${sha}`));
  const what = c.merge ? `merge · changes brought in against <span class="mono">${esc(c.parents[0].slice(0, 7))}</span>` : "";
  $("#git-commit-head").innerHTML = `<div class="subj">${esc(c.subject)}</div>
    <div class="small"><span class="mono">${esc(c.hash.slice(0, 10))}</span> · ${esc(c.author)} · ${esc(c.when)}
      · ${c.files.length} file(s) <span class="gstat"><span class="a">+${c.add}</span> <span class="d">−${c.del}</span></span>
      ${what ? `· ${what}` : ""}</div>${c.body ? `<pre>${esc(c.body)}</pre>` : ""}`;
  const openAll = c.files.length <= 12;
  $("#git-files").innerHTML = c.files.map((f) => {
    const internal = f.path.startsWith(".loopsmith/");
    const name = f.old_path && f.old_path !== f.path ? `${esc(f.old_path)} → ${esc(f.path)}` : esc(f.path);
    return `<details class="gfile" ${openAll && !internal ? "open" : ""}>
      <summary><span class="gst ${f.status}">${f.status}</span><span class="p">${name}</span>${f.status !== "D" ? `<a href="#" class="small" data-openfile="${esc(f.path)}">open file</a>` : ""}
        <span class="gstat"><span class="a">+${f.add}</span> <span class="d">−${f.del}</span></span></summary>
      <div class="gdiff">${renderPatch(f)}</div></details>`;
  }).join("") || `<div class="muted">No file changes.</div>`;
}

function renderPatch(f) {
  if (f.binary) return `<div class="note">Binary file.</div>`;
  if (!f.patch) return `<div class="note">${f.truncated ? "Diff too large to show." : "No content changes."}</div>`;
  let o = 0, n = 0, inHunk = false;
  const rows = [];
  for (const line of f.patch.split("\n")) {
    const h = line.match(/^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/);
    if (h) { o = +h[1]; n = +h[2]; inHunk = true; rows.push(`<tr class="hunk"><td class="ln"></td><td class="ln"></td><td>${esc(line)}</td></tr>`); continue; }
    if (!inHunk || line.startsWith("\\")) continue;
    const t = line[0];
    if (t === "+") rows.push(`<tr class="add"><td class="ln"></td><td class="ln">${n++}</td><td>${esc(line)}</td></tr>`);
    else if (t === "-") rows.push(`<tr class="del"><td class="ln">${o++}</td><td class="ln"></td><td>${esc(line)}</td></tr>`);
    else if (t === " ") rows.push(`<tr><td class="ln">${o++}</td><td class="ln">${n++}</td><td>${esc(line)}</td></tr>`);
  }
  const more = f.truncated ? `<div class="note">Diff cut here (too large).</div>` : "";
  return (rows.length ? `<table>${rows.join("")}</table>` : `<div class="note">No content changes (mode or rename only).</div>`) + more;
}

$("#git-branch").onchange = guard(async (e) => { gitb.branch = e.target.value; gitb.sha = ""; await loadGitLog(); });
document.addEventListener("click", (e) => {  // "open file" in a diff: the current version of that file
  const a = e.target.closest("#git-files [data-openfile]");
  if (a) { e.preventDefault(); e.stopPropagation(); window.openFile(a.dataset.openfile); }
});
window.showCommit = showCommit;
window.loadGitBrowser = loadGitBrowser;
