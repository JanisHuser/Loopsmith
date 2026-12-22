// The requirement files and system files of a project, on the Requirements tab: what the agents drafted, and the one
// thing only the user does, agreeing. Nothing is built from a draft; an agreed story becomes a lane.
// Uses helpers from app.js ($, $$, esc, api, guard, state, setHtml, toast, refreshProject).

const rf = { pid: null, data: null, at: 0, busy: false };
const RF_EVERY = 15000;  // while the tab is open, the files are read again this often (a chat may write them)

async function loadReqFiles(force = false) {
  const p = state.project;
  if (!p || rf.busy || (!force && rf.pid === p.id && Date.now() - rf.at < RF_EVERY)) return;
  rf.busy = true;
  try {
    const data = await api(`/api/projects/${p.id}/requirement-files`);
    Object.assign(rf, { pid: p.id, data, at: Date.now() });
  } catch (e) { /* the page shows what it had */ } finally { rf.busy = false; }
  drawReqFiles();
}

const renameBtn = (name, title) => `<button class="hbtn small quiet" data-rename="${esc(name)}" data-title="${esc(title)}">Rename</button>`;
const rfChip = (status) => `<span class="rf-st ${esc(status || "draft")}">${esc(status || "draft")}</span>`;
function rfReq(r) {
  const [, name] = r.name.split("/");
  return `<li class="rf-req"><div><b>${esc(r.title || name)}</b>${rfChip(r.status)}${r.id ? `<span class="mono">${esc(r.id)}</span>` : ""}${
    r.sound ? "" : `<span class="rf-st bad">breaks the format</span>`}${
    r.status === "draft" && r.sound ? `<button class="hbtn small" data-agree="${esc(r.name)}">Agree</button>` : ""}${renameBtn(r.name, r.title)}</div>
    <p>${esc(r.sentence)}</p><ul>${r.examples.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></li>`;
}
function rfStory(s) {
  const drafts = s.requirements.filter((r) => r.status === "draft").length;
  const can = drafts && s.has_story && s.requirements.every((r) => r.sound);
  return `<details class="rf-story" data-story="${esc(s.name)}"><summary><b>${esc(s.title || s.name)}</b>${rfChip(s.status)}
      <small>${s.requirements.length} requirement${s.requirements.length === 1 ? "" : "s"}${drafts ? ` · ${drafts} to agree` : ""}</small>${
      can ? `<button class="hbtn small primary" data-agree="${esc(s.name)}">Agree story</button>` : ""}</summary>
    <div class="rf-who"><p>${esc(s.sentence || (s.has_story ? "" : "This folder has no story.md yet."))}</p>${s.has_story ? renameBtn(s.name, s.title) : ""}</div>
    <ul>${s.requirements.map(rfReq).join("")}</ul></details>`;
}
function rfSystem(s) {
  return `<li class="rf-req"><div><b>${esc(s.title || s.name)}</b>${rfChip(s.status)}${s.sound ? "" : `<span class="rf-st bad">breaks the format</span>`}${
    s.status === "draft" && s.sound ? `<button class="hbtn small" data-agree-system="${esc(s.name)}">Agree</button>` : ""}</div>
    <p>${esc(s.sentence)}</p><p class="mono">${esc(s.stack)}${s.layers.length ? ` · layers: ${esc(s.layers.join(" → "))}` : ""}</p></li>`;
}

function drawReqFiles() {
  const box = $("#rv-files"), d = rf.data;
  if (!box) return;
  if (!d || rf.pid !== state.project?.id || (!d.stories.length && !d.systems.length)) { box.hidden = true; return; }
  const open = new Set($$("details[open]", box).map((x) => x.dataset.story));
  const drafts = d.stories.reduce((n, s) => n + s.requirements.filter((r) => r.status === "draft").length, 0);
  const built = d.stories.filter((s) => s.status !== "draft").length;
  box.hidden = false;
  const changed = setHtml(box, `<div class="ov-card-head"><h2>Requirement files</h2>
      <small>${d.stories.length} stor${d.stories.length === 1 ? "y" : "ies"} · ${built} agreed${drafts ? ` · ${drafts} draft${drafts === 1 ? "" : "s"} to agree` : ""}</small></div>
    <p class="subtle">Agents write these files as drafts. Nothing is built from a draft: a story is built once you agreed every requirement in it.</p>
    ${d.systems.length ? `<span class="cap">Systems</span><ul>${d.systems.map(rfSystem).join("")}</ul>` : ""}
    ${d.stories.length ? `<span class="cap">Stories</span>${d.stories.map(rfStory).join("")}` : ""}
    ${d.problems.length ? `<details class="rf-story"><summary><b>${d.problems.length} file${d.problems.length === 1 ? "" : "s"} break the format</b></summary><ul>${d.problems.map((x) => `<li class="rf-req"><p>${esc(x)}</p></li>`).join("")}</ul></details>` : ""}`);
  if (!changed) return;
  $$("details[data-story]", box).forEach((x) => { x.open = open.has(x.dataset.story); });
  $$("[data-rename]", box).forEach((b) => b.onclick = guard(async (e) => {
    e.preventDefault(); e.stopPropagation();
    const title = prompt("New title. The file and every reference to it follow.", b.dataset.title);
    if (!title?.trim() || title.trim() === b.dataset.title) return;
    await api(`/api/projects/${state.project.id}/requirement-files/rename`, { method: "POST", body: { name: b.dataset.rename, title: title.trim() } });
    toast(`Renamed to "${title.trim()}"`); await loadReqFiles(true); refreshProject(true);
  }));
  const agree = (path, name) => guard(async (e) => {
    e.preventDefault(); e.stopPropagation();
    const out = await api(`/api/projects/${state.project.id}/${path}`, { method: "POST", body: { name } });
    toast(out.agreed.length ? `Agreed: ${out.agreed.join(", ")}` : "Nothing was left to agree");
    await loadReqFiles(true); await refreshProject(true);
  });
  $$("[data-agree]", box).forEach((b) => b.onclick = agree("requirement-files/agree", b.dataset.agree));
  $$("[data-agree-system]", box).forEach((b) => b.onclick = agree("systems/agree", b.dataset.agreeSystem));
}
Object.assign(window, { loadReqFiles });
