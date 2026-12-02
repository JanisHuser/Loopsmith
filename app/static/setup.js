// First-run setup wizard: everything configurable from the browser, no .env needed.
const wiz = { step: 0, source: "host", values: {}, tested: {} };
const STEPS = ["Model source", "Connect", "GitHub", "Cost", "Done"];
const rand = () => [...crypto.getRandomValues(new Uint8Array(18))].map((b) => b.toString(16).padStart(2, "0")).join("");

window.startWizard = () => {
  // Defaults for the common case: Loopsmith in Docker on the same PC as the model server.
  Object.assign(wiz, { step: 0, values: { MODEL_HOST_TOKEN: rand(), MODEL_HOST_URL: "http://host.docker.internal:8079",
    OLLAMA_URL: "http://host.docker.internal:11434", GPU_WATTS: 300, KWH_PRICE: 0.30, COST_CURRENCY: "CHF" }, tested: {} });
  renderWizard();
};
$("#btn-wizard").onclick = () => showPage("setup");

const field = (key, label, attrs = "") => `<label>${label}<input data-wk="${key}" value="${esc(wiz.values[key] ?? "")}" ${attrs}></label>`;
const testBtn = (kind) => `<div class="row"><button data-test="${kind}">Test connection</button><span class="test-result" id="tr-${kind}"></span></div>`;

function renderWizard() {
  $("#wiz-steps").innerHTML = STEPS.map((s, i) => `<span class="${i === wiz.step ? "on" : i < wiz.step ? "past" : ""}">${i < wiz.step ? "✓ " : ""}${s}</span>`).join("");
  $("#wiz-back").style.visibility = wiz.step ? "visible" : "hidden";
  $("#wiz-skip").hidden = ![2, 3].includes(wiz.step);
  $("#wiz-next").textContent = wiz.step === 4 ? "Finish" : "Next →";
  const host = location.hostname;
  const b = $("#wiz-body");
  if (wiz.step === 0) {
    b.innerHTML = `<h2 style="margin-top:0">Welcome to Loopsmith</h2>
      <p class="muted">Let's connect a coding model. Where should it run?</p>
      <div class="options">${[
        ["host", "Model host on my GPU PC (recommended)", "Download, install and run models from this web UI. Installs llama.cpp for you and supports fast MoE offloading."],
        ["ollama", "Ollama", "If you already use Ollama. Pull and switch models from this web UI."],
        ["direct", "An existing OpenAI-compatible server or API", "llama-server you start yourself, LM Studio, vLLM, or a paid API."],
      ].map(([id, t, d]) => `<button class="option ${wiz.source === id ? "sel" : ""}" data-src="${id}"><b>${t}</b><span>${d}</span></button>`).join("")}</div>`;
    $$("[data-src]").forEach((o) => o.onclick = () => { wiz.source = o.dataset.src; renderWizard(); });
  } else if (wiz.step === 1) {
    if (wiz.source === "host") {
      b.innerHTML = `<h3 style="margin-top:0">Start the model host on the GPU PC</h3>
        <ol class="howto">
          <li>Install <b>Python 3.10+</b> on the GPU PC (<span class="copy">winget install Python.Python.3.12</span>).</li>
          <li>Download both files into one folder on the GPU PC:
            <a href="/download/model-host/model_host.py">model_host.py</a> and
            <a href="/download/model-host/start-model-host.ps1">start-model-host.ps1</a>.</li>
          <li>Open <code>start-model-host.ps1</code>, set <code>$Token</code> to the token below and <code>$ModelsDir</code> to a disk with space (models are 10–50 GB).</li>
          <li>Right-click PowerShell → <i>Run as Administrator</i> (first time only, for the firewall rule), then run:
            <div class="copy" style="margin-top:4px">powershell -ExecutionPolicy Bypass -File start-model-host.ps1</div></li>
        </ol>
        ${field("MODEL_HOST_TOKEN", "Token (copy this into the script)", 'class="mono"')}
        ${field("MODEL_HOST_URL", "Model host URL", 'placeholder="http://192.168.1.50:8079  (GPU PC address, port 8079)"')}
        <p class="muted small">Same machine as Loopsmith's Docker? Use <code>http://host.docker.internal:8079</code>, or <code>http://modelhost:8079</code> with the compose <code>gpu</code> profile.</p>
        ${testBtn("host")}`;
    } else if (wiz.source === "ollama") {
      b.innerHTML = `<h3 style="margin-top:0">Connect Ollama</h3>
        <ol class="howto"><li>On the Ollama machine, set the environment variable <code>OLLAMA_HOST=0.0.0.0</code>
          (Windows: Settings &rarr; System &rarr; About &rarr; Advanced system settings &rarr; Environment Variables), then quit
          Ollama from the tray and start it again. Without this, Ollama only accepts connections from its own machine,
          which excludes Docker containers.</li>
          <li>If Loopsmith runs on another PC: allow port 11434 in the firewall for private networks.</li></ol>
        ${field("OLLAMA_URL", "Ollama URL", 'placeholder="http://192.168.1.50:11434"')}
        <p class="muted small">Ollama on the <b>same</b> PC as Loopsmith's Docker? Use <code>http://host.docker.internal:11434</code>.
          Loopsmith gives each model a large context window automatically when you select it.</p>
        ${testBtn("ollama")}`;
    } else {
      b.innerHTML = `<h3 style="margin-top:0">Connect an OpenAI-compatible endpoint</h3>
        ${field("LLM_BASE_URL", "Base URL", 'placeholder="http://192.168.1.50:8080/v1"')}
        ${field("LLM_MODEL", "Model name", 'placeholder="as the server calls it"')}
        ${field("LLM_API_KEY", "API key", 'type="password" placeholder="optional for local servers"')}
        <p class="muted small">llama-server needs <code>--jinja</code> for tool calling and <code>--host 0.0.0.0</code> to be reachable.</p>
        ${testBtn("llm")}`;
    }
  } else if (wiz.step === 2) {
    b.innerHTML = `<h3 style="margin-top:0">GitHub (optional)</h3>
      <p class="muted">Each project gets its own repo with requirements, tests, knowledge and chats. Create a
        <a href="https://github.com/settings/personal-access-tokens/new" target="_blank" rel="noopener">fine-grained token</a>
        with <b>Contents</b> and <b>Pull requests</b> read/write (and <b>Administration</b> read/write so Loopsmith can create repos).
        Without a token, projects are local-only git repos.</p>
      ${field("GITHUB_TOKEN", "Token", 'type="password" autocomplete="new-password"')}
      ${field("GITHUB_OWNER", "Organisation for new repos (optional)", 'placeholder="empty = your user"')}
      ${testBtn("github")}`;
  } else if (wiz.step === 3) {
    b.innerHTML = `<h3 style="margin-top:0">Cost tracking (optional)</h3>
      <p class="muted">Loopsmith counts every token. For local models the real cost is electricity: power draw × model time × price.</p>
      <div class="grid4" style="grid-template-columns:1fr 1fr 1fr">
        ${field("GPU_WATTS", "PC power while generating (W)", 'type="number"')}
        ${field("KWH_PRICE", "Electricity price per kWh", 'type="number" step="any"')}
        ${field("COST_CURRENCY", "Currency")}</div>
      <p class="muted small">Using a paid API? Set the per-token prices later in Settings.</p>`;
  } else {
    const next = wiz.source === "host" ? `Next: open <b>Models</b>, press <b>Install llama.cpp</b>, then download a model and press <b>Run</b>.`
      : wiz.source === "ollama" ? `Next: open <b>Models → Ollama</b>, pull a model (e.g. <code>qwen3-coder:30b</code>) and press <b>Use in Loopsmith</b>.`
      : `Next: create your first project and start a <b>Requirements</b> chat.`;
    b.innerHTML = `<h2 style="margin-top:0">All set ✓</h2><p>${next}</p>
      <p class="muted small">You can change everything later in <b>Settings</b>, or run this wizard again from there.</p>`;
  }
  $$("#wiz-body [data-wk]").forEach((el) => el.oninput = () => { wiz.values[el.dataset.wk] = el.value; });
  $$("#wiz-body [data-test]").forEach((btn) => btn.onclick = guard(async () => {
    const kind = btn.dataset.test, out = $(`#tr-${kind}`);
    out.className = "test-result"; out.textContent = "testing…";
    const r = await api("/api/setup/test", { method: "POST", body: { kind, values: wiz.values } });
    wiz.tested[kind] = r.ok; out.className = `test-result ${r.ok ? "ok" : "bad"}`; out.textContent = `${r.ok ? "✓" : "✗"} ${r.detail}`;
  }));
}

const STEP_KEYS = {
  1: { host: ["MODEL_HOST_URL", "MODEL_HOST_TOKEN"], ollama: ["OLLAMA_URL"], direct: ["LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY"] },
  2: ["GITHUB_TOKEN", "GITHUB_OWNER"], 3: ["GPU_WATTS", "KWH_PRICE", "COST_CURRENCY"],
};
async function saveStep() {
  const keys = wiz.step === 1 ? STEP_KEYS[1][wiz.source] : STEP_KEYS[wiz.step] || [];
  const changes = {};
  keys.forEach((k) => { if (wiz.values[k] !== undefined && wiz.values[k] !== "") changes[k] = wiz.values[k]; });
  if (wiz.step === 1) {
    const need = { host: "MODEL_HOST_URL", ollama: "OLLAMA_URL", direct: "LLM_BASE_URL" }[wiz.source];
    if (!changes[need]) throw new Error("Please fill in the URL first");
    const kind = { host: "host", ollama: "ollama", direct: "llm" }[wiz.source];
    if (!wiz.tested[kind] && !confirm("The connection hasn't been tested successfully. Save anyway?")) throw new Error("Test the connection first");
  }
  if (Object.keys(changes).length) await api("/api/settings", { method: "PUT", body: changes });
}
$("#wiz-next").onclick = guard(async () => {
  if (wiz.step === 4) {
    await api("/api/setup/done", { method: "POST", body: { done: true } });
    loadHealth();
    if (wiz.source === "direct") { showPage(state.pid ? "project" : "empty"); openNew(); }
    else { showPage("models"); if (wiz.source === "ollama") window.switchModelTab?.("ollama"); }
    return;
  }
  if (wiz.step > 0) await saveStep();
  wiz.step++; renderWizard();
});
$("#wiz-skip").onclick = () => { wiz.step++; renderWizard(); };
$("#wiz-back").onclick = () => { wiz.step = Math.max(0, wiz.step - 1); renderWizard(); };
