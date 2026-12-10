# Install and run

**The idea.** CarlEgid is a Python engine (`engine/`, an HTTP server on port 8780) plus optional clients. Models run
in separate programs that you install yourself: Ollama (or CarlEgid's own llama-server) for language models, ComfyUI
for images, video and music. Nothing is downloaded without your say-so.

Tested platform: Linux with an NVIDIA GPU (8 GB). Installers and launchers for macOS and Windows exist in the
repository but have not yet been verified on a clean machine; the sandbox of the agent's commands (bubblewrap) is
Linux-only, elsewhere a Podman / Docker container is used when available.

## Minimal example

```bash
./install.sh                              # Linux (macOS: Install CarlEgid.command, Windows: Install CarlEgid.cmd)
scripts/launch/start_carlegid.sh          # engine + web interface, opens http://127.0.0.1:8781
curl http://127.0.0.1:8780/api/health     # the engine answers
scripts/launch/stop_carlegid.sh           # stops both
```

The installer shows one plan with every download and its size, asks once, then creates the Python environments,
installs Ollama and a model that fits your GPU. Run it again to repair or update; your `data/` is never touched.

## Without the web interface

The engine alone is enough for the API, the CLI, the Python library, the MCP server and the editor extensions:

```bash
~/miniforge3/envs/chatbot_llm/bin/python -m engine.main     # the engine only, port 8780
scripts/install/install_cli.sh                              # once: the `carlegid` command in ~/.local/bin
carlegid status
carlegid ask "Which files in ~/project changed today?"
```

## Reference

| Task | Command |
|---|---|
| plan of the install, nothing done | `scripts/install/install_engine.sh --dry-run` |
| start / stop / open / status | `carlegid start \| stop \| open \| status`, or `python -m engine.launch start \| stop \| open \| status` |
| stop every running chat turn, keep CarlEgid running | `scripts/launch/stop_chats.sh` |
| health checks (no model used) | `carlegid doctor`, or Settings > Health in the interface |
| live view of GPU, CPU / RAM, the running turn's speed, API requests, jobs | `carlegid monitor` (`--once`, `--json`; [docs/CLIENTS.md](../CLIENTS.md)) |
| many coding tasks at once, one worktree and branch each | `carlegid batch tasks.txt --project PATH` (`--issue N`, `--jobs N`, `--open-prs`; [docs/CLIENTS.md](../CLIENTS.md)) |
| liveness / readiness | `GET /api/health`, `GET /api/ready` |
| logs | `data/logs/engine.log`, `data/logs/interface.log` |
| stack of every thread of a stuck engine | `kill -USR1 $(cat data/run/engine.pid)` |

Python environments: `requirements/engine.conda.yml` (engine, `chatbot_llm`) and `requirements/agent.conda.yml` (the
agent's scripts, `chatbot_agent`), with the exact versions of `requirements/*.lock.txt`. Optional environments (custom
voices, training, ComfyUI) are listed in `requirements/optional.txt`.

Other install methods (Homebrew, winget, Docker, GPU builds beyond Ollama): [docs/INSTALL.md](../INSTALL.md).
