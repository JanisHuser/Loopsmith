// Mockups in the chat: the designer agent's screens (docs/mockups/*.html) are listed under the chats, a designer chat
// shows its screen at the top, and the studio, an overlay over the whole app (or the whole screen), is where the user
// marks what should change. A markup is a box or a pin in fractions of the page size, a comment, and the elements it
// covers (read from the preview's DOM, so a text-only model knows what was marked). Uses helpers from app.js ($, $$,
// esc, api, guard, toast, state, md, switchTab, syncHash, loadSession, newSession, queuedToast, ST_LABEL).

const mk = { pid: null, list: [], name: null, cur: null, html: null, tool: "box", sel: null, sid: null, open: false,
  saveTimer: null, pollTimer: null, seq: 0, session: null, versions: [], comparing: false, shownName: null };

// The screen open in the studio, for the URL: #/p/<pid>/mockups/<name>
window.mockupName = () => (mk.open ? mk.name : null);

function resetForProject() {
  if (mk.pid === state.pid) return;
  if (mk.open) hideStudio();
  Object.assign(mk, { pid: state.pid, list: [], name: null, cur: null, html: null, sel: null, sid: null, session: null,
    versions: [], comparing: false, shownName: null });
}

// The screens listed under the chats.
async function loadMockupList() {
  if (!state.pid) return;
  resetForProject();
  const seq = ++mk.seq;
  const list = await api(`/api/projects/${state.pid}/mockups`);
  if (seq !== mk.seq) return;
  mk.list = list;
  renderMockupList();
}
window.loadMockupList = guard(loadMockupList);

const countsHtml = (m) => `${m.review ? `<span class="st waiting">${m.review} to check</span> ` : ""}${m.open
  ? `<span class="st">${m.open} open</span>` : m.review ? "" : `<span class="st done">no open markups</span>`}`;

function renderMockupList() {
  const n = mk.list.reduce((a, m) => a + m.open + (m.review || 0), 0);
  $("#mockup-open").hidden = !n; $("#mockup-open").textContent = n;
  $("#mockup-open").title = `${n} markup(s) open or waiting for your check`;
  const active = mk.open ? mk.name : state.session?.mockup;
  $("#mockup-list").innerHTML = mk.list.map((m) => `<li class="chat-thread mk-thread ${m.name === active ? "active" : ""}" data-mockup="${esc(m.name)}"
      title="Open “${esc(m.title)}” to mark it up"><span class="ttl">${esc(m.title)}</span><small>${countsHtml(m)}</small></li>`).join("")
    || `<li class="chat-thread hint" data-new-mockup>Describe a screen and @designer draws it</li>`;
  $$("#mockup-list [data-mockup]").forEach((li) => li.onclick = () => window.openMockup(li.dataset.mockup));
  $$("#mockup-list [data-new-mockup]").forEach((li) => li.onclick = startNewMockup);
}

// A preview that runs nothing: scripts and inline handlers are taken out (the saved file keeps them).
function cleanHtml(html) {
  const doc = new DOMParser().parseFromString(html || "", "text/html");  // parsing runs no scripts
  doc.querySelectorAll("script").forEach((s) => s.remove());
  doc.querySelectorAll("*").forEach((el) => [...el.attributes].forEach((a) => {
    if (/^on/i.test(a.name) || /^\s*javascript:/i.test(a.value)) el.removeAttribute(a.name);
  }));
  return (doc.doctype ? `<!DOCTYPE ${doc.doctype.name}>` : "") + doc.documentElement.outerHTML;
}

// ---------------------------------------------------------------- the screen at the top of a designer chat
async function renderChatMockup(s) {
  const box = $("#chat-mockup");
  if (!s || (!s.mockup && s.mode !== "mockup")) { box.hidden = true; box.dataset.key = ""; return; }
  if (!s.mockup) {  // a new designer chat: the screen shows up here once it is saved
    box.dataset.key = "";
    box.innerHTML = `<div class="cm-hint">${s.busy ? "@designer is drawing the screen… it shows up here once it is saved."
      : "Describe a screen below: what it is for, who uses it, what is on it. @designer draws it as an HTML page you can mark up."}</div>`;
    box.hidden = false;
    return;
  }
  if (!mk.list.some((m) => m.name === s.mockup)) await loadMockupList();
  const row = mk.list.find((m) => m.name === s.mockup);
  if (state.sid !== s.id) return;
  if (!row) { box.hidden = true; return; }
  const key = `${row.name}@${row.updated}`;
  if (box.dataset.key !== key) {
    box.dataset.key = key;
    box.innerHTML = `<button type="button" class="cm-thumb" data-open-mockup title="Open full screen to mark it up">
        <iframe sandbox="" tabindex="-1" aria-hidden="true" title=""></iframe></button>
      <div class="cm-info"><div class="cm-title">${esc(row.title)}</div><div class="cm-meta"></div>
        <div class="cm-path subtle mono">${esc(row.path)}</div></div>
      <div class="cm-actions"><button type="button" class="btn primary small" data-open-mockup>✎ Mark up</button></div>`;
    $$("[data-open-mockup]", box).forEach((b) => b.onclick = () => window.openMockup(row.name));
    const cur = await api(`/api/projects/${state.pid}/mockups/${encodeURIComponent(row.name)}`).catch(() => null);
    if (cur && box.dataset.key === key) $("iframe", box).srcdoc = cleanHtml(cur.html);
  }
  $(".cm-meta", box).innerHTML = countsHtml(row);
  box.hidden = false;
  $$("#mockup-list [data-mockup]").forEach((li) => li.classList.toggle("active", !mk.open && li.dataset.mockup === s.mockup));
}
window.showChatMockup = (s) => renderChatMockup(s).catch(() => {});

// ---------------------------------------------------------------- the studio: open, close, full screen
window.openMockup = guard(async (name) => {
  if (!name) return closeStudio();
  resetForProject();
  if (state.tab !== "chat") switchTab("chat");
  await flushMarkups();
  if (mk.name !== name) Object.assign(mk, { name, cur: null, sel: null, sid: null, session: null, comparing: false });
  mk.open = true;
  $("#mockup-studio").hidden = false;
  document.body.classList.add("studio-open");
  renderMockupList(); renderDesigner();
  await loadMockup();
  syncHash();
});
function hideStudio() {
  mk.open = false;
  clearTimeout(mk.pollTimer);
  $("#mockup-studio").hidden = true;
  document.body.classList.remove("studio-open");
  if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
}
async function closeStudio() {
  if (!mk.open) return;
  hideStudio();
  syncHash();
  await flushMarkups();
  await loadMockupList();
  if (state.session) await renderChatMockup(state.session);
}
$("#btn-mockup-close").onclick = guard(closeStudio);
$("#btn-mockup-fs").onclick = guard(async () => {
  if (document.fullscreenElement) await document.exitFullscreen();
  else await $("#mockup-studio").requestFullscreen();
});
document.addEventListener("fullscreenchange", () => {
  const on = document.fullscreenElement === $("#mockup-studio");
  $("#btn-mockup-fs").classList.toggle("on", on);
  $("#btn-mockup-fs").title = on ? "Leave full screen (F)" : "Fill the whole screen (F)";
});
// Keys while the studio is open: Esc closes it (or leaves a comment box), B / P / L pick the tool, F full screen.
document.addEventListener("keydown", (e) => {
  if (!mk.open || e.metaKey || e.ctrlKey || e.altKey || e.isComposing) return;
  const typing = /^(TEXTAREA|INPUT|SELECT)$/.test(document.activeElement?.tagName || "");
  if (e.key === "Escape") { e.preventDefault(); if (typing) document.activeElement.blur(); else guard(closeStudio)(); return; }
  if (typing) return;
  const tool = { b: "box", p: "pin", l: "none" }[e.key.toLowerCase()];
  if (tool) { e.preventDefault(); setTool(tool); }
  if (e.key.toLowerCase() === "f") { e.preventDefault(); $("#btn-mockup-fs").click(); }
});

async function loadMockup() {
  const name = mk.name;
  const cur = await api(`/api/projects/${state.pid}/mockups/${encodeURIComponent(name)}`);
  if (name !== mk.name) return;
  // Unsaved or in-progress edits win over the server copy (only the HTML is taken).
  const keepEdits = mk.cur && mk.cur.name === cur.name && (mk.saveTimer || editingMark());
  if (!keepEdits) mk.cur = cur; else mk.cur.html = cur.html;
  mk.sid = cur.session || (mk.sid && mk.session?.mockup === name ? mk.sid : null);
  $("#mockup-title").textContent = cur.title;
  $("#mockup-path").textContent = cur.path;
  if (cur.html !== mk.html || mk.shownName !== name) {
    const replaced = mk.html !== null && mk.shownName === name;  // a new version of the screen being looked at
    mk.html = cur.html; mk.shownName = name; mk.comparing = false;
    showInFrame(cur.html);  // sized and marked on load
    await loadVersions(replaced);
  } else renderMarks();
  if (mk.sid) await loadDesigner(); else renderDesigner();
}

// ---------------------------------------------------------------- preview + markups
const frame = () => $("#mockup-frame");
// The frame is sandboxed without scripts (it shares the app's origin so markups can read its layout), so a screen's
// scripts and inline handlers could never run; they are taken out before showing it instead of letting the browser
// log "Blocked script execution" for each one.
function showInFrame(html) { frame().srcdoc = cleanHtml(html); }
// The frame is as tall as the screen's content (at least the visible canvas), so the canvas scrolls it as a whole
// and the overlay on top of it covers the full page.
function sizeFrame() {
  const doc = frame().contentDocument;
  if (!doc?.documentElement) return;
  const canvas = $("#mockup-canvas"), top = canvas.scrollTop;
  frame().style.height = "0px";  // measure the content, not the old frame height
  frame().style.height = `${Math.max(canvas.clientHeight, doc.documentElement.scrollHeight)}px`;
  canvas.scrollTop = top;
  renderMarks();
}
frame().addEventListener("load", sizeFrame);
new ResizeObserver(() => { if (mk.open) sizeFrame(); }).observe($("#mockup-canvas"));

const markPct = (v) => `${(v * 100).toFixed(2)}%`;
function visibleMarks() {
  if (mk.comparing) return [];  // the previous version: markups belong to the current one
  const showDone = $("#mockup-show-done").checked;
  return (mk.cur?.markups || []).filter((m) => showDone || m.status !== "done");
}
const MARK_STATE = { open: "", review: " · changed", done: " · done" };
const checkRow = (m) => m.status !== "review" ? "" : `<div class="markup-check"><span>Did the designer get it right?</span>
  <button class="btn small primary" data-mark-accept title="Accept the change">✓ Yes</button>
  <button class="btn small" data-mark-back title="Not what I meant: send it back to the designer">↺ Not yet</button></div>`;
function markButtons(m) {
  if (m.status === "review") return "";  // the check row below the comment has the buttons
  return `<button class="btn small" data-mark-status title="${m.status === "open" ? "Mark as done" : "Reopen"}">${m.status === "open" ? "✓" : "↺"}</button>`;
}
// The comment box that has the focus, so a redraw can put the cursor back where it was.
function editingMark() {
  const ta = document.activeElement;
  return ta?.tagName === "TEXTAREA" && ta.closest("#mockup-marks li[data-mark]") ? ta : null;
}
function renderMarks() {
  if (!mk.cur) return;
  const marks = visibleMarks();
  const ta = editingMark();
  const typing = ta && { id: ta.closest("li").dataset.mark, start: ta.selectionStart, end: ta.selectionEnd, top: ta.scrollTop };
  $("#mockup-overlay").innerHTML = marks.map((m) => {
    const pin = !m.w && !m.h;
    const pos = pin ? `left:${markPct(m.x)};top:${markPct(m.y)}` : `left:${markPct(m.x)};top:${markPct(m.y)};width:${markPct(m.w)};height:${markPct(m.h)}`;
    return `<div class="mark ${pin ? "pin" : ""} ${m.status} ${m.id === mk.sel ? "sel" : ""}" data-mark="${m.id}" style="${pos}"
      title="${esc(m.comment || "no comment yet")}"><span class="mark-no">${m.id}</span></div>`;
  }).join("");
  $$("#mockup-overlay .mark").forEach((el) => {
    el.onmousedown = (e) => e.stopPropagation();
    el.onclick = () => selectMark(+el.dataset.mark, true);
  });
  const all = mk.cur.markups, count = (st) => all.filter((m) => m.status === st).length;
  const open = count("open"), review = count("review");
  $("#mockup-mark-count").textContent = all.length ? [open && `${open} open`, review && `${review} to check`, `${count("done")} done`].filter(Boolean).join(" · ") : "";
  $("#mockup-marks").innerHTML = marks.map((m) => `<li class="markup ${m.status} ${m.id === mk.sel ? "sel" : ""}" data-mark="${m.id}">
      <div class="markup-head"><span class="mark-no">${m.id}</span><span class="subtle">${!m.w && !m.h ? "pin" : "box"}${MARK_STATE[m.status]}${m.returned ? ` · sent back ${m.returned}×` : ""}</span>
        <span class="spacer"></span>${markButtons(m)}
        <button class="btn small" data-mark-del title="Remove this markup">✕</button></div>
      <textarea rows="2" placeholder="What should change here?" ${m.status === "done" ? "readonly" : ""}>${esc(m.comment)}</textarea>${checkRow(m)}
      ${m.targets.length ? `<div class="covers" title="${esc(m.targets.join("\n"))}">covers ${esc(m.targets[0])}${m.targets.length > 1 ? ` +${m.targets.length - 1}` : ""}</div>` : ""}
    </li>`).join("") || `<li class="muted small">${mk.comparing ? "Showing the previous version." : mk.cur.markups.length ? "All markups are done." : "Drag a box (or drop a pin) on the screen where something should change."}</li>`;
  $$("#mockup-marks li[data-mark]").forEach((li) => {
    const m = mk.cur.markups.find((x) => x.id === +li.dataset.mark);
    li.onmouseenter = () => $(`#mockup-overlay [data-mark="${m.id}"]`)?.classList.add("hot");
    li.onmouseleave = () => $(`#mockup-overlay [data-mark="${m.id}"]`)?.classList.remove("hot");
    li.onclick = (e) => { if (!e.target.closest("button, textarea")) selectMark(m.id, false); };
    $("textarea", li).onfocus = () => { if (mk.sel !== m.id) selectMark(m.id, false); };
    $("textarea", li).oninput = (e) => { m.comment = e.target.value; scheduleSave(); };
    const set = (sel, fn) => { const b = $(sel, li); if (b) b.onclick = () => { fn(); scheduleSave(); renderMarks(); renderMockupCounts(); }; };
    set("[data-mark-status]", () => { m.status = m.status === "open" ? "done" : "open"; });
    set("[data-mark-accept]", () => { m.status = "done"; });
    set("[data-mark-back]", () => { m.status = "open"; m.returned = (m.returned || 0) + 1; selectMark(m.id, true); });
    $("[data-mark-del]", li).onclick = () => {
      mk.cur.markups = mk.cur.markups.filter((x) => x !== m); scheduleSave(); renderMarks();
    };
  });
  if (typing) {
    const back = $(`#mockup-marks li[data-mark="${typing.id}"] textarea`);
    if (back) { back.focus(); back.setSelectionRange(typing.start, typing.end); back.scrollTop = typing.top; }
  }
  const sendable = open > 0;
  $("#btn-mockup-send").textContent = sendable ? `Send ${open} markup${open > 1 ? "s" : ""} ↗` : "Send ↗";
}

// Selecting only moves the highlight and never redraws, so a comment box being clicked keeps its focus.
function selectMark(id, focus) {
  mk.sel = id;
  $$("#mockup-overlay [data-mark], #mockup-marks li[data-mark]").forEach((el) => el.classList.toggle("sel", +el.dataset.mark === id));
  const li = $(`#mockup-marks li[data-mark="${id}"]`);
  li?.scrollIntoView({ block: "nearest" });
  if (focus) $("textarea", li)?.focus();
  else $(`#mockup-overlay [data-mark="${id}"]`)?.scrollIntoView({ block: "nearest" });
}

// What the box covers, as short element descriptions: `button.primary "Save" in form.login`.
function describe(el) {
  const name = (e) => e.tagName.toLowerCase() + (e.id ? `#${e.id}` : "") +
    [...e.classList].slice(0, 2).map((c) => `.${c}`).join("");
  const text = (el.innerText || el.getAttribute("alt") || el.getAttribute("placeholder") || el.value || "").trim().replace(/\s+/g, " ");
  const path = [];
  for (let p = el.parentElement; p && p.tagName !== "BODY" && path.length < 2; p = p.parentElement) path.unshift(name(p));
  return `${name(el)}${text ? ` "${text.slice(0, 60)}${text.length > 60 ? "…" : ""}"` : ""}${path.length ? ` in ${path.join(" > ")}` : ""}`;
}
function coveredElements(r) {
  const doc = frame().contentDocument;
  if (!doc?.body) return [];
  if (!r.w || !r.h) {
    const el = doc.elementFromPoint(r.x, r.y);
    return el && el !== doc.body && el !== doc.documentElement ? [describe(el)] : [];
  }
  const inside = [];
  doc.body.querySelectorAll("*").forEach((el) => {
    const b = el.getBoundingClientRect();
    if (!b.width || !b.height || ["SCRIPT", "STYLE"].includes(el.tagName)) return;
    const ix = Math.max(0, Math.min(b.right, r.x + r.w) - Math.max(b.left, r.x));
    const iy = Math.max(0, Math.min(b.bottom, r.y + r.h) - Math.max(b.top, r.y));
    if (ix * iy >= 0.8 * b.width * b.height) inside.push(el);
  });
  const top = inside.filter((el) => !inside.some((o) => o !== el && o.contains(el)));  // outermost covered elements
  if (top.length) return top.slice(0, 5).map(describe);
  const el = doc.elementFromPoint(r.x + r.w / 2, r.y + r.h / 2);  // the box sits inside one element
  return el && el !== doc.body ? [describe(el)] : [];
}

// Drawing: drag for a box, click (or the pin tool) for a pin.
$("#mockup-overlay").addEventListener("mousedown", (e) => {
  if (mk.tool === "none" || e.button !== 0 || !mk.cur || mk.comparing) return;
  e.preventDefault();
  const ov = $("#mockup-overlay"), box = ov.getBoundingClientRect();
  const sx = e.clientX - box.left, sy = e.clientY - box.top;
  const ghost = document.createElement("div");
  ghost.className = "mark drawing";
  ov.appendChild(ghost);
  let r = { x: sx, y: sy, w: 0, h: 0 };
  const move = (ev) => {
    if (mk.tool === "pin") return;
    const cx = Math.min(Math.max(ev.clientX - box.left, 0), box.width), cy = Math.min(Math.max(ev.clientY - box.top, 0), box.height);
    r = { x: Math.min(sx, cx), y: Math.min(sy, cy), w: Math.abs(cx - sx), h: Math.abs(cy - sy) };
    Object.assign(ghost.style, { left: `${r.x}px`, top: `${r.y}px`, width: `${r.w}px`, height: `${r.h}px` });
  };
  const up = () => {
    window.removeEventListener("mousemove", move); window.removeEventListener("mouseup", up);
    ghost.remove();
    if (r.w < 8 || r.h < 8) r = { x: sx, y: sy, w: 0, h: 0 };  // a click is a pin
    const id = Math.max(0, ...mk.cur.markups.map((m) => m.id)) + 1;
    mk.cur.markups.push({ id, x: r.x / box.width, y: r.y / box.height, w: r.w / box.width, h: r.h / box.height,
      comment: "", targets: coveredElements(r), status: "open" });
    mk.sel = id; scheduleSave(); renderMarks(); selectMark(id, true);
  };
  window.addEventListener("mousemove", move); window.addEventListener("mouseup", up);
});

function setTool(tool) {
  mk.tool = tool;
  $$("[data-mtool]").forEach((x) => x.classList.toggle("on", x.dataset.mtool === tool));
  $("#mockup-overlay").className = `mockup-overlay tool-${tool}`;
}
$$("[data-mtool]").forEach((b) => b.onclick = () => setTool(b.dataset.mtool));
$("#mockup-show-done").onchange = renderMarks;

function scheduleSave() {
  clearTimeout(mk.saveTimer);
  mk.saveTimer = setTimeout(() => flushMarkups().catch((e) => toast(e.message, true)), 700);
}
async function flushMarkups() {
  if (!mk.saveTimer || !mk.cur) return;
  clearTimeout(mk.saveTimer); mk.saveTimer = null;
  const cur = mk.cur;
  await api(`/api/projects/${state.pid}/mockups/${encodeURIComponent(cur.name)}/markups`, { method: "PUT", body: { markups: cur.markups } });
  renderMockupCounts();
}
// The screen list's "open / to check" counts follow local changes right away.
function renderMockupCounts() {
  const row = mk.cur && mk.list.find((m) => m.name === mk.cur.name);
  if (!row) return;
  row.open = mk.cur.markups.filter((m) => m.status === "open").length;
  row.review = mk.cur.markups.filter((m) => m.status === "review").length;
  renderMockupList();
}

// ---------------------------------------------------------------- versions: what changed, and the one before
async function loadVersions(replaced) {
  const name = mk.name;
  const vs = await api(`/api/projects/${state.pid}/mockups/${encodeURIComponent(name)}/versions`).catch(() => []);
  if (name !== mk.name) return;
  mk.versions = vs;
  renderVersionBar();
  if (replaced) {  // make a new version impossible to miss
    const bar = $("#mockup-version");
    bar.classList.remove("flash"); void bar.offsetWidth; bar.classList.add("flash");
    toast(`New version of "${mk.cur.title}" from the designer`);
  }
}
function renderVersionBar() {
  const vs = mk.versions || [];
  $("#mockup-version-label").textContent = !vs.length ? "" : mk.comparing
    ? `Showing the previous version (v${vs.length - 1} · ${vs[1].when}) — markups are hidden`
    : `Version ${vs.length} · saved ${vs[0].when}`;
  $("#btn-mockup-compare").hidden = vs.length < 2;
  $("#btn-mockup-compare").textContent = mk.comparing ? "Back to the latest" : "◐ Compare with previous";
  $("#mockup-version").classList.toggle("comparing", !!mk.comparing);
}
$("#btn-mockup-compare").onclick = guard(async () => {
  const vs = mk.versions || [];
  if (vs.length < 2) return;
  mk.comparing = !mk.comparing;
  showInFrame(mk.comparing
    ? (await api(`/api/projects/${state.pid}/mockups/${encodeURIComponent(mk.name)}/versions/${vs[1].ref}`)).html
    : mk.html);
  renderVersionBar(); renderMarks();
});

// ---------------------------------------------------------------- designer chat
function designerSid() { return mk.sid; }
async function loadDesigner() {
  const sid = designerSid();
  if (!sid) return renderDesigner();
  mk.session = await api(`/api/projects/${state.pid}/sessions/${sid}`).catch(() => null);
  renderDesigner();
  clearTimeout(mk.pollTimer);
  if (mk.session?.busy) mk.pollTimer = setTimeout(guard(pollDesigner), 1500);
}
async function pollDesigner() {
  if (!mk.open) return;
  const wasBusy = mk.session?.busy;
  await loadDesigner();
  const s = mk.session;
  if (!s || s.busy || !wasBusy) return;
  await loadMockup();  // the designer finished a turn: pick up the new version and the resolved markups
  await loadMockupList();
}
window.mockupEvents = (events) => {
  if (state.tab !== "chat" && !mk.open) return;
  if (!events.some((e) => e.kind === "mockup" || e.kind === "chat_done")) return;
  (async () => {
    await loadMockupList();
    if (state.session) await renderChatMockup(state.session);
    if (mk.open && !mk.session?.busy) await loadMockup();
  })().catch(() => {});
};

function renderDesigner() {
  const s = mk.session && mk.session.id === designerSid() ? mk.session : null;
  $("#mockup-agent-state").textContent = s ? (s.busy ? "Working" : ST_LABEL[s.status] || s.status) : "";
  $("#mockup-agent-state").className = `state ${s?.busy ? "active" : s ? "wait" : ""}`;
  $("#mockup-agent-state").hidden = !s;
  $("#mockup-open-chat").hidden = !s;
  $("#btn-mockup-stop").hidden = !s?.busy;
  $("#btn-mockup-send").disabled = !!s?.busy;
  const box = $("#mockup-messages");
  if (!s) { box.innerHTML = `<div class="muted small">The designer's replies appear here.</div>`; return; }
  const html = s.messages.map((m) => {
    if (m.role === "user") return `<article class="message user"><div class="message-body">${esc(m.content)}</div></article>`;
    if (m.role !== "assistant") return "";
    const tools = (m.tool_calls || []).map((c) => `<div class="tool-event">↳ ${esc(c.function.name)}</div>`).join("");
    return (m.content ? `<article class="message assistant">${md(m.content)}</article>` : "") + tools;
  }).join("") + (s.busy ? `<div class="typing">designing… (local models can be slow)</div>` : "");
  if (box._html !== html) { box.innerHTML = html; box._html = html; box.scrollTop = box.scrollHeight; }
}

$("#mockup-open-chat").onclick = guard(async (e) => {
  e.preventDefault();
  const sid = designerSid();
  await closeStudio();
  if (sid) await loadSession(sid);
});
$("#btn-mockup-stop").onclick = guard(() => api(`/api/projects/${state.pid}/sessions/${designerSid()}/stop`, { method: "POST" }));

$("#mockup-form").onsubmit = guard(async (e) => {
  e.preventDefault();
  const text = $("#mockup-input").value.trim();
  if (!mk.cur) return;
  await flushMarkups();
  const r = await api(`/api/projects/${state.pid}/mockups/${encodeURIComponent(mk.cur.name)}/revise`, { method: "POST", body: { text } });
  mk.sid = r.session; queuedToast(r);
  $("#mockup-input").value = "";
  await loadDesigner();
});
$("#mockup-input").onkeydown = (e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); $("#mockup-form").requestSubmit(); } };

// ---------------------------------------------------------------- new / build / delete
// A new screen is a new chat with @designer: the user describes it there, and the chat is bound to the screen
// the designer saves first (app/chat/sessions.py).
const startNewMockup = guard(async () => {
  await closeStudio();
  await newSession("mockup");
});
$("#btn-new-mockup").onclick = startNewMockup;

$("#btn-mockup-build").onclick = guard(async () => {
  if (!mk.cur) return;
  if (!confirm(`Ask the build loop to implement "${mk.cur.title}" as designed?\n\nThis queues a change request; it is applied when the loop runs.`)) return;
  state.project = await api(`/api/projects/${state.pid}/mockups/${encodeURIComponent(mk.cur.name)}/build`, { method: "POST" });
  toast("Queued as a change request for the build loop");
});
$("#btn-mockup-delete").onclick = guard(async () => {
  if (!mk.cur || !confirm(`Delete the mockup "${mk.cur.title}"? (It stays in git history.)`)) return;
  clearTimeout(mk.saveTimer); mk.saveTimer = null;
  await api(`/api/projects/${state.pid}/mockups/${encodeURIComponent(mk.cur.name)}`, { method: "DELETE" });
  Object.assign(mk, { name: null, cur: null, html: null, sid: null, session: null, shownName: null });
  await closeStudio();
});
