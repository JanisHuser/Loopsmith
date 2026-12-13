// First-run setup wizard: everything configurable from the browser, no .env needed. The Models step connects every
// server you have, one card each; which model an agent uses is picked later on the Models page.
// Uses helpers from app.js ($, $$, esc, api, guard, toast, showPage, openNew, loadHealth) and agents.js.
const wiz = { step: 0, sources: ["host"], values: {}, tested: {} };
const STEPS = ["Welcome", "Models", "GitHub", "Cost", "Done"];
const rand = () => [...crypto.getRandomValues(new Uint8Array(18))].map((b) => b.toString(16).padStart(2, "0")).join("");

window.startWizard = () => {
  // Defaults for the common case: Loopsmith in Docker on the same PC as the model server.
  Object.assign(wiz, { step: 0, sources: ["host"], values: { MODEL_HOST_TOKEN: rand(), MODEL_HOST_URL: "http://host.docker.internal:8079",
    OLLAMA_URL: "http://host.docker.internal:11434", GPU_WATTS: 300, KWH_PRICE: 0.30, COST_CURRENCY: "CHF" }, tested: {} });
  renderWizard();
};
$("#btn-wizard").onclick = () => showPage("setup");

const field = (key, label, attrs = "") => `<label>${label}<input data-wk="${key}" value="${esc(wiz.values[key] ?? "")}" ${attrs}></label>`;
const testBtn = (kind) => {
  const t = wiz.tested[kind];
  return `<div class="wiz-test"><button class="hbtn small" data-test="${kind}">Test connection</button><span class="test-result ${t ? (t.ok ? "ok" : "bad") : ""}" id="tr-${kind}">${t ? esc(t.detail) : ""}</span></div>`;
};

// The places a model can run: what to call it, the setting that must be filled in, its test, its fields and how to start it.
const SOURCES = {
  host: { title: "GPU PC · llama.cpp host", add: "llama.cpp host", need: "MODEL_HOST_URL", test: "host", keys: ["MODEL_HOST_URL", "MODEL_HOST_TOKEN"],
    fields: () => field("MODEL_HOST_URL", "Address", 'class="mono" placeholder="http://192.168.1.50:8079"') + field("MODEL_HOST_TOKEN", "Token", 'class="mono"'),
    help: `<details class="wiz-how"><summary>How to start it on the GPU PC</summary><ol>
        <li>Install <b>Python 3.10+</b> (<code>winget install Python.Python.3.12</code>).</li>
        <li>Download <a href="/download/model-host/model_host.py">model_host.py</a> and <a href="/download/model-host/start-model-host.ps1">start-model-host.ps1</a> into one folder.</li>
        <li>In <code>start-model-host.ps1</code>, set <code>$Token</code> to the token above and <code>$ModelsDir</code> to a disk with space (models are 10–50 GB).</li>
        <li>Run PowerShell as administrator the first time (firewall rule), then: <code>powershell -ExecutionPolicy Bypass -File start-model-host.ps1</code></li></ol></details>
      <p>It installs llama.cpp and downloads, starts and switches models from this web UI. On the same machine as Loopsmith's Docker use
        <code>http://host.docker.internal:8079</code>, with the compose <code>gpu</code> profile <code>http://modelhost:8079</code>.</p>` },
  ollama: { title: "Ollama", add: "Ollama", need: "OLLAMA_URL", test: "ollama", keys: ["OLLAMA_URL"],
    fields: () => field("OLLAMA_URL", "Address", 'class="mono" placeholder="http://192.168.1.50:11434"'),
    help: `<p>Set the environment variable <code>OLLAMA_HOST=0.0.0.0</code> on that machine and restart Ollama: without it, Ollama only accepts connections
        from its own machine, which excludes Docker containers. On another PC, also allow port 11434 in the firewall for private networks.</p>` },
  direct: { title: "OpenAI-compatible endpoint", add: "OpenAI-compatible endpoint", need: "LLM_BASE_URL", test: "llm", keys: ["LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY"],
    fields: () => field("LLM_BASE_URL", "Address", 'class="mono" placeholder="http://192.168.1.50:8080/v1"') + field("LLM_MODEL", "Model name", 'class="mono" placeholder="as the server calls it"')
      + field("LLM_API_KEY", "API key", 'type="password" placeholder="optional for local servers"'),
    help: `<p>A llama-server you start yourself, LM Studio, vLLM or a paid API. llama-server needs <code>--jinja</code> for tool calling and <code>--host 0.0.0.0</code> to be reachable.</p>` },
};

function sourceCard(id) {
  const s = SOURCES[id], t = wiz.tested[s.test];
  return `<section class="wiz-src"><div class="wiz-src-head"><b>${s.title}</b>${t?.ok ? `<span class="srv-st ok">Reachable</span>` : t ? `<span class="srv-st bad">Unreachable</span>` : ""}
      ${wiz.sources.length > 1 ? `<button class="wiz-rm" data-rm="${id}">Remove</button>` : ""}</div>
    <div class="wiz-fields">${s.fields()}</div>${s.help}${testBtn(s.test)}</section>`;
}

const wizHead = (title, text) => `<div class="wiz-head"><h1>${title}</h1><p>${text}</p></div>`;
const WIZ_PAGES = [
  () => wizHead("Welcome to Loopsmith", "Describe software in a chat; a team of agents turns it into requirements, locks a test for each one, builds it and checks it, on your own models.")
    + `<ul class="wiz-team">${[["thinker", "shapes your idea with you"], ["architect", "plans the features"], ["qa", "locks the acceptance checks"], ["builder", "writes the code"], ["verifier", "runs every check"], ["reviewer", "judges the result independently"]]
      .map(([a, does]) => `<li>${agentAvatar(a, "lg")}<span>${agentNameHtml(a)} ${does}</span></li>`).join("")}</ul>`,
  () => wizHead("Connect your model servers", "Add every place that runs models. You pick a model per agent later in Models.")
    + wiz.sources.map(sourceCard).join("")
    + `<div class="wiz-adds">${Object.keys(SOURCES).filter((k) => !wiz.sources.includes(k)).map((k) => `<button data-add="${k}"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg>${SOURCES[k].add}</button>`).join("")}</div>`,
  () => wizHead("Connect GitHub", `Optional. Each project gets its own repository with its code, requirements, tests and chats; without a token projects stay on this machine.`)
    + `<section class="wiz-src"><div class="wiz-fields">${field("GITHUB_TOKEN", "Token", 'type="password" autocomplete="new-password"')}${field("GITHUB_OWNER", "Organisation for new repositories", 'placeholder="empty = your user"')}</div>
      <p>Create a <a href="https://github.com/settings/personal-access-tokens/new" target="_blank" rel="noopener">fine-grained token</a> with <b>Contents</b> and <b>Pull requests</b>
        read/write, and <b>Administration</b> read/write so Loopsmith can create repositories.</p>${testBtn("github")}</section>`,
  () => wizHead("Cost tracking", "Optional. Loopsmith counts every token. For local models the real cost is electricity: power draw × model time × price.")
    + `<section class="wiz-src"><div class="wiz-fields three">${field("GPU_WATTS", "PC power while generating (W)", 'type="number"')}${field("KWH_PRICE", "Price per kWh", 'type="number" step="any"')}${field("COST_CURRENCY", "Currency")}</div>
      <p>Using a paid API? Set the per-token prices later in Settings.</p></section>`,
  () => wizHead("All set", wiz.sources.includes("direct") ? "Next: create your first project and tell the Thinker what to build."
    : wiz.sources.includes("host") ? "Next: open Models, install llama.cpp, then download a model and press Run."
    : "Next: open Models → Ollama, pull a model (for example qwen3-coder:30b) and press Use in Loopsmith."),
];

function renderWizard() {
  $("#wiz-steps").innerHTML = STEPS.map((s, i) => `<li class="${i === wiz.step ? "on" : i < wiz.step ? "past" : ""}" ${i === wiz.step ? 'aria-current="step"' : ""}><span>${i < wiz.step ? "✓" : i + 1}</span>${s}</li>`).join("");
  $("#wiz-back").hidden = !wiz.step;
  $("#wiz-skip").hidden = ![2, 3].includes(wiz.step);
  $("#wiz-next").textContent = wiz.step === 4 ? "Finish" : `Next: ${STEPS[wiz.step + 1]}`;
  $("#wiz-body").innerHTML = WIZ_PAGES[wiz.step]();
  $$("#wiz-body [data-add]").forEach((b) => b.onclick = () => { wiz.sources.push(b.dataset.add); renderWizard(); });
  $$("#wiz-body [data-rm]").forEach((b) => b.onclick = () => { wiz.sources = wiz.sources.filter((x) => x !== b.dataset.rm); renderWizard(); });
  $$("#wiz-body [data-wk]").forEach((el) => el.oninput = () => { wiz.values[el.dataset.wk] = el.value; });
  $$("#wiz-body [data-test]").forEach((btn) => btn.onclick = guard(async () => {
    const kind = btn.dataset.test, out = $(`#tr-${kind}`);
    out.className = "test-result"; out.textContent = "Testing…";
    wiz.tested[kind] = await api("/api/setup/test", { method: "POST", body: { kind, values: wiz.values } });
    renderWizard();
  }));
}

const STEP_KEYS = { 2: ["GITHUB_TOKEN", "GITHUB_OWNER"], 3: ["GPU_WATTS", "KWH_PRICE", "COST_CURRENCY"] };
async function saveStep() {
  const keys = wiz.step === 1 ? wiz.sources.flatMap((s) => SOURCES[s].keys) : STEP_KEYS[wiz.step] || [];
  const changes = {};
  keys.forEach((k) => { if (wiz.values[k] !== undefined && wiz.values[k] !== "") changes[k] = wiz.values[k]; });
  if (wiz.step === 1) {
    const empty = wiz.sources.find((s) => !changes[SOURCES[s].need]);
    if (empty) throw new Error(`Fill in the address of ${SOURCES[empty].title} first`);
    const untested = wiz.sources.filter((s) => !wiz.tested[SOURCES[s].test]?.ok).map((s) => SOURCES[s].title);
    if (untested.length && !confirm(`No successful connection test yet for ${untested.join(", ")}. Save anyway?`)) throw new Error("Test the connection first");
  }
  if (Object.keys(changes).length) await api("/api/settings", { method: "PUT", body: changes });
}
$("#wiz-next").onclick = guard(async () => {
  if (wiz.step === 4) {
    await api("/api/setup/done", { method: "POST", body: { done: true } });
    loadHealth();
    if (wiz.sources.includes("direct")) openNew();
    else { showPage("models"); if (!wiz.sources.includes("host")) window.switchModelTab?.("ollama"); }
    return;
  }
  if (wiz.step > 0) await saveStep();
  wiz.step++; renderWizard();
});
$("#wiz-skip").onclick = () => { wiz.step++; renderWizard(); };
$("#wiz-back").onclick = () => { wiz.step = Math.max(0, wiz.step - 1); renderWizard(); };
