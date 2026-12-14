<div align="center">

# ⚒️ Loopsmith

**Build software with local coding models. Requirements in, verified code out.**

Loopsmith plans, builds and fixes your project, and keeps looping until **every requirement passes**
independent verification.

[![Docker images](https://github.com/JanisHuser/Loopsmith/actions/workflows/docker.yml/badge.svg)](https://github.com/JanisHuser/Loopsmith/actions/workflows/docker.yml)
[![ghcr.io](https://img.shields.io/badge/ghcr.io-janishuser%2Floopsmith-2496ED?logo=docker&logoColor=white)](https://github.com/JanisHuser/Loopsmith/pkgs/container/loopsmith)
![Python 3.12](https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-backend-009688?logo=fastapi&logoColor=white)
![Local models](https://img.shields.io/badge/models-llama.cpp%20%7C%20Ollama%20%7C%20OpenAI--compatible-8A2BE2)

[Deploy](#-deploy-in-60-seconds) · [Use it](#-using-loopsmith) · [How it works](#-how-it-keeps-requirements-honest) · [Configuration](#%EF%B8%8F-configuration) · [Development](#-developing-loopsmith)

</div>

---

```mermaid
flowchart LR
    R[💬 Requirements chat] --> P[🗺️ Plan + contract]
    P --> A[🔒 Locked acceptance checks<br/><i>independent verifier</i>]
    A --> B[🛠️ Build / fix<br/><i>builder agent</i>]
    B --> V{✅ Verify EVERY requirement<br/>checks + reviewer + gates}
    V -- failures fed back --> B
    V -- all green --> D[🎉 Done: REPORT.md + commit]
    V -- out of budget --> N[🙋 Needs attention<br/>you steer]
    N --> R
```

## ✨ Highlights

- 🔒 **Tamper-proof checks**: acceptance tests are written before the code and locked, so the builder can't game them.
- 🧑‍⚖️ **Independent reviewer** judges every requirement, catching stubs and hard-coded answers.
- 🧱 **Four kinds of guidance** (structure, test, quality, run) enforced as gates on every round.
- 📦 **One sandbox per feature**: every feature is built in its own git clone and container, side by side with the
  others, with a live desktop you can watch.
- 🎨 **Mockups**: a designer agent draws UI screens; you mark changes right on the preview.
- 🖥️ **Runs on your GPU**: download, size-check and start GGUF models from the browser.
- 🐙 **Everything in git**: spec, plan, checks and reports live in the repo; every agent step is a commit.
- 🔌 **Plugins**: borrow agents, context, requirements, tickets and exports from other systems, such as CompanyGraph
  or GitHub issues ([docs/plugins.md](docs/plugins.md)).
- 💸 **Cost tracking**: tokens, time and energy cost per phase, requirement and iteration.

---

## 🚀 Deploy in 60 seconds

**You need:** Docker with Compose v2 (Docker Engine 26+ or a current Docker Desktop) and a model server.
The model server can be on another machine, or in the same stack (see [profiles](#pick-your-stack)).

```bash
mkdir loopsmith && cd loopsmith
curl -fsSLO https://raw.githubusercontent.com/JanisHuser/Loopsmith/main/docker-compose.yml
docker compose up -d
```

Open **http://localhost:8090**. A setup wizard connects your model (with a connection test), GitHub and cost
tracking. No `.env` needed.

> [!TIP]
> On Windows, clone or unzip the repo and run `start-loopsmith.ps1` (as Administrator the first time). It pulls the
> latest image, starts the stack and opens port 8090 so other PCs on your network can reach it.

### Pick your stack

```mermaid
flowchart TB
    subgraph host["🐳 Docker host"]
        LS["loopsmith<br/>:8090"]
        SB1["sandbox: project A"]
        SB2["sandbox: project B"]
        OL["ollama<br/><i>profile: ollama</i>"]
        MH["modelhost + llama.cpp<br/><i>profile: gpu</i>"]
        VOL[("loopsmith-data")]
        LS -- docker.sock --> SB1 & SB2
        LS --- VOL
        SB1 & SB2 -. workspace sub-path .- VOL
    end
    LS -- OpenAI API --> OL
    LS -- OpenAI API --> MH
    LS -. or .-> EXT["🌐 GPU PC / any OpenAI-compatible API"]
    LS -- push / PR --> GH["🐙 GitHub"]
```

| Command | What runs | Model URL for the wizard |
|---|---|---|
| `docker compose up -d` | Loopsmith only | your server, e.g. `http://192.168.1.50:8080/v1`, or `http://host.docker.internal:11434` for Ollama on the same PC |
| `docker compose --profile ollama up -d` | + **Ollama** on this machine (NVIDIA GPU) | Ollama: `http://ollama:11434` |
| `docker compose --profile gpu up -d` | + **model host + llama.cpp** on this machine (NVIDIA GPU) | Model host: `http://modelhost:8079`, token `MODEL_HOST_TOKEN` |

GPU profiles need the [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/)
on Linux, or Docker Desktop with the WSL2 backend on Windows. For the `gpu` profile, set a token first:

```bash
echo "MODEL_HOST_TOKEN=$(openssl rand -hex 16)" >> .env
docker compose --profile gpu up -d
```

### Images

The [Docker images workflow](.github/workflows/docker.yml) runs the tests, then builds and pushes three images
to GitHub Container Registry:

| Image | Built from | Platforms | Purpose |
|---|---|---|---|
| `ghcr.io/janishuser/loopsmith` | `Dockerfile` | amd64, arm64 | the web app |
| `ghcr.io/janishuser/loopsmith-sandbox` | `sandbox/Dockerfile` | amd64, arm64 | per-project sandbox, pulled on first use |
| `ghcr.io/janishuser/loopsmith-modelhost` | `model-host/Dockerfile` | amd64 | model host + llama.cpp CUDA |

| Trigger | Tags |
|---|---|
| push to `main` | `latest`, `sha-<short>` |
| tag `v1.2.3` | `1.2.3`, `1.2`, `1`, `sha-<short>` |
| pull request | built only, not pushed |

```bash
LOOPSMITH_TAG=1.2.0 docker compose up -d                    # pin a release (app + sandbox + model host)
LOOPSMITH_REGISTRY=ghcr.io/your-fork docker compose up -d   # use images from your fork
```

> [!NOTE]
> New ghcr.io packages start private. Make them public under **Packages → Package settings → Change visibility**,
> or run `docker login ghcr.io` on the host before pulling.

### Update, back up, build from source

```bash
docker compose pull && docker compose up -d                          # update Loopsmith
docker pull ghcr.io/janishuser/loopsmith-sandbox:latest              # update the sandbox image, then Code → Sandbox → Reset
docker run --rm -v loopsmith-data:/data -v "$PWD":/backup alpine tar czf /backup/loopsmith-data.tgz -C /data .   # back up
docker compose -f docker-compose.yml -f docker-compose.build.yml up -d --build   # build everything from this checkout
```

> [!IMPORTANT]
> Loopsmith gets the Docker socket so it can manage project sandboxes; the sandboxes never get it. Treat the
> Loopsmith UI as admin access to the host: keep it on a private network or behind an authenticating reverse proxy.

---

## 🧭 Using Loopsmith

1. **Connect a model.** The wizard on first start offers *model host*, *Ollama* or *any OpenAI-compatible URL*,
   each with a connection test. You can change everything later under **Settings**.
2. **Get a model** (optional). On **Models**, download a recommended coding model from Hugging Face. Each
   quantisation shows whether it **fits in VRAM**, needs **GPU + RAM offload** or is **too large**. Press **Run**
   and Loopsmith starts llama-server and switches to it. With Ollama, pull a model and press **Use in Loopsmith**.
3. **Create a project**: a new private GitHub repo, a clone of an existing repo (work happens on a
   `loopsmith/<project>` branch) or local only.
4. **Draft requirements.** In the **Requirements** chat the assistant interviews you a few questions at a time and
   writes, edits and deletes requirements as you go.
5. **Sketch the UI** (optional). On **Mockups** the designer agent draws screens; draw a box on the preview, type
   what should change and send the markups back.
6. **Set guidance.** **Settings → Development guidance** holds the defaults; the project's **Guidance** tab
   overrides them (layout preset, test policy, quality gates, run commands).
7. **Run the loop** from **Work**. Watch tickets move, follow live model calls on **Workspace → Debug**, and see
   the requirement × iteration matrix on **Quality**.
8. **Try the result.** **Sandboxes** → **Start app** runs it in a sandbox of your own. See its web UI right in the
   page (**Browser**, with its console), what it prints (**Console**) or the sandbox's **Desktop (VNC)**.
9. **Ship it.** Every step is a commit; with auto-push on, it is pushed right away. Open a PR from the repo tab.
   If the loop runs out of budget, the project goes to *needs attention*: add guidance or edit requirements and
   run again.

### Project tabs at a glance

| Tab | What it's for |
|---|---|
| **Work** | the ticket board and the loop: plan, build, verify, report |
| **Requirements** | requirements chat and the spec with its verification status |
| **Chat** | Requirements, Ask, Build, Mockup and Implementation chats; questions from the assistant arrive as answer cards. Chat turns and loop jobs share one work queue, chats first |
| **Mockups** | designer agent screens and your markups |
| **Guidance** | per-project structure, test, quality and run overrides |
| **Quality** | gates, goals, findings and the requirement matrix |
| **Code** | files, git history, sandbox status and reset |
| **Sandboxes** | your demo and every lane's sandbox, each as Browser, Console or Desktop (`/desktop/<project-id>` opens the desktop full screen) |
| **Usage** | tokens, time and cost per phase, requirement, iteration and session |

---

## 🛡️ How it keeps requirements honest

| Mechanism | Why |
|---|---|
| **Locked acceptance checks** | A separate *verifier* agent writes tests under `.loopsmith/acceptance/` from the acceptance criteria and the contract **before** any code exists. The builder can read them but gets a permission error if it tries to edit them. |
| **Independent reviewer** | Each requirement is also judged by a read-only reviewer agent (changes its commands make to the code are undone). It catches stubs, hard-coded outputs and criteria that tests miss. Set `REVIEW_MODEL` to use a different model as the judge. |
| **Disputes** | If a check is wrong, the builder can dispute it (skill `disputed-check`): the verifier reviews it right away, and the builder goes on with the answer. After a check fails 2 rounds in a row, the reviewer inspects the check itself. A check marked invalid goes back to the verifier, never to the builder. |
| **Regression checks** | Every round re-runs **all** checks, not just the ones being fixed. |
| **Stall handling** | If a round brings no progress, the builder is told to step back and find the root cause. Once the iteration budget is used up, the project goes to *needs attention*. |
| **Traceability** | A requirement × iteration matrix in the UI, plus `.loopsmith/REPORT.md` in the repo. |

### Development guidance: structure, test, quality, run

Every agent follows configurable guidance in four areas, and every verification round checks all four as
**gates** next to the per-requirement checks:

| Area | What you configure | Checked by |
|---|---|---|
| **Structure** | layout preset (python-package, fastapi-service, node-ts, react-vite, custom), rules (`require`, `forbid`, `tests`, `naming`, `layers`, `max`), policy | planner layout validation + structure check |
| **Test** | test policy, tests after every change, builder writes unit tests | the project's own test suite + coverage |
| **Quality** | lint, types, complexity, function/file length, coverage, duplication, security, secrets, suppression budget | ruff, mypy, eslint, prettier, tsc, jscpd, gitleaks |
| **Run** | run policy, ready/smoke timeouts | start → ready → smoke → always stop |

Test and run are separate: tests never start the app, and running the app never counts as a test. Structure and
quality gates are `off`, `report` or `block`. Analyzer configs are generated into `.loopsmith/quality/` and locked.
For cloned repos, existing findings become a baseline and only new ones count. Details:
[`docs/development-guidance.md`](docs/development-guidance.md).

### Everything lives in the repo

```
.loopsmith/
  requirements.json  REQUIREMENTS.md   the spec (with verification status)
  plan.json  CONTRACT.md               architecture + interface contract
  acceptance/                          locked acceptance tests
  quality/                             locked analyzer configs
  sessions/*.json                      chat sessions
  REPORT.md                            latest verification report + token usage
docs/notes/*.md                        project notes all agents read
.loopsmith/skills/<name>/SKILL.md      the project's own agent skills (see Skills)
docs/mockups/                          UI mockups and markups
```

If you clone a repo Loopsmith has worked on before, it picks up the existing requirements and plan.

### Sandboxes and the live desktop

Each project gets its own long-lived container (`loopsmith-sbx-<project>`) that sees only that project's main
workspace, and every feature being built gets one of its own (`loopsmith-sbx-<project>-<feature>`) that sees only the
feature's clone. Features whose prerequisites are finished are built side by side, as many as there are queue workers;
each clone is collected into `development` when its feature ends and then thrown away. Agent commands, setup commands
and acceptance checks run in the sandbox of the workspace they belong to. Workspaces are mounted read-write; the
locked checks are kept outside every sandbox and restored before they run.

Sandboxes are created with Terraform (`SANDBOX_PROVIDER`, `docker` for now; `TERRAFORM_BIN`), or with the Docker SDK
when no terraform binary is installed. The DevOps agent records what a project needs as three Ansible playbooks in
its repo: `ansible/base.yml` (OS packages, runtimes), `dev.yml` (build, test and lint tools) and `prod.yml` (only
what the app needs to run). Feature, chat and test sandboxes get base + dev; the run gate runs in a separate
`…-prod` sandbox with base + prod. The first sandbox of each kind applies the playbooks and is saved as the
project's provisioned image (`loopsmith-env/<project>:<dev|prod>-<hash>`); later sandboxes start from it in seconds
until a playbook changes. **Code → Sandbox → Rebuild image** drops the cached images.
The sandbox runs a virtual desktop with a window manager, Chromium and xterm, shown live on **Sandboxes** through noVNC.
VNC traffic goes through Loopsmith and `docker exec`, so no port of a sandbox is opened.

The **Browser** view shows the app's web UI itself, relayed the same way. Loopsmith serves it on a port of its own
(`SANDBOX_WEB_PORT`, 8091): the app is code an agent wrote, and on another origin it cannot reach Loopsmith's API. If
that port is not reachable from your browser, the page says so and shows the desktop. A browser looks at one sandbox at
a time. Lane sandboxes are read-only: only GET requests get through.

---

### Skills

Every agent is the same base agent. What it is for comes from its skills: folders in `app/skills/` with a `SKILL.md`
(when to use it, the tools it needs, the instructions). A run starts with the skills for its job and loads others
when it gets stuck, e.g. `environment` for a missing package or `split-ticket` for a ticket that is too big. What an
agent may change is set by its run, never by a skill: reviewers stay read-only and locked checks stay locked.

Add your own in the project repo, `.loopsmith/skills/<name>/SKILL.md`; with the name of a built-in skill it replaces
that skill's text:

```markdown
---
description: When you add or change an API route
jobs: work, review
---
Routes are plural nouns. Every route has a test for its error cases.
```

## ⚙️ Configuration

Everything can be set in the UI (**Settings**); values saved there are stored in `data/settings.json` and win
over environment variables. Secrets are write-only in the UI. To preset defaults, copy
[`.env.example`](.env.example) to `.env` next to `docker-compose.yml`.

| Variable | Default | |
|---|---|---|
| `LLM_BASE_URL` / `LLM_MODEL` / `LLM_API_KEY` | `http://localhost:8080/v1` | any OpenAI-compatible endpoint (usually set by the wizard) |
| `REVIEW_MODEL` | same as `LLM_MODEL` | separate judge model |
| `CONTEXT_BUDGET` | `48000` | keep below the server's context size |
| `MAX_ITERATIONS` / `MAX_AGENT_STEPS` | `6` / `60` | loop and agent budgets |
| `MODEL_HOST_URL` / `MODEL_HOST_TOKEN` | | model host for the Models page |
| `OLLAMA_URL` | | Ollama instead of the model host |
| `GITHUB_TOKEN` / `GITHUB_OWNER` | | fine-grained PAT: *Contents* + *Pull requests* RW (+ *Administration* RW to create repos) |
| `SANDBOX` / `SANDBOX_IMAGE` | `container` / set by compose | `off` runs commands in the Loopsmith container |
| `SANDBOX_CPUS` / `SANDBOX_MEMORY` | `4` / `6g` | limits per sandbox |
| `PRICE_INPUT_PER_M` / `PRICE_OUTPUT_PER_M` | `0` | API cost |
| `GPU_WATTS` / `KWH_PRICE` / `COST_CURRENCY` | `0` / `0` / `CHF` | energy cost of running locally, e.g. `300` W at `0.30` per kWh |

Compose-only variables: `LOOPSMITH_TAG`, `LOOPSMITH_REGISTRY`, `LOOPSMITH_PORT` (default `8090`), `LOOPSMITH_APP_PORT`
(the web UI of sandboxed apps, default `8091`), `HF_TOKEN`.

<details>
<summary><b>Separate GPU PC (Windows) with the model host</b></summary>

1. Install Python 3.10+ and download the llama.cpp **Windows CUDA** build from
   https://github.com/ggml-org/llama.cpp/releases (`llama-…-bin-win-cuda-…-x64.zip` plus the matching
   `cudart-…` zip, extracted into one folder).
2. Copy the `model-host/` folder to the GPU PC, edit the top of `start-model-host.ps1` (token, models folder,
   llama-server path) and run it:
   ```powershell
   powershell -ExecutionPolicy Bypass -File start-model-host.ps1
   ```
   It opens ports 8079 (host) and 8080 (llama-server) on **private** networks. Run it as Administrator the first
   time. Tailscale works too.
3. In Loopsmith, set the model host URL to `http://<gpu-pc>:8079` with the same token.

Prefer to run llama-server by hand? Skip the model host and set the model URL directly:

```bash
llama-server -hf unsloth/Qwen3-Coder-30B-A3B-Instruct-GGUF:Q4_K_M --jinja -ngl 99 --n-cpu-moe 30 -c 65536 --host 0.0.0.0 --port 8080 --api-key CHANGE_ME
```

</details>

<details>
<summary><b>Ollama notes</b></summary>

Set `OLLAMA_HOST=0.0.0.0` on the Ollama machine and restart Ollama (not needed for the `ollama` compose profile).
**Use in Loopsmith** creates a large-context variant (e.g. `qwen3-coder:30b-ctx72k`), because Ollama's default
context is too small for agents and its OpenAI endpoint can't change it. Ollama offloads whole layers rather than
MoE experts, so big MoE models run slower than with llama.cpp's `--n-cpu-moe`.

</details>

<details>
<summary><b>Tips for local models</b></summary>

- Keep requirements small and atomic. Each requirement gets its own fresh, short context, which small models
  handle much better than one giant conversation.
- Put conventions and decisions in project notes (`docs/notes/`). Every agent reads them.
- Use **Guidance** to steer all agents, e.g. "use FastAPI", "no external database".
- Keep `CONTEXT_BUDGET` below the server's `-c`. Old tool outputs are elided when the budget is exceeded.

</details>

---

## 🧪 Developing Loopsmith

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt pytest pytest-cov ruff mypy
.venv/bin/python -m pytest -q                         # tests: fast, offline
.venv/bin/ruff check app tests && .venv/bin/mypy      # quality
```

**Try it without a GPU:** `tests/fakes/mock_llm.py` is a scripted fake model that builds a small calculator. Its
first build ships a deliberate bug and one acceptance check is broken on purpose, so you can watch both the fix
loop and the dispute path.

```bash
.venv/bin/uvicorn tests.fakes.mock_llm:app --port 8081 &
LOOPSMITH_DATA=/tmp/loopsmith-dev SANDBOX=off LLM_BASE_URL=http://127.0.0.1:8081/v1 LLM_MODEL=mock .venv/bin/uvicorn app.main:app --port 8090
```

See [`CLAUDE.md`](CLAUDE.md) for the code layout and the structure / test / quality / run rules for contributors.
