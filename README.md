# CarlEgid — local agentic assistant

CarlEgid is a personal assistant that runs entirely on your computer. It uses local models (Ollama for language,
ComfyUI for images and video) and really acts: it searches the web, writes and runs code, creates documents, generates
images/video/audio, works on the desktop and handles email, asking for permission before sensitive actions.

This page says what CarlEgid does, never how well: every statement about quality or speed is a line of
[docs/CLAIMS.md](docs/CLAIMS.md) with its recorded result (none yet: the launch plan's measurements have not run).
Inner states that a module computes are described in functional terms only (docs/CLAIMS.md, "Words for inner states").

## Quick start

```bash
scripts/launch/start_carlegid.sh          # starts engine + interface and opens the browser on http://127.0.0.1:8781
scripts/launch/stop_carlegid.sh           # stops everything (refused while a chat runs: --force)
scripts/launch/stop_chats.sh              # stops every chat turn running now (every user's); CarlEgid keeps running
carlegid start | stop | open | status     # the same from anywhere, once scripts/install/install_cli.sh has run
```

On every system the same commands exist in Python: `python -m engine.launch start | stop | open | status`.
Windows: `scripts\launch\windows\start_carlegid.cmd`, `stop_carlegid.cmd`, `open_carlegid.cmd` (double-click), and
`scripts\install\windows\install_shortcuts.ps1` for a Start menu entry; Git for Windows (Git Bash) is recommended, without it
the commands run in PowerShell and each one asks for confirmation. macOS: `scripts/launch/macos/CarlEgid.command`
(double-click) or `scripts/install/install_desktop.sh`.

## Install

**One step:** Windows: double-click `Install CarlEgid.cmd`. macOS: double-click `Install CarlEgid.command`. Linux:
`./install.sh`. One plan with every download and its size, one question, then everything (Python environments, Ollama,
a model that fits your GPU, the icon), and CarlEgid opens. Run it again to repair or update; your data are never touched.

Every other way (script, Homebrew, winget, Docker, and the GPU builds beyond Ollama): [docs/INSTALL.md](docs/INSTALL.md).

```bash
scripts/install/install_engine.sh --dry-run        # the plan: what would be created and installed
scripts/install/install_engine.sh                  # Linux / macOS; Windows: scripts\install\install_engine.ps1 [-DryRun]
```

It needs conda (Miniforge) and does three things, nothing else: (1) creates the conda environments of
`requirements/engine.conda.yml` (engine, `chatbot_llm`: Python 3.12, ripgrep) and `requirements/agent.conda.yml`
(the agent's scripts, `chatbot_agent`: Python 3.12, pandoc) when they are missing; (2) installs the exact versions
of `requirements/engine.lock.txt` and `agent.lock.txt` into them (`--hashes`: the hash-locked copies `*.hashes.txt`
with `--require-hashes`; `--dev`: also `requirements/dev.lock.txt`, ruff and import-linter); (3) lists the optional
system programs found and missing (Ollama, ripgrep, bubblewrap, git, Node, pandoc, ffmpeg, FluidSynth, DjVuLibre,
Graphviz, LilyPond, readpst, Blender), which CarlEgid never installs. No model, voice or browser is downloaded: pull
the Ollama models you want (`agent` / `ollama` sections of `config/settings.yaml`), and the doctor (Settings > Health)
says what is still missing. The direct dependencies are `requirements/engine.txt` / `agent.txt`; a test
(`tests/tooling/test_declared_dependencies.py`) fails when the engine imports a package declared nowhere. Optional
components (custom voices, the steering worker, ComfyUI) have their own environments: `requirements/optional.txt`.

Requirements already set up on this machine:

| Component | Where |
|---|---|
| Engine environment | `~/miniforge3/envs/chatbot_llm` |
| Environment of the agent's scripts | `~/miniforge3/envs/chatbot_agent` (pandoc, rembg, reportlab, python-pptx, scipy, anndata, pysam, ...) |
| Ollama (LLM) | system service, port 11434 |
| ComfyUI (images/video) | `~/ComfyUI`, environment `~/miniforge3/envs/comfyui`, started automatically when needed |
| Models | `~/00_MODELLI_LLM` (Z-Image Turbo, Wan 2.2 TI2V 5B, importable Qwen3-8B GGUF) |
| Italian voices | `~/piper-voices/it` |
| Custom voices | environment `~/miniforge3/envs/carlegid_voice`: `pip install chatterbox-tts "setuptools<81"` (Chatterbox's audio watermark requires `pkg_resources`) |
| Music | ACE-Step in `~/00_MODELLI_LLM/ACE-Step/all_in_one` (linked to ComfyUI by `extra_model_paths.yaml`) |

## Architecture

Interface and engine are separate applications that communicate only over HTTP.

```
interface/  (port 8781)             engine/  (port 8780; ~3,160 Python files, measured 2026-11-07)
 index.html, css/, js/   ──HTTP/SSE──▶  api/          FastAPI routes and response contracts (+ OpenAI-compatible /v1)
                                       app/          the container (EngineServices), startup, feature profiles
                                       agents/       chat runner and turn phases, agentic loop, delegation, modes,
                                                     prompts, review, runs (journal, resume), workflows
                                       assistant/    the language checks, speech, scheduler, style, vision
                                       coding/       workspace, blueprints, analysis, assist, verification
                                       domains/      the domain agents (science, humanities, engineering, everyday...)
                                       tools/        the tools of the agent (files, code, web, media, desktop...)
                                       llm/          Ollama client, router, context, residency (VRAM/RAM)
                                       memory/, knowledge/   long-term memory; documents and their index
                                       integrations/ MCP, browser, channels (Slack, Teams...), ComfyUI, editors
                                       security/     permissions, auth, network access policy
                                       sandbox/, formats/, storage/ (SQLite), maintenance/ (doctor, checkup), core/
```

Which subsystem imports which, part by part: [docs/DEPENDENCY_MAP.md](docs/DEPENDENCY_MAP.md), generated from the code
(`python scripts/dev/dependency_map.py`; a test fails when it is stale).

Project folder: `~/PYTHON CODE/CarlEgid_MCB`, a local Git repository.

| What | Where | Versioned |
|---|---|---|
| Code, docs, tests | `engine/`, `interface/`, `scripts/`, `integrations/`, `docs/`, `tests/` | yes |
| Default configuration | `config/settings.yaml` (alternative path: `CARLEGID_CONFIG`) | yes |
| Configuration of this computer | `config/settings.local.yaml`, merged over the defaults (template: `config/settings.local.example.yaml`; other path: `CARLEGID_LOCAL_CONFIG`) | no |
| Secrets | environment variables (`*_env_var` settings) or `data/secrets/` | no |
| Runtime data | `data/`: database, chat files, agent workspace, logs, backups, readable copy of the memory in `data/memory/` | no |
| Dependencies | `requirements/`: `engine.txt` / `agent.txt` (direct), `dev.txt` (ruff, import-linter), `*.lock.txt` (exact versions that work), `*.hashes.txt`, `*.conda.yml`, `optional.txt`; installed by `scripts/install/install_engine.sh` | yes |

## Main functions

- **ChatGPT-style chat**: history grouped by date, search, rename/pin/archive/delete, automatic title,
  editing and regeneration of messages, one URL per chat (`#/c/<id>`).
- **Switching model without losing the context**: the history is independent of the model and is adapted
  (images described in words for models without vision, tools in text form for models without tools).
- **Agent**: plan in the working memory, execution with tools, verification, protection against error loops and
  truncated answers. Specialists `coder`, `researcher`, `documents`, `media`, `computer`, `email`, also
  **in parallel** (`delegate_parallel`).
- **Responsiveness**: you can write while CarlEgid is working; the message is taken in at the first safe point
  (also by the specialists at work), not at the end of the task.
- **Right-hand panel**: code (canvas with Copy/Edit/Download) and previews: YouTube/Vimeo videos, web pages
  (embedded or screenshotted), result cards (e.g. listings with price and photo), galleries, files.
- **Voice**: dictation from the microphone, continuous voice conversation with silence detection, answers read aloud.
- **Permissions**: every tool is `auto` or `ask` (settings.yaml); "Always allow in this chat"; "Approve all"
  switch; "Computer" switch to exclude code/shell/desktop/email.
- **Time and space orientation**: date/time/time zone described in words, time markers on the messages, pauses
  in the conversation, age of the memories; position estimated by consensus among several sources (`locate_me` tool).

## Intelligence

- **Model router** ("Auto" model, the default): conversation and simple questions go to `qwen3.5:4b`
  (the small one, sees images); multi-step tasks (code, documents, research, files) go to `qwen3-coder:30b`
  (MoE, chosen for tool use). Configurable in the `router` section.
- **Plan -> execute -> verify**: in complex tasks the agent writes a plan in the working memory and an
  automatic reviewer checks files and results before delivery (with one chance to correct).
- **Learned skills**: the scripts that complete a task become reusable (`data/skills/`).
- **Learning from feedback**: every day the 👍/👎 become rules in the permanent instructions (automatic block).
- **Adaptive vision**: `qwen3-vl:8b` when the free VRAM is enough, otherwise `qwen3.5:4b`.

## Capabilities

| Area | Tools |
|---|---|
| User's documents | indexing of folders (code, PDF, Word, OpenDocument, slides with their notes, Excel, EPUB, email, RTF, notebooks...) with semantic `bge-m3` + text search, tables kept as Markdown with their header in every chunk, citations of file and position, per-file import report, identical files embedded once, search filters (date, type, name, author) and the surrounding chunks when the output allows; every document answer carries an **evidence card** (queries, excerpts with their ranks, reranker, document check with the unbacked sentences marked, versions of the same document) and **clickable citations** that open the file at its page; a per-chat **"Documents only"** switch enforces answers from the documents; collections have a description, standing instructions, a preferred model and can be shared with other users of the computer; each folder has its own sync switch and refresh interval; the **mailbox** of the email settings can be a source too (chosen IMAP folders, read-only mirror, nothing marked as read) |
| Time | reminders and scheduled tasks (once, every day/week, every N minutes), run even when you are not in the chat, with notifications |
| Research | `deep_research`: plan, parallel searches, reading of the sources, report with citations (Markdown + Word) |
| Data | `python_session`: persistent Python session per chat (variables and charts), in addition to single scripts |
| Images | generation, guided editing or editing of an area, variants, 4x upscaling (Real-ESRGAN) |
| Audio | standard Piper voice, custom voices from a sample (Chatterbox, with consent), music with lyrics (ACE-Step) |
| Text from images | `ocr_document`: `accurate` mode (vision model) or `fast` mode (RapidOCR), scanned PDFs too |
| Code | Git (status, diffs, history; commit/branches/clone with permission) |
| Organisation | local calendar (+ optional CalDAV, .ics export) and contacts address book |
| Extensions | MCP client: the servers configured in `mcp_servers` add their tools |

## Accounts (optional)

Without an account CarlEgid works as a **guest**. From the sidebar ("Sign in or create an account") you create a
user with a name and a password: whoever signs in has **their own chats, their own long-term memory and their own
permanent instructions**, and CarlEgid knows who it is talking to. Passwords are stored with scrypt; sessions
are random tokens (only their hash is in the database). Every route checks that chats, files and memories belong
to the current user.

## Multi-user on the local network

Several people can use CarlEgid **at the same time** from a phone, a tablet or other PCs on the same network.
It is enabled in `config/settings.yaml` with `server.lan_access: true`; then restart CarlEgid, which shows
the address to open on the other devices (e.g. `https://192.168.1.10:8781`). The same address appears in
Settings → Users and network.

| Who | What they can do |
|---|---|
| **Owner**: whoever uses this computer, or an "Administrator" account | everything: access to the computer (code, shell, desktop, email), any file, settings, backups, models, user management |
| **User**: an account connected from another device | their own chats, memory, projects, calendar, tasks and voices; web, images, video, music and documents. The agent uses only the files of its chats and opens only public websites; no access to the computer |

- From the network an account is always required (no guest). The first account created from this computer is the administrator.
  Accounts are created from the network (`remote_registration`) or by the owner in Settings.
- Requests from the Internet are refused: CarlEgid listens only on IPv4 and accepts only private addresses.
- **HTTPS** (`server.https`): self-signed certificate in `data/tls/` (browsers grant the microphone only to
  secure pages). The first time the browser asks you to accept it, for the engine too: the interface explains how.
- **Queue**: at most `max_parallel_turns` answers at the same time (the others wait, with a message) and
  `max_turns_per_user` for each network user. Image/video/music generations use the GPU **one at a
  time**: they wait for the answers in progress to finish and, during the generation, the chats wait.
- Repeated wrong sign-in attempts from the same address are blocked for a few minutes.
- The OpenAI-compatible API (`/v1`) from the network requires `integrations.openai_api.api_key`.

## Interface functions

Projects with their own instructions and documents, temporary chats, answer versions (‹ 1/2 ›), search in the
chat (Ctrl+F), context indicator, Activity panel with notifications, wake word "CarlEgid" (Vosk,
local) that also interrupts the reading. History grouped by date, rename/pin/archive/delete; **Chat archive** (button next to New chat, Ctrl+K / Cmd+K): an index of every chat by creation date with one search box for names, topics, words and dates said naturally ("ieri", "last week", "a marzo"), filters, a preview with summary and matching passages that open the chat at the right message, and "New chat with a name..."; **export** (the chat's menu > Export..., or `/export`) to Markdown, JSON (complete),
HTML (one self-contained page that opens offline: styles inline, images and files embedded up to 8 MB each and 48 MB
in all and listed beyond, code highlighted, the "First.Last:" speaker labels, a Content-Security-Policy that loads
nothing), JSONL (one message per line with role, speaker, time, content and attachments as metadata; the training
importer reads it as one example per chat), PDF (that page printed offline by Chrome / Chromium or wkhtmltopdf, else
LibreOffice, else typeset with pandoc + LuaLaTeX; with none of them the export says what is missing) or the typeset
PDF; the earlier versions of the answers only when "Include the earlier versions" is ticked; a temporary chat is only
a browser download, never stored (its PDF is printed inside its own TEMPORARY_CHAT folder); editing (↑ in an empty box) and regeneration; **Retry** and **Continue**; 👍/👎 on the answers (a 👎 with a
comment becomes a memory of type *feedback*); **LaTeX** formulas (KaTeX); code canvas with **live preview
of HTML/SVG** in a sandbox; "back to bottom" button; end-of-work notification; resuming a turn in progress
after the page is reloaded. Shortcuts: Ctrl+Shift+O new chat, Esc stop, Ctrl+Shift+C copy the last
answer, `/` write, Ctrl+P / Cmd+P the **command palette** (also More > Command palette): a few letters find a chat, a
page, a section of Settings, a "/" command or a model, the recent choices first (the browser's print stays in its menu
and in the palette, "Print this page"; every shortcut can be changed in Settings > Interface). **Pinned chats** keep
the order you give them (drag one, Alt+↑ / Alt+↓, or "Move up / down" in its menu; dropping another chat among them
pins it there), saved on the engine for every device. **"/" command menu** in the message box (like Claude Code): `/new [name]`, `/plan`, `/hints`,
`/effort`, `/model`, `/profile`, `/collection`, `/template`, `/documents`, `/memory`, `/todo`, `/archive`, `/search`,
`/settings`, `/share`, `/voice`, `/stop`, `/retry`, `/continue`, `/edit`, `/copy`, `/changes` (accept or reject every change of the last turn, with a comment for CarlEgid), `/help`; the text after "/" filters
the list, arrows move, Enter or Tab choose, Esc closes it (a path such as `/home/...` is never taken for a command).
Also `/rename [name]` (alone: the current name to edit), `/fork [name]` (a new chat continuing from the last answer,
same folder and settings; every answer also has a "Continue in a new chat from here" button; the original chat is
never changed; a bin under every message deletes, after a confirmation, that message alone, or an answer with its
steps and earlier versions, never what follows), `/resume`, `/rewind` (undo the files and/or restart the conversation from one of your messages),
`/export`, `/context` (the last request to the model broken down: system prompt, tool definitions, memories,
documents, context of the turn, conversation; computed by the engine from what it actually sent), `/status`,
`/stats`, and for the owner `/review` (the uncommitted changes reviewed, as "Review my diff" in VS Code),
`/doctor`, `/permissions`, `/hooks`; the same commands exist in the VS Code chat panel. In a chat with a project
folder, `@file:path` / `@folder:path` anywhere in the message (completion while typing) attach that file or the
folder's file list (read by the engine inside the folder only; hidden / secret files and denied paths excluded).
**Library** (`/library`): custom agents, saved prompts and recipes.
- **Custom agents**: the custom assistants of Settings and the Markdown agent files of `.agents/agents/`,
  `.claude/agents/`, `.goose/agents/` (open project and home folder; frontmatter `name`, `description`, `model`,
  `tools`, optional `verification`). Write `@name ...` at the start of a message (the "@" menu lists them; in VS Code
  `@agent:name`). An agent's `tools` can only narrow the tools of the turn and its `verification` can only raise the
  level; its text is project data in a labelled section and never changes permissions or confirmations. Assistants
  export as agent files and agent files import as assistants (owner). `agent.custom_agents_delegate: true` also offers
  them to `delegate_task` (off by default: it changes every prompt). Network users see only the assistants. The
  same "@" menu then lists CarlEgid's domain agents this user may use (disabled ones and owner-only ones not opened
  to a network user are left out): `@physics ...` offers the turn to that agent alone.
- **Saved prompts** (personal): text with `{{variable}}` / `{{variable|default}}`, a form fills them, `/name` opens it;
  every change is a version and earlier versions can be restored.
- **Recipes** (YAML, goose-compatible subset): parameters with types, extensions mapped only to tools you already
  have, `retry.checks` run in the sandbox after the work (more turns while they fail). Run from the Library, with
  `carlegid run --recipe file.yaml --params k=v`, or scheduled (owner). Unknown and unsupported keys are reported.
- **Project review checks**: `.agents/checks/*.md` (goose review format: `tools`, `turn-limit`, `severity-default`)
  are extra criteria of the independent reviewer of coding turns; they only restrict its tools and steps.

## Languages

The code base is in English. The interface is available in English, Italian, French, Spanish, German, Portuguese,
Russian, Chinese and Japanese (Settings -> Language). By default the language is detected from the keyboard layout
and falls back to English. Translations live in `interface/i18n/<code>.json`; `scripts/i18n/extract_i18n.py` lists the
strings to translate.

## Security

- The code written by the agent runs in a **sandbox** (bubblewrap): it can read but write only in the
  working folder of the chat (`agent.sandbox`). Network off by default for tests, scripts, commands, the persistent
  terminal and its background processes (a command that needs it asks, with the reason); resource limits include the
  largest file a run may write; approved host calls (git remotes, system packages) keep only the secret variables
  their reason needs; without bubblewrap the code runs in a Podman/Docker container when one is installed and its image
  is already on the computer (`agent.sandbox_container`, never pulled by CarlEgid), otherwise the first command of
  each project asks a confirmation with the install hint. Optional container profile (off by default):
  `agent.sandbox_backend: container` (always a Podman / Docker container) or `auto` (bubblewrap when it works, else a
  container); its image (~43 MB) is downloaded only when you click "Download the sandbox image" in Settings >
  Permissions, and until then the agent's commands are refused rather than run unisolated.
- Automatic daily backup (`data/backups/`, last 14) and restore from the Settings.
  Optional encryption (`backup.encrypt`): AES-256-GCM archives, passphrase from an environment variable or a file
  kept outside `data/`, so a copy of `data/` alone cannot be read.
- Log of all the agent's actions (Settings -> Action log).

- Remote images in the answers are loaded only with a click; only http/https links are allowed.
- HTML/SVG files served in a sandbox (`Content-Security-Policy: sandbox`) and shown in isolated iframes.
- Reading sensitive files (hidden folders, `.env`, keys, passwords) always requires permission.
- LaTeX compiled without Lua/`\openout`/shell-escape; no shell command built with file names.
- Chat identifiers validated: no access to paths outside `data/`.

## Memory

| Type | What it contains | Where |
|---|---|---|
| Working | plan and state of the task in progress (`update_working_memory` tool) | per chat, in the DB |
| Short term | full recent messages + progressive summary of the old part (with `personality.situation_model`, off by default: also the key facts, promises and open questions of the old part kept by rules in the user's own words, which a lossy summary may drop) | per chat, in the DB |
| Long term | lasting facts typed as in Claude: `user`, `feedback`, `project`, `reference`; index always in context, semantic (nomic-embed-text) + text search, deduplication, automatic consolidation in the background | DB + `data/memory/*.md` |
| Permanent instructions | rules that always apply (like CLAUDE.md) | `data/memory/INSTRUCTIONS.md` |

Everything can be viewed and edited from the **Memory** panel of the interface.

### Skills editor

The **Learned skills** tab of the Memory panel edits a skill's name, description, trigger and body
(`engine/memory/skill_editor/`, routes under `/api/skill-editor`):

- **Two kinds, one editor.** A learned skill lives in CarlEgid's store and is per user: a network user edits only his
  own. A SKILL.md folder of the open project or of the home folder is the owner's only and is edited **in place**,
  only after he confirms it; only the edited frontmatter keys (`name`, `description`, `when_to_use`) and the body
  change, every other key and comment stays. A save is refused when the file changed on disk since it was opened. A
  plugin's skill is read-only.
- **What the model sees.** While you type, the engine renders the draft with the turn's own prompt functions: the list
  line, the inlined body when it is the matching skill (a skill folder's labelled as untrusted data, `SKILL_GUARD`, whatever is
  edited), its tokens, and the checks. A skill folder is checked by the discovery's own parser, so an edit it would
  refuse (no description, too big, an instruction injection) is refused here too.
- **Trigger.** Words of the requests that should select the skill (`skills.when_to_use`, or `when_to_use` in the
  frontmatter): matched with the name and description, never shown to the model. Without one the matched text is
  the one of before.
- **Never lose an edit.** Every save and every restore first keeps the state it replaces (`skill_versions`); Versions
  shows them and puts one back.
- **Test.** A sample request runs the turn's own skill search (the embedding model only, no chat model, use counts
  untouched) and says whether the saved skill is selected, its place and similarity, and whether its body would be
  inlined. A turn looks skills up only in complex tasks.

## GPU and memory

Ollama automatically splits each model between VRAM and RAM (the layers that do not fit in the GPU run on the CPU).
CarlEgid's planner chooses the context window from data: the KV cache size per token of the model
(architecture from Ollama, KV cache type) and the free VRAM give the largest context that does not push
extra layers to the CPU, capped by the model maximum and by a quality cap per model size
(`ollama.context_caps`: up to 4B -> 32k, up to 14B -> 64k, larger -> 128k); without a GPU it is limited by
the RAM and the measured prefill speed (`ollama.cpu_max_reread_s`). Every load is then measured (`/api/ps`):
the real memory cost of the context is learned per model (`data/context_calibration.json`) and used by the
next decisions; a model left partly on the CPU although a smaller context fits whole gets that context once,
right after the warm-up or at the start of the next turn (never within a turn). The model menu shows the
context in use, why, and whether its cost is measured or estimated; a manual choice there wins (with a
warning when it does not fit on the GPU). The context is decided once per load (no reloads), and the planner
shows the GPU/CPU split of each model in the sidebar. Optional YaRN (`agent.yarn: auto`, off by default):
Qwen models whose native context is too small for what a request needs are extended (factor up to 4)
through llama-server when the memory allows it. Before generating images or
video the LLMs are unloaded from the GPU; afterwards, ComfyUI frees it. To force the layers onto the GPU: `ollama.gpu_layers`.

## Directional steering (optional, off by default)

For **style and behaviour** control (verbosity, tone, formality) CarlEgid can run a Hugging Face model
(safetensors folder) with activation editing, using the same linear rule as ds4's directional steering:
`y = y - scale * d * dot(d, y)` on the MLP output (`ffn`, default scale 1 when a direction file is set)
and/or the attention output (`attn`, default 0) of every decoder layer. Positive scale removes the
direction, negative amplifies it; start between -1 and 2 (strong values collapse into repetition).
Steering is meant for style; removing refusals or other safety behaviour is **not** a supported use.

- Ollama stays the engine: nothing changes unless a chat selects a model registered in
  **Settings > Steering** (or `steering.models`). Steered models show a *steered* badge in the model
  selector and a **Steer** slider in the top bar, which changes the scale from the next token.
- The model runs in a separate worker process (`engine/llm/activation_steering/worker.py`) with the Python of an
  environment that has torch + transformers (`steering.python`, auto-detected among the conda envs).
  It starts on first use, stops when idle and before ComfyUI generations, and refuses with a clear
  message when the model does not fit in the free VRAM (use 8/4-bit, which needs bitsandbytes, or the CPU).
- Direction files hold one vector per layer (`layers x hidden`): ds4-compatible flat little-endian float32
  (`.f32`), `.npy` or `.safetensors` (tensor `directions`, or the only 2-D one; F32/F16/BF16/F64); a file built
  for another model is rejected. Optional per model: the layers to steer (e.g. `8-20,24`, 0-based) and a linear
  ramp of the scale over the first N generated tokens. Hooks are registered only while a scale is non-zero.
- Settings > Steering > Research lab builds a direction from target/contrast prompts and compares scales side
  by side (prompt x scale table) without the command line. From the command line:

```bash
python -m engine.llm.activation_steering.cli build --model ~/models/Qwen3-4B \
  --target engine/llm/activation_steering/examples/verbosity_succinct.txt \
  --contrast engine/llm/activation_steering/examples/verbosity_verbose.txt --out data/steering/verbosity.f32
python -m engine.llm.activation_steering.cli sweep --model ~/models/Qwen3-4B --direction data/steering/verbosity.f32 \
  --prompts engine/llm/activation_steering/examples/verbosity_eval.txt --scales=-1,-0.5,0,0.5,1,2
```

The verbosity direction is `succinct - verbose`: negative scales give shorter answers, positive longer ones.

## Tools and MCP

Every tool (built-in, a domain agent's, a connector's) is described in the same shape as an MCP tool: name,
description, input schema, optional output schema and annotations. The details for developers are in
`docs/TOOL_MODEL.md`; what changed in October 2026 is in `docs/MIGRATION_REPORT_TOOL_MODEL.md`. How to add a tool, a
domain agent, a connector (MCP or native) or a chat channel, each with a runnable example: `docs/EXTENDING.md`.

**Checks on every call** (`agent` section of settings.yaml):

| Setting | Default | What it does |
|---|---|---|
| `tool_argument_validation` | `strict` | a call whose arguments do not match the tool's schema is refused with a message naming the field, and the model corrects it. Small slips are fixed first ("12" for 12, "Beam" for "beam", an optional value sent as null). `report`: problems are only logged and the tool decides |
| `tool_output_validation` | `warn` | a tool's structured result that does not match its declared shape is dropped (the text answer stays); `strict` makes it an error; `off` skips the check |
| `checked_outside_calls` | `true` | calls that do not come from the chat (scheduled goal checks, image edits and canvas exports from the interface, arena test runs) get the same argument check, your path rules and a line in the action log; `false` runs them directly as before |

**Annotations** (read-only, destructive, idempotent, open-world) are hints for other programs. CarlEgid never trusts
them to allow anything: permissions, path rules and the deletion guard decide. A tool states only the hints that are
true for it; nothing is guessed (before October 2026 every tool that could change something was announced as
destructive).

**MCP connectors** (`mcp_servers`, options in `integrations.mcp_bridge`): a server's tools become CarlEgid tools,
each marked "[From MCP server ...]", and always count as tools that can change files.

| Setting | Default | What it does |
|---|---|---|
| `destructive_hint_confirms` | `false` | `true`: a remote tool whose server calls it destructive also asks the explicit delete confirmation at every call. Off by default because many servers mark harmless actions (a browser's click, navigate...) as destructive; CarlEgid's own check of the tool's name, description and arguments still applies |
| `discover_probe` | `true` | each connection first tries the newest protocol (2026-07-28), then the classic handshake, so servers of both kinds connect. An old server that never answers the probe makes each start wait about 10 s; `false` skips the probe (a server that speaks only 2026-07-28 then cannot connect) |
| `http_check_s` | `30` | a server reached over HTTP is asked every this many seconds whether it still answers; when it does not, its tools are removed (and `reconnect` applies). `0` = never |
| `description_chars` | `600` | longer remote descriptions are shortened for the model, saying so; the model can ask for the full text |
| `reconnect`, `follow_list_changed` | `true` | a server that stops is started again; a new tool list announced by the server is read again |

**CarlEgid as an MCP server** (`carlegid mcp-serve`, options in `integrations.mcp_serve`; client setup in
`docs/CLIENTS.md`): a read-only set of tools by default; a tool that can change something only when also listed in
`allow_modifying`; `ask_agent` (off by default) lets the client hand a task to a domain agent. The ML Research
agent's fine-tuning tools can be named too: `finetune_read` (plan / status / list / compare / checkpoints,
read-only) and `finetune_run` (start / resume / stop, also in `allow_modifying`; start and resume ask through the client). Every call is checked
strictly against the tool's schema, whatever `tool_argument_validation` says (the protocol requires it), and goes
through the same permissions, dialogs and action log as a chat. Protocol revisions 2024-11-05 to 2025-11-25 are
served, and 2026-07-28 too while `revision_2026` is `true` (the default). The old `validate_input` option was removed:
the check can no longer be turned off.

A fine-tuning run is a long job: `finetune_run start` / `resume` answer at once with an opaque job handle (`ftj_...`,
valid 30 days, kept across restarts), which `finetune_read status` and `finetune_run stop` take. A 2026-07-28 client
that declares the tasks extension (`io.modelcontextprotocol/tasks`) gets `start` as a task instead: `tasks/get` polls
it, `tasks/update` answers its permission question and `tasks/cancel` is `stop`. The results (adapter folder, merged
GGUF, metrics, loss chart, plan) come as resource links that the client opens with `resources/read`; model weights
are never sent, only their path and size. A full session from Claude Code: `docs/CLIENTS.md`, "Example: fine-tuning
from Claude Code"; the protocol details: `docs/TOOL_MODEL.md`, "Long-running jobs and their results".

**Backups**: with `backup.all_stores: true` (the default) the daily backup covers every store of `data/` (the self's
memory, the MCP configuration, skills, the domain agents' records...); credentials are included only when the backup
is encrypted (`backup.encrypt`). `false` keeps the older, smaller backup (chats, memories, four JSON files and the
settings).

## Integration with VS Code / Codex

The engine exposes an OpenAI-compatible API on `http://127.0.0.1:8780/v1`:

- `model: "carlegid"` → the full CarlEgid agent (the conversations appear in the history);
- any other name (e.g. `qwen3-coder:30b`) → forwarded directly to Ollama, with the client's tools.

Codex configuration (`~/.codex/config.toml`):

```toml
[model_providers.carlegid]
name = "CarlEgid"
base_url = "http://127.0.0.1:8780/v1"
wire_api = "chat"

[profiles.carlegid]
model_provider = "carlegid"
model = "carlegid"
```

Then `codex --profile carlegid` (or select the profile in the VS Code extension). Actions that would require
permission are denied when they come from an external client, unless `integrations.openai_api.auto_approve: true`.

**CarlEgid extension for VS Code** (`integrations/vscode-carlegid`, installation: `scripts/install/install_vscode_extension.sh`,
then "Developer: Reload Window"):

- it sends CarlEgid the active file, the visible lines, the selection and the errors reported by the editor: in
  coding requests CarlEgid knows what you are looking at ("fix this function", "the error I see");
- `Ctrl+Alt+E` / "CarlEgid: Ask": a question with the project open in VS Code as the code project; the
  answer appears in a panel, permissions are granted from VS Code, follow-up questions continue the chat;
- "CarlEgid: Open the chat in the browser" opens the same chat in the full interface;
- "CarlEgid: Review my diff": your uncommitted changes (working tree against the last commit, new files included)
  reviewed by CarlEgid's independent reviewer without a chat turn; the findings go to the Problems panel and nothing
  is changed. The JetBrains plugin has the same action (Tools > CarlEgid) and shows a live diff while CarlEgid writes
  a file, before the per-hunk review.

## Browser extension "Explain with CarlEgid"

`integrations/browser-carlegid` (Manifest V3, Chrome/Chromium/Brave/Edge and Firefox 121+), like Grok's "Explain this post":

- right-click on selected text: **Explain with CarlEgid**, **Summarize**, **Translate**, **Ask CarlEgid…** (your own
  question); on an image **Describe this image**; on a link **Summarize this page**; the toolbar icon opens a
  question box about the current page;
- the answer is streamed, rendered as Markdown, in the side panel (Chrome), the sidebar (Firefox) or a small window,
  with **Copy**, **Stop**, follow-up questions and **Continue in CarlEgid** (opens the chat in the interface);
- it sends **only what you explicitly select or ask**: the selected text, the title and address of the page, the
  link or image address (and the image itself when the browser allows it). It never reads pages by itself and
  never clicks or types on them — except with the opt-in switch below;
- **"Let CarlEgid use this browser"** (extension 0.3.0, toolbar popup; off by default, per browser session: closing
  the browser switches it off): the `browser` tool with `target: user_browser` then works in YOUR browser, with your
  sign-ins — in the tabs it opens itself, and in an existing tab only after you click **Share this tab with
  CarlEgid**: open, snapshot (elements with refs), click / type / select / press / scroll / back, a screenshot of the
  tab in front, its console errors. While it is on the icon shows a red **ON** badge and **Stop** switches it off in
  one click (every pending command ends). Submitting, sending, buying, booking, deleting and logging in, and typing
  into a password / card / one-time-code field, always ask your explicit confirmation first (the extension itself
  refuses them without it); password and card fields are never read. Sites: banking and payment services are
  refused by default (`browser_agent.user_browser_blocked_categories`), with per-site lists
  (`user_browser_allowed_sites` / `user_browser_blocked_sites`) and the agent's own domain rules; CarlEgid's own
  pages and this computer's local services never. Only the owner's pairing, never a network user; the extension
  asks the local engine for work (a long poll with its token), nothing listens in the browser. **Permission
  change:** `alarms`, and access to the pages as an OPTIONAL permission the browser asks when you switch it on
  (given back when you switch it off); `browser_agent.user_browser: off` disables it for everyone;
- **the page itself, on your click only** (extension 0.2.0): a question from the toolbar box (checkbox "Send the
  text of the page", on by default) and the menu item **Summarize the open page** send the text of the page in the
  tab — your selection when there is one, otherwise its readable text (the main article when the page marks it),
  at most 200,000 characters — so webmail, intranet, paywalled and logged-in pages are answered from what you see,
  not re-fetched without your login. Optionally (options: "Also send a capture of the visible part of the page",
  off by default) a screenshot of the visible tab goes to the vision model. **Permission change:** the manifest
  now asks for `scripting` (with the existing `activeTab`): one function runs in the tab you acted on, only in that
  click; there are still no host permissions and no content scripts, nothing runs in the background, and pages the
  browser protects (settings, extension stores) are never read — the question then goes with title and address
  as before. On the engine the page text is masked for secrets and fenced as untrusted data like a selection; a
  page longer than 20,000 characters is saved as a file of the chat that `summarize_document` reads in full;
- **Browsing memory** (opt-in twice: `integrations.browser_extension.browsing_memory: false` by default, then each
  user's switch in Settings > Integrations, off by default): the pages you send with their text are kept, with
  their date, in your own "Browsing" document collection and found later by the document search ("the article
  about X I read last week"). Only the embeddings cost; the pages are listed and removable in Settings >
  Integrations (or remove the whole source in the Documents panel); nothing is stored while it is off;
- on the engine side (`engine/api/routes/integrations/browser.py`) that content is treated as untrusted web content: it goes
  through the injection guard, so after it the sensitive actions of the chat ask for confirmation (always, if it
  contains instructions for the assistant). By default the extension's chats have no computer access
  (`integrations.browser_extension.computer_access: false`); permission requests can be allowed once or denied
  from the panel.

Installation: `scripts/install/install_browser_extension.sh` (packs `dist/browser-carlegid-<version>.zip` and explains the
steps; `--open` opens the browser's extensions page): in `chrome://extensions` turn on "Developer mode" and "Load
unpacked" the folder `integrations/browser-carlegid`; in Firefox use `about:debugging` > "Load Temporary Add-on".
Pairing: CarlEgid **Settings > Integrations > Generate a token**, paste it in the options of the extension with
the engine address (`http://127.0.0.1:8780`, or the LAN address when multi-user network access is on; with HTTPS
open the engine address once in the browser to accept the certificate). The token is shown once and only its hash
is stored; generating a new one revokes the old one. Network rules stay the same: nothing from the Internet; from
another device of the network the token must belong to a signed-in account, with the restrictions of network
users. The answer language follows the CarlEgid interface unless chosen in the options; the menu items to show
are chosen there too. CORS is opened only for extension origins (`chrome-extension://`, `moz-extension://`) and only
on `/api/browser/`; `integrations.browser_extension.allowed_origins` can restrict it to your extension's id.

## Terminal (CLI)

`scripts/install/install_cli.sh` creates the `carlegid` command in `~/.local/bin` (`--remove` removes it;
`scripts/install/install_desktop.sh` installs it too). The CLI (`integrations/cli/carlegid_cli`, standard library only)
talks to the engine like the VS Code extension: from this computer no account is needed and you act as the owner.
To use a signed-in account, put its session token in `CARLEGID_TOKEN` (or `"token"` in `~/.config/carlegid/cli.json`).
`carlegid start | stop | open | status` run the engine folder's launchers (scripts/launch/, `python -m engine.launch` on
Windows; extra arguments such as `--no-browser` are passed on): the folder is `"engine_dir"` of `cli.json`, recorded by
install_cli.sh, or `CARLEGID_HOME`.

```bash
carlegid ask "how do I list the open ports?"           # one turn, answer on stdout
cat error.log | carlegid ask - "explain this error"    # "-" attaches stdin as context
carlegid run --project ~/code/myapp "add a test for the parser"   # coding task in a folder (or a project name)
carlegid run --recipe weekly.yaml --params days=7 --project ~/code/myapp   # a recipe: turns, sandboxed checks, retries
carlegid chat                                          # interactive chat
```

- The answer is rendered as Markdown on a terminal (bold, headings, code blocks with simple highlighting) and
  left unchanged when piped; tool activity (`$ cmd`, `reading file…`) and status lines go to stderr.
- Options: `--model`, `--effort auto|fast|normal|deep|heavy`, `--chat ID` / `-c` (continue the last CLI chat) / `--new`,
  `--project NAME|PATH`, `--json` (raw events as JSON lines, for scripts), `--engine URL` (default from
  `config/settings.yaml`, or `CARLEGID_ENGINE_URL`), `--lang CODE`, `--yes`. `ask` and `run` also take `--image FILE`
  (repeatable) and `--output-schema FILE` (only the JSON answer on stdout); `carlegid --version` prints the version.
- Other commands: `carlegid review [--project PATH] [--base REF] [--branch REF] [--pr N] [--focus NAMES]
  [--max-seconds S] [--json]`; `carlegid doctor [--project PATH] [--mcp] [--json] [--bundle FILE]` (`--bundle` saves the
  support bundle, secrets redacted); `carlegid acp`; `carlegid mcp-serve [--folder PATH] [--http [HOST:PORT]]`
  (stdio, or the Streamable HTTP transport with an API key, or with an OAuth sign-in the owner approves when
  `integrations.mcp_serve.http_oauth` is on: docs/CLIENTS.md).
- Permissions: on a terminal CarlEgid asks `y` (once) / `n` / `a` (always in this chat); without a terminal (or with
  `--json`) requests are denied, unless `--yes` approves them all (a warning is printed).
- Exit codes: 0 ok, 1 error or interrupted, 2 a permission was denied.
- Chat: history in `~/.carlegid_history`; end a line with `\` to continue it, or open a block with ```;
  Ctrl+C interrupts the answer (the engine stops the turn), Ctrl+D exits. Commands: `/new`, `/list`,
  `/switch <id|number>`, `/project <name|path|off>`, `/model [name]`, `/effort`, `/continue`, `/dismiss`, `/help`, `/quit`
  (`/plan` appears when the engine supports a plan mode).

## Programming

For coding requests CarlEgid works like a programming assistant:

- **Code project**: "Project" button at the top (or "open the project ~/..."): the folder becomes the root of
  paths, searches and tests; the agent edits its files without asking every time. Project notes in `CarlEgid.md`.
- **Tools**: `edit_file`/`multi_edit` (targeted edits; only what has been read can be edited), `search_code` and
  `find_files` (ripgrep), `file_outline`, `code_navigation` (definitions and usages), `lookup_api` (real signatures of the
  libraries), `run_tests` (summary of the failures), `shell_session` (persistent terminal and background processes),
  `try_candidates` (several versions chosen by the tests), `undo_changes`, `ask_user`, `editor_context`.
- **Method**: written initial analysis, explore -> plan -> edit -> verify; automatic diagnostics after every
  edit; final verification with tests and review of the diff; warnings when it repeats actions or makes no progress;
  lessons learned from the errors it solved.
- **Context**: project map, cleanup of old tool results, stable prompt for Ollama's cache.
  For a longer context with the same VRAM: `sudo scripts/install/ollama_tuning.sh`.
- **Undo**: every turn is a restore point of the edited files ("Project" button -> "Undo from here").
- **Benchmark**: `python scripts/bench/run_coding_bench.py` runs 8 tasks with hidden tests and measures success,
  time and steps (results in `data/bench/results.jsonl`); `--baseline LABEL --gate` flags slower or newly failing
  tasks against an earlier run and records GPU/load facts per task. `--suite v2` runs 24 realistic multi-file
  projects (`bench/suite_v2/`: bug fixes, features, refactors, migrations, test writing graded by mutants,
  performance, monorepos, JavaScript, C/CMake) with git history, "do not touch" constraints and regression checks,
  and prints pass rate, time and tokens per category (`--category`, `--repeat N`, `--effort`, `--verification-level`).
  `python scripts/bench/profile_runs.py --label LABEL` turns a run into a per-phase profile (prefill vs generation,
  tools, verification steps, review, compaction, prefix-cache reuse, slowest steps).
  `python scripts/bench/harness_compare.py plan | freeze | report --name NAME` compares the harness profiles
  minimal / lean / full on the same tasks and seeds: a stratified held-out split kept away from tuning, the
  environment recorded at the freeze, and paired intervals (task-cluster bootstrap, exact McNemar with Holm) that say
  "no significant difference" when that is the result. Every coding turn also records its seconds per phase and its
  cost to an accepted change (failed attempts included) and the selectors' accuracy: `GET /api/system/performance`
  ("solutions").
- **Capability eval**: `python scripts/eval/run_eval.py --suite smoke` scores reasoning, code comprehension and secure-code
  review cases (`eval/`, see `eval/README.md`) through the engine or `--raw` through Ollama (results in `data/eval/`).
  Manual release checklist: `docs/QA.md`.
- **Verification pipeline** (local, versioned; no hosted CI): `scripts/ci/verify.sh` (Windows:
  `scripts\ci\verify.ps1`) runs stage 1 (`fast`), the offline gate (ruff, `tests/test_structure.py`, the description lint,
  the schema-token and other ratchets), then stage 2, the whole suite in shards (`--shards 10`, `--jobs N` at once,
  the network guard on) compared case by case with the last recorded run: a test that passed there and fails now
  fails the run. `--stage fast|suite|bench` runs one stage; `bench` (the release gate, GPU) only when named. Every
  run is written to `data/ci/<commit>-<env-hash>.json` (commit, Python / OS / installed packages / lock files, each
  stage's steps and totals).
- **Structural measurement**: `python scripts/dev/structural_measure.py` (offline, no model) records the tool
  schema tokens, the prompt size of fixed fixture turns (conversation, coding, delegation), the engine import and
  start time (median of fresh processes) and, with `--suites`, the time of the targeted test suites in
  `data/bench/structural/<commit>.json`, and prints the deltas against the previous record (`--gate`: exit code 1 on
  a flagged growth).

## Email

Fill in the `email` section of `config/settings.yaml` and set the password (for Gmail an "app password")
in the environment variable named there, for example in `~/.profile`:

```bash
export CHATBOT_EMAIL_PASSWORD="xxxx xxxx xxxx xxxx"
```

Outlook.com and Microsoft 365 refuse passwords on IMAP, and Exchange Online switches SMTP AUTH with a password off
by default at the end of December 2026 (Microsoft's MC786329): for them set `auth: oauth2` in the `email` section
(`oauth_provider: microsoft`, `oauth_tenant: common`, or `consumers` for Outlook.com only, `organizations` or your
tenant id for Microsoft 365; `imap_host: outlook.office365.com`, `smtp_host: smtp.office365.com`, `smtp_port: 587`).
Register an app in Microsoft Entra ID (platform "Mobile and desktop applications", redirect address
`http://localhost:<interface port>/`, delegated permissions IMAP.AccessAsUser.All, SMTP.Send and offline_access of
Office 365 Exchange Online), then in Settings > Integrations > Mail account sign-in type its client id and press
"Sign in with Microsoft". CarlEgid keeps only the refresh record in `data/secrets/email_oauth` (mode 600) and signs in
with SASL XOAUTH2; the doctor shows whether the sign-in is valid. Gmail works the same way with
`oauth_provider: google` (scope https://mail.google.com/) or, as before, with an app password.

Every mail connection (IMAP and SMTP, TLS from the start or STARTTLS, password and OAuth2 alike) verifies the
server's certificate and its name before signing in, so the password or token never reaches an impostor. A mail
server with a self-signed or private-CA certificate is refused with an error naming the host and the reason; trust it
by setting `email.ca_file` to a PEM file with its certificate or CA (it is trusted besides the system's authorities;
there is no "accept every certificate" switch). The doctor's "Mail account TLS" row says which applies.

## Desktop app

`scripts/install/install_desktop.sh` adds CarlEgid to the applications menu (dedicated window) and starts the engine
at login; `--remove` removes it. The interface can also be installed as an app (PWA) from the browser.

## Tests

```bash
~/miniforge3/envs/chatbot_llm/bin/python -m pytest      # engine and API on temporary data
scripts/dev/check_ui.sh                                      # interface without JavaScript errors (CarlEgid running)
~/miniforge3/envs/chatbot_llm/bin/python scripts/release/smoke_live.py --model qwen3.5:4b   # live multi-turn smoke test (CarlEgid running)
```

## Diagnostics

- Logs: `data/logs/engine.log`, `data/logs/interface.log`, `data/comfyui.log`
- If the engine seems stuck: `kill -USR1 $(cat data/run/engine.pid)` writes the stack of all the threads to the log.
- Status and resources: `curl http://127.0.0.1:8780/api/health` (liveness: the engine answers; it never waits for
  Ollama or ComfyUI, their keys are the last cached check), `/api/ready` (owner / local: each component ready,
  starting, degraded, missing or failed, with the reason; HTTP 503 while starting or when Ollama, the model list or
  the scheduler failed) and `/api/system/resources`.

## Known limits and betas

- What is not measured yet is not claimed: [docs/CLAIMS.md](docs/CLAIMS.md).
- Functions built but switched off until their measurement (A/B) are listed, setting by setting, in
  [docs/OFF_FEATURES.md](docs/OFF_FEATURES.md): treat them as research / beta when you switch them on.
- The known limitations (what a function does not cover yet) are the "Known limitations" section of
  [TODO_LIST.md](TODO_LIST.md); its other sections list what is left to build, to decide and to measure.

## To do

Features that are not implemented or incomplete are listed in [TODO_LIST.md](TODO_LIST.md).
