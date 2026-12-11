<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/hero-dark.svg">
  <img alt="CarlEgid: one local engine, reachable as a Python library, an MCP server, an HTTP API and an optional web interface" src="docs/assets/readme/hero-light.svg">
</picture>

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

## What's new

The latest updates, in short. Every change, with the steps to do by hand after updating, is in
[CHANGELOG.md](CHANGELOG.md), and Settings > Updates shows it before installing.

| New | Where | In plain words |
|---|---|---|
| **Generated media marked as AI-generated** | Settings > Generated media, `config/settings.yaml` > `media.ai_mark`, then [the manual](docs/manual/configuration.md#generated-media-the-ai-generated-mark) | Every image, video, piece of music and speech CarlEgid makes carries a machine-readable "AI-generated" mark in the file's metadata, as the EU AI Act asks: no visible watermark, the picture and the sound stay exactly the same. The owner can turn it off for his own files (personal use: whoever shares them says they are AI-generated); what people on the network generate is always marked. |
| **The same delivery view in the browser, VS Code and the terminal** | The Run page, the agents board, VS Code's **Show a project run by several agents**, `carlegid delivery`, then [the manual](docs/manual/capabilities.md#the-same-delivery-view-in-the-browser-vs-code-and-the-terminal) | What a coding turn or a project delivered reads the same everywhere: whether the checks still hold for your files now, which checks to run again, and one undo for the whole change. A project's patch can now be applied hunk by hunk (a part is always marked unverified) and undone, the patch staying ready to apply again. |
| **A frontend change shown in the browser, before and after (off until tried)** | `config/settings.yaml` > `agent.frontend_qa`, then [the manual](docs/manual/capabilities.md#a-frontend-change-shown-in-the-browser) | After a change of a web page, CarlEgid follows one user path in the browser on the old code and on the new one (the path written in CarlEgid.md, else taken from the change, else proposed by the Frontend QA role): the delivery report shows whether it works, the console errors and the screenshots before and after. It uses the browser already installed and never downloads one. |
| **Targeted checks of what a change can break, and edited tests explained** | `config/settings.yaml` > `agent.targeted_checks` (off until tried) and `agent.tests_edited_notice` (on), then [the manual](docs/manual/capabilities.md#targeted-checks-on-complex-changes) | Beyond the tests of the changed files, CarlEgid can check the code that uses them: callers broken by a new signature and their tests, an API's permission checks, a migration's way back and whether it was tried on old data, a refactor's behaviour on the old and new code. The delivery report also lists every existing test the agent changed, with its reason in its own words, or says that it gave none. |
| **A bug reproduced before the fix, shown before and after (off until tried)** | `config/settings.yaml` > `agent.bug_reproducer_first`, then [the manual](docs/manual/capabilities.md#a-bug-reproduced-before-the-fix) | On a bug fix, the Bug reproducer role first tries to reproduce the bug and writes the failing test; CarlEgid runs it itself and keeps it only if it fails for the reported reason. The delivery report then shows the same test on the old code and on the new one, or says plainly what blocked the reproduction (missing data, another platform, timing, a service that cannot be reached) with what was observed. |
| **Projects run by several agents: a patch checked as a whole, one base, an honest outcome** | The agents board, `carlegid project`, then [the manual](docs/manual/capabilities.md#projects-run-by-several-agents) | The combined patch of a project's workers is tested on exactly that combination before it is called verified; an unverified one is applied only when you say so. Every worker starts from the same snapshot (the commit plus your local changes), and the project says what its evidence supports, from "reproduced and fixed" down to "checks missing", never more; the checks say when an edit or a rebase means they must run again. Each worker stays inside the tools you, the project and its task allow at once (none means none), with optional no-web and nothing-leaves-this-computer rules. |
| **From an issue to a draft PR, and back from CI** | A coding chat with `gh` / `glab` logged in, then [the manual](docs/manual/capabilities.md#from-an-issue-to-a-pull-request-and-back-from-ci) | The PR description names the commit the passing tests cover and says whether they ran on exactly that commit. When CI fails, each failing check can be compared with the base branch: failures that were already there are named and left alone, those the change brought get a small, bounded number of targeted fix attempts (`integrations.forge.ci_fix_loop`, off by default). Every push, PR, comment and "ready" still asks first. |
| **The environment of a green check, and running it again there** | The delivery report or Run details > Proof, then [the manual](docs/manual/capabilities.md#the-environment-of-a-green-check) | When the tests of a coding turn pass, CarlEgid writes down where they ran: the sandbox, the container image, the interpreter, the key packages, the lock files and the setup commands. "Run again in the same environment" repeats the same test commands there after you confirm, and refuses, saying why, when that environment is gone (another sandbox, a changed image, interpreter or lock file). |
| **Own decode loop for the PyTorch answers (off until tried on the GPU)** | `config/settings.yaml` > `steering.decode_loop` and `steering.decode_int4`, then [the manual](docs/manual/training.md#own-decode-loop-of-the-pytorch-answers) | The models served through PyTorch (steered models, a run's adapter for the evaluation gate) can write their answers with CarlEgid's own loop: the memory of the conversation kept in place, each token's whole step replayed on the GPU at once, and the 4-bit layers called directly; a second switch adds a 4-bit format with its own GPU kernel. Any problem goes back to the usual path by itself. The speed is measured later (`scripts/bench/inf7_decode_bench.py --dry-run`). |
| **Blink live view, Sync Module USB clips, camera video as HLS** | `/cameras` in the web interface, then [the manual](docs/manual/capabilities.md#security-cameras) | The cameras dialog can now show a Blink camera live (Blink ends each live view by itself after a while, and it uses the camera's battery; CarlEgid stops it after 2 minutes anyway), download the clips a Blink Sync Module 2 keeps on its USB drive into the camera archive and delete from the drive the ones already saved, and play an RTSP / ONVIF camera as HLS video where the browser plays it. The video passes through a temporary folder that is removed when you stop watching. Blink is contacted only after you say OK. Tested here with stand-ins for Blink and ffmpeg; the first run with real cameras is still to do. |
| **Models from ModelScope and LM Studio** | Model Hub > On this computer, Training > Base model, then [the manual](docs/manual/training.md#model-hub) | The models already downloaded by ModelScope or LM Studio are listed where they are, labelled by where they come from, without copying them. Unfinished downloads are left out. Each can be switched off in `config/settings.yaml` (`mlresearch.modelscope_cache_models`, `mlresearch.lmstudio_models`). |
| **Loss chart and comparison report of a run** | The run's folder, or `finetune_read` in MCP, then [the manual](docs/manual/training.md#loss-chart-and-comparison-report) | Every run ends with its loss curve as a picture (`metrics/loss.png`, or an SVG), and a finished evaluation gate leaves `comparison.md` and `comparison.json` beside the run: verdict, arena counts, benchmark rates, losses and a few judged samples. |
| **GRPO answers written by vLLM or llama-server (off until tried on the GPU)** | `config/settings.yaml` > `mlresearch.training_grpo_rollout`, then [the manual](docs/manual/training.md#grpo-answers-from-a-server) | The answers GRPO scores at every step can be written by a vLLM server or llama-server that always holds the adapter of that step, instead of the model being trained. If the server is missing or fails, the run goes on as before. |
| **Image LoRA for Flux and SD3, and video (off until tried on the GPU)** | Training > Type: Image or video, after `mlresearch.training_image_transformer` or `mlresearch.training_video`, then [the manual](docs/manual/training.md#image-and-video-runs) | A style or a subject taught to FLUX.1, Stable Diffusion 3 or the Wan 2.1 video model from captioned images or short clips, the adapter ready for ComfyUI and diffusers with a before / after sample. Both switches stay off until one real run on the GPU each. |
| **Callable roles: planner, tester, reviewer and five more** | `@planner` in the message box, `/agents`, `carlegid ask --agent tester`, then [the manual](docs/manual/capabilities.md#callable-roles) | Eight job roles you can call alone: planner, bug reproducer, patch integrator, tester, reviewer, frontend QA, performance analyst, release reviewer. Each one ends with the same structured hand-off (status, artefact, evidence, blockers, the snapshot it checked), and code checks it: a "done" without evidence is not accepted. Combining patches, conflicts and rollback are done by code, not by the model. A trial script compares one agent, a delegation and the team on the same tasks (`scripts/bench/team_vs_single.py --dry-run`); it has not been run yet. |
| **Projects run by several agents** | Agents board (`/board`) > Projects > New project, `carlegid project new "goal" --folder ~/code/app --run`, then [the manual](docs/manual/capabilities.md#projects-run-by-several-agents) | One bigger goal split into tasks with dependencies, each given to a role (explorer, implementer, tester, reviewer...) with its own files, tools and budget. The project is kept in the database: it survives closing the chat and restarting CarlEgid, and resumes from the last good step without redoing a finished task. One model generation at a time by default, one shared budget (seconds, tokens, attempts), every task's evidence on the board. The combined patch reaches your folder only after you confirm it. |
| **Own training techniques (not measured yet)** | `config/settings.yaml` > `mlresearch.training_compact_rows` and the others, then [the manual](docs/manual/training.md#own-training-techniques) | Four ways of our own to make a LoRA run take less time or less memory, or keep it steady: only the learned tokens through the last layer, an exact loss for tokens the model is sure of, a step with a broken loss skipped and the slow fallbacks counted, more layers kept when the video memory has room. Every one is off: a ready measurement on Qwen3-1.7B (`scripts/training/bench_pc51.py`, about 20 minutes of GPU plus cooling) decides which ones to keep. Also: choose how an export merges the adapter (`training_merge_rounding`). |
| **Coding on another computer, now complete** | Code project > Remote folder, `carlegid chat --remote host:/path`, `carlegid acp --remote host:/path`, then [the manual](docs/manual/capabilities.md#working-on-another-computer-ssh) | The terminal chat and the editors can now work on a folder of another computer over SSH, like the browser. Commands there run in the sandbox that computer has (bubblewrap, firejail, or Podman / Docker with the image already there), chosen like here; when it has none, the tool card and Settings > Programming say so plainly. Development servers and watchers can run there in the background and stop with the chat. Nothing is ever installed on the other computer. Tested here with a stand-in for the other computer; the first run on a real one is still to do. |
| **From my data to a model, guided** | Training > Guided path, then [the manual](docs/manual/training.md#guided-path-from-my-data-to-a-model) | One page, five steps: your data (checked, with every problem said in plain words and its fix, prepared into a clean training copy, a few examples read), the plan (the base model that suits this computer suggested, memory and time shown), the training (live progress, stop), the evaluation gate, the export into Ollama or to Hugging Face. Each step shows whether it is done, current or waiting, and why. Nothing runs until you click and confirm, and a reload picks up where you were. Tested with fakes only; the first real guided run is still to do. |
| **The admin panel** | More > System > Admin panel (or Settings > Users and network), then [the manual](docs/manual/configuration.md#the-admin-panel) | People, groups, daily quotas, every shared collection, usage per account and per group, and the audit log of everyone, on one page with cards on top. Disable an account or change a role safely: the owner and the last administrator always stay. Quotas limit messages or tokens a day per account or group, are off until you turn them on and never limit you. The audit log filters and exports to CSV. |
| **Training on several GPUs or computers** | Training > run setup > Devices, then [the manual](docs/manual/training.md#several-gpus-or-computers) | Choose This GPU (as before), All GPUs on this computer (DDP: a whole copy on each GPU; FSDP: the weights shared out, for a model too big for one) or Several computers (one node each, over your network). The page shows the GPUs it found and greys out what is not possible here, with the reason. Only the first process writes the run, so the gate and export work as usual. Nothing changes until you choose. Tested here only with processes on one computer's processor; the first run on real GPUs or computers is still to do. |
| **Document collections shared with groups** | Documents > a collection > Edit > Shared with groups, then [the manual](docs/manual/capabilities.md#collections-shared-with-people-and-groups) | A collection can now be shared with whole groups: each group can read it (search it, open its documents) or write it (also rename it, choose its folders and update them), and an owning group can look after it. A live number shows how many people each choice reaches. Answers and their citation links never show a file the account asking cannot open. Deleting a collection stays with its owner and the administrator. |
| **Evaluation gate after training** | Training > a finished run > Evaluation gate | The base and the tuned model answer the same held-out prompts and one benchmark; a third model judges each pair in both orders. The verdict (`better`, `not better` or `inconclusive`) comes with the win rate, its interval and the benchmark delta, and every judged sample. Export and Hub publishing are offered only with a `better` verdict; "Export anyway" stays, behind a confirmation. It waits for your chats on the GPU and starts only when you press Start. Tested with fake models only; the first real gate is still to do. |
| **Company sign-in, with its groups** | Settings > Users and network > Company sign-in, then [the manual](docs/manual/configuration.md#accounts-groups-and-the-company-sign-in) | Set up the "Sign in with ..." button (OpenID Connect: Entra, Google, Keycloak, Okta...) or the company directory (LDAP) from a page that ticks each step as you fill it and tests the connection before you save. The provider's groups now keep CarlEgid's groups in step at every sign-in, through a map you write; a sign-in never makes anyone an administrator. Secrets stay out of the settings files. Off until you turn it on. |
| **Cloud documents in the index** | Documents > Add cloud documents | A OneDrive or Google Drive folder, a SharePoint document library or a Confluence space is copied to this computer, indexed like a folder and kept in sync on a schedule: only new and changed files are downloaded, deleted ones leave the index, very large files are skipped and named. It reads only, through the connector you turned on in Settings > Connectors. Built and tested against local fake servers; the first check on real accounts is still to do. |
| **The agents board** | `/board`, or "Agents board" in the Agents-L list | Every agent session running in your chats as a live card: what it is doing now, time, tokens, how many lines it changed, its sub-agents and batch item. Open the chat, stop it, or approve a waiting permission from the board, in the chat's own dialog with the same rules. |
| **A server in one command** | `scripts/install/server_install.sh`, then [docs/INSTALL.md](docs/INSTALL.md#server-install-in-one-command) | CarlEgid on a Linux server with Docker: the command finds an NVIDIA GPU (or uses the CPU), uses the Ollama already there or starts its own, checks the ports, builds the image and waits until CarlEgid answers. It listens only on the server itself unless you add `--lan`; your data stay in a Docker volume that updates and `--stop` never remove. Run it again after `git pull` to update; `--dry-run` shows the plan first. |
| **CarlEgid's tools in LangGraph** | [integrations/langgraph-example/](integrations/langgraph-example/) | A small LangGraph graph whose tool node calls CarlEgid's coding and document tools through `carlegid mcp-serve`, under CarlEgid's own permissions: the engine needs no change, and a call that would need a dialog is refused and reported to the graph. |
| **The cloud as the last step** | `agent.escalation_cloud` (off by default) | When a coding turn is still stuck after the bigger local model took over, the last step may be a remote model with your own key. It asks first, shows what would be sent, stays within a daily budget you set with prices you declare (none is guessed), hands the turn back to the local model, and the answer says which model, why and what it cost. |
| **Never leaves this computer** | the project dialog, `never_leaves: true` in CarlEgid.md, or `agent.never_leaves` | A switch per project, or for everything, that wins over the cloud step, expert calls and remote models: nothing of that chat is sent out. |
| **The terminal and the editors catch up** | `carlegid chat`, `carlegid run`, Zed and other Agent Client Protocol editors | Fork a chat (`--fork-session`, `/fork`), run the chat's file commands and skills (`/commands`), give a task its own git worktree (`--worktree`, `/worktree`), go back to a restore point (`/rewind`), summarise now (`/compact`) and list or stop background tasks (`/tasks`); editors can reopen a past chat. What was compared with Claude Code and Codex CLI: [docs/research/2026-12-09-workflow-parity.md](docs/research/2026-12-09-workflow-parity.md). |
| **The GitHub Action in one line** | `uses: OWNER/CarlEgid_MCB/integrations/github-action@v1` | Two ready workflows on a runner of your own computer: review a pull request and post the review, or label an issue `carlegid` and get a pull request to review. Nothing is merged, and the action itself never pushes or comments. [integrations/github-action/](integrations/github-action/) |
| **Many coding tasks at once** | `carlegid batch tasks.txt` or `--issue 12,14` | A list of tasks or issues, each in its own chat and git branch, as many at once as the measured memory allows; progress in `carlegid monitor`. Each one ends as a local branch with one commit and its tests; pull requests only with `--open-prs`, as drafts. Your folder is never touched, and nothing is approved that a normal headless run would not approve. |
| **One container per coding session** | `sandbox.session_container` (off by default), Podman or Docker | A coding chat's tests, scripts and terminal run in one container kept for the session, from the image the project declares (`.devcontainer`, or `.carlegid/sandbox.yaml`). No network, no capabilities, limited memory; CarlEgid never downloads the image itself. What cannot run there uses the usual sandbox, and its card says why. |
| **Python SDK 1.0** | `pip install ./integrations/python-client`, then [EXAMPLES.md](integrations/python-client/EXAMPLES.md) | The Python SDK has its own version, 1.0.0, and follows semantic versioning: a minor version only adds, only a major one removes or changes. A test freezes everything scripts use and checks each route the SDK calls against the engine. Four ready examples: run a task, stream its events, approve a permission step, run several tasks at once, each in its own chat. |
| **Live metrics** | More > System > Live metrics | Every model call as it happens: its writing speed, how long the first word takes, how much of the prompt came from the cache, how many drafted words were accepted. Below that, the machine (GPU, video memory, power, temperature, RAM) and every engine's state. Thresholds turn each figure green, amber or red, with the reason in words. |
| **Prometheus and Grafana** | `telemetry.prometheus: true`, then [docs/monitoring/](docs/monitoring/) | `GET /metrics` publishes the same figures under vLLM's metric names, so existing vLLM dashboards work; a ready Grafana dashboard is included. |
| **Terminal monitor** | `carlegid monitor` | The same live view in a terminal: speed, memory, running turns and the last API requests. `--once` and `--json` for scripts. |
| **Engines, chosen per model** | Settings > Models and engines, and the chat bar's model menu | An overview first (tasks ready, in use, measured, decisions waiting), then one card per task (chat, coding, vision, documents, voice, images...) with its state, the model and the engine that runs it. Each model can run in Ollama, llama.cpp, vLLM, colibrì or Strata, or on Automatic, and the engines measured on this computer are drawn as bars beside the choice. Off by default (`engines.selector`). |
| **Engine calibration** | Settings > Models and engines | When the GPU has been free for 10 minutes, CarlEgid measures the engines that can serve the same model and proposes the one that wrote more words per second, with the measured speeds. Nothing changes until you press Accept. |
| **Strata as an engine** | `remote_models.strata` | CarlEgid starts and stops a local `strata serve` like its own llama-server and counts its memory. Strata's packs (`.strata`) can be declared as another file of a model CarlEgid already has, so the calibration compares them. |
| **DFlash 2 drafting, only where it pays** | `draft:` in `llamacpp.local_models` | A small drafter model proposes several words at a time. CarlEgid measures it per kind of request (chat, code, edits, long documents) and keeps it only where its measured gain on this computer reaches `llamacpp.draft_min_gain` (`0.10` by default). |
| **The engine for your graphics card** | the installer, the first-run guide, Settings > Models | When no llama.cpp build is installed, the installer's one plan lists the official build for this computer's card with its size and licence; the first-run guide and Settings offer it behind a button. Nothing is downloaded until you confirm. |
| **Every graphics card** | Settings > Models, Live metrics, `carlegid monitor` | AMD cards and APUs such as Strix Halo (dedicated plus shared memory), Intel Arc, NVIDIA DGX Spark's unified memory, and several NVIDIA cards at once, with llama.cpp splitting the model by each card's free memory. |
| **A real check of each client** | Settings > Coding clients > Check this client, or `carlegid connect <client> --check` | One short prompt and one tool call sent the way that client sends them (Chat Completions, Responses or Anthropic Messages), each step with its time and a verdict in plain words. `carlegid connect <client>` prints its ready configuration. |
| **Desktop icon** | `scripts/install/install_desktop.sh --desktop-icon` | An icon on the desktop that opens CarlEgid in a tab of your default browser, and starts it first if it is not running. |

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
| **OpenHands**, coding agent (the same model) | Not measured yet: a one-hour pilot (4 tasks) is planned; it will be listed in docs/CLAIMS.md whatever it shows. | [docs/CLAIMS.md](docs/CLAIMS.md) |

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
./install.sh                              # Linux; macOS: "Install CarlEgid.command"; Windows: "Install CarlEgid.cmd"
scripts/launch/start_carlegid.sh          # engine (8780) + web interface (8781), opens the browser
scripts/launch/stop_carlegid.sh           # stops both (refused while a chat runs: --force)
scripts/install/install_desktop.sh --desktop-icon   # menu entry, start at login, and a desktop icon (browser tab)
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
interface/  (port 8781, optional)  engine/  (port 8780; 3,706 Python files on 2026-12-07)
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
                                     domains/      domain agents (off by default)
                                     sandbox/, security/, storage/, formats/, maintenance/, core/
```

| Process | Port | Implemented in | Needed? |
|---|---|---|---|
| Engine (FastAPI, one process) | 8780; artifact pages on their own origin 8782 | `engine/app/main.py` | yes |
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
- **Off switches.** 177 settings are off by default (2026-12-07), each listed with its reason and the measurement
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

Sizes counted with `git ls-files` on 2026-12-07: 3,706 Python files in `engine/`, 316 JavaScript files in
`interface/js/`, 2,161 Python files in `tests/`; the HTTP contract has 652 `/api` paths and 26 `/v1` paths.

## Manual

Concept, minimal example, reference: the full pages are in [docs/manual/](docs/manual/README.md).

<details>
<summary><b>Install and run</b></summary>

`./install.sh`, then `scripts/launch/start_carlegid.sh` (or `carlegid start | stop | open | status` once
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

- **Measurements.** Two results are recorded (fine-tuning, documents); the coding comparison against OpenHands is
  planned as a one-hour pilot. The comparison against a minimal agent loop, the latency benchmark and the validation of the other model
  judges have not run. What is measured is only what [docs/CLAIMS.md](docs/CLAIMS.md) lists.
- **Switched-off functions.** 177 settings wait for an A/B test, a live check, a GPU run or a decision before they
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

The full legal notices are in [DISCLAIMER.md](DISCLAIMER.md), the acceptable use policy in
[ACCEPTABLE_USE.md](ACCEPTABLE_USE.md), how to report a vulnerability in [SECURITY.md](SECURITY.md).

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

**Availability.** This repository is private. Its existence does not grant access, support or any service
commitment; features may change or be removed between versions.

<div align="center"><sub>CarlEgid · MIT License · <a href="CHANGELOG.md">Changelog</a> · <a href="docs/manual/README.md">Manual</a> · <a href="docs/THIRD_PARTY_NOTICES.md">Third-party notices</a> · <a href="DISCLAIMER.md">Legal notices</a> · <a href="ACCEPTABLE_USE.md">Acceptable use</a> · <a href="SECURITY.md">Security</a></sub></div>
