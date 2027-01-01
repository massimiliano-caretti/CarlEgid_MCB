<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/hero-dark.svg">
  <img alt="CarlEgid: one local engine, reachable as a Python library, an MCP server, an HTTP API and an optional web interface" src="docs/assets/readme/hero-light.svg">
</picture>

<h1>CarlEgid</h1>

<p>
<img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-2b2f45">
<img alt="Python 3.12" src="https://img.shields.io/badge/python-3.12-1d4ed8">
<img alt="Tested on Linux" src="https://img.shields.io/badge/tested_on-Linux_with_NVIDIA-1a7f37">
<img alt="Status: experimental" src="https://img.shields.io/badge/status-experimental-dc2626">
</p>

<a href="#whats-new">What's new</a> ·
<a href="#measured-so-far">Measured</a> ·
<a href="#what-it-does">What it does</a> ·
<a href="#quick-start">Quick start</a> ·
<a href="#three-ways-in-one-engine">Library · MCP · Interface</a> ·
<a href="#architecture">Anatomy</a> ·
<a href="#physiology-how-a-request-flows">Physiology</a> ·
<a href="#manual">Manual</a> ·
<a href="#not-implemented-yet">Not implemented yet</a> ·
<a href="#third-party-software-and-licenses">Licenses</a> ·
<a href="#disclaimers">Disclaimers</a>

</div>

CarlEgid is an AI application that runs on your own computer. Its core is a Python engine (FastAPI, port 8780) that
runs an agent with tools: it chats, writes and tests code, searches your documents, generates images, video, music and
speech, fine-tunes local models and compares them. Language models run in Ollama or llama.cpp, and optionally in
vLLM, colibrì or Strata, with the engine chosen per model; media models run in ComfyUI. The engine is used from a
terminal, from Python, from any MCP or OpenAI / Anthropic-compatible client, or from an optional web interface.

This page says what CarlEgid does and how it is built, never how well it does it: a statement about quality or speed
would have to be a line of [docs/CLAIMS.md](docs/CLAIMS.md) backed by a recorded result; the first two are quoted
under [Measured so far](#measured-so-far). Everything marked "implemented" below was checked against the code on
2026-12-07, and the parts added since then on the day they were added; the file that implements it is named next
to it.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/proof-dark.svg">
  <img alt="How a coding delivery is judged: three steps (reproduce the bug as a failing test, change and check, deliver), then the outcome ladder from the strongest to the weakest (reproduced and fixed, plausible fix, pre-existing test failures, checks missing, partial, failed) with the evidence each one needs, and the same delivery read in the browser, VS Code and the terminal" src="docs/assets/readme/proof-light.svg">
</picture>

A coding turn or a project ends with an outcome that code computes from what was run, never from what a model or a
role wrote: "fixed" needs a test that fails on the old code and passes on the change, and a check that no longer
covers your files says so. The levels are `engine/agents/projects/outcome.py`; how each client shows them is in
[the manual](docs/manual/capabilities.md#the-same-delivery-view-in-the-browser-vs-code-and-the-terminal).

## What's new

The latest updates, in short. Every change, with the steps to do by hand after updating, is in
[CHANGELOG.md](CHANGELOG.md), and Settings > Updates shows it before installing.

| New | Where | In plain words |
|---|---|---|
| **Generated media marked as AI-generated, in every format** | Settings > Generated media, `config/settings.yaml` > `media.ai_mark`, then [the manual](docs/manual/configuration.md#generated-media-the-ai-generated-mark) | Every image, video, piece of music and speech CarlEgid makes carries a machine-readable "AI-generated" mark in the file's metadata, as the EU AI Act asks: PNG, JPEG, WEBP, MP3, WAV, FLAC, MP4, M4A, MOV and OGG / Opus, written by CarlEgid's own code with no extra package. No visible watermark: the picture and the sound stay exactly the same. The owner can turn it off for his own files; what people on the network or a chat channel generate is always marked. |
| **Legal notices you can read before installing** | [DISCLAIMER.md](docs/legal/DISCLAIMER.md), [ACCEPTABLE_USE.md](docs/legal/ACCEPTABLE_USE.md), [SECURITY.md](docs/SECURITY.md) | What CarlEgid is and is not (free software you run yourself, no service, no warranty), what you may not do with it, your duties when you record or transcribe other people or share what it generates, who owns the output, and how to report a security problem privately. |
| **The same delivery view in the browser, VS Code and the terminal** | The Run page, the agents board, VS Code's **Show a project run by several agents**, `carlegid delivery`, then [the manual](docs/manual/capabilities.md#the-same-delivery-view-in-the-browser-vs-code-and-the-terminal) | What a coding turn or a project delivered reads the same everywhere: whether the checks still hold for your files now, which checks to run again, and one undo for the whole change. A project's patch can now be applied hunk by hunk (a part is always marked unverified) and undone, the patch staying ready to apply again. |
| **A frontend change shown in the browser, before and after (off until tried)** | `config/settings.yaml` > `agent.frontend_qa`, then [the manual](docs/manual/capabilities.md#a-frontend-change-shown-in-the-browser) | After a change of a web page, CarlEgid follows one user path in the browser on the old code and on the new one (the path written in CarlEgid.md, else taken from the change, else proposed by the Frontend QA role): the delivery report shows whether it works, the console errors and the screenshots before and after. It uses the browser already installed and never downloads one. |
| **Targeted checks of what a change can break, and edited tests explained** | `config/settings.yaml` > `agent.targeted_checks` (off until tried) and `agent.tests_edited_notice` (on), then [the manual](docs/manual/capabilities.md#targeted-checks-on-complex-changes) | Beyond the tests of the changed files, CarlEgid can check the code that uses them: callers broken by a new signature and their tests, an API's permission checks, a migration's way back and whether it was tried on old data, a refactor's behaviour on the old and new code. The delivery report also lists every existing test the agent changed, with its reason in its own words, or says that it gave none. |
| **A bug reproduced before the fix, shown before and after (off until tried)** | `config/settings.yaml` > `agent.bug_reproducer_first`, then [the manual](docs/manual/capabilities.md#a-bug-reproduced-before-the-fix) | On a bug fix, the Bug reproducer role first tries to reproduce the bug and writes the failing test; CarlEgid runs it itself and keeps it only if it fails for the reported reason. The delivery report then shows the same test on the old code and on the new one, or says plainly what blocked the reproduction (missing data, another platform, timing, a service that cannot be reached) with what was observed. |
| **Projects run by several agents: a patch checked as a whole, one base, an honest outcome** | The agents board, `carlegid project`, then [the manual](docs/manual/capabilities.md#projects-run-by-several-agents) | The combined patch of a project's workers is tested on exactly that combination before it is called verified; an unverified one is applied only when you say so. Every worker starts from the same snapshot (the commit plus your local changes), and the project says what its evidence supports, from "reproduced and fixed" down to "checks missing", never more; the checks say when an edit or a rebase means they must run again. Each worker stays inside the tools you, the project and its task allow at once (none means none), with optional no-web and nothing-leaves-this-computer rules. |
| **From an issue to a draft PR, and back from CI** | A coding chat with `gh` / `glab` logged in, then [the manual](docs/manual/capabilities.md#from-an-issue-to-a-pull-request-and-back-from-ci) | The PR description names the commit the passing tests cover and says whether they ran on exactly that commit. When CI fails, each failing check can be compared with the base branch: failures that were already there are named and left alone, those the change brought get a small, bounded number of targeted fix attempts (`integrations.forge.ci_fix_loop`, off by default). Every push, PR, comment and "ready" still asks first. |
| **The environment of a green check, and running it again there** | The delivery report or Run details > Proof, then [the manual](docs/manual/capabilities.md#the-environment-of-a-green-check) | When the tests of a coding turn pass, CarlEgid writes down where they ran: the sandbox, the container image, the interpreter, the key packages, the lock files and the setup commands. "Run again in the same environment" repeats the same test commands there after you confirm, and refuses, saying why, when that environment is gone (another sandbox, a changed image, interpreter or lock file). |
| **Own decode loop for the PyTorch answers (off until tried on the GPU)** | `config/settings.yaml` > `steering.decode_loop` and `steering.decode_int4`, then [the manual](docs/manual/training.md#own-decode-loop-of-the-pytorch-answers) | The models served through PyTorch (steered models, a run's adapter for the evaluation gate) can write their answers with CarlEgid's own loop: the memory of the conversation kept in place, each token's whole step replayed on the GPU at once, and the 4-bit layers called directly; a second switch adds a 4-bit format with its own GPU kernel. Any problem goes back to the usual path by itself. The speed is measured later (`scripts/bench/inf7_decode_bench.py --dry-run`). |

Earlier updates, from the Blink live view back to the desktop icon: [docs/WHATS_NEW.md](docs/WHATS_NEW.md).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/screens/metrics-dark.png">
  <img alt="The Live metrics page: live speed, time to first token, drafting acceptance and the GPU on top, then the counters and the speed and latency tiles, each with a green, amber or red state and its reason" src="docs/assets/readme/screens/metrics-light.png">
</picture>
<sub><b>Live metrics</b> on a throw-away instance after a few calls to qwen3.5:4b on an 8 GB laptop GPU: the figures are that run's, not claims. A figure nothing has measured yet says "unknown", never a guess.</sub>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/screens/engines-dark.png">
  <img alt="Settings, Models and engines: four tiles on top (tasks ready, in use now, tasks measured on this computer, waiting for your decision), the engine selector switched on, then the Chat, Coding and Vision cards with their state as words and colours, the model, the engine and the engine choice" src="docs/assets/readme/screens/engines-light.png">
</picture>
<sub><b>Settings > Models and engines</b> on a throw-away instance with few models installed, before any calibration: no speed is drawn until this computer has measured one.</sub>

Why the drafter is kept per kind of request, and how the engines compared on one laptop, is in a dated research
note, [docs/research/2026-12-09-strata-compared.md](docs/research/2026-12-09-strata-compared.md): notes from one
computer, not claims.

## Measured so far

Recorded on 2026-12-09 on one RTX 3070 Laptop (8 GB), each under a plan committed before its run. Every figure with
its interval, the setup, and what went against CarlEgid are in [docs/CLAIMS.md](docs/CLAIMS.md); this table only
quotes it.

| Compared with | Result | Source |
|---|---|---|
| **Unsloth**, fine-tuning (QLoRA rank 16, Qwen3-1.7B, 200 steps on the same batches) | 1,863 against 1,515 tokens/s, a ratio of 1.23 (interval 1.19 to 1.27), with the same loss. With its dequantisation cache off, CarlEgid kept that speed in 2,322 MB of video memory against Unsloth's 2,382 MB. | [docs/CLAIMS.md](docs/CLAIMS.md#speed) |
| **Open WebUI v0.14.0**, documents with citations (35 questions, same answer and embedding models) | At least as correct: 91.4% against 80.0% by a calibrated judge; the gain itself is not established (interval 0.0 to +25.7 points). Citation precision and recall not significantly different. Open WebUI's answers kept closer to the expected documents. | [docs/CLAIMS.md](docs/CLAIMS.md#quality) |
| **OpenHands**, coding agent (the same model) | No difference established, so nothing is claimed: on 12 tasks never used for tuning (300 s each) CarlEgid solved 4, OpenHands Agent Canvas 1.46.0 5 and the same model in a minimal loop 3 (CarlEgid against OpenHands -0.08, interval -0.42 to 0.25); in an earlier pilot of 4 tasks CarlEgid solved 1 and OpenHands 3. | [docs/CLAIMS.md](docs/CLAIMS.md#coding-against-openhands-described-not-claimed) |

## What it does

| Area | What you can do | Try it |
|---|---|---|
| **Chat with tools** | an agent that plans, uses tools, checks its result and asks before sensitive actions | `carlegid ask "Find the three largest files in ~/Downloads and say what they are"` |
| **Coding agent** | edits a project, runs its tests in a sandbox, reviews its own diff; every turn is a restore point | `carlegid run --project ~/code/app "add a test for the parser and make it pass"` |
| **Documents (RAG)** | indexes folders (PDF, Office, OpenDocument, EPUB, e-mail, code...) and answers with cited files and positions | add `~/papers` as a source, then *"Which papers use a learning rate above 1e-3? Cite them."* |
| **Images and video** | text to image, edits, 4x upscaling; text or image to video (through ComfyUI) | *"A 16:9 image of a lighthouse at dusk, then a 5-second clip of the waves"* |
| **Music and speech** | music with or without lyrics; reading aloud; transcription; a custom voice from a sample, with declared consent | *"Transcribe meeting.m4a with timestamps"* |
| **Fine-tuning** | LoRA / QLoRA, DPO, ORPO, KTO, GRPO, continued pre-training, full or per-layer; resumable, queued, exported to GGUF / Ollama | `carlegid train --base-model ~/models/Qwen3-1.7B --data ~/datasets/support --plan` |
| **Synthetic data** | dataset recipes: sampled values, LLM blocks, judges, validators; preview, then a training-ready dataset | More > Training and models > Synthetic data |
| **Model Arena** | one prompt, two local models side by side, with time to first token, tokens per second, VRAM, and a vote | More > Training and models > Model Arena |
| **Model Hub** | search Hugging Face, see the fit of each quantisation on this machine, download a file after a confirmation | More > Training and models > Model Hub |
| **Custom agents** | Markdown agent files with their own instructions, model and narrowed tools; saved prompts; YAML recipes | `@reviewer check my last change` |
| **MCP server** | other agents call a chosen subset of CarlEgid's tools, under CarlEgid's permissions | `{"command": "carlegid", "args": ["mcp-serve", "--folder", "~/project"]}` |
| **MCP client** | the tools of MCP servers you configure become tools of the agent | `carlegid mcp add ...` or `mcp_servers:` in the settings |
| **OpenAI / Anthropic API** | `/v1` chat, responses, messages, completions, embeddings, images, audio, video, files, fine-tuning jobs | `ANTHROPIC_BASE_URL=http://127.0.0.1:8780 claude` |
| **Editors and terminals** | VS Code extension, JetBrains plugin, Agent Client Protocol (Zed and others), a headless CLI for CI | `carlegid review --project ~/code/app` |
| **Engines and models** | which model does each task and which engine runs it (Ollama, llama.cpp, vLLM, colibrì, Strata or Automatic); measured proposals, applied only on your click | Settings > Models and engines |
| **Live metrics** | every model call's speed, first-word time, cache and drafting; GPU, memory, power and the engines; Prometheus with vLLM metric names and a Grafana dashboard | More > System > Live metrics, or `carlegid monitor` |
| **Research and schedules** | web search, page reading, research reports with citations; reminders and scheduled tasks | *"Every Monday at 9, give me the headlines of the RSS feeds I follow"* |

<details>
<summary><b>Screenshots of the web interface</b> (taken on a throw-away instance with demo content)</summary>
<br>

<table>
<tr>
<td><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/screens/chat-dark.png"><img alt="A coding chat: the agent writes a test file, runs the tests and answers with the code" src="docs/assets/readme/screens/chat-light.png"></picture><br><sub><b>Chat.</b> A coding turn: the <code>write_file</code> and <code>run_tests</code> steps, then the answer.</sub></td>
<td><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/screens/training-dark.png"><img alt="The Training page with its Model, Dataset, Parameters, Config and Run sections" src="docs/assets/readme/screens/training-light.png"></picture><br><sub><b>Training.</b> Model, dataset, parameters, configuration, run.</sub></td>
</tr>
<tr>
<td><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/screens/arena-dark.png"><img alt="The Model Arena with two answers side by side and their measurements" src="docs/assets/readme/screens/arena-light.png"></picture><br><sub><b>Model Arena.</b> Two models, one prompt, measured side by side.</sub></td>
<td><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/screens/data-dark.png"><img alt="The synthetic data builder with a recipe of six blocks" src="docs/assets/readme/screens/data-light.png"></picture><br><sub><b>Synthetic data.</b> A recipe of blocks, validated and previewed.</sub></td>
</tr>
<tr>
<td><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/screens/hub-dark.png"><img alt="The Model Hub search page" src="docs/assets/readme/screens/hub-light.png"></picture><br><sub><b>Model Hub.</b> Search, fit on this machine, confirmed downloads.</sub></td>
<td><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/screens/media-dark.png"><img alt="The Media studio with its Audio, Translate and Video tabs" src="docs/assets/readme/screens/media-light.png"></picture><br><sub><b>Media studio.</b> Speak, voices, music, transcription, translation, video.</sub></td>
</tr>
<tr>
<td><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/screens/library-dark.png"><img alt="The Library with two custom agents and a saved prompt" src="docs/assets/readme/screens/library-light.png"></picture><br><sub><b>Library.</b> Custom agents, saved prompts, recipes.</sub></td>
<td><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/screens/health-dark.png"><img alt="Settings, Health: the deterministic checks of the installation" src="docs/assets/readme/screens/health-light.png"></picture><br><sub><b>Health.</b> Deterministic checks of the installation, no model used.</sub></td>
</tr>
</table>

</details>

## Quick start

```bash
LINUX/install.sh      # macOS: MAC_OS/"Install CarlEgid.command"; Windows: WINDOWS\"Install CarlEgid.cmd"
LINUX/start_carlegid.sh          # engine (8780) + web interface (8781), opens the browser
LINUX/stop_carlegid.sh           # stops both (refused while a chat runs: --force)
LINUX/support/install_desktop.sh --desktop-icon   # menu entry, start at login, and a desktop icon (browser tab)
```

The installer shows one plan with every download and its size, asks once, then creates the Python environments,
installs Ollama and a chat model that fits your GPU. It never downloads image, video or voice models: Settings >
Health says what is still missing. Run it again to repair or update; `data/` is never touched.

Without the browser:

```bash
~/miniforge3/envs/chatbot_llm/bin/python -m engine.main      # the engine alone
scripts/install/install_cli.sh                               # once: `carlegid` in ~/.local/bin
carlegid ask "how do I list the open ports?"
cat error.log | carlegid ask - "explain this error"
carlegid chat
```

Other install methods (Homebrew, winget, Docker, GPU builds beyond Ollama): [docs/INSTALL.md](docs/INSTALL.md).

## Three ways in, one engine

Every client below talks to the same engine over HTTP, so every client gets the same tools and the same permission
checks. Three claims about this page were checked in the code:

| Claim | Verdict | How far it goes | Evidence |
|---|---|---|---|
| **CarlEgid is a library** | **partly** | `carlegid-sdk` is a Python package (standard library only, Python 3.10+, `pip install ./integrations/python-client`) with typed messages, sessions, permission callbacks, custom tools and structured answers. It is a client: it needs a running engine. The engine itself can be embedded as an ASGI application (`engine.app.main.create_app()`), but it is not published as a package and its internal modules are not a stable API. | `integrations/python-client/`, `engine/app/main.py` |
| **CarlEgid is an MCP server** | **yes**, while the engine runs | `carlegid mcp-serve` speaks MCP over stdio and Streamable HTTP (`127.0.0.1:8789`, off until enabled), protocol revisions 2024-11-05 to 2025-11-25 and 2026-07-28: tools, prompts, resources, elicitation for permission questions, tasks for long jobs. It is a separate process that forwards each call to the engine. | `integrations/cli/carlegid_cli/mcp_serve.py`, `engine/integrations/mcp_server.py`, `tests/clients/test_clients_mcp_*.py` |
| **The web interface is separate and optional** | **yes** | Its server (`interface/serve_interface.py`) imports only the Python standard library and PyYAML, no engine module; the engine imports nothing from `interface/`; `python -m engine.main` runs without it. Some owner tasks are described in the docs as interface clicks (an API key, a model download); each of them is an HTTP route too ([docs/openapi.json](docs/openapi.json)). | `interface/serve_interface.py`, `engine/app/main.py` |

### Used by people and by other AIs

| Who | How | Entry point |
|---|---|---|
| You, in a browser | the web interface (optional) | `http://127.0.0.1:8781` |
| You, in a terminal | `carlegid ask`, `run`, `chat`, `review`, `train`, `doctor` | `integrations/cli/` |
| You, in an editor | VS Code extension, JetBrains plugin, any Agent Client Protocol editor (`carlegid acp`) | `integrations/vscode-carlegid/`, `integrations/jetbrains-carlegid/` |
| Your scripts and notebooks | `carlegid_sdk`, or plain HTTP | `integrations/python-client/`, [docs/openapi.json](docs/openapi.json) |
| Another AI agent (Claude Code, Codex, an MCP client) | calls CarlEgid's tools over MCP; or uses CarlEgid as its model backend through `/v1`; `carlegid start claude` starts it already pointed at the engine | [docs/CLIENTS.md](docs/CLIENTS.md) |
| CI and automations | headless `carlegid run` with an output schema, a GitHub Action in one line (`uses: OWNER/CarlEgid_MCB/integrations/github-action@v1`, with ready workflows to review a pull request or turn an issue into a pull request), signed webhook triggers (`/v1/triggers/{task_id}`) | `integrations/github-action/` |

What an AI client may do is decided by the engine, not by the client: the same tool policies (`auto`, `ask`, `deny`),
path rules, sandbox and deletion guard apply. A permission question reaches the human through the client (an MCP
elicitation, the SDK's callback, a terminal prompt); a client that cannot ask gets a refusal.

Two recorded sessions show this. They ran on a throw-away instance with a scripted test model (so the answers are
canned), on a six-line demo project; the full, unshortened text is in
[docs/assets/readme/transcripts/](docs/assets/readme/transcripts/). In the MCP session each tool call first comes back
as an `elicitation/create` question; the same session without the `elicitation` capability got both calls denied.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/mcp-session-dark.svg">
  <img alt="An MCP stdio session: initialize, tools/list, then search_code and read_file, each approved through an elicitation question" src="docs/assets/readme/mcp-session-light.svg">
</picture>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/cli-sdk-v1-dark.svg">
  <img alt="The carlegid ask command, a short carlegid_sdk script and a /v1/chat/completions call, with their output" src="docs/assets/readme/cli-sdk-v1-light.svg">
</picture>

## Architecture

The **anatomy**: what exists and where. Processes and ports (defaults), the engine's packages, and the stores.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/anatomy-dark.svg">
  <img alt="Anatomy: clients on top, the engine's packages in the middle, model servers, Python environments and stores below" src="docs/assets/readme/anatomy-light.svg">
</picture>

```
interface/  (port 8781, optional)  engine/  (port 8780; 3,876 Python files on 2026-12-11)
 index.html, css/, js/  ──HTTP/SSE──▶  api/          FastAPI routes, response contracts, compat (OpenAI, Anthropic)
                                     app/          the services container, startup, feature profiles
                                     agents/       chat runner, agent loop, delegation, custom agents, recipes, runs
                                     coding/       workspace, analysis, verification, strategies
                                     tools/        the agent's tools: files, code, web, media, git, orchestration
                                     knowledge/    document index and search (RAG)
                                     memory/       working, short-term and long-term memory, skills
                                     assistant/    speech, scheduler, artifacts, vision
                                     llm/          Ollama and llama.cpp clients, router, context, residency
                                     integrations/ MCP, ComfyUI, channels, editors, browser extension
                                     domains/      domain agents, used only on demand
                                     sandbox/, security/, storage/, formats/, maintenance/, core/
```

| Process | Port | Implemented in | Needed? |
|---|---|---|---|
| Engine (FastAPI, one process) | 8780; AppliCE pages on their own origin 8782 | `engine/app/main.py` | yes |
| Web interface (static server) | 8781 | `interface/serve_interface.py` | no |
| `carlegid mcp-serve` | stdio, or 8789 with `--http` | `integrations/cli/carlegid_cli/mcp_serve.py` | only for MCP clients |
| Ollama | 11434 | external program | yes, unless llama-server is used |
| llama-server | a free local port | external program, started by the engine | optional |
| Strata, vLLM, colibrì | their own local ports (Strata 8797) | external programs; Strata and colibrì started by the engine when chosen | optional |
| ComfyUI | 8188 | external program, started when needed | for images, video, music |
| Agent scripts, training workers, voice worker | none (subprocesses) | conda environments `chatbot_agent`, the training Python, `carlegid_voice` | per feature |

Which package imports which is generated from the code: [docs/DEPENDENCY_MAP.md](docs/DEPENDENCY_MAP.md)
(`python scripts/dev/dependency_map.py`; a test fails when it is stale), and the import directions are contracts in
`.importlinter`, checked by `tests/test_structure.py`.

| What | Where | Versioned |
|---|---|---|
| Code, docs, tests | `engine/`, `interface/`, `scripts/`, `integrations/`, `docs/`, `tests/` | yes |
| Default configuration | `config/settings.yaml` (alternative path: `CARLEGID_CONFIG`) | yes |
| Configuration of this computer | `config/settings.local.yaml`, merged over the defaults (template: `config/settings.local.example.yaml`) | no |
| Secrets | environment variables (`*_env_var` settings) or `data/secrets/` | no |
| Runtime data | `data/`: the SQLite database `chat_history.sqlite3` (chats, memories, document index, tasks), chat files, agent workspace, training runs `data/training/`, logs, backups, a readable copy of the memory in `data/memory/` | no |
| Dependencies | `requirements/`: `engine.txt` / `agent.txt` (direct), `*.lock.txt` (exact versions), `*.hashes.txt`, `*.conda.yml`, `optional.txt` | yes |

## Physiology: how a request flows

Five paths through the anatomy above. Each is implemented; the file that does each step is named under it.

<details open>
<summary><b>1. A chat turn</b></summary>

```mermaid
sequenceDiagram
    autonumber
    participant C as Client (interface, CLI, SDK, /v1)
    participant A as api (POST /api/chat)
    participant R as ChatRunner
    participant L as Agent loop
    participant M as llm (router, context)
    participant O as Ollama or llama-server
    participant T as Tools
    participant S as SQLite
    C->>A: message, chat id, model, options
    A->>R: start the turn (a queue of parallel turns)
    R->>S: turn journal row (resumable after a restart)
    loop until the answer is ready
        R->>L: next step
        L->>M: system prompt + memory + documents + history
        M->>O: streamed model call
        O-->>L: text and tool calls
        L->>T: tool calls (path 3)
        T-->>L: results
    end
    L-->>C: server-sent events: text, tool steps, permission requests
    R->>S: messages saved, memory updated in the background
```

`engine/api/routes/` · `engine/agents/chat/runner.py` · `engine/agents/runs/turn_journal.py` ·
`engine/agents/loop/agent_loop.py` · `engine/llm/` · events: [docs/stream_events.schema.json](docs/stream_events.schema.json)
</details>

<details>
<summary><b>2. A coding-agent run</b></summary>

```mermaid
flowchart LR
    P["Request + project folder"] --> A["Initial analysis,<br/>files localised"]
    A --> E["Edits<br/>edit_file, multi_edit"]
    E --> D["Diagnostics<br/>after every edit"]
    D --> T["run_tests<br/>in the sandbox"]
    T -- "red" --> E
    T -- "green" --> V["Independent review<br/>of the diff"]
    V -- "one chance to correct" --> E
    V --> F["Answer + restore point"]
```

`engine/coding/` (analysis, verification) · `engine/tools/files/edit.py` · `engine/tools/code/tests.py` ·
`engine/sandbox/` · `engine/agents/review/` · undo: `engine/tools/code/project.py`
</details>

<details>
<summary><b>3. A tool call</b></summary>

```mermaid
flowchart TD
    C["The model proposes a call"] --> V{"Arguments valid for<br/>the tool's schema?"}
    V -- "no" --> X["Refused with the field named,<br/>the model corrects"]
    V -- "yes" --> G["Toolbox of the chat, path rules,<br/>caution after untrusted content"]
    G --> P{"Policy of the tool"}
    P -- "deny" --> N["Refused"]
    P -- "ask" --> Q["Permission question<br/>to the user or the client"]
    Q -- "deny" --> N
    Q -- "allow" --> R
    P -- "auto" --> R["Run: commands in the sandbox,<br/>deletion and destructive guards inside"]
    R --> O["Output schema check,<br/>secret masking"]
    O --> L["Action log"] --> B["Result to the model"]
```

`engine/agents/loop/argument_check.py` · `engine/agents/loop/tools.py` ·
`engine/security/permissions/permission_manager.py` · `engine/sandbox/` · the tool contract:
[docs/TOOL_MODEL.md](docs/TOOL_MODEL.md)
</details>

<details>
<summary><b>4. An MCP call from another agent</b></summary>

```mermaid
sequenceDiagram
    participant K as MCP client
    participant S as carlegid mcp-serve
    participant E as Engine
    participant U as You
    K->>S: initialize, tools/list
    S->>E: GET /api/mcp-serve/tools
    E-->>S: the offered tools
    K->>S: tools/call {name, arguments}
    S->>E: POST /api/mcp-serve/call
    E->>E: path 3, schema check always strict
    E-->>S: permission request (policy "ask")
    S->>K: elicitation/create
    K->>U: the question
    U-->>K: allow or deny
    K-->>S: the answer
    S->>E: POST /api/permissions/{id}
    E-->>S: result, structured content
    S-->>K: tools/call result
```

`integrations/cli/carlegid_cli/mcp_serve.py` · `engine/api/routes/integrations/mcp_serve.py` ·
`engine/integrations/mcp_server.py`
</details>

<details>
<summary><b>5. A fine-tuning run</b></summary>

```mermaid
flowchart LR
    I["Training page, carlegid train,<br/>finetune_run, /v1/fine_tuning"] --> P["POST /api/training/plan<br/>data and hardware checked"]
    P --> C["Your confirmation"]
    C --> Q["One-GPU queue<br/>gives way to chat turns"]
    Q --> W["Worker process<br/>in the training Python"]
    W --> M["Metrics, checkpoints<br/>data/training/"]
    M --> X["Export: adapter or<br/>merged GGUF into Ollama"]
```

`engine/domains/science/mlresearch/training/` (plan, queue, supervisor) · `scripts/training/lora_worker.py` and
its siblings · routes `/api/training/*`
</details>

## Modularity and scale

What the code implements today, and nothing more:

- **Feature profiles.** `features.profile` is `full`, `minimal` (chat, history, files), `coding` (adds code tools,
  documents, memory) or `custom`; `features.disabled` removes any of the 17 optional features on top (`core` stays). A feature that is off
  registers no routes and no tools. `engine/core/features.py`, `engine/app/features.py`.
- **Off switches.** More than 300 settings are off by default, each listed with its reason and the measurement
  that would switch it on: [docs/OFF_FEATURES.md](docs/OFF_FEATURES.md), generated from the settings and
  `eval/off_status.yaml`. Features are switched off, not deleted, until a measurement decides.
- **Model backends.** Ollama (default), CarlEgid's own llama-server for GGUF files, local OpenAI-compatible servers
  (vLLM, colibrì, Strata) chosen per model, optional OpenAI-compatible endpoints and cloud providers (off), a PyTorch
  worker for safetensors models (`engine/llm/`). The engine selector, its calibration and the drafter rule are in
  `engine/llm/engines/` and `engine/llm/speeds/`.
- **Extensions without engine code.** MCP connectors, declarative REST connectors, OpenAPI imports, Markdown agent
  files, recipes: [docs/EXTENDING.md](docs/EXTENDING.md).
- **Scale.** One engine process serves one computer and its local network; parallel turns are limited
  (`server.max_parallel_turns`) and GPU work is queued. Several engine processes are **not** supported: what that would
  need is a design only, [docs/SCALE_OUT.md](docs/SCALE_OUT.md).

Sizes counted with `git ls-files` on 2026-12-11: 3,876 Python files in `engine/`, 365 JavaScript files in
`interface/js/`, 2,358 Python files in `tests/`; the HTTP contract has 734 `/api` paths and 26 `/v1` paths.

## Manual

Concept, minimal example, reference: the full pages are in [docs/manual/](docs/manual/README.md).

<details>
<summary><b>Install and run</b></summary>

`LINUX/install.sh`, then `LINUX/start_carlegid.sh` (or `carlegid start | stop | open | status` once
`scripts/install/install_cli.sh` has run; `python -m engine.launch ...` on every system). Health: `carlegid doctor` or
Settings > Health. Logs: `data/logs/engine.log`. More: [install and run](docs/manual/install-and-run.md).
</details>

<details>
<summary><b>Use it from Python</b></summary>

```python
import asyncio
from carlegid_sdk import AssistantMessage, CarlEgidOptions, query

async def main():
    async for message in query("Summarise the TODO comments in this project", CarlEgidOptions(cwd="~/project")):
        if isinstance(message, AssistantMessage):
            print(message.text)

asyncio.run(main())
```

Without a permission callback every permission request is denied. More: [library and HTTP API](docs/manual/library-and-api.md).
</details>

<details>
<summary><b>Use it from another agent (MCP)</b></summary>

```json
{ "mcpServers": { "carlegid": { "command": "carlegid", "args": ["mcp-serve", "--folder", "/path/to/project"] } } }
```

By default a read-only set of tools is offered (`read_file`, `search_code`, `git_diff`, `search_documents`...); a
tool that can change something must be named in `integrations.mcp_serve.allow_modifying`. More: [MCP](docs/manual/mcp.md).
</details>

<details>
<summary><b>Use it from an OpenAI or Anthropic client</b></summary>

```bash
curl http://127.0.0.1:8780/v1/chat/completions -H "Content-Type: application/json" \
  -d '{"model": "carlegid", "messages": [{"role": "user", "content": "Hello"}]}'
export ANTHROPIC_BASE_URL=http://127.0.0.1:8780 ANTHROPIC_AUTH_TOKEN=local; claude
```

`model: "carlegid"` is the whole agent; any other name goes to that local model. More: [docs/CLIENTS.md](docs/CLIENTS.md).
</details>

<details>
<summary><b>Use the web interface</b></summary>

Chats, projects (a code folder per chat), the `"/" command menu` (`/help` lists the commands), the Library of custom
agents, More > Training and models, More > Media, Settings. More: [web interface](docs/manual/interface.md).
</details>

<details>
<summary><b>Coding, documents, media, custom agents</b></summary>

What to ask, which tools answer, which models they need: [capabilities](docs/manual/capabilities.md).
</details>

<details>
<summary><b>Training, data, Arena, Hub</b></summary>

`carlegid train ... --plan` first: the plan for your data and hardware, nothing runs. More: [training](docs/manual/training.md).
</details>

<details>
<summary><b>Watch it live</b></summary>

More > System > Live metrics in the browser, or in a terminal:

```bash
carlegid monitor                 # refreshes every 2 s; q or Ctrl-C quits
carlegid monitor --once --json   # one snapshot, for a script
```

For Prometheus and Grafana, set `telemetry.prometheus: true` and follow [docs/monitoring/](docs/monitoring/).
</details>

<details>
<summary><b>Configuration, privacy, updates</b></summary>

`config/settings.yaml` (defaults, commented) and `config/settings.local.yaml` (this computer). What leaves the
computer and the switch of each: [configuration](docs/manual/configuration.md). Updates: Settings > Updates or
`carlegid update`, [docs/UPDATES.md](docs/UPDATES.md).
</details>

## Security model

- **Permissions.** Every tool has a policy, `auto`, `ask` or `deny` (`agent.permissions` in the settings);
  "Always allow in this chat" and per-path rules narrow the questions. Deleting or moving away a user file always
  asks an explicit confirmation that no blanket approval covers (`safety.deletion_guard`).
- **Sandbox.** Code written by the agent runs under bubblewrap (Linux): it reads, but writes only in the project and
  the chat's folder; network off unless a command asks with a reason. Without bubblewrap, a Podman / Docker container
  when its image is present; otherwise the first command of a project asks. With `sandbox.session_container` (off by
  default), a coding session's commands run in one container kept for the session, from the image the project
  declares (`.devcontainer/devcontainer.json` or `.carlegid/sandbox.yaml`): only the project and the chat's folder
  mounted, no network, your own user, stopped when idle; CarlEgid never pulls or builds its image
  ([manual](docs/manual/configuration.md#the-sandbox-one-container-per-coding-session)).
- **Network.** The engine listens on 127.0.0.1. LAN access is off by default; with it, other devices need an account,
  get no access to the computer, and Internet addresses are refused.
- **Content from outside** (web pages, documents, MCP results) is treated as untrusted: after it, sensitive actions
  ask again.
- **Audit.** Every action of the agent is logged (Settings > Action log). Daily backups of `data/`, optionally
  encrypted (AES-256-GCM).

These are defences, not guarantees: see [Disclaimers](#disclaimers).

## Not implemented yet

From [docs/OFF_FEATURES.md](docs/OFF_FEATURES.md), `eval/off_status.yaml` and the project's open work list, in plain
words:

- **Measurements.** Two results are claimed (fine-tuning, documents). The coding comparisons against OpenHands and a
  minimal agent loop have been run on few tasks and establish no difference; many switched-off functions still wait
  for their trial (`scripts/trials/run_all.py`). What is measured is only what [docs/CLAIMS.md](docs/CLAIMS.md) lists.
- **Switched-off functions.** More than 300 settings wait for an A/B test, a live check, a GPU run or a decision before they
  can be switched on.
- **Live checks.** Several built parts are covered by automated tests but not yet tried end to end with real
  services: chat channels (Telegram, Discord, Matrix, Signal), remote MCP servers with OAuth, the browser agent on
  real sites, the container sandbox backend, the JetBrains plugin build, ACP in Zed and JetBrains IDEs, several file
  formats from their own programs.
- **Platforms.** The macOS and Windows installers and launchers have not been verified on a clean machine; there is
  no macOS or Windows sandbox other than a container. AMD cards and APUs, Intel Arc, Apple, DGX Spark, several
  NVIDIA cards and the Linux ARM64 builds are read and planned, but tested only on simulated hardware.
- **Training.** FP8 training and more QLoRA variants are not built; the NVFP4 export and the project's own Triton
  training kernels exist but are not measured; training across GPUs of different vendors is a plan.
- **Scale.** More than one engine process (several replicas, remote agent sessions) is a design, not code.
- **Domain agents.** The built-in domain agents (Argus, the analyst of persuasion and manipulation, among them) are
  used on demand: CarlEgid offers one only when a request needs it and loads its code only then. Their rework is
  still planned.
- **Translations.** The interface languages besides English have not all been reviewed by native readers; more
  languages are planned.

## Third-party software and licenses

CarlEgid's own code is MIT. It contains a few vendored files (JavaScript libraries, fonts, icons, public-domain
images) under their own permissive licenses, and it uses, without containing them, Python packages, external
programs and model weights under their own licenses. The full list, with versions and the license of each:
[docs/THIRD_PARTY_NOTICES.md](docs/THIRD_PARTY_NOTICES.md). In short:

| Part | Examples | Licenses |
|---|---|---|
| Vendored in this repository | Chart.js, highlight.js, marked, DOMPurify, KaTeX and its fonts, Lucide icons, React, Babel, Mermaid, D3, Recharts, lodash, Papa Parse, SheetJS CE, math.js, NASA Earth images | MIT, BSD-3-Clause, ISC, Apache-2.0, OFL-1.1, public domain |
| Python packages (installed by you) | FastAPI, Starlette, uvicorn, pydantic, httpx, numpy, Pillow, mcp, jsonschema, pypdf, python-docx, `faster-whisper`, PyAV, Vosk, caldav, pandas, SciPy, matplotlib, rembg, RapidOCR, py7zr, pysam, torch, transformers | mostly MIT, BSD, Apache-2.0; **GPL-3.0**: piper-tts (with espeak-ng); **AGPL-3.0**: pyreadr, icalendar-searcher (via caldav); **LGPL**: py7zr, FFmpeg inside the PyAV / OpenCV wheels; **MPL-2.0**: certifi, pywebpush |
| External programs (installed by you) | Ollama, llama.cpp, Strata (optional), ComfyUI, bubblewrap, ripgrep, git, pandoc, FFmpeg, LibreOffice, Blender | MIT, GPL-3.0 (ComfyUI), LGPL, GPL and others |
| Models (downloaded by you) | Qwen3 / Qwen3.5, bge-m3, Z-Image Turbo, Wan 2.2, ACE-Step, Whisper, Piper voices, Kokoro, Chatterbox | Apache-2.0, MIT, CC0 and per-voice terms; optional ones (Gemma, Llama, SDXL, some FLUX variants) carry use restrictions |

The copyleft packages are imported, not copied: they do not change the license of CarlEgid's files. Whoever
**redistributes a bundle** that contains them (a Docker image, an installer with the environments inside) takes on
their duties: [docs/THIRD_PARTY_NOTICES.md](docs/THIRD_PARTY_NOTICES.md), section 5.

## License

The code of this repository, except the third-party files listed above, is released under the [MIT License](LICENSE),
Copyright (c) 2026 Massimiliano Caretti.

## Responsible use

In short, and not legal advice:

- **As is.** CarlEgid is free software, distributed as is under the MIT License. Whoever runs a copy is responsible for
  how it is used.
- **Other people on your copy.** If you let other people use your copy (accounts, invites, the LAN, chat channels), you
  are the data controller of their data under the GDPR: give them a privacy notice, handle their requests about their
  data, decide how long you keep it, and follow the age rule (in Italy, law 132/2025: under 14 only with a parent's
  consent).
- **Real people.** Cloning a voice, enrolling a voiceprint or animating a photo of someone real needs their
  consent. Spreading deepfakes is a crime in Italy (art. 612-quater of the criminal code).
- **Model licenses.** Each model's license is accepted by whoever downloads it; the Model Hub shows it before the
  download.
- **AI-generated mark.** Generated images, video, music and speech carry a machine-readable "AI-generated" mark by
  default; whoever turns it off and shares the files must label them. Other programs can strip the mark, and some
  layouts stay unmarked.
- **Models you make.** Whoever trains, fine-tunes or publishes a model with CarlEgid is its provider, with the
  duties of the base model's license, of the data's licenses and of the AI Act.
- **Agents and costs.** Agents act on your computer and accounts with the permissions you approve; cloud models and
  online services may bill you. Keep the confirmations on and set spending limits with those services.

## Disclaimers

The full legal notices are in [DISCLAIMER.md](docs/legal/DISCLAIMER.md), the acceptable use policy in
[ACCEPTABLE_USE.md](docs/legal/ACCEPTABLE_USE.md), how to report a vulnerability in [SECURITY.md](docs/SECURITY.md).

**No warranty.** CarlEgid is experimental software, provided "as is", without warranty of any kind, as the MIT License
states. It may contain errors, lose data or behave unexpectedly. Keep backups of anything that matters, and try it
first on data you can afford to lose.

**AI output can be wrong.** Answers, code, summaries, citations, transcriptions, translations and generated media are
produced by statistical models and can be incorrect, incomplete, outdated or invented, while sounding certain.
Check them before you rely on them. Nothing CarlEgid produces is medical, legal, financial, tax, engineering, safety
or other professional advice; ask a qualified professional for those.

**You are responsible for how you use it.** That includes what you ask it to do, the actions you approve, the files
and accounts you connect, the content you generate and publish, and compliance with the laws and regulations that
apply to you (privacy and data protection, copyright, consumer protection, workplace and sector rules, export
controls, and rules on AI-generated content, including disclosure where it is required).

**Models are not distributed with CarlEgid.** You download each model yourself, and each comes with its own license
and acceptable-use terms, which you must read and accept; some forbid commercial use or certain uses. The names of
models in this repository are not a license to use them.

**Voices, images and video.** Clone a voice only from your own recordings or with the explicit consent of the
speaker; CarlEgid asks you to declare that consent. Do not generate or edit images, video or audio that depict or
imitate a real individual without consent, that deceive (impersonation, fake evidence, fraud), that harass or
sexualise anyone, or that infringe copyright, trademarks or rights of likeness. Label synthetic media where the law
or the context requires it.

**Code execution.** The agent writes and runs code and shell commands on your computer. The sandbox, permission
questions, path rules and deletion guard reduce the risk but do not remove it: a sandbox can have weaknesses, an
approved command can do damage, and a malicious document, web page or MCP server can try to steer the agent (prompt
injection). Read what you approve, keep the defaults that ask, do not run CarlEgid with administrator rights, and do
not expose its ports to the Internet.

**Privacy.** CarlEgid keeps its data on your computer, in `data/`, which is not encrypted by default (backups can be).
Some functions send data out, each only when used or configured: web search and page fetches, the public-IP location
lookup at start (switch: `location.lookup`), weather and science databases, Hugging Face searches and downloads, the
update check, e-mail, calendars, chat channels, push notifications, connectors and any cloud model you enable (then
your conversation goes to that provider). The full list and the switches: [configuration](docs/manual/configuration.md).
When other people use your installation over the network, you are responsible for informing them and for handling
their data lawfully.

**Third-party services.** Searches go to third-party search engines and other services under their terms of service;
some may restrict automated use. Respect them.

**Trademarks.** Names of products and companies (Ollama, ComfyUI, Hugging Face, Qwen, Llama, Gemma, FLUX, Whisper,
Claude, Anthropic, OpenAI, Codex, GitHub, Visual Studio Code, JetBrains, Docker, NVIDIA and others) are trademarks of
their owners, used only to say what CarlEgid works with. CarlEgid is not affiliated with, sponsored or endorsed by any
of them.

**Availability.** This repository's existence does not grant access, support or any service commitment;
features may change or be removed between versions.

<div align="center"><sub>CarlEgid · MIT License · <a href="CHANGELOG.md">Changelog</a> · <a href="docs/manual/README.md">Manual</a> · <a href="docs/THIRD_PARTY_NOTICES.md">Third-party notices</a> · <a href="docs/legal/DISCLAIMER.md">Legal notices</a> · <a href="docs/legal/ACCEPTABLE_USE.md">Acceptable use</a> · <a href="docs/SECURITY.md">Security</a></sub></div>
