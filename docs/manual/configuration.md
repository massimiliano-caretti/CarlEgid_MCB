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
| `remote_models.colibri.enabled`, `.vllm.enabled`, `.strata.enabled` | `false` | a colibrì, vLLM or Strata server you start yourself on this computer (loopback only) as chat models `<model>@colibri`, `<model>@vllm`, `<model>@strata`: nothing leaves this computer ([CLIENTS.md](../CLIENTS.md)) |
| `engines.selector` | `false` | per chat model and user, Auto or a manual engine (Ollama, llama.cpp, colibrì, vLLM, Strata); Auto = today's choice; colibrì / vLLM / Strata started and stopped (Strata: unloaded first) only when CarlEgid started them ([CLIENTS.md](../CLIENTS.md) "Choosing the engine") |
| `comfyui.base_url` | `http://127.0.0.1:8188` | images, video, music |

### Local GGUF models (`llamacpp.local_models`)

A GGUF file on this computer served by CarlEgid's own llama-server, without Ollama. Entries go in
`config/settings.local.yaml` (paths of one computer); every key is optional except `gguf`:

| Key | Meaning |
|---|---|
| `gguf` | the model file |
| `context` | its context (0 = `llamacpp.context`, else `ollama.num_ctx`) |
| `thinking` | `true` (default): the model may think; `false`: the server starts with `enable_thinking: false` (Qwen3.x templates) and the model list does not offer thinking. A turn that asks for thinking on or off still sends `chat_template_kwargs.enable_thinking` with its request |
| `n_gpu_layers` | `auto` (planned from the free VRAM; a MoE model is placed by the expert planner) or a number |
| `draft` | speculative decoding: `{type: dflash \| eagle3 \| simple \| mtp, path: draft.gguf, n_max, n_min}`. `type: mtp` with no `path` uses the multi-token-prediction head inside the model's own GGUF (`--spec-type draft-mtp`, no `--model-draft`); `n_max` / `n_min` = `--spec-draft-n-max` / `-n-min` (0 = `llamacpp.draft_max`, else llama.cpp's default, 3) |
| `mmproj` | vision projector (loaded while `llamacpp.vision` is on) |
| `adapters`, `default_adapter` | LoRA adapters, one name per adapter (`<name>-<key>`, `<name>-base`) |
| `same_as` | the Ollama model this GGUF is another file of (`same_as: qwen3.5:9b`): with `engines.selector` on it is that model's llama.cpp engine, measured by the engine calibration and proposed when clearly faster ([CLIENTS.md](../CLIENTS.md) "Another file of the same model") |

MTP (the head inside the GGUF) needs a llama.cpp build whose `--spec-type` lists `draft-mtp` (b13043 does, for
`qwen35`, `qwen35moe`, `qwen3next` and other architectures) and a GGUF that carries the head: its header has
`<arch>.nextn_predict_layers` > 0 and `blk.<last>.nextn.*` tensors. CarlEgid reads the header before the start and
leaves MTP off, with a log line, when the head is missing, when `llamacpp.parallel` is above 1 (MTP follows one
sequence) or when the build does not list it; the model then runs with prompt-lookup n-grams as any other. A model
with an MTP draft is text only: its `mmproj` is ignored with a warning (llama-server does not combine the two).

Two examples (Qwen3.5 9B with its MTP head; Qwen3.6 35B-A3B, a hybrid MoE, for coding agents):

```yaml
llamacpp:
  local_models:
    qwen3.5-9b-mtp:
      gguf: ~/00_MODELLI_LLM/Qwen3.5-9B-MTP/Qwen3.5-9B-Q4_K_M.gguf   # qwen35, nextn_predict_layers 1
      context: 32768
      thinking: true
      draft: {type: mtp}                 # the MTP head inside the GGUF, llama.cpp's default 3 tokens per step
      same_as: qwen3.5:9b                # Ollama's Q4_K_M of the same model: its llama.cpp engine (selector on)
    qwen3.6-35b-a3b:
      gguf: ~/00_MODELLI_LLM/Qwen3.6-35B-A3B/Qwen3.6-35B-A3B-UD-IQ4_XS.gguf   # qwen35moe, no MTP head
      context: 32768                     # KV only on its 10 full-attention layers: one expert layer fewer than 16k
      thinking: false                    # agent loops: thinking on 8 GB is very slow; a turn may still ask for it
```

Both chat templates write tool calls in the Qwen3-Coder XML form (`<tool_call><function=name><parameter=key>value
</parameter></function></tool_call>`). llama-server starts with `--jinja`; its Qwen3-Coder parser (b13043:
`common_chat_params_init_qwen3_coder`) returns OpenAI `tool_calls`, which CarlEgid turns into its own calls; a call
the model leaves in the text is read back by the agent loop's repair (`engine/agents/loop/tool_call_repair.py`).
The KV cache type is `llamacpp.cache_type` (`q8_0` by default). Measured speed, Ollama against the GGUF with and
without MTP: `scripts/bench/serve_speed_bench.py` (targets `raw-mtp`, `carlegid-mtp`).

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
