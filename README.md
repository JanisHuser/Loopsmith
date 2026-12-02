# Loopsmith

A web tool for building software with local coding models. It is driven by requirements and keeps looping
until every requirement is verified.

```
 requirements chat ─► requirements ─► plan + contract ─► locked acceptance checks (independent verifier)
        ▲                                                         │
        │                                                         ▼
  you edit / add guidance ◄─ needs attention ◄─ verify EVERY requirement ◄── build / fix (builder agent)
                                                 │  check + independent review    ▲
                                                 └─────── failures fed back ──────┘
```

## How it keeps requirements honest

| Mechanism | Why |
|---|---|
| **Locked acceptance checks** | A separate *verifier* agent writes tests under `.loopsmith/acceptance/` from the acceptance criteria and the contract **before** any code exists. The builder can read them but gets a permission error if it tries to edit them, so it cannot game them. |
| **Independent reviewer** | Each requirement is also judged by a read-only reviewer agent. It catches stubs, hard-coded outputs and criteria that tests miss. You can set `REVIEW_MODEL` to use a different model as the judge. |
| **Disputes** | If a check is wrong, the builder can `dispute_check`. After a check fails 2 rounds in a row, the reviewer inspects the check itself. A check marked invalid goes back to the verifier to fix, never to the builder. |
| **Regression checks** | Every round re-runs **all** checks, not just the ones being fixed. |
| **Stall handling** | If a round brings no progress, the builder is told to step back and find the root cause. Once the iteration budget is used up, the project goes to *needs attention* for you to steer. |
| **Traceability** | A requirement × iteration matrix in the UI, plus `.loopsmith/REPORT.md` in the repo. |

## Everything lives in the GitHub repo

```
.loopsmith/
  requirements.json  REQUIREMENTS.md   the spec (with verification status)
  plan.json  CONTRACT.md               architecture + interface contract
  acceptance/                          locked acceptance tests
  knowledge/*.md                       knowledge base all agents read
  sessions/*.json                      chat sessions (requirements / ask / build)
  REPORT.md                            latest verification report + token usage
```

Each project is either a **new private GitHub repo**, a **clone of an existing repo** (work happens on a
`loopsmith/<project>` branch and you can open a PR from the Repo tab), or **local only**. Every agent step
is a git commit, and with auto-push on, each commit is pushed straight away. If you clone a repo
Loopsmith has worked on before, it picks up the existing requirements and plan.

## Chat sessions

- **Requirements**: the assistant interviews you, asking a few focused questions at a time. It writes,
  edits and deletes requirements as you go and saves decisions to the knowledge base.
- **Ask**: read-only questions about the code, plan or verification status.
- **Build**: interactive coding with the builder's tools. The acceptance files stay locked here too.

## Live sandbox desktop

Each project's sandbox runs a virtual desktop with a window manager, Chromium and xterm. GUI apps the agents
start show up there, and `browser <url>` opens a page on it. On the Overview tab, the **Sandbox** card shows a
screenshot that refreshes every few seconds. Click it, or open `/desktop/<project-id>`, to use the desktop live in
your browser through noVNC: you can click, type and resize. VNC traffic goes through Loopsmith and `docker exec`,
so no port is opened. A sandbox created before this feature has no desktop; press **Reset** to recreate it.

**▶ Start app** (same card) runs the plan's `setup_command` and `run.start` in a terminal window on that desktop.
For a web app it waits until `run.ready` passes, then opens the app's URL (guessed from the run commands) in
the sandbox's Chromium. For a CLI with no `run.start`, it runs `run.smoke` instead. Use ⚙ to change the command
or URL; your values are saved per project. Starting a build loop stops the app first, so the run gate gets the port.

## Token usage and cost

Every LLM call is metered (prompt and completion tokens, time, tok/s), broken down by phase, requirement,
iteration and chat session. Cost has two parts:
- **API**: `PRICE_INPUT_PER_M` and `PRICE_OUTPUT_PER_M`, for when you point it at a paid API.
- **Energy**: `GPU_WATTS` × model time × `KWH_PRICE`, the actual cost of running locally.

## Models page: download and run models from the web UI

The **Models** page manages models on the GPU PC:

- **Download** from Hugging Face: recommended coding models with one click, or search any GGUF repo. Each
  quantisation shows its size and whether it **fits in VRAM**, needs **GPU + RAM offload**, or is **too large**,
  based on the GPU PC's actual VRAM and RAM. Downloads resume after interruptions, and split files are
  handled.
- **Run** a downloaded model. Loopsmith starts llama-server on the GPU PC with context, `-ngl` and
  `--n-cpu-moe` settings, suggests a `--n-cpu-moe` starting value for MoE models, and switches itself
  over to the new model. You can follow the server log live.
- **Ollama** is the alternative: pull, delete and select models if you run Ollama instead of llama.cpp.

This works through `model-host/model_host.py`, a small stdlib-only Python program on the GPU PC that
Loopsmith talks to with a shared token.

## Development guidance: structure, test, quality, run

Every agent follows configurable guidance in four separate areas, and every verification round checks all four
as **gates** next to the per-requirement checks:

| Area | What you configure | Checked by |
|---|---|---|
| **Structure** | layout preset (python-package, fastapi-service, node-ts, react-vite, custom), rules (`require`, `forbid`, `tests`, `naming`, `layers`, `max`), policy | planner layout validation + structure check |
| **Test** | test policy, tests after every change, builder writes unit tests | the project's own test suite + coverage |
| **Quality** | lint, types, complexity, function/file length, coverage, duplication, security, secrets, suppression budget | ruff, mypy, eslint, prettier, tsc, jscpd, gitleaks |
| **Run** | run policy, ready/smoke timeouts | start → ready → smoke → always stop |

Test and run are separate: tests never start the app, and running the app never counts as a test. Structure and
quality gates are `off`, `report` (shown, not blocking) or `block`. Analyzer configs are generated into
`.loopsmith/quality/` and locked, so the builder cannot loosen them. For cloned repos, existing findings become
a baseline and only new ones count. Defaults live in **Settings → Development guidance**; each project can
override them in its **Guidance** tab, and the **Quality** tab shows gates, goals and findings. Details:
`docs/development-guidance.md`.

## Settings page

All configuration can be edited in the UI: model endpoint and names, API key, reviewer model, context
budget, loop limits, GitHub token and owner, model host / Ollama URLs, and cost prices. Values are saved in
`data/settings.json` and override `.env`. Secrets are write-only: the UI only shows whether they are set.

## Quick start: one Windows PC runs everything (Docker + Ollama)

1. Install **Docker Desktop** (WSL2 backend) and **Ollama**, and set the Windows environment variable
   `OLLAMA_HOST=0.0.0.0`, then restart Ollama.
2. Unzip Loopsmith anywhere and run `start-loopsmith.ps1`. Run it as Administrator the first time, so it
   can open port 8090 for other PCs on your network.
3. Open `http://localhost:8090` on that PC, or `http://<pc-ip>:8090` from another machine. In the wizard
   choose **Ollama**: the URL `http://host.docker.internal:11434` is already filled in. Then pull a model under
   **Models → Ollama** and press **Use in Loopsmith**.

## Setup (separate GPU PC and office PC)

### 1. GPU PC (Windows): model host + llama.cpp

1. Install Python 3.10+ and download the llama.cpp **Windows CUDA** build from
   https://github.com/ggml-org/llama.cpp/releases (`llama-…-bin-win-cuda-…-x64.zip` plus the matching
   `cudart-…` zip, extracted into one folder).
2. Copy the `model-host/` folder to the GPU PC, edit the top of `start-model-host.ps1` (token, models folder,
   llama-server path) and run it:
   ```powershell
   powershell -ExecutionPolicy Bypass -File start-model-host.ps1
   ```
   It adds firewall rules for ports 8079 (host) and 8080 (llama-server) on **private** networks. Run it as
   Administrator the first time. Tailscale works too.

Prefer to run llama-server by hand? Skip the model host and set the model URL in Settings directly:
```bash
llama-server -hf unsloth/Qwen3-Coder-30B-A3B-Instruct-GGUF:Q4_K_M --jinja -ngl 99 --n-cpu-moe 30 -c 65536 --host 0.0.0.0 --port 8080 --api-key CHANGE_ME
```

### 2. Office PC: Loopsmith in Docker

```bash
docker compose up -d --build
```

Open http://localhost:8090. A **setup wizard** walks you through connecting a model (model host, Ollama or
any OpenAI-compatible URL, each with a connection test), GitHub and cost tracking. No `.env` is needed.
`.env.example` only documents optional defaults.

**Using Ollama instead of the model host:** set `OLLAMA_HOST=0.0.0.0` on the Ollama machine and restart
Ollama. In the wizard, pick *Ollama* and enter `http://<pc-ip>:11434`, or `http://host.docker.internal:11434`
if it runs on the same PC as Docker. Pull models in **Models → Ollama**. **Use in Loopsmith**
automatically creates a large-context variant (e.g. `qwen3-coder:30b-ctx72k`), because Ollama's default
context is too small for agents and its OpenAI endpoint can't change it. Ollama offloads whole layers
rather than MoE experts, so big MoE models run slower than with llama.cpp's `--n-cpu-moe`.

- If the GPU and Docker are on the **same** machine, run the model host in compose instead:
  `docker compose --profile gpu up -d`, with the model host URL `http://modelhost:8079`.
- GitHub token: a fine-grained PAT with *Contents* and *Pull requests* read/write. Add *Administration*
  read/write if Loopsmith should create repos.
- The agents run shell commands inside the container, which is their sandbox. Add the toolchains your
  projects need (Go, Java, Rust, …) to the `Dockerfile`.

### Try it without a GPU

`tests/fakes/mock_llm.py` is a scripted fake model that builds a small calculator. Its first build ships a
deliberate bug and one of its acceptance checks is broken on purpose, so you can watch the fix loop and the
check-dispute path both work.

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn tests.fakes.mock_llm:app --port 8081 &
LLM_BASE_URL=http://127.0.0.1:8081/v1 LLM_MODEL=mock .venv/bin/uvicorn app.main:app --port 8090
```

## Tips for local models

- Keep requirements small and atomic. The loop gives each requirement its own fresh, short context, which
  small models handle much better than one giant conversation.
- Put conventions and decisions in **Knowledge**. Every agent reads them.
- Use **Guidance** (Requirements tab) to steer all agents, e.g. "use FastAPI", "no external database".
- Keep `CONTEXT_BUDGET` below the server's `-c`. Old tool outputs get elided automatically when the
  budget is exceeded.
