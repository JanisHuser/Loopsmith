// Plugins page of a project: what other systems lend to Loopsmith (agents, skills, context, requirements, tickets) and
// what it writes for them. Uses helpers from app.js ($, $$, esc, api, guard, toast, state, fieldInput, readField, setHtml).
const PLUGIN_LENDS = { agents: "Agents", skills: "Skills", context: "Context for agents", source: "Import", sink: "Export" };
let pluginList = [];

async function loadPlugins() {
  if (!state.pid) return;
  const pid = state.pid, list = await api(`/api/projects/${pid}/plugins`);
  if (pid !== state.pid) return;  // another project was opened meanwhile
  pluginList = list;
  renderPlugins();
}
function pluginCard(x) {
  const lends = x.lends.map((k) => k === "agents" ? `Agents: ${x.roles.join(", ")}` : PLUGIN_LENDS[k]);
  const can = (k) => x.on && !x.error && x.lends.includes(k);
  return `<article class="surface pad-box plugin" data-plugin="${esc(x.name)}">
    <div class="plugin-head"><div><h3>${esc(x.title)}</h3><span class="subtle">${x.built_in ? "Built in" : "Installed"}${lends.length ? ` · ${esc(lends.join(" · "))}` : ""}</span></div>
      <label class="switch"><span>${x.on ? "On" : "Off"}</span><input type="checkbox" role="switch" data-on ${x.on ? "checked" : ""} ${x.error && !x.on ? "disabled" : ""} aria-label="${esc(x.title)}"><i></i></label></div>
    ${x.description ? `<p>${esc(x.description)}</p>` : ""}
    ${x.error ? `<p class="plugin-error">Cannot be used: ${esc(x.error)}</p>` : ""}
    ${x.on && x.options.length ? x.options.map((f) => `<div class="set-row"><div class="lbl"><b>${esc(f.label)}</b><br><small>${esc(f.help)}</small></div><div>${fieldInput(f, f.value, `aria-label="${esc(f.label)}"`)}</div></div>`).join("") : ""}
    ${can("sink") ? `<p class="subtle">Writes to <code>${esc(x.folder)}/</code> whenever work is delivered.</p>` : ""}
    <div class="title-actions">${x.on && x.options.length ? `<button class="btn" data-save>Save</button>` : ""}
      ${can("source") ? `<button class="btn" data-preview>Preview import</button>` : ""}
      ${can("sink") ? `<button class="btn" data-export>Export now</button>` : ""}</div>
    <div data-report aria-live="polite"></div></article>`;
}
function renderPlugins() {
  setHtml($("#plugin-list"), pluginList.map(pluginCard).join("") || `<p class="muted">No plugins installed.</p>`);
  $$("#plugin-list [data-plugin]").forEach((card) => {
    const name = card.dataset.plugin, url = `/api/projects/${state.pid}/plugins/${name}`;
    const on = (sel, fn) => { const b = $(sel, card); if (b) b.onclick = guard(fn); };
    const save = async (to) => {
      const options = Object.fromEntries($$("[data-key]", card).map((el) => [el.dataset.key, readField(el)]));
      pluginList = await api(url, { method: "PUT", body: { on: to, options } });
    };
    $("[data-on]", card).onchange = guard(async (e) => { try { await save(e.target.checked); } finally { renderPluginsFresh(); } });
    on("[data-save]", async () => { await save(true); renderPluginsFresh(); toast("Saved"); });
    on("[data-preview]", async () => {
      await save(true);  // preview what the fields say now
      showReport(card, url, await api(`${url}/import`, { method: "POST", body: { save: false } }));
    });
    on("[data-export]", async () => {
      await save(true);
      const r = await api(`${url}/export`, { method: "POST" });
      toast(`${r.files.length} file(s) written`);
    });
  });
}
// setHtml leaves unchanged markup alone, but a switch the server refused must show its old state again.
function renderPluginsFresh() { setHtml($("#plugin-list"), ""); renderPlugins(); }

function showReport(card, url, r) {
  const list = (title, xs) => xs.length ? `<details class="disclosure" ${xs.length <= 12 ? "open" : ""}><summary>${title} <span class="subtle">${xs.length}</span></summary><ul>${xs.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></details>` : "";
  const n = r.created.length + r.updated.length;
  const box = $("[data-report]", card);
  box.innerHTML = `${list("New", r.created)}${list("Changed", r.updated)}${list("No longer in the source (kept here)", r.gone)}${list("Notes", r.notes)}
    <p class="subtle">${r.unchanged} unchanged.${r.updated.length ? " Changed requirements are verified again." : ""}</p>
    ${n ? `<button class="btn primary" data-import>Import ${n} item${n === 1 ? "" : "s"}</button>` : ""}`;
  const go = $("[data-import]", box);
  if (go) go.onclick = guard(async () => {
    go.disabled = true;
    try {
      await api(`${url}/import`, { method: "POST", body: { save: true } });
      box.innerHTML = ""; toast(`Imported ${n} item${n === 1 ? "" : "s"}`); refreshProject();
    } finally { go.disabled = false; }
  });
}
window.loadPlugins = loadPlugins;
