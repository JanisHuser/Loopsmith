// Code tab: the repository's history and its files in one view, with the repository actions on top.
// History (gitbrowser.js): branch, commit timeline, the selected commit's diff. Files: a tree with "Go to file", the
// file with line numbers, the latest commit that touched it and, behind History, every commit that did.
// Project notes (docs/notes/*.md) can be edited right here. "/" searches, j / k step through the commits.
// Uses helpers from app.js ($, $$, esc, api, guard, state, copyText, toast).

const cxStore = {
  get: (k, d) => { try { return localStorage.getItem(k) ?? d; } catch (e) { return d; } },
  set: (k, v) => { try { localStorage.setItem(k, v); } catch (e) { /* storage blocked: keep it for this page */ } },
};
const cxIcon = (id) => `<svg class="ico"><use href="#i-${id}"/></svg>`;
const OLD_SIDE = { commits: "history" };
const cx = { mode: OLD_SIDE[cxStore.get("code-side", "history")] || cxStore.get("code-side", "history"), files: [], expanded: new Set(),
  showInternal: false, hist: false, content: null, pid: "", ws: "", wsPid: "", wsList: [] };

// Which checkout the tab shows: "" = the main workspace, else a feature's clone (its work before it reaches main).
// cxUrl adds it to a URL of the tree, file and git read routes.
const cxUrl = (url) => cx.ws ? `${url}${url.includes("?") ? "&" : "?"}ws=${encodeURIComponent(cx.ws)}` : url;
async function loadCodeWorkspaces() {
  if (cx.wsPid !== state.pid) Object.assign(cx, { ws: "", wsPid: state.pid });
  const list = await api(`/api/projects/${state.pid}/workspaces`).catch(() => []);
  cx.wsList = list;
  if (cx.ws && !list.some((w) => w.id === cx.ws)) { toast(`${cx.ws} ended: showing the main workspace`); cx.ws = ""; }
  $("#cx-ws-wrap").hidden = list.length < 2 && !cx.ws;
  $("#cx-ws").innerHTML = list.map((w) => `<option value="${w.id === "main" ? "" : esc(w.id)}" ${(w.id === "main" ? "" : w.id) === cx.ws ? "selected" : ""}>${esc(w.label)}${w.feature ? " (in progress)" : ""}</option>`).join("");
}
$("#cx-ws").onchange = guard(async (e) => {
  cx.ws = e.target.value;
  state.file = null; cx.content = null;
  $("#file-path").innerHTML = ""; $("#file-last").hidden = true; $("#file-history-n").textContent = ""; $("#file-history").innerHTML = "";
  window.resetGitBrowser?.();
  setCodeSide(cx.mode);
  await Promise.all([window.loadFiles(), window.loadGitBrowser?.()]);
});

function setCodeSide(mode) {
  cx.mode = mode === "files" ? "files" : "history";
  cxStore.set("code-side", cx.mode);
  $$("[data-codeside]").forEach((b) => { b.classList.toggle("on", b.dataset.codeside === cx.mode); b.setAttribute("aria-selected", b.dataset.codeside === cx.mode); });
  $("#code-files").hidden = cx.mode !== "files";
  $("#code-commits").hidden = cx.mode !== "history";
  showCodePane(cx.mode === "files" ? "file" : "commit");
  if (cx.mode === "files" && !state.file) $("#file-view").innerHTML = `<div class="cx-empty">Pick a file on the left, or press <kbd>/</kbd> to find one.</div>`;
}

// The main pane shows either a file or a commit; it follows the mode, and a file opened from a diff switches it.
function showCodePane(mode) {
  if ((mode === "file") !== (cx.mode === "files")) { setCodeSide(mode === "file" ? "files" : "history"); return; }
  $("#code-file").hidden = mode !== "file";
  $("#code-commit").hidden = mode !== "commit";
}

// ---- the tree
function buildTree(paths) {
  const root = { dirs: {}, files: [] };
  for (const p of paths) {
    const parts = p.split("/"); let n = root;
    parts.slice(0, -1).forEach((d, i) => { n.dirs[d] ||= { dirs: {}, files: [], path: parts.slice(0, i + 1).join("/") }; n = n.dirs[d]; });
    n.files.push(p);
  }
  return root;
}

function renderCodeTree(files) {
  if (files) {
    if (cx.pid !== state.pid) {  // a project opens with its top-level folders (but no dot-folders) expanded
      cx.pid = state.pid;
      cx.expanded = new Set(files.map((f) => f.split("/")).filter((p) => p.length > 1 && !p[0].startsWith(".")).map((p) => p[0]));
    }
    cx.files = files;
  }
  const q = $("#cx-fq").value.trim().toLowerCase();
  const paths = cx.files.filter((p) => (cx.showInternal || !p.startsWith(".loopsmith/")) && (!q || p.toLowerCase().includes(q)));
  const tree = $("#file-tree");
  if (!paths.length) { tree.innerHTML = `<div class="cx-empty">${q ? `No file matches “${esc(q)}”.` : "No files yet."}</div>`; return; }
  if (q) {  // flat results while searching
    tree.innerHTML = paths.slice(0, 200).map((p) => {
      const i = p.toLowerCase().indexOf(q);
      return `<div class="cx-tn ${p === state.file ? "on" : ""}" data-f="${esc(p)}">${cxIcon("file")}<span>${esc(p.slice(0, i))}<mark>${esc(p.slice(i, i + q.length))}</mark>${esc(p.slice(i + q.length))}</span></div>`;
    }).join("");
  } else {
    const walk = (n, depth) => Object.keys(n.dirs).sort().map((d) => {
      const node = n.dirs[d], open = cx.expanded.has(node.path);
      return `<div class="cx-tn dir ${open ? "" : "closed"}" data-d="${esc(node.path)}" style="padding-left:${6 + depth * 14}px"><svg class="ico chev"><use href="#i-chev"/></svg>${cxIcon("folder")}<span>${esc(d)}</span></div>${open ? walk(node, depth + 1) : ""}`;
    }).join("") + n.files.sort().map((p) => `<div class="cx-tn ${p === state.file ? "on" : ""}" data-f="${esc(p)}" style="padding-left:${23 + depth * 14}px">${cxIcon("file")}<span>${esc(p.split("/").pop())}</span>${isNote(p) ? `<span class="badge">note</span>` : ""}</div>`).join("");
    tree.innerHTML = walk(buildTree(paths), 0);
  }
  $$("#file-tree [data-d]").forEach((el) => el.onclick = () => { const d = el.dataset.d; if (cx.expanded.has(d)) cx.expanded.delete(d); else cx.expanded.add(d); renderCodeTree(); });
  $$("#file-tree [data-f]").forEach((el) => el.onclick = () => window.openFile(el.dataset.f));
}
$("#cx-fq").oninput = () => renderCodeTree();
$("#cx-fq").onkeydown = (e) => { if (e.key === "Enter") { const f = $("#file-tree [data-f]"); if (f) f.click(); } };
$("#cx-show-internal").onchange = (e) => { cx.showInternal = e.target.checked; renderCodeTree(); };

// ---- the file
// Project notes are markdown files in docs/notes/ (see app/project/notes.py): they can be edited right here.
const NOTES_DIR = "docs/notes/";
const isNote = (path) => !cx.ws && path.startsWith(NOTES_DIR) && path.endsWith(".md") && !path.slice(NOTES_DIR.length).includes("/");

function showFile(r) {
  state.file = r.path; cx.content = r.content;
  const parts = r.path.split("/"), name = parts.pop();
  parts.forEach((_, i) => cx.expanded.add(parts.slice(0, i + 1).join("/")));
  if (r.path.startsWith(".loopsmith/") && !cx.showInternal) { cx.showInternal = true; $("#cx-show-internal").checked = true; }
  $("#file-path").innerHTML = `${parts.map((x) => `<span>${esc(x)} / </span>`).join("")}<b>${esc(name)}</b>`;
  $("#file-path").title = r.path;
  const lines = r.content.split("\n");
  if (lines.at(-1) === "") lines.pop();
  $("#file-view").innerHTML = `<table>${lines.map((l, i) => `<tr><td class="ln">${i + 1}</td><td>${esc(l)}</td></tr>`).join("")}</table>`;
  $("#file-edit-btn").hidden = !isNote(r.path);
  setNoteEditing(false);
  showCodePane("file");
  renderCodeTree();
  $(`#file-tree [data-f="${CSS.escape(r.path)}"]`)?.scrollIntoView({ block: "nearest" });
  loadFileHistory(r.path);
}

function setNoteEditing(on) {
  $("#file-edit").hidden = !on;
  $("#file-view").hidden = on;
  $("#file-edit-btn").textContent = on ? "Editing…" : "Edit";
  $("#file-edit-btn").disabled = on;
  if (on) { $("#file-editor").value = cx.content ?? ""; $("#file-editor").focus(); }
}
$("#file-edit-btn").onclick = () => setNoteEditing(true);
// While a note is being edited, Copy takes the editor's (possibly unsaved) text.
$("#file-copy-btn").onclick = () => copyText($("#file-edit").hidden ? cx.content ?? "" : $("#file-editor").value,
  `${(state.file || "File").split("/").pop()} copied`);
$("#file-copy-path-btn").onclick = () => copyText(state.file, "Path copied");
$("#file-edit-cancel").onclick = () => setNoteEditing(false);
$("#file-edit-save").onclick = guard(async () => {
  const path = state.file, name = path.slice(NOTES_DIR.length);
  await api(`/api/projects/${state.pid}/knowledge/${encodeURIComponent(name)}`, { method: "PUT", body: { content: $("#file-editor").value } });
  toast("Note saved");
  await window.openFile(path);
});
$("#file-editor").onkeydown = (e) => { if ((e.metaKey || e.ctrlKey) && e.key === "s") { e.preventDefault(); $("#file-edit-save").click(); } };
$("#btn-new-note").onclick = guard(async () => {
  const title = (prompt("Title of the new note (e.g. Auth decision)") || "").trim();
  if (!title) return;
  const r = await api(`/api/projects/${state.pid}/knowledge/${encodeURIComponent(title)}`, { method: "PUT", body: { content: `# ${title}\n\n` } });
  await window.openFile(NOTES_DIR + r.name);
  setNoteEditing(true);
});

// Like GitHub: the latest commit that touched the file in one bar; every commit that did behind "History".
async function loadFileHistory(path) {
  const bar = $("#file-last");
  const rows = await api(cxUrl(`/api/projects/${state.pid}/git/log?ref=HEAD&n=50&path=${encodeURIComponent(path)}`)).catch(() => []);
  if (state.file !== path) return;  // another file was opened meanwhile
  const c = rows[0];
  const ava = (x) => `<span class="cx-ava">${x.author && x.author !== "Loopsmith" ? esc(x.author.split(/\s+/).map((w) => w[0]).join("").slice(0, 2).toUpperCase()) : cxIcon("bot")}</span>`;
  bar.innerHTML = c ? `${ava(c)}<a href="#" class="s" data-sha="${esc(c.hash)}">${esc(c.subject)}</a><span class="mono muted">${esc(c.short)}</span><span class="muted">${esc(c.when)}</span>`
    : `<span class="muted">Not committed yet.</span>`;
  bar.hidden = false;
  $("#file-history-n").textContent = rows.length ? (rows.length >= 50 ? "50+" : rows.length) : "";
  $("#file-history").innerHTML = `<h3>Changed in ${rows.length}${rows.length >= 50 ? "+" : ""} commit${rows.length === 1 ? "" : "s"}</h3>${rows.map((x, i) => {
    const kind = commitKind(x);
    return `<div class="cx-cm t-${kind} ${i === 0 ? "is-first" : ""} ${i === rows.length - 1 ? "is-last" : ""}" data-sha="${esc(x.hash)}" role="button"><div class="rail"><span class="dot"></span></div>
      <div><div class="subj">${esc(x.subject)}</div><div class="meta"><span class="sha">${esc(x.short)}</span>·<span>${esc(x.when)}</span></div></div></div>`;
  }).join("") || `<p class="muted small">Not committed yet.</p>`}`;
  $$("#file-last [data-sha], #file-history [data-sha]").forEach((a) => a.onclick = (e) => { e.preventDefault(); setCodeSide("history"); window.showCommit(a.dataset.sha); });
}

function syncHistoryBtn() {
  $("#file-history").hidden = !cx.hist;
  $("#file-history-btn").classList.toggle("primary", cx.hist);
}
$("#file-history-btn").onclick = () => { cx.hist = !cx.hist; syncHistoryBtn(); };

// ---- head, keys
$$("[data-codeside]").forEach((b) => b.onclick = () => setCodeSide(b.dataset.codeside));
document.addEventListener("click", (e) => {  // the ⋯ and branch menus close on a click elsewhere
  $$("#tab-code details.cx-menu[open]").forEach((d) => { if (!d.contains(e.target)) d.open = false; });
});
document.addEventListener("keydown", (e) => {
  if (state.tab !== "code" || $("#tab-code").hidden || e.metaKey || e.ctrlKey || e.altKey) return;
  if (e.target.closest?.("input, textarea, select, [contenteditable]")) { if (e.key === "Escape" && e.target.matches("#cx-q, #cx-fq")) e.target.blur(); return; }
  if (document.querySelector("dialog[open]")) return;
  if (e.key === "/") { e.preventDefault(); (cx.mode === "history" ? $("#cx-q") : $("#cx-fq")).focus(); }
  if (cx.mode === "history" && e.key === "j") { e.preventDefault(); window.stepCommit?.(1); }
  if (cx.mode === "history" && e.key === "k") { e.preventDefault(); window.stepCommit?.(-1); }
});

setCodeSide(cx.mode);
syncHistoryBtn();
Object.assign(window, { showFile, showCodePane, renderCodeTree, loadCodeWorkspaces });
