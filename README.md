<div align="center">

# ⚒️ Loopsmith

**Build software with local coding models. Requirements in, verified code out.**

You agree what the product must do. A big model designs it, a small fast one fills it in, and code checks **every
requirement** before anything is delivered.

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
    R[💬 Requirements chat<br/><i>you agree them</i>] --> D[📐 Design<br/><i>typed functions, empty bodies</i>]
    D --> T[🔒 Locked tests<br/><i>independent Verifier</i>]
    T --> F[🧩 Fill the stubs<br/><i>small model, one body per call</i>]
    F --> G{✅ Gates<br/>every requirement, tests, the running app}
    G --> X[🥷 Attack<br/><i>a copy without a network</i>]
    X --> M[🎉 Delivered<br/>one story, merged and pushed]
    G & X -- what fails goes back --> F
    M --> D
```

## ✨ Highlights

- 📄 **Requirements are files** in your repository, one sentence and a few examples each. Nothing is built from a draft, and
  only you agree one.
- 📐 **Design before code**: a big model writes the signatures, a small one writes one function body per call.
- 🔒 **Tamper-proof tests**: written before the code, from your examples, and locked for whoever writes it.
- 🧑‍⚖️ **Independent review** of every requirement, and an exploiter that tries to break the app before you get it.
- 🧱 **Four kinds of guidance** (structure, test, quality, run), checked by tools and not by a model.
- 📦 **One sandbox per story**: a git clone and a container of its own, with a live desktop you can watch.
- 🎨 **Screens first**: a designer agent draws the UI; you mark what must change right on the preview.
- 🖥️ **Runs on your GPU**: download, size-check and start GGUF models from the browser.
- 🔑 **Yours alone**: every request needs the access key, and nothing is reachable from outside until you say so.

---

## 🚀 Deploy in 60 seconds

**You need:** Docker with Compose v2 (Docker Engine 26+ or a current Docker Desktop) and a model server.
The model server can be on another machine, or in the same stack (see [profiles](#pick-your-stack)).

```bash
mkdir loopsmith && cd loopsmith
curl -fsSLO https://raw.githubusercontent.com/JanisHuser/Loopsmith/main/docker-compose.yml
docker compose up -d
```

Open **http://localhost:8090** and enter the access key. Loopsmith made it at its first start:

```bash
docker compose exec loopsmith cat /data/access.key
```

A setup wizard then connects your model (with a connection test), GitHub and cost tracking. No `.env` needed.

> [!TIP]
> On Windows, clone or unzip the repo and run `start-loopsmith.ps1` (as Administrator the first time). It pulls the
> latest image, starts the stack and opens port 8090 to your network. It prints how to see the access key.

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
| `ghcr.io/janishuser/loopsmith-sandbox` | `sandbox/Dockerfile` | amd64, arm64 | the sandboxes, pulled on first use |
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
> Loopsmith gets the Docker socket so it can manage project sandboxes; the sandboxes never get it. Whoever has the access
> key controls Docker on this machine. Out of the box Loopsmith listens on this machine only; `LOOPSMITH_BIND=0.0.0.0`
> opens it to your network, still with the key. Use it over the internet only through HTTPS.

---

## 🧭 Using Loopsmith

1. **Connect a model.** The wizard on first start offers *model host*, *Ollama* or *any OpenAI-compatible URL*,
   each with a connection test. You can change everything later under **Settings**.
2. **Get a model** (optional). On **Models**, download a recommended coding model from Hugging Face. Each
   quantisation shows whether it **fits in VRAM**, needs **GPU + RAM offload** or is **too large**. Press **Run**
   and Loopsmith starts llama-server and switches to it. With Ollama, pull a model and press **Use in Loopsmith**.
3. **Create a project**: local only, a new private GitHub repo, or a clone or fork of an existing one (work happens on a
   branch of its own, and the existing architecture stays).
4. **Say what it must do.** A new project opens the requirements chat. `@requirements` asks a few questions at a time and
   saves stories and requirements as files. `@architect` describes the systems, if you want a say in them.
5. **Sketch the UI** (optional). Under **Mockups** in the chat a designer agent draws screens; draw a box on the preview,
   type what should change and send it back.
6. **Agree.** On **Requirements**, agree the stories you want built. Everything else stays a draft.
7. **Build.** The **Lanes** show each story from its design to the delivery, with its stubs, tickets and what needs you.
   Change or agree requirements at any time: they count from the next story on.
8. **Try the result.** **Sandboxes → Start app** runs the delivered code, or a story in work, in a sandbox of your own: its
   web UI right in the page, its console, or the sandbox's desktop.
9. **Ship it.** A delivered story is merged into `development` and pushed. Open a pull request from the repo tab: it lists
   the stories and their requirements. What fails for good waits for you, and says for what.

### Project tabs at a glance

| Tab | What it's for |
|---|---|
| **Lanes** | one lane per story: design, tests, build, gates, attack, merge; its stubs and tickets; what needs you |
| **Requirements** | the requirement and system files with **Agree**, and where each requirement stands |
| **Chat** | the agents by name (`@requirements`, `@architect`, `@builder`, …), their questions as cards, the mockups |
| **Code** | files, git history, sandbox status and reset |
| **Sandboxes** | your demo and every running sandbox, as browser, console or desktop |
| **Exploitation** | what is attacked and how, what was proved, with its script |
| **⋯ Guidance, Quality, Usage** | the project's own rules; gates and findings; tokens, time and cost, and the numbers of each story |

---

## 🛡️ How it keeps requirements honest

| Mechanism | Why |
|---|---|
| **Only you agree** | An agent saves drafts and cannot agree one. A changed requirement is a draft again, and its test is written anew. |
| **Contracts as code** | The design is typed functions with `@serves`, `@calls` and `@refuses` lines above them. Code refuses a design with gaps, and a body that does what its contract does not say. |
| **Locked tests** | The *Verifier* writes them from the examples before the code exists. A test that passes on an empty function is not taken. The builder can read them and not change them; it disputes a wrong one. |
| **A fixed ladder** | A function that fails goes from the small model to the big one, to a run with tools, to a dispute, to you. No step is tried twice. |
| **Independent review** | A read-only *Reviewer* judges every requirement: stubs, hard-coded answers, what the tests miss. Give it another model than the builder. |
| **Regression** | A story is delivered only when the requirements of all stories before it still pass, the whole test suite passes and the real app starts. |
| **The attack** | An *Exploiter* attacks a copy of the app in a sandbox without a network. A break-in counts when Loopsmith's own run of the script repeats it. |
| **A report per round** | A requirement × round matrix in the UI, `.loopsmith/REPORT.md` in the repository. |

### Guidance: structure, test, quality, run

| Area | What you set | Checked by |
|---|---|---|
| **Structure** | a layout (python-package, fastapi-service, node-ts, react-vite, custom), rules, a policy | the structure check |
| **Test** | the policy, tests after every change | the project's own suite, coverage |
| **Quality** | lint, types, complexity, length, coverage, duplication, security, secrets, suppressions | ruff, mypy, eslint, prettier, tsc, jscpd, gitleaks |
| **Run** | the policy, the time to get ready and to try the main path | start → ready → smoke → always stop |

Tests never start the app, and a running app never counts as a test. The structure and quality gates are `off`, `report` or
`block`. In code that was there before, only new findings count. **Settings** hold the defaults, a project's **Guidance**
page overrides them. Structure rules are lines like these:

```
require:  README.md, tests/, pyproject.toml
forbid:   *.bak, *_old.*
naming:   files=snake_case  classes=PascalCase
layers:   api -> services -> repository
max:      depth=4  files_per_dir=20
```

### Everything lives in the repo

```
docs/requirements/<story>/<name>.md    the requirements: the only place one is written down
docs/architecture/<system>.md          the systems, their stack and their layers
docs/notes/*.md                        notes every agent reads
docs/mockups/                          UI screens and their marks
ansible/{base,dev,prod}.yml            what the sandboxes hold
.loopsmith/
  acceptance/                          the locked tests
  quality/                             the locked settings of the analyzers
  sessions/                            the chats
  skills/<name>/SKILL.md               the project's own skills
  plan.json  CONTRACT.md  DECISIONS.md  REPORT.md
```

Clone such a repository on another machine with Loopsmith, and it goes on from there.

### Sandboxes

Every command an agent runs, every test and the app itself run in a container that sees one checkout and nothing else: the
main copy, a story's clone, or your own demo. `SANDBOX_MAX` of them are in use at once; an unused one is removed. The DevOps
agent writes what a project needs into three playbooks (`base`, `dev`, `prod`); the first sandbox of a kind applies them and is
saved as an image, so the next one starts in seconds. The app must also start in a fresh `prod` sandbox that holds none of
the build tools. **Code → Sandbox → Rebuild image** drops the saved images.

The sandbox has a virtual desktop with a browser, shown live through noVNC; no port of a sandbox is opened. The app's web
UI is relayed on a port of its own (`SANDBOX_WEB_PORT`, 8091): it is code an agent wrote, and from another origin it cannot
act on Loopsmith.

### Skills

What an agent knows comes from skills: folders in `app/skills/` with a `SKILL.md`. A run starts with those for its job and loads
others when it gets stuck. What it may change is set by its run, never by a skill. Add your own in the project,
`.loopsmith/skills/<name>/SKILL.md`; with the name of a built-in one it replaces that one's text:

```markdown
---
description: When you add or change an API route
jobs: work, review
---
Routes are plural nouns. Every route has a test for its error cases.
```

---

## ⚙️ Configuration

Everything can be set in the UI (**Settings**); values saved there are stored in `data/settings.json` and win
over environment variables. Secrets are write-only in the UI. To preset defaults, copy
[`.env.example`](.env.example) to `.env` next to `docker-compose.yml`.

| Variable | Default | |
|---|---|---|
| `LLM_BASE_URL` / `LLM_MODEL` / `LLM_API_KEY` | `http://localhost:8080/v1` | any OpenAI-compatible endpoint (usually set by the wizard) |
| `MODEL_PLANNING`, `MODEL_BUILDER`, `MODEL_LEAF`, `MODEL_TESTS`, `MODEL_REVIEW`, … | `LLM_MODEL` | the model per kind of run: the strongest for the design, a small fast one for the bodies (`MODEL_LEAF`), another than the builder for the review |
| `LLM_WORKERS` | | more model servers, one per line |
| `LLM_SWAP` | `false` | the default server holds one model at a time: models take turns |
| `CONTEXT_BUDGET` | `48000` | keep below the server's context size |
| `MAX_ITERATIONS` / `MAX_AGENT_STEPS` | `6` / `60` | loop and agent budgets |
| `MODEL_HOST_URL` / `MODEL_HOST_TOKEN` | | model host for the Models page |
| `OLLAMA_URL` | | Ollama instead of the model host |
| `GITHUB_TOKEN` / `GITHUB_OWNER` | | fine-grained PAT: *Contents* + *Pull requests* RW (+ *Administration* RW to create repos) |
| `SANDBOX_IMAGE` | set by compose | the image of the sandboxes |
| `SANDBOX_CPUS` / `SANDBOX_MEMORY` | `4` / `6g` | limits per sandbox |
| `PRICE_INPUT_PER_M` / `PRICE_OUTPUT_PER_M` | `0` | API cost |
| `GPU_WATTS` / `KWH_PRICE` / `COST_CURRENCY` | `0` / `0` / `CHF` | energy cost of running locally, e.g. `300` W at `0.30` per kWh |

Only in the environment, never in the UI:

| Variable | Default | |
|---|---|---|
| `LOOPSMITH_BIND` | `127.0.0.1` | the address compose opens the ports on; `0.0.0.0` for your network |
| `LOOPSMITH_KEY` | made at the first start | the access key, instead of the one in `/data/access.key` |
| `LOOPSMITH_HOSTS` | | host names Loopsmith is opened under, besides localhost and IP addresses, separated by commas |
| `SANDBOX` | `container` | `off` runs every command unprotected, where Loopsmith runs. Every page says so |
| `LOOPSMITH_PORT` / `LOOPSMITH_APP_PORT` | `8090` / `8091` | the UI; the web UI of sandboxed apps |
| `LOOPSMITH_TAG` / `LOOPSMITH_REGISTRY` / `HF_TOKEN` | | images; gated Hugging Face models |

A program uses the key as `Authorization: Bearer <key>`.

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

- Keep requirements small: one sentence, one behaviour. The design gets better, and every function smaller.
- Give the small model only the bodies (`MODEL_LEAF`) and the strongest one the design (`MODEL_PLANNING`).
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

Run it from source, with a model server of your own:

```bash
LOOPSMITH_DATA=/tmp/loopsmith-dev LLM_BASE_URL=http://127.0.0.1:11434/v1 LLM_MODEL=qwen3:8b .venv/bin/uvicorn app.main:app --port 8090
cat /tmp/loopsmith-dev/access.key
```

[`docs/requirements/`](docs/requirements/README.md) says what Loopsmith does, [`docs/design.md`](docs/design.md) how and why.
[`CLAUDE.md`](CLAUDE.md) holds the code layout and the rules for contributors.
