// Code tab: the project's files and its git history in one view, with the repository actions on top.
// Left: Files (tree) or Commits (branch + list). Main: a file (with the commits that touched it) or a commit's diff.
// Uses helpers from app.js ($, $$, esc, api, guard, state) and gitbrowser.js (showCommit).

const code = { side: (() => { try { return localStorage.getItem("code-side") || "files"; } catch (e) { return "files"; } })() };

function setCodeSide(side) {
  code.side = side;
  try { localStorage.setItem("code-side", side); } catch (e) { /* storage blocked: keep it for this page */ }
  $$("[data-codeside]").forEach((b) => b.classList.toggle("on", b.dataset.codeside === side));
  $("#code-files").hidden = side !== "files";
  $("#code-commits").hidden = side !== "commits";
}

// The main pane shows either a file or a commit.
function showCodePane(mode) {
  $("#code-file").hidden = mode !== "file";
  $("#code-commit").hidden = mode !== "commit";
}

// Project notes are markdown files in docs/notes/ (see app/project/notes.py): they can be edited right here.
const NOTES_DIR = "docs/notes/";
const isNote = (path) => path.startsWith(NOTES_DIR) && path.endsWith(".md") && !path.slice(NOTES_DIR.length).includes("/");

function showFile(r) {
  state.file = r.path;
  $("#file-path").textContent = r.path;
  $("#file-view").textContent = r.content;
  $("#file-history").hidden = true;
  $("#file-history-btn").textContent = "History";
  $("#file-edit-btn").hidden = !isNote(r.path);
  setNoteEditing(false);
  showCodePane("file");
  showLastCommit(r.path);
}

function setNoteEditing(on) {
  $("#file-edit").hidden = !on;
  $("#file-view").hidden = on;
  $("#file-edit-btn").textContent = on ? "Editing…" : "Edit";
  $("#file-edit-btn").disabled = on;
  if (on) { $("#file-editor").value = $("#file-view").textContent; $("#file-editor").focus(); }
}
$("#file-edit-btn").onclick = () => setNoteEditing(true);
// While a note is being edited, Copy takes the editor's (possibly unsaved) text.
$("#file-copy-btn").onclick = () => copyText($("#file-edit").hidden ? $("#file-view").textContent : $("#file-editor").value,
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
  setCodeSide("files");
  await window.openFile(NOTES_DIR + r.name);
  setNoteEditing(true);
});

// Like GitHub: the latest commit that touched the file in one bar; the full list stays behind "History".
async function showLastCommit(path) {
  const bar = $("#file-last");
  bar.hidden = true;
  const rows = await api(`/api/projects/${state.pid}/git/log?ref=HEAD&n=1&path=${encodeURIComponent(path)}`).catch(() => []);
  if (state.file !== path) return;  // another file was opened meanwhile
  const c = rows[0];
  bar.innerHTML = c ? `<span class="mono small">${esc(c.short)}</span><a href="#" class="grow" data-sha="${esc(c.hash)}">${esc(c.subject)}</a>
      <span class="muted small">${esc(c.when)}</span>` : `<span class="muted small">Not committed yet.</span>`;
  const a = $("#file-last [data-sha]");
  if (a) a.onclick = (e) => { e.preventDefault(); window.showCommit(a.dataset.sha); };
  bar.hidden = false;
}

$("#file-history-btn").onclick = guard(async () => {
  const box = $("#file-history");
  if (!box.hidden) { box.hidden = true; $("#file-history-btn").textContent = "History"; return; }
  const rows = await api(`/api/projects/${state.pid}/git/log?ref=HEAD&n=50&path=${encodeURIComponent(state.file)}`);
  box.innerHTML = rows.length ? `<div class="small muted">Commits that changed this file (newest first):</div><ul class="items mono">${rows.map((c) =>
    `<li data-sha="${esc(c.hash)}"><span class="s">${esc(c.subject)}</span><small>${esc(c.short)} · ${esc(c.when)}</small></li>`).join("")}</ul>`
    : `<p class="muted small">Not committed yet.</p>`;
  $$("#file-history [data-sha]").forEach((li) => li.onclick = () => window.showCommit(li.dataset.sha));
  box.hidden = false;
  $("#file-history-btn").textContent = "Hide history";
});

$$("[data-codeside]").forEach((b) => b.onclick = () => setCodeSide(b.dataset.codeside));
setCodeSide(code.side);
showCodePane("commit");
Object.assign(window, { showFile, showCodePane });
