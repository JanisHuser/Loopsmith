// Guidance tab (what the agents follow: instructions, constraints, decisions, behaviour, development guidance) and
// Quality tab (gates, goals, findings).
// Uses helpers from app.js ($, $$, esc, api, guard, toast, state, fieldInput, readField, sameValue, setHtml, renderMeta).

// --------------------------------------------------------------- guidance rows
// Instructions and decisions every agent gets: the description, the concept's constraints and approved decisions
// (Thinker, edited in Requirements → Product concept), the guidance lines for all agents, and open questions.
function renderGuidanceRows(p) {
  if (!p) return;
  const c = p.concept || {}, list = (xs) => `<ul>${xs.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>`;
  const plural = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`;
  const questions = c.open_questions || [];  // the Realist adds its questions here too
  const rows = [
    ["Project instructions", p.description ? `<p>${esc(p.description)}</p>` : `<p class="muted">No description yet.</p>`,
      p.description ? ["pass", "Active"] : ["", "Not set"]],
    ["Technical constraints", (c.constraints || []).length ? list(c.constraints) : `<p class="muted">None yet. They come from the product concept.</p>`,
      ["", plural((c.constraints || []).length, "rule")]],
    ["Approved decisions", (c.decisions || []).length ? list(c.decisions) : `<p class="muted">None yet. Answered questions and approvals land here.</p>`,
      ["", plural((c.decisions || []).length, "decision")]],
    ["Agent behaviour", (p.notes || []).length ? list(p.notes) : `<p class="muted">None.</p>`,
      ["", plural((p.notes || []).length, "instruction")]],
  ];
  if (questions.length) rows.push(["Open questions", list(questions) + `<button class="btn small" data-discuss>Answer in chat</button>`,
    ["wait", `${questions.length} open`]]);
  setHtml($("#guidance-rows"), rows.map(([title, body, [cls, label]]) => `<article class="guidance-row"><h3>${title}</h3>
    <div>${body}</div><span class="state ${cls}">${label}</span></article>`).join(""));
  const discuss = $("#guidance-rows [data-discuss]");
  if (discuss) discuss.onclick = guard(() => window.discussOpenQuestions());
}
function openMetaForm(focus) {
  window.renderMeta?.();
  $("#desc-box").hidden = false;
  const el = $(focus);
  if (focus === "#p-notes" && el.value && !el.value.endsWith("\n")) el.value += "\n";
  el.focus(); el.setSelectionRange(el.value.length, el.value.length);
  $("#desc-box").scrollIntoView({ behavior: "smooth", block: "nearest" });
}
$("#btn-edit-meta").onclick = () => openMetaForm("#p-desc");
$("#btn-add-guidance").onclick = () => openMetaForm("#p-notes");
$("#btn-cancel-meta").onclick = () => { $("#desc-box").hidden = true; };
window.renderGuidanceRows = renderGuidanceRows;

// --------------------------------------------------------------- guidance
let guidanceData = null;
async function loadGuidance() {
  if (!state.pid) return;
  guidanceData = await api(`/api/projects/${state.pid}/guidance`);
  const groups = {};
  guidanceData.fields.forEach((f) => (groups[f.group] ||= []).push(f));
  $("#guidance-form").innerHTML = Object.entries(groups).map(([g, fields]) => `<div class="set-group"><h3>${esc(g.replace("Guidance · ", ""))}</h3>` +
    fields.map((f) => {
      const own = f.source === "project";
      return `<div class="set-row g-row ${own ? "" : "inherited"}" data-row="${esc(f.key)}">
        <div class="lbl"><label class="inline"><input type="checkbox" data-own="${esc(f.key)}" ${own ? "checked" : ""}>
          <b>${esc(f.label)}</b></label><small class="mono">${esc(f.key)}</small>${f.help ? `<br><small>${esc(f.help)}</small>` : ""}</div>
        <div>${fieldInput(f, f.effective, own ? "" : "disabled")}</div>
        <div class="src">${own ? "project" : `inherited<br><small>${esc(f.source)}</small>`}</div></div>`;
    }).join("") + "</div>").join("");
  $$("#guidance-form [data-own]").forEach((c) => c.onchange = () => {
    const key = c.dataset.own, row = $(`[data-row="${key}"]`);
    row.classList.toggle("inherited", !c.checked);
    $$("[data-key]", row).forEach((el) => {
      el.disabled = !c.checked;
      if (!c.checked) {  // show the inherited value again
        const f = guidanceData.fields.find((x) => x.key === key);
        if (el.type === "checkbox") el.checked = !!f.inherited; else el.value = f.inherited ?? "";
      }
    });
  });
  $$("#guidance-form input[type=checkbox][data-key]").forEach((c) => c.addEventListener("change", () => {
    c.previousElementSibling.textContent = c.checked ? "On" : "Off";
  }));
  const errs = guidanceData.rule_errors || [];
  $("#guidance-rules").textContent = `# preset: ${guidanceData.preset}\n${guidanceData.rules || "(no rules)"}` +
    (errs.length ? `\n\n# PROBLEMS\n${errs.map((e) => `# ${e}`).join("\n")}` : "");
}
$("#btn-save-guidance").onclick = guard(async () => {
  const changes = {};
  guidanceData.fields.forEach((f) => {
    const own = $(`[data-own="${f.key}"]`).checked, el = $(`[data-row="${f.key}"] [data-key]`);
    const wasOwn = f.source === "project";
    if (!own && wasOwn) changes[f.key] = null;
    else if (own && (!wasOwn || !sameValue(readField(el), f.effective))) changes[f.key] = readField(el);
  });
  if (!Object.keys(changes).length) return toast("No changes");
  await api(`/api/projects/${state.pid}/guidance`, { method: "PUT", body: changes });
  toast(`Saved ${Object.keys(changes).length} change(s)`); loadGuidance();
});
window.loadGuidance = loadGuidance;

// --------------------------------------------------------------- quality
let qualityData = null;
const CAT_LABEL = { structure: "Structure", lint: "Lint", format: "Format", typecheck: "Types", complexity: "Complexity",
  func_length: "Function length", file_length: "File length", duplication: "Duplication", security: "Security",
  secrets: "Secrets", suppression: "Suppressions" };

async function loadQuality() {
  if (!state.pid) return;
  qualityData = await api(`/api/projects/${state.pid}/quality`);
  renderQuality();
}
function gateCard(name, r, detail) {
  const st = !r ? "" : r.skipped || r.passed == null ? "" : r.passed ? "pass" : "fail";
  const label = !r ? "not run" : r.skipped ? "skipped" : r.passed == null ? "off" : r.passed ? "pass" : "fail";
  return `<article class="gate ${st || "skip"}"><small>${esc(name)}</small><strong>${label}</strong><p>${detail || ""}</p></article>`;
}
function renderQuality() {
  const { analysis, gates, baseline } = qualityData;
  const t = gates.tests, r = gates.run;
  const a = analysis || {}, s = a.structure || gates.structure, q = a.quality || gates.quality;
  $("#q-gates").innerHTML =
    gateCard("Tests", t, t ? (t.skipped ? esc(t.output || "") : `<span class="mono">${esc(t.command)}</span>${t.coverage != null ? ` · ${t.coverage}% coverage` : ""}`) : "") +
    gateCard("Run", r, r ? esc(r.detail || "") : "off or not run yet") +
    gateCard("Structure", s, s ? `gate ${esc(s.gate)} · ${s.new} new / ${s.total}` : "") +
    gateCard("Quality", q, q ? `gate ${esc(q.gate)} · ${q.new} new / ${q.total}` : "");
  $("#q-baseline").textContent = baseline ? "Baseline active: only new findings count." : "";
  $("#btn-q-clear").hidden = !baseline;
  const goals = q?.goals || [];
  $("#q-goal-count").textContent = goals.length ? `${goals.length} checks` : "";
  $("#q-goals").innerHTML = goals.length ? `<table class="data-table"><thead><tr><th>Check</th><th>Target</th><th>Actual</th><th>Result</th><th>Note</th></tr></thead><tbody>` +
    goals.map((g) => `<tr><td>${esc(g.label)}</td><td>${esc(g.target)}</td><td>${g.actual == null ? "—" : esc(g.actual)}</td>
      <td>${g.skipped ? `<span class="result-pill skipped">Skipped</span>` : `<span class="result-pill ${g.passed ? "met" : "missed"}">${g.passed ? "Met" : "Missed"}</span>`}</td>
      <td>${esc(g.note || "")}</td></tr>`).join("") + "</tbody></table>"
    : `<p class="muted pad-box">${q?.gate === "off" ? "The quality gate is off." : "Appears after the first verification round, or press Analyse now."}</p>`;
  renderExploits();
  const all = [...(s?.findings || []), ...(q?.findings || [])];
  const cats = [...new Set(all.map((f) => f.category))];
  const cur = $("#q-cat").value;
  $("#q-cat").innerHTML = `<option value="">All categories</option>` + cats.map((c) =>
    `<option value="${esc(c)}" ${c === cur ? "selected" : ""}>${esc(CAT_LABEL[c] || c)} (${all.filter((f) => f.category === c).length})</option>`).join("");
  renderFindings(all);
  const tools = q?.tools || {};
  $("#q-tools").innerHTML = Object.keys(tools).length ? Object.entries(tools).map(([k, v]) =>
    `<span class="tool-chip ${v === "ok" ? "" : v === "missing" ? "missing" : "fail"}" title="${esc(v)}">${esc(k)}${v === "ok" ? "" : ` · ${esc(v)}`}</span>`).join("")
    + `<p class="subtle wide">Missing tools are skipped, not failed.</p>` : `<p class="muted">No analysis yet.</p>`;
}
// What the exploiter proved against the app (app/project/exploits.py); dismissing one is the user's decision.
const EXPLOIT_PILL = { open: ["missed", "Open"], noted: ["skipped", "Noted"], fixed: ["met", "Fixed"], dismissed: ["skipped", "Dismissed"] };
const ATTACK_WORD = { clean: "held", exploited: "broken", incomplete: "attack not finished", unavailable: "not attacked" };
const EXPLOITER_MODES = { features: "Attack every feature", final: "Attack the finished project", off: "Never attack", only: "Attack only, build nothing" };
$("#q-exploiter").onchange = guard(async (e) => {
  try { state.project = await api(`/api/projects/${state.pid}/exploiter`, { method: "PUT", body: { mode: e.target.value } }); toast("Saved"); }
  finally { await loadQuality(); window.refreshProject?.(true); }
});
function renderExploits() {
  const d = qualityData, modes = Object.entries(EXPLOITER_MODES).filter(([k]) => k !== "only" || d.can_only_attack);
  $("#q-exploiter").innerHTML = `<option value="">Default: ${esc(EXPLOITER_MODES[d.exploiter_default])}</option>`
    + modes.map(([k, name]) => `<option value="${k}">${name}</option>`).join("");
  $("#q-exploiter").value = d.exploiter;
  const list = qualityData.exploits || [], attacks = Object.entries(qualityData.attacks || {});
  $("#q-attacks").innerHTML = attacks.map(([w, a]) => `<span title="${esc(a.detail)}">${esc(w)}: ${esc(ATTACK_WORD[a.status] || "attacking")}</span>`).join(" · ");
  $("#q-exploits").innerHTML = list.length ? `<table class="data-table"><thead><tr><th>Exploit</th><th>Severity</th><th>Status</th><th>Found in</th><th></th></tr></thead><tbody>`
    + list.map((x) => `<tr><td><details><summary>${esc(x.id)} ${esc(x.title)}</summary><p>${esc(x.impact)}</p><p class="muted">Breaks: ${esc(x.breaks)}</p>
        ${x.reason ? `<p>Dismissed: ${esc(x.reason)}</p>` : ""}<pre class="mono small">${esc(x.script)}</pre></details></td>
      <td>${esc(x.severity)}</td><td><span class="result-pill ${EXPLOIT_PILL[x.status][0]}">${EXPLOIT_PILL[x.status][1]}</span></td><td>${esc(x.feature || "main")}</td>
      <td>${["open", "noted"].includes(x.status) ? `<button class="btn" data-dismiss="${esc(x.id)}">Dismiss</button>` : ""}</td></tr>`).join("") + "</tbody></table>"
    : `<p class="muted pad-box">${attacks.some(([, a]) => a.status === "clean") ? "The exploiter found nothing that works against the app."
      : "Appears once a feature passes QA: the exploiter then attacks a copy of the app in an isolated sandbox."}</p>`;
  $$("#q-exploits [data-dismiss]").forEach((b) => b.onclick = guard(async () => {
    const reason = prompt(`Why is ${b.dataset.dismiss} no defect, or an accepted risk? It will not block the delivery any more.`);
    if (!reason?.trim()) return;
    qualityData = await api(`/api/projects/${state.pid}/exploits/${b.dataset.dismiss}/dismiss`, { method: "POST", body: { reason } });
    renderQuality(); toast(`${b.dataset.dismiss} dismissed`);
  }));
}
function renderFindings(all) {
  const cat = $("#q-cat").value, onlyNew = $("#q-new").checked;
  const rows = all.filter((f) => (!cat || f.category === cat) && (!onlyNew || f.new !== false));
  $("#q-count").textContent = `${rows.length} shown`;
  $("#q-findings").innerHTML = rows.length ? `<table class="data-table"><tr><th>Category</th><th>File</th><th>Rule</th><th>Message</th><th>Tool</th></tr>` +
    rows.slice(0, 500).map((f) => `<tr><td>${esc(CAT_LABEL[f.category] || f.category)}</td>
      <td class="mono"><a href="#" data-qfile="${esc(f.file)}">${esc(f.file)}${f.line ? `:${f.line}` : ""}</a></td>
      <td class="mono muted">${esc(f.rule)}</td><td>${esc(f.message)}</td><td class="muted small">${esc(f.tool || "")}</td></tr>`).join("") + "</table>"
    : `<div class="findings"><strong>0</strong><span>No findings${onlyNew ? " (new only)" : ""} in the latest analysis.</span></div>`;
  $$("#q-findings [data-qfile]").forEach((a) => a.onclick = (e) => {
    e.preventDefault(); window.openFile?.(a.dataset.qfile);
  });
}
$("#q-cat").onchange = () => qualityData && renderQuality();
$("#q-new").onchange = () => qualityData && renderQuality();
$("#btn-q-run").onclick = guard(async () => {
  $("#btn-q-run").disabled = true; toast("Analysing…");
  try { qualityData = await api(`/api/projects/${state.pid}/quality/run`, { method: "POST" }); renderQuality(); }
  finally { $("#btn-q-run").disabled = false; }
});
$("#btn-q-baseline").onclick = guard(async () => {
  if (!confirm("Accept all current findings as the baseline? Only new findings will count against the goals afterwards.")) return;
  qualityData = await api(`/api/projects/${state.pid}/quality/baseline`, { method: "POST", body: { action: "create" } });
  renderQuality(); toast("Baseline saved");
});
$("#btn-q-clear").onclick = guard(async () => {
  qualityData = await api(`/api/projects/${state.pid}/quality/baseline`, { method: "POST", body: { action: "clear" } });
  renderQuality(); toast("Baseline cleared");
});
window.loadQuality = loadQuality;
