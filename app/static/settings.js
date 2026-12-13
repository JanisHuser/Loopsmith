// Settings page, organised like VS Code: a table of contents on the left, one search box on top that filters every
// setting by label, key, description, group and options. "@modified" shows only what is changed on this page.
// Uses helpers from app.js ($, $$, esc, api, guard, toast, fieldInput, readField, sameValue, loadHealth).

const sets = { data: [], sections: [], query: "" };
const slug = (kind, s) => `set-${kind}-` + s.toLowerCase().replace(/[^a-z0-9]+/g, "-");  // a section and a group may share a name

function settingHaystack(f) {
  return [f.label, f.key, f.help, f.group, f.section, ...(f.options || [])].join(" ").toLowerCase();
}

// Wrap each search term in <mark>; the text is escaped first, so marks never break the markup.
function markTerms(text, terms) {
  let html = esc(text);
  for (const t of terms) {
    const re = new RegExp(`(${esc(t).replace(/[.*+?^${}()|[\]\\]/g, "\\$&")})`, "gi");
    html = html.replace(/(<[^>]*>)|([^<]+)/g, (m, tag, txt) => tag || txt.replace(re, "<mark>$1</mark>"));
  }
  return html;
}

function parseQuery(q) {
  const words = q.toLowerCase().split(/\s+/).filter(Boolean);
  return { modified: words.includes("@modified"), terms: words.filter((w) => w !== "@modified") };
}

function settingRow(f) {
  const changed = f.source === "settings";
  return `<div class="set-row ${changed ? "modified" : ""} ${f.type === "text" ? "tall" : ""}" data-row="${esc(f.key)}">
    <div class="lbl"><div><b data-l>${esc(f.label)}</b><span class="mono" data-k>${esc(f.key)}</span>${
      changed && f.type !== "secret" ? `<a href="#" data-reset="${esc(f.key)}" title="Back to the default">reset</a>` : f.source === "env" ? `<span class="mono">.env</span>` : ""}</div>${f.help ? `<small data-h>${esc(f.help)}</small>` : ""}</div>
    <div class="ctl">${fieldInput(f, f.value)}</div></div>`;
}
// What differs from the saved values right now; the Save button counts it.
function pendingSettings() {
  const changes = {};
  $$("#settings-form [data-key]").forEach((el) => {
    const f = sets.data.find((x) => x.key === el.dataset.key);
    if (f.type === "secret") { if (el.value) changes[f.key] = el.value; }
    else if (!sameValue(readField(el), f.value)) changes[f.key] = readField(el);
  });
  return changes;
}
function syncSave() {
  const keys = Object.keys(pendingSettings()), n = keys.length;
  $("#btn-save-settings").textContent = n ? `Save ${n} change${n === 1 ? "" : "s"}` : "Save";
  $("#btn-save-settings").disabled = !n;
  $$("#settings-form .set-row").forEach((r) => r.classList.toggle("dirty", keys.includes(r.dataset.row)));
}
// Open the Settings page at one setting (other pages link here).
window.openSetting = (key) => { sets.query = key; $("#settings-search").value = key; showPage("settings"); };

function renderSettings() {
  const bySection = sets.sections.map((s) => ({ ...s, groups: s.groups.map((g) => ({ name: g, fields: sets.data.filter((f) => f.group === g) })) }));
  const known = new Set(sets.sections.flatMap((s) => s.groups));
  const rest = sets.data.filter((f) => !known.has(f.group));
  if (rest.length) bySection.push({ name: "Other", description: "", groups: [{ name: "Other", fields: rest }] });
  $("#settings-form").innerHTML = bySection.map((s) => `<section class="set-sec" id="${slug("sec", s.name)}" data-sec="${esc(s.name)}">
      <div class="set-title"><h2 class="cap">${esc(s.name)}</h2>${s.description ? `<p>${esc(s.description)}</p>` : ""}</div>
      ${s.groups.filter((g) => g.fields.length).map((g) => `<div class="set-group" id="${slug("grp", g.name)}" data-grp="${esc(g.name)}">
        <h3>${esc(g.name.replace(/^Guidance · /, ""))}</h3>${g.fields.map(settingRow).join("")}</div>`).join("")}</section>`).join("")
    + `<p class="muted set-empty" hidden>No settings match. Try fewer words, or clear the search.</p>`;
  $("#settings-toc").innerHTML = bySection.map((s) => `<a href="#" data-toc="${slug("sec", s.name)}" class="toc-sec"><span>${esc(s.name)}</span><small data-n></small>${s.groups.some((g) => g.fields.some((f) => f.source === "settings")) ? `<i title="Changed on this page"></i>` : ""}</a>`
    + s.groups.filter((g) => g.fields.length).map((g) => `<a href="#" data-toc="${slug("grp", g.name)}" class="toc-grp" ${g.name === s.name ? "data-same" : ""}><span>${esc(g.name.replace(/^Guidance · /, ""))}</span><small data-n></small></a>`).join("")).join("");
  $$("#settings-toc [data-toc]").forEach((a) => a.onclick = (e) => {
    e.preventDefault(); document.getElementById(a.dataset.toc)?.scrollIntoView({ behavior: "smooth", block: "start" });
  });
  $$("#settings-form [data-reset]").forEach((a) => a.onclick = guard(async (e) => {
    e.preventDefault(); await api("/api/settings", { method: "PUT", body: { _reset: [a.dataset.reset] } }); loadSettings();
  }));
  $$("#settings-form input[type=checkbox]").forEach((c) => c.onchange = () => { syncSave(); c.previousElementSibling.textContent = c.checked ? "On" : "Off"; });
  $("#settings-form").oninput = syncSave;
  filterSettings(); syncSave();
}

// Hide rows that do not match; groups and sections without a visible row go too. Counts go into the TOC.
function filterSettings() {
  const { modified, terms } = parseQuery(sets.query);
  let shown = 0;
  for (const f of sets.data) {
    const row = $(`#settings-form [data-row="${CSS.escape(f.key)}"]`);
    if (!row) continue;
    const hay = settingHaystack(f);
    const ok = (!modified || f.source === "settings") && terms.every((t) => hay.includes(t));
    row.hidden = !ok;
    shown += ok;
    row.querySelector("[data-l]").innerHTML = markTerms(f.label, terms);
    row.querySelector("[data-k]").innerHTML = markTerms(f.key, terms);
    const h = row.querySelector("[data-h]");
    if (h) h.innerHTML = markTerms(f.help, terms);
  }
  const filtering = modified || terms.length > 0;
  $$("#settings-form [data-grp]").forEach((g) => {
    const n = g.querySelectorAll(".set-row:not([hidden])").length;
    g.hidden = !n;
    const toc = $(`#settings-toc [data-toc="${g.id}"]`);
    toc.hidden = !n || toc.hasAttribute("data-same");  // "Cost › Cost": the section entry is enough
    toc.querySelector("[data-n]").textContent = filtering ? n : "";
  });
  $$("#settings-form [data-sec]").forEach((s) => {
    const n = s.querySelectorAll(".set-row:not([hidden])").length;
    s.hidden = !n;
    const toc = $(`#settings-toc [data-toc="${s.id}"]`);
    toc.hidden = !n; toc.querySelector("[data-n]").textContent = filtering ? n : "";
  });
  $("#settings-form .set-empty").hidden = shown > 0;
  const modCount = sets.data.filter((f) => f.source === "settings").length;
  $("#settings-count").textContent = filtering ? `${shown} of ${sets.data.length} settings` : `${sets.data.length} settings`;
  $("#settings-modified").textContent = `@modified${modCount ? ` ${modCount}` : ""}`;
  $("#settings-modified").classList.toggle("on", modified);
}

async function loadSettings() {
  [sets.data, sets.sections] = await Promise.all([api("/api/settings"), api("/api/settings/sections")]);
  renderSettings();
}
window.loadSettings = loadSettings;

$("#settings-search").oninput = (e) => { sets.query = e.target.value; filterSettings(); };
$("#settings-search").onkeydown = (e) => { if (e.key === "Escape") { e.target.value = sets.query = ""; filterSettings(); } };
$("#settings-modified").onclick = () => {
  const { modified, terms } = parseQuery($("#settings-search").value);  // the box is the source of truth
  sets.query = (modified ? terms : ["@modified", ...terms]).join(" ");
  $("#settings-search").value = sets.query; filterSettings();
};
// Like VS Code: typing "/" (or Ctrl/Cmd+F) on the Settings page jumps to the search box.
document.addEventListener("keydown", (e) => {
  if ($("#settings-page").hidden) return;
  const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName || "");
  if ((e.key === "/" && !typing) || (e.key === "f" && (e.metaKey || e.ctrlKey))) {
    e.preventDefault(); $("#settings-search").focus(); $("#settings-search").select();
  }
});

$("#btn-save-settings").onclick = guard(async () => {
  const changes = pendingSettings();
  if (!Object.keys(changes).length) return toast("No changes");
  await api("/api/settings", { method: "PUT", body: changes });
  toast(`Saved ${Object.keys(changes).length} setting(s)`); loadSettings(); loadHealth();
});
