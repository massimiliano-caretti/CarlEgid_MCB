# A staging copy of CarlEgid

A staging copy is a second CarlEgid that runs next to the one you use, on a **copy** of your data, with its own
configuration and ports. Use it for any test that writes (a live check, a client matrix, a migration rehearsal):
the real instance, its data and its ports are never touched. `scripts/dev/staging.py` makes it, starts it, reports on
it and stops it.

## In short

```bash
python scripts/dev/staging.py start              # copy data/ + write the configuration (first time), then start
python scripts/dev/staging.py status             # running? where? which features are off?
eval "$(python scripts/dev/staging.py env)"      # point a terminal (carlegid CLI, scripts) at the copy
python scripts/dev/staging.py stop               # stop it; the folder stays
```

Run it with CarlEgid's Python (`~/miniforge3/envs/chatbot_llm/bin/python`, or the one in `.carlegid-python`). The copy
lives in `~/CarlEgid_staging/default/` (`--root` and `--name` choose another place or keep several). Keep it in a
visible folder: inside a hidden one (`~/.local`, `~/.cache`, any `.name` on the path) CarlEgid treats every file of
the copy as sensitive, so the agent asks a permission even to read a chat's own attachment, which the live
instance never does (T54, S4). `create` writes a `warning` into `STAGING.json` when the folder is hidden.

| Path | What it is |
|---|---|
| `STAGING.json` | when and from where it was made, its ports, what was copied, skipped and rewritten |
| `config/settings.yaml` | the live configuration (settings.yaml + settings.local.yaml) merged with the staging overlay |
| `config/settings.local.yaml` | empty on purpose: the file beside it is already merged |
| `data/` | the copy of the data folder; `data/logs/engine.log` and `data/run/*.pid` are the copy's own |
| `cli.json`, `cli_history` | the terminal client's sign-in and history for the copy (never `~/.config/carlegid/cli.json`) |

Nothing is ever deleted by the tool: remove the folder yourself when you no longer need it (its path is printed by
every command).

## What is different in the copy

- **Ports**: engine 8783, interface 8784, artifacts 8785 (`--engine-port`, `--interface-port`, `--artifacts-port`).
  Ports 8770-8779 and the live instance's own ports (engine, interface, artifacts, avatar, mcp-serve HTTP) are
  refused; a port already used by another program is refused before anything starts. `start --no-interface` runs
  the engine alone (the web API, `/v1`, the CLI and VS Code only need the engine); `--artifacts-port 0` at create
  turns the artifacts origin off. The three ports are ONE slot: only one staging copy runs at a time, so a second
  user (another agent, a second test) waits until the first one is stopped.
- **Data**: `paths.data_dir` is the copy. The live folder is only read, never opened by SQLite (even a read-only
  connection would create `-wal` / `-shm` files there): a database and its `-wal` are copied as bytes until no write
  happened during the copy, then the copy's WAL is folded in and `PRAGMA quick_check` must answer `ok`. `run/` (PID
  files), `logs/`, the llama.cpp slot files and SQLite side files are not copied. The live data folder's absolute
  path is rewritten to the copy's in the copied text files and database values (and the database is vacuumed), so
  nothing in the copy points back to the live data.
- **Off** (features `channels`, `automations`, `desktop`, `cameras`, `home`, `browser`, `backends`, plus ComfyUI
  autostart, MCP servers of the web, the agent bridge, the public-IP location lookup, mcp-serve over HTTP, the
  avatar, forge watch, webhooks, every chat channel and your own `agent.notify_command`): what would act outside the
  copy, reach your accounts or devices, or start a second instance of a shared service. `--keep-feature NAME` keeps
  one of the features. The copied Web Push subscriptions are removed from the copy's databases
  (`push_subscriptions_removed` in `STAGING.json`): Web Push runs whatever the features say, and an unattended staging
  turn that asks a permission would otherwise ring your phone.
- **Shared GPU**: no model is warmed up at start, models are served by the shared Ollama (no second llama-server),
  and `ollama.keep_alive` is 2 minutes so the copy gives the GPU back soon after its last request. `stop` never
  asks for a release of the models: Ollama is shared, and a release would unload the live instance's idle models too.
- **Anything else**: `--set KEY=VALUE` (dotted key, YAML value), e.g. `--set ollama.default_model=qwen3.5:4b`.

The engine runs with `CARLEGID_CONFIG` = the copy's configuration and `CARLEGID_STAGING=1` (only a staging engine
reads `staging.prompt_overrides`). `stop` stops only the processes whose environment names this copy's
configuration; anything else with the same PID file is left alone.

## What still reaches outside

- **Code folders**: a copied chat bound to a project folder still points to that real folder. A staging turn that
  writes files there writes the real files: use a new chat, or a scratch folder, for tests that write.
- **The internet**: web search and web pages stay on (they only read); a turn that searches the web does it for
  real (T54 saw a 4B model search the web for an attachment it was not allowed to read). For an offline test add
  `--set agent.permissions.web_search=deny --set agent.permissions.fetch_webpage=deny` at create.
- **Shared services**: Ollama, an already running ComfyUI, the models folder and the conda environments are the
  same ones the live instance uses (read only by design; models are never pulled by the copy).
- **A turn running at copy time**: a chat turn the live engine was running while the copy was made is found
  interrupted by the staging engine, which answers it about 20 s after start when it had not called a tool yet
  (`engine/agents/runs/auto_resume.py`, permissions denied). It writes only into the copy but uses the shared GPU:
  make the copy while nobody chats.
- **The person at the computer**: the copy shares the GPU with the live CarlEgid. Do not run model-heavy tests while
  someone chats there; `scripts/dev/client_matrix.py` waits while the live instance has a chat turn running.
- **Other testers**: the ports are one slot and the GPU is one card. Scripts that share this computer take
  `flock staging.lock` and then `flock gpu.lock` (always in that order, so two of them never wait on each other)
  and stop the copy before giving the locks back. Ollama also lets a model wait while another program's turn
  runs on it (`engine/llm/residency/external_turns.py`): with other programs busy on Ollama a first turn can
  wait minutes (T54 measured 5 min waits and a 20 min turn under load).

## Reusing it from scripts

`scripts/dev/client_matrix.py` (the T54 cross-client matrix) reads a staging copy's `STAGING.json`, refuses to run
when its engine is not running, and drives the web API, `/v1`, the terminal client, the VS Code-facing endpoints and
mcp-serve against it. `staging.environment()` gives the variables a subprocess needs to talk to the copy
(`CARLEGID_CONFIG`, `CARLEGID_LOCAL_CONFIG`, `CARLEGID_ENGINE_URL`, `CARLEGID_CLI_CONFIG`, `CARLEGID_HISTORY`,
`CARLEGID_STAGING`). The data-folder copy itself is in `scripts/dev/staging_copy.py`. If `start` fails (the engine
exits or does not answer), what it started is stopped again. Tests: `python -m pytest tests/tooling/test_staging.py`.
