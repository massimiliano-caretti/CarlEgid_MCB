# Configuration

**The idea.** Every behaviour is a setting in one YAML file. `config/settings.yaml` holds the defaults (versioned,
commented line by line); `config/settings.local.yaml` (never versioned) holds this computer's changes and is merged
over it. Secrets are never in either file: they come from environment variables or `data/secrets/`.

## Minimal example: a smaller CarlEgid

```yaml
# config/settings.local.yaml
features:
  profile: coding          # full | minimal (chat, history, files) | coding (minimal + code, documents, memory) | custom
  disabled: [channels]     # switched off on top of any profile
```

Restart the engine; `GET /api/features` and Settings > Health show what runs. A feature that is off registers no
routes and no tools, and the interface hides its pages. The features are `core` (always on), `memory`, `knowledge`,
`coding`, `documents`, `desktop`, `voice`, `media`, `cameras`, `home`, `browser`, `api`, `channels`, `automations`,
`agents`, `mcp`, `backends` and `finetuning` (`engine/core/features.py`). A feature whose Python package is not
installed is reported unavailable instead of failing.

## Switches that are off

177 settings are off by default (2026-12-07). Each is listed with what it does, why it is off and the measurement that
would switch it on in [docs/OFF_FEATURES.md](../OFF_FEATURES.md), generated from the settings and
`eval/off_status.yaml`. Rule of the project: a feature that is not accepted is switched off, not deleted, so it can be
measured and switched on later. Treat one you switch on as experimental.

## Models and backends

| Setting | Default | Meaning |
|---|---|---|
| `ollama.default_model` | `qwen3.5:4b` | the chat model when nothing else is chosen |
| `router.enabled` | `true` | the "Auto" model sends multi-step work to a larger model |
| `llamacpp.local_models` | `{}` | GGUF files served by CarlEgid's own llama-server, without Ollama |
| `remote_models.enabled`, `.anthropic`, `.openrouter` | `false` | your own OpenAI-compatible endpoints or cloud providers as chat models: the conversation then leaves this computer |
| `remote_models.colibri.enabled`, `.vllm.enabled` | `false` | a colibrì or vLLM server you start yourself on this computer (loopback only) as chat models `<model>@colibri`, `<model>@vllm`: nothing leaves this computer ([CLIENTS.md](../CLIENTS.md)) |
| `engines.selector` | `false` | per chat model and user, Auto or a manual engine (Ollama, llama.cpp, colibrì, vLLM); Auto = today's choice; colibrì / vLLM started and stopped only when CarlEgid started them ([CLIENTS.md](../CLIENTS.md) "Choosing the engine") |
| `comfyui.base_url` | `http://127.0.0.1:8188` | images, video, music |

## What leaves this computer

By default the models run locally and the data stay in `data/`. These are the exceptions, each with its switch:

| What | When | Switch |
|---|---|---|
| web search, page fetches, deep research | when a request needs them (search engines through `ddgs`) | `agent.permissions.web_search`, `fetch_webpage` (default `auto`; set `ask` or `deny`) |
| location lookup by public IP (ipwho.is, ipinfo.io) | at start, refreshed at most hourly | `location.lookup: off` |
| weather (Open-Meteo), science databases | when a request needs them | the tools' permissions |
| Hugging Face search and downloads | only on the Model Hub page or a confirmed download | owner action |
| update check (GitHub) | when you press "Check for updates"; daily only with `updates.notify: true` | `updates.notify` |
| remote / cloud models | only when the owner enables and picks one | `remote_models.*` (off) |
| e-mail, calendar (CalDAV), chat channels, push notifications, connectors | only when configured | their sections (empty by default) |
| telemetry (OpenTelemetry, Prometheus) | only when enabled; never the message text | `telemetry.enabled` (off) |

## Updates

Settings > Updates (or `carlegid update [--check] [--yes]`) brings the installed copy to the latest version of the
repository's `main` branch; data migrations run by themselves. Details and the signed-release check:
[docs/UPDATES.md](../UPDATES.md).

## Reference

- Every setting, with its comment: `config/settings.yaml`; a template for the local file:
  `config/settings.local.example.yaml`; other paths: `CARLEGID_CONFIG`, `CARLEGID_LOCAL_CONFIG`.
- Health checks that read the configuration: `carlegid doctor`, Settings > Health.
- Backups: daily, `data/backups/` (the last 14), optional AES-256-GCM encryption (`backup.encrypt`).
