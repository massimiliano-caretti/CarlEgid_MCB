# Using CarlEgid from coding clients

CarlEgid's engine (port 8780) speaks three client protocols under `/v1`:

| Protocol | Endpoint | Typical clients |
|---|---|---|
| OpenAI Chat Completions | `POST /v1/chat/completions` | Continue, Cline, OpenCode, Open WebUI |
| OpenAI Responses | `POST /v1/responses` | Codex CLI (`wire_api = "responses"`) |
| Anthropic Messages | `POST /v1/messages` (+ `/v1/messages/count_tokens`) | Claude Code, Cline / Continue "Anthropic" providers |

`GET /v1/models` lists `carlegid` plus the installed Ollama models (OpenAI and Anthropic fields).

More OpenAI endpoints (request and response shapes of the OpenAI API's OpenAPI specification, version 2.3.0), on
the same keys, scopes and GPU queue:

| Endpoint | What answers |
|---|---|
| `POST /v1/completions` | legacy text completion: `carlegid` (the agent, the prompt as one message), a local GGUF alias, or an Ollama model |
| `POST /v1/embeddings` | CarlEgid's embedding model (`memory.embedding_model`; `carlegid` or `text-embedding-*` ask for it), float or base64 |
| `POST /v1/images/generations` | the ComfyUI image model of `generate_image`; `b64_json`, or a `data:` URL as `url`; n up to 4 |
| `POST /v1/images/edits` | the `edit_image` tool's ComfyUI edit (`comfyui.image_model`), multipart with no `Origin` header: one `image` (or `image[]` with one file; PNG, JPEG or WebP, at most 25 MB and 40 megapixels), an optional `mask` (a PNG of the image's size with an alpha channel: its transparent pixels are the area to edit), `prompt`, `n` up to 4, `size` (`auto` keeps the edit's own size, `<w>x<h>` resizes the result), `b64_json` by default or a `data:` URL as `url`, `output_format` png / jpeg / webp. Two or more images, a transparent `background` and `stream` are refused (400); no image model or ComfyUI not starting is a 503 |
| `POST /v1/videos` (+ `GET /v1/videos`, `GET`/`DELETE /v1/videos/{id}`, `GET /v1/videos/{id}/content`, `POST /v1/videos/{id}/remix`) | the ComfyUI video model of `generate_video` (`comfyui.video_model`), in the background: the video object comes back `queued`, then `in_progress` with `progress`, then `completed` or `failed` with `error`. JSON or multipart; `input_reference` (an image file, or a `data:` URL in JSON) is the start image. `seconds` is a whole number ("4", "8", "12"); longer than one clip of the model (`max_length` frames at `fps`: 10 s by default) is refused with the limit, never cut short. `size` keeps the asked shape at the model's own pixel area (`1280x720` -> `832x480`); the object reports the size actually made. `content?variant=video\|thumbnail\|spritesheet` streams the MP4, its first frame (WebP) or 10 frames (JPEG). `DELETE` stops a running video and forgets it; its files stay on disk. A remix keeps the source's size, length and start image (its first frame when it had none). Each account sees only its own videos; the list (`after`, `limit`, `order`) is kept in `<data>/v1_videos/videos.json` without the prompts, and a video unfinished at a restart is `failed` (`interrupted`); a network user's key makes one at a time (429) |
| `POST /v1/audio/speech` | the installed Piper / Kokoro voices (an unknown voice name reads with the default one); mp3, opus, aac, flac and pcm through ffmpeg, wav as made |
| `POST /v1/audio/transcriptions` | faster-whisper (multipart upload, no `Origin` header): json, text, srt, vtt, verbose_json with word times |

A request that needs the GPU while a person's chat turn runs waits for the turn (at most
`integrations.openai_api.gpu_wait_s`, then 503 with `Retry-After`); an image queues behind other generations. A key
bound to a project or a collection opens only the agent; a network user's key keeps the speech limits of
`server.network_*`. The speech model is never downloaded by the API (503 until the owner allows it).

**API monitor** (More > API monitor, owner only): the last `integrations.openai_api.monitor_size` (500) `/v1`
requests with endpoint, client, caller, model, status, time to the first token, total time, tokens and an error line,
and their totals per endpoint and model, kept in memory only and never with the prompt or the answer. It updates live
over Server-Sent Events, at most once a second.

Live check on a staging copy (2026-12-01, `docs/research/2026-12-01-tools_formats-live-checks.md`): speech and
transcriptions answered with the installed Piper voice and faster-whisper, shapes compared with the spec, every
request seen in the monitor's stream; the first speech call no longer stalls the engine. Still to run (GPU):
completions, embeddings and images. Not run: the official `openai` Python SDK (installed in no environment here; it
needs `pip install openai` with the owner's OK).

> **HTTPS (2026-11-06)**: the engine serves HTTPS signed by CarlEgid's local certificate authority. Node clients (Continue, Cline, OpenCode, Claude Code-compatible) trust it with `NODE_EXTRA_CA_CERTS=<data>/tls/authority/authority.pem`; Python and Rust clients (Aider, Codex) with `SSL_CERT_FILE` in a shell that only talks to CarlEgid, or install the authority system-wide (docs/LOCAL_CERTIFICATE.md). Settings > Integrations prints the exact lines.

## What each client supports

The same engine answers every client; what differs is who can approve an action and what the client can show.

| Client | An action that needs permission | Changing files | The proof of a patch | Inline completion |
|---|---|---|---|---|
| Web interface | a dialog in the page | yes; per-hunk Accept / Reject from the delivery report or `/changes`; a project's patch hunk by hunk (**Choose hunks…** on the board); **Undo the turn** / **Undo…** | delivery report; the Run page checks it again against the files now and lists the checks to run again | no |
| VS Code extension | a dialog in VS Code | yes; live diffs, per-hunk review; a project's patch hunk by hunk and its undo (**Show a project run by several agents**) | Testing view; the Run page (the same delivery lines, **Run the checks again**); the project tab | fill-in-the-middle with a small installed model that supports it; without one the status bar says so (owner's computer only) |
| Zed, JetBrains, Neovim, Emacs (`carlegid acp`) | the editor's dialog; no answer is a refusal | yes | the Run page | no |
| `carlegid ask` / `run` | the terminal's dialog; a non-interactive run refuses every dialog unless `--yes` (exit code 2) | yes, within `--permission-mode`; `carlegid project apply --hunks`, `project undo`, `delivery undo` | `--output-format json`; `carlegid delivery` (the same delivery lines, `recheck`); the Run page | no |
| `/v1` clients (Continue, Cline, OpenCode, Codex CLI, Claude Code) | no window to ask: refused unless `integrations.openai_api.auto_approve: true` | only what needs no dialog, or everything with `auto_approve` | the Run page in the browser | the client's own (CarlEgid's FIM is the VS Code extension's) |
| MCP clients (`carlegid mcp-serve`) | the client's elicitation; a client without it, or no answer, is a refusal | read-only by default; a tool that changes something only when named in `allow_modifying` | no | no |

A permission refused once is not asked again in the same turn for the same file or command, whichever tool tries it
(`agent.denial_memory`). The Run page (`GET /api/runs/<chat>/run/<run>`) compares the proof's files with the files
as they are when it is read: an edit made after the delivery (by hand, by a partial accept, by a later turn) turns
"current" into "stale"; `delivered_state` keeps the state at delivery.

**One delivery state (PC-8.13).** The Run view and a project's JSON carry `delivery`
(`engine/coding/verification/delivery_state.py`): `state`, `why`, `changed`, `rerun` (the checks to run again),
`files`, `partial`, `recheck` and `undo` (the restore point). The browser, VS Code and `carlegid delivery` /
`carlegid project show` draw the same lines from it (`interface/js/utils/delivery_lines.js`, a byte-identical copy in
the extension, the same words in `integrations/cli/carlegid_cli/delivery.py`; `tests/clients/test_delivery_parity.py`
checks it), so a session resumed in another client shows the same state and evidence
([the manual](manual/capabilities.md#the-same-delivery-view-in-the-browser-vs-code-and-the-terminal)).

## Two kinds of model

- **`carlegid`**: the full CarlEgid agent answers, with its own tools, memories and models. The
  conversation appears in CarlEgid's history. The client's own tools are not used. Header
  `x-carlegid-effort: fast | normal | deep | heavy` sets the effort (otherwise it follows the client's
  reasoning setting); `x-carlegid-conversation: <id>` continues a specific chat.
- **Any Ollama model name** (e.g. `qwen3-coder:30b`): the request goes to that local model **with the
  client's tools** (function calls are mapped to and from Ollama). The context window is chosen by
  CarlEgid's memory planner, never smaller than the request needs. A request that cannot fit even the model's
  largest context is refused with HTTP 400 in the client's own error format ("Prompt is too long: ...";
  OpenAI chat completions: code `context_length_exceeded`) instead of being silently cut at its start; CarlEgid
  never trims the client's history itself.

Names that are not installed (e.g. `claude-sonnet-4-5`) can be mapped in `config/settings.yaml`:

```yaml
integrations:
  openai_api:
    model_aliases:
      "claude-*": qwen3-coder:30b       # glob -> installed model
```

## Security (same rules for every /v1 route)

- Without `integrations.openai_api.api_key` only requests from this computer are accepted. With the local owner
  proof on (`server.local_owner_proof`, on by default with `lan_access`; [configuration](manual/configuration.md))
  "this computer" also means the `X-CarlEgid-Local-Proof` header with the key of `data/run/local_owner.key`: the
  `carlegid` CLI, the VS Code extension and the Python client (given `engine_dir`, or `CARLEGID_LOCAL_KEY_FILE`)
  send it by themselves, and a program that has only an API key slot may put the same key there
  (`Authorization: Bearer <key>`, as `carlegid start AGENT` does); any other program uses an API key. A request
  from this computer that lacks the proof gets a 401 that says so (and names the header and the key file), not the
  network's "set integrations.openai_api.api_key".
- With an `api_key`, clients must send `Authorization: Bearer <key>` (Anthropic clients may also send
  `x-api-key: <key>`).
- Actions of the `carlegid` agent that need permission are **denied** (there is no window to approve
  them) unless `integrations.openai_api.auto_approve: true`.
- **Per-user keys** (Settings > Integrations > API keys) work alongside the key above, from this computer and
  from the local network (never from the Internet): `gk_...`, shown once, stored as a hash, with an optional
  expiry, one-click revoke and "last used". The turn runs as the key's user (a network user's key gets that user's
  restricted turns) within its scope: `full`, `chat` (only the local models, not the agent), `no_tools`,
  `read_only`, `project` (one project), `collection` (answers only from one of your collections: no tools, no
  memories, "Documents only"), `trigger` (only `POST /v1/triggers/<automation id>`, see below). An unknown,
  expired or revoked `gk_` key is refused also from this computer.

### Starting an automation from n8n / Home Assistant

Turn on "It can be started from the local network" in the automation dialog, create a key with scope
`trigger` for it, then `POST http://<CarlEgid>:8780/v1/triggers/<automation id>` with
`Authorization: Bearer gk_...` and `Content-Type: application/json`. The JSON body (at most
`integrations.triggers.max_payload_bytes`) reaches the agent as quoted untrusted data, never as instructions;
requests are rate limited per automation (`integrations.triggers.max_per_minute`). Answer: `202` with the chat id.
A retrying sender adds `Idempotency-Key: <its event id>` (or `X-CarlEgid-Delivery`): the same key for the same
automation within `integrations.triggers.dedupe_window_s` (600 s) starts nothing and answers `200`
`{"started": false, "duplicate": true, "conversation_id": <the first run's chat>}`; an empty or overlong key is a
`400`.

### Signed webhooks at the end of an automation

Owner only, off until `integrations.webhooks.enabled: true`. Add the endpoint in Settings > Integrations >
Webhooks (a local-network address only when allowed explicitly; CarlEgid's own ports never), then tick it in the
automation dialog. Each POST carries `X-CarlEgid-Event`, `X-CarlEgid-Delivery`, `X-CarlEgid-Timestamp` and
`X-CarlEgid-Signature: v1=<hex HMAC-SHA256(secret, "<timestamp>.<raw body>")>`: recompute it with the secret shown
at creation and refuse timestamps older than 5 minutes. Payload: event (`automation.completed` /
`automation.failed`), automation id and title, status, chat id; the report (secrets masked) only if the endpoint
allows it. Up to `max_attempts` tries on network errors, 429 and 5xx; redirects are not followed.

## Codex CLI (Responses API)

`~/.codex/config.toml`:

```toml
model = "qwen3-coder:30b"          # or "carlegid" for the full agent
model_provider = "carlegid"

[model_providers.carlegid]
name = "CarlEgid"
base_url = "https://127.0.0.1:8780/v1"
wire_api = "responses"
# env_key = "CARLEGID_API_KEY"     # only when integrations.openai_api.api_key is set
```

The route is stateless by default: Codex sends the whole conversation each time. `previous_response_id` and
`conversation` are refused with HTTP 400. Function tools and Codex's freeform (`custom`) tools such as
`apply_patch` are supported.

Stored responses are an opt-in (`integrations.openai_api.stored_responses: true`, off by default): a request with
`"store": true` is kept under an opaque random id for `stored_responses_days` (30) days, at most
`stored_responses_max` (200) per account; `previous_response_id` continues it; `"background": true` (with
`"store": true`, not with `stream`) answers at once with `"status": "queued"`, and `GET /v1/responses/{id}` and
`POST /v1/responses/{id}/cancel` (a JSON body, also `{}`) read and stop it. An `Idempotency-Key` header returns the
first response to a repeated request. Another account's id, or another key's id for a scoped key, answers 404. A
response still running when the engine stopped is reported `failed` with the error code `interrupted`.
`conversation` stays unsupported. Codex with `store = false` is unaffected by the switch.

Context compaction is another opt-in (`integrations.openai_api.compaction: true`, off by default; off, the
operation answers 404). `POST /v1/responses/compact` with `model`, `input` (or `previous_response_id` when stored
responses are on) and the same `tools` the conversation uses runs the chat compactor once and answers with one item
`{"type": "compaction", "id": ..., "encrypted_content": ...}`. Put that item at the head of the next request's
`input`, followed by the new items: the server replaces it with the summary, the last user message and every tool
call still waiting for its output (unresolved checks, pending permissions). The item is signed by the server (a key
in the data folder), bound to the caller's account, the model and the tool list, and valid for 7 days; it is
readable, not encrypted. A changed, foreign, expired or mismatched item is refused with 400 and the code
`compaction_invalid`, `compaction_foreign`, `compaction_expired`, `compaction_model_mismatch` or
`compaction_tools_mismatch`; an item that is not at the head of `input` gets `compaction_position`. The item is the
only trim point: every continuation from the same item sends the model the same prefix, byte for byte. A request
without the item is unchanged and makes no compaction call.

Batches are an opt-in too (`integrations.openai_api.batches: true`, off by default; off, every batch route answers
404). `POST /v1/batches` takes `endpoint` (`/v1/chat/completions` or `/v1/responses`), `completion_window: "24h"`
and the requests as `input`, the JSONL text (or the same lines as a JSON list), or as a multipart upload with `file`
and `endpoint`; `input_file_id` is refused, because `/v1/files` keeps fine-tuning files only. Each line is
`{"custom_id", "method": "POST", "url", "body"}` with a local model (not `carlegid`, and without `stream`,
`background`, `store` or `previous_response_id`); a wrong line refuses the whole batch with its line number. The
requests run one at a time, after any chat turn in progress or /v1 request waiting for one, and are kept on disk:
after a restart the finished results stay, a request with a result never runs again, and one cut by the stop runs
again (twice at most, then it fails with the code `interrupted`). `GET /v1/batches/{id}` gives the status and
`request_counts`; `GET /v1/batches/{id}/output` gives one JSONL line per finished request, in the input's order,
also while the batch runs; `POST /v1/batches/{id}/cancel` keeps the finished results and fails the rest with
`batch_cancelled`. Another account's id, or another key's id for a scoped key, answers 404. With
`integrations.openai_api.event_webhooks` naming webhook endpoints of Settings > Integrations > Webhooks (and webhooks
on), the owner's batches and background responses send a signed `batch.completed`, `batch.failed`, `batch.expired`,
`batch.cancelled` or `response.completed` (`.failed`, `.cancelled`, `.incomplete`) event when they end: its stable
event id, type, time and `data` `{"id", "status"}` only. A failed delivery is retried at most 5 times, from 30 s to
1 h apart, also after a restart, and re-sends the same stored event: a retry never runs the model again.

A WebSocket transport is another opt-in (`integrations.openai_api.responses_websocket: true`, off by default; off,
the handshake is closed with code 4404). A program (no `Origin` header, the same key rules as HTTP) connects to
`wss://127.0.0.1:8780/v1/responses` and sends one JSON object per text frame:

| Message | Effect |
|---|---|
| `{"type": "response.create", "request_id": "r1", ...}` | a new stream; the other fields are the `POST /v1/responses` body |
| `{"type": "response.fork", "stream_id": ..., "input": ...}` | a new stream from an own stream's input and finished output, then the new input |
| `{"type": "response.steer", "stream_id": ..., "text": ...}` | a message for an agent (`carlegid`) turn, taken in at its next safe point |
| `{"type": "response.cancel", "stream_id": ...}` | stops that stream only; idempotent |
| `{"type": "stream.resume", "stream_id": ..., "cursor": n}` | after a reconnect: the events after `n` (`-1`: all those kept) |

Every frame of a stream carries `stream_id` and `cursor` (0, 1, 2 ... without gaps). A stream starts with
`stream.created` (echoing `request_id`), then sends the SSE route's events with the same types, fields and order,
and always ends with `stream.ended` (`status`: completed, failed, cancelled or incomplete). A steer is acknowledged
with `response.steer.accepted`, then `response.steer.applied` when the turn took it in, or
`response.steer.not_applied` when the turn ended first (the chat keeps it as a message); a local model's stream has
no safe point (`steer_unsupported`). A dropped stream keeps running: reconnect and resume from the last cursor you
read, nothing runs twice. Bounds: `responses_websocket_streams` (4) streams running at once per caller (account and
key), 32 kept, 4,096 events kept per stream (an older cursor gets a `stream.snapshot` of the response so far), 8
steers waiting per stream; a stream with no connection for `responses_websocket_resume_s` (600) seconds is cancelled
or forgotten. Only the same account and key can resume, steer, cancel or fork a stream: for anybody else it is
`not_found`. Errors come as `{"type": "error", "error": {"code": ..., "message": ...}}`. `background` is refused (a
stream already runs on its own); `store` works as on HTTP when stored responses are on.

## Claude Code (Anthropic Messages API)

```bash
export ANTHROPIC_BASE_URL=https://127.0.0.1:8780
export ANTHROPIC_AUTH_TOKEN=local          # the api_key when one is set, any text otherwise
export ANTHROPIC_MODEL=qwen3-coder:30b     # or carlegid
export ANTHROPIC_DEFAULT_HAIKU_MODEL=qwen3:8b   # background tasks: a small local model (or use model_aliases)
claude
```

Claude Code sends a large system prompt and many tool definitions: use a model with a large context
window (the model menu lets you choose it, see below) and with tool support.

### One command instead: `carlegid start AGENT`

`carlegid start claude | opencode | pi | codex | aider | qwen [--model NAME] [-- agent arguments]` starts that agent
in the current folder, already pointed at the running engine (integrations/cli/carlegid_cli/agents.py): the address,
key and HTTPS trust come from the same data as Settings > Integrations, the key only in the agent's environment
(never on its command line), the user's own agent configuration untouched (pi gets CarlEgid's own agent folder).
The model is `--model`, else the model guide's installed coding choice; Claude Code's background model is the same
one, so a small GPU loads one model. Nothing is installed: `carlegid start --list-agents` shows which are. `carlegid
start` with no agent still starts CarlEgid.

## Local models and fine-tuning from the terminal

- `carlegid run NAME:TAG [question]`: one answer, or the chat, with that local model (also served at `/v1` under its
  name). A model that is not installed is shown with its size, licence, fit on this machine and the free disk; only
  a typed `yes` runs `ollama pull` (`--yes` does not count; without a terminal the command is printed instead).
- `carlegid train --base-model DIR --data DIR [--config FILE|NAME] [--set KEY=VALUE ...] [--plan | --resume H |
  --stop H | --catalog]`, `carlegid export HANDLE [--route] [--checkpoint final|latest|best|NAME] [--quantize] [--run]`
  and `carlegid list-checkpoints [HANDLE]` call the running engine's Training routes, the same operations as the
  Training page and the chat's `finetune_run` / `finetune_read`: the same checks, the same one-GPU queue, and the same
  confirmation (`--yes` or `[y/N]` on the terminal) before a start, a resume or an export that runs. With the engine
  off they refuse; they never start an engine of their own. `--json` prints the engine's answer.

### A colibrì server as a local backend (`remote_models.colibri`, off by default)

colibrì (`coli serve`) is a separate program that serves models on this computer with an OpenAI-compatible API
(`/v1/chat/completions`, `/v1/models`, health at `GET /health`, default API port 8000). CarlEgid can use a running
colibrì server as one more local backend: its models appear in the model menu as `<model>@colibri`. CarlEgid does not
install or build colibrì, and starts it only with the engine selector on ("Choosing the engine" below);
nothing about its speed on this computer has been measured yet.

1. Start colibrì yourself, on the loopback address: `coli serve` (API on `http://127.0.0.1:8000`). With a key, export
   it first (`export COLI_API_KEY=...`) in the shell that starts both programs.
2. Switch it on: Settings > Models > "colibrì server (on this computer)", or in `config/settings.local.yaml`:

   ```yaml
   remote_models:
     colibri:
       enabled: true
       url: http://127.0.0.1:8000/v1    # loopback only: any other address is refused
       api_key_env: COLI_API_KEY        # only when colibrì was started with a key; "" = no key
   ```

3. Pick a `<model>@colibri` model for the chat. The panel shows whether the server answers now and its models.

What CarlEgid does with it: before reading its model list it asks `GET /health` (2 s at most); a server that is not
running lists nothing and is logged once, not at every refresh. Tool calls are sent. Its models are never picked by
the automatic router and never offered to users connected from the network; a confidential chat does not ask before
sending, because nothing leaves this computer. A chat with a missing or stopped server ends with the error; it never
falls back to another model.

Reasoning: its models think when CarlEgid would let an Ollama model think (the effort, adaptive thinking in coding
turns). colibrì reasons only when asked, so a request that thinks carries `reasoning_effort` from the turn's effort
(Low `low`, Medium `medium`, High and Max `high`) and a request that does not carries `enable_thinking: false` (the
lowest effort on the families that cannot switch reasoning off). The reasoning comes back apart from the answer.

The GPU: colibrì loads and holds its model in the GPU and RAM itself, and CarlEgid cannot see or unload it. While a
colibrì answer runs, an image / video / music generation waits for it (the GPU coordinator's shared use), a
fine-tuning run is asked to pause and an idle llama-server of another model is stopped at the start of the turn. What
CarlEgid cannot prevent: Ollama or llama-server loading another model beside it (a side call, a delegation on another
model), because it does not know how much memory colibrì holds. Do not run a colibrì model and a llama-server or
Ollama model on the GPU at the same time: use colibrì for the chat, or stop `coli serve` before going back to the
other models. The model menu marks `@colibri` models like the other endpoints ("leaves this computer"), although
colibrì runs here.

### A vLLM server as a local backend (`remote_models.vllm`, off by default)

vLLM (`vllm serve`) serves a Hugging Face model folder on this computer with an OpenAI-compatible API
(`/v1/chat/completions`, `/v1/models` with `max_model_len`, health at `GET /health`). CarlEgid uses a running vLLM
server exactly like colibrì above (engine/llm/backends/openai_compatible/local_server.py): loopback address only,
health first, its models as `<model>@vllm` (the name is vLLM's `--served-model-name`), tool calls on, never the
automatic router or network users, no confidential-chat dialog, the GPU coordinator's shared use and the chat's
priority over a fine-tuning run. CarlEgid does not install vLLM; it starts and stops it only with the engine selector
on ("Choosing the engine" below).

1. Start vLLM yourself, on the loopback address and port 8787. The command tested on this machine (the shared
   `carlegid_vllm` environment, an 8 GB GPU):

   ```bash
   ~/miniforge3/envs/carlegid_vllm/bin/vllm serve <model-folder> --host 127.0.0.1 --port 8787 \
       --served-model-name <name> --gpu-memory-utilization 0.85 --max-model-len 8192 \
       --enable-auto-tool-choice --tool-call-parser hermes --reasoning-parser qwen3
   ```

   `--enable-auto-tool-choice --tool-call-parser hermes` give the tool calls (Qwen models; another family needs its
   own parser), `--reasoning-parser qwen3` separates the thinking from the answer. With `--api-key KEY` (or
   `VLLM_API_KEY` in its environment), export the same variable in the shell that starts CarlEgid. vLLM is ready when
   it logs `Application startup complete` (`curl http://127.0.0.1:8787/health` answers 200).
2. Switch it on: Settings > Models > "vLLM server (on this computer)", or in `config/settings.local.yaml`:

   ```yaml
   remote_models:
     vllm:
       enabled: true
       url: http://127.0.0.1:8787/v1    # loopback only: any other address is refused
       api_key_env: VLLM_API_KEY        # only when vLLM was started with a key; "" = no key
       context_window: 0                # 0 = vLLM's max_model_len from its model list
       vision: false                    # true only for a multimodal model: images are then sent to it
   ```

3. Pick the `<name>@vllm` model for the chat. The panel shows whether the server answers now and its models.
4. Stop it with Ctrl+C in its terminal (or `kill` its process) before going back to the Ollama / llama-server models.

The GPU: vLLM reserves its share of the GPU memory (`--gpu-memory-utilization`, here 85 %) when it STARTS and keeps
it until it stops, whether it answers or not. On the 8 GB card it cannot share the GPU with an Ollama or llama-server
model: one of them fails to load or runs out of memory. Start vLLM for a vLLM chat and stop it before using the other
models (an image / video / music generation still waits for a vLLM answer to end, but it cannot free vLLM's memory).
A chat with a stopped server ends with the error (it names `vllm serve`); it never falls back to another model.
With the engine selector on (next section), CarlEgid can also start and stop vLLM itself.

### A Strata server as a local backend (`remote_models.strata`, off by default)

Strata (`strata serve`, github.com/Niko1221/Strata, MIT) serves one model on this computer with an OpenAI-compatible
API (`/v1/chat/completions`, `/v1/models`, health at `GET /health`, which also says whether the model is loaded).
CarlEgid uses a running Strata server exactly like colibrì and vLLM above
(engine/llm/backends/openai_compatible/strata.py): loopback address only, health first, its model as `<model>@strata`
(the run config's `model_name`), tool calls on, never the automatic router or network users, no confidential-chat
dialog, the GPU coordinator's shared use and the chat's priority over a fine-tuning run. Strata also speaks
Anthropic's `/v1/messages`; CarlEgid does not use it. CarlEgid does not install Strata or download its models; it
starts it only with the engine selector on ("Choosing the engine" below).

A Strata model is a **run config**: `strata launch` writes `strata-<model>.json` into
`~/.local/share/strata/install` (its engine program, the model file after `--native` or `--model`, the served
`model_name`, its tokenizer). A run config made with `--model-path <gguf>` reads your own GGUF where it is, so it can
serve the same weights as Ollama or llama.cpp; a Strata pack (a `.strata` file, Strata's own quantisation such as
SQ-10) is another file of the model, never the same weights. The engine itself is a Strata component
(`"exe": "component:strata-inkling"`), found in `~/.local/share/strata/components` (`STRATA_COMPONENTS_DIR`
overrides it): CarlEgid needs no variable of its own for it.

1. Start Strata yourself, on the loopback address and port 8797 (8780-8789 are CarlEgid's ports, 8790-8795 another
   program's):

   ```bash
   ~/strata/bin/strata serve --profile ~/.local/share/strata/install/strata-<model>.json \
       --host 127.0.0.1 --port 8797 --offline
   ```

   `--offline` keeps Strata's own MCP servers, tool programs and remote image fetches off (CarlEgid runs the tools);
   Strata refuses a run config with MCP servers or `before_load` commands under it. `--plan` prints what would start
   without loading anything. With a key (in the run config or `STRATA_API_KEY`), export the same variable in the
   shell that starts CarlEgid.
2. Switch it on: Settings > Models > "Strata server (on this computer)", or in `config/settings.local.yaml`:

   ```yaml
   remote_models:
     strata:
       enabled: true
       url: http://127.0.0.1:8797/v1    # loopback only: any other address is refused
       api_key_env: ""                  # STRATA_API_KEY when Strata was started with a key; "" = no key
       context_window: 0                # 0 = the context its model list reports, else ollama.num_ctx
       vision: false                    # true only for a run config with images on
   ```

3. Pick the `<model>@strata` model for the chat. The panel shows whether the server answers now and its models.

Reasoning: its models think when CarlEgid would let an Ollama model think. A request that thinks carries
`reasoning_effort` from the turn's effort (Low `low`, Medium `medium`, High and Max `high`), a request that does not
carries `reasoning_effort: "none"`; the reasoning comes back apart from the answer.

The GPU: Strata loads its model at the first request and holds it, but unlike colibrì and vLLM it can give the memory
back without stopping: `POST /unload` (the server keeps running and answers `"loaded": false` on `/health`; the next
request loads the model again). When CarlEgid needs the GPU for another engine, a Strata server **it started** is
unloaded first and stopped only when it cannot unload (an error, `unsupported`). While a request is still running it
answers `busy`: CarlEgid asks again until `engines.stop_timeout_s` and then reports it, never stopping a server in the
middle of an answer, and starts nothing beside it. A Strata server you started by hand is never unloaded or stopped by CarlEgid: stop it
(Ctrl+C) before going back to the Ollama / llama-server models, as with colibrì. A chat with a stopped server ends with the
error; it never falls back to another model.

### Choosing the engine (`engines.selector`, off by default)

The same chat model can often be served by more than one program. The engine selector lets each user choose, per chat
model, **Auto** or one engine: Ollama, llama.cpp (CarlEgid's own `llama-server`), colibrì, vLLM or Strata. With
`engines.selector: false` (the default) nothing changes: no choice is read, no engine is started.

**Auto** is CarlEgid's choice of today (Ollama, or llama.cpp for a model switched on for it in Settings > Models),
and it never changes by itself: a faster engine is only proposed (below). Once the owner accepts a proposal, Auto may
use that engine for these weights, turn by turn, while the latest measures still find it faster and only when the
switch pays (the engine that holds the GPU now, the cold start of the other, counted over a few turns).

**Calibration** (`engines.calibration`, on with the selector). While the GPU stays free (`engines.calibration_idle_s`,
600 s: no chat turn, no generation, no fine-tuning run, no scheduled task, no other program on the GPU), CarlEgid
measures the engines that serve the SAME weights of a model in use (the default model, the models with a chosen
engine, the models used lately). Each engine is loaded from cold `engines.calibration_cold_runs` times (2: the cost of
a switch, from the start to its first answer), then answers `engines.calibration_repeats` rounds (3) of three short
prompts, other questions each round and the same ones for every engine, so an engine that copies its earlier answer
is not measured faster than it writes (time to the first token, tokens per second written and read); the cold and warm numbers are kept
apart, each as a median and a 95th percentile, with the conditions they were taken under (context, free VRAM, what
else was loaded, the computer). Every answer is checked: an empty one, one that is only an end-of-sequence or special
token, one too short to time, an error, a timeout or an out-of-memory never counts as a speed; a first answer that
ends at once is asked again with another prompt (the model is not broken), and a measure that fails is recorded with
its reason and never replaces the last valid one. Auto reads the warm medians for the speed and the cold median for
the switch. One model at a time; today's engine first. A turn, a
generation or another program on the GPU stops the measure at once: what it started is stopped (a colibrì / vLLM
server only when the calibration started it, with the configured start command; a Strata server of CarlEgid's is
unloaded; a server you started is used as it is), and what it measured is kept. A measure is taken again after
`engines.calibration_max_age_days` (30), at once for a new engine version (for Strata: its Terminal's folder or an
engine component installed under `~/.local/share/strata/components`) or another computer (the last valid measure of
each computer is kept), and a failed one after a day; a measure of an older CarlEgid (one answer per prompt) is taken
again and used until then. The results are in `data/engine_calibration.json` (versioned; a file of a newer CarlEgid is ignored and never
rewritten). Its system job ("Engine calibration") is added at the engine's start only when the calibration is on
and either the selector is on or a `llamacpp.local_models` entry declares a `draft` (below): switched on later, it
starts at the next start; switched off, it stops at once.

**Drafters** (`llamacpp.draft_rule`, on by default). With no engine left to measure, the same job measures the
drafters of CarlEgid's llama-server: with the selector on, every model's (a DFlash or other draft file, an MTP head,
prompt-lookup n-grams); with it off, only the drafts declared in `llamacpp.local_models` (the default n-grams alone
never start a GPU measure). Each model once without and once with its drafter, two short fixed prompts per kind of
request (chat and free text, code, code edit, quoting a long context). A drafter then stays on only for the kinds
where it writes at least `llamacpp.draft_min_gain` (10%) more tokens per second, and is not loaded when it stays below
that for every kind. llama.cpp b13043 cannot switch a drafter per request, so the choice is made when llama-server
starts, by the kind of the request that starts it, and a running server is never restarted for it; a `/v1` request
with tools (OpenCode, Hermes, pi, Codex through `/v1/responses`) counts as code, one without tools takes the mean of
the kinds. Changing the model or the engine stays a proposal. Results in `data/drafter_gain.json`, shown per local
model in Settings > Models (llama.cpp) and in `GET /api/llamacpp` (`drafters`, `local_models[].drafter`);
[configuration.md](manual/configuration.md) has the details.

**Proposals.** An engine is proposed when it writes at least 15% faster, its first token is not later (5% + 50 ms of
noise), it reads the prompt no more than 10% slower, and its slower cold start is won back within 5 turns. Accepting
writes the owner's own choice for the model (as `PUT .../engine`); dismissing it means it is not proposed again until
an engine's version changes. An accepted engine that later measures slower is marked `still_faster: false` and Auto
stops using it.

**Same weights only.** Two engines serve "the same model" only when they read the same file, never another
quantisation:

| The model | Served by | How CarlEgid knows it is the same file |
|---|---|---|
| an Ollama model | Ollama, llama.cpp | llama.cpp reads Ollama's own blob |
| a GGUF of `llamacpp.local_models` (in `~/00_MODELLI_LLM`) | llama.cpp, Ollama, colibrì | same file, or same size and same quick fingerprint (the first and last MiB) as the Ollama blob or the GGUF a colibrì import names |
| a colibrì import (`coli import <gguf>` -> `<name>.colibri/gguf.json`) | colibrì, and the engines of its GGUF | its `gguf.json` names the GGUF and its size |
| a vLLM model (a Hugging Face folder) | vLLM only | vLLM reads safetensors, not a GGUF: never offered for a GGUF model |
| a Strata run config made with `--model-path <gguf>` | Strata, and the engines of its GGUF | the file after `--native` / `--model` in its `args` is that GGUF (same file, or same size and fingerprint) |
| a Strata pack (`.strata`, e.g. SQ-10) | Strata only | another quantisation: never the same weights (but see `same_as` below) |

**Another file of the same model (`same_as`).** The one exception is yours to declare: a GGUF of
`llamacpp.local_models` with `same_as: <ollama model>` (e.g. Unsloth's Qwen3.5-9B Q4_K_M with its MTP head for
Ollama's `qwen3.5:9b`) becomes that model's llama.cpp engine: chosen by hand, or measured against Ollama by the
calibration (a group of its own: the measures of Ollama's file are kept apart) and proposed when clearly faster.
Only your word says it is the same model: the files' own names disagree (that Ollama blob calls itself "Source", based
on "Qwen3.5 9B Base") and a fine-tune of the same shape would pass any test of the header. CarlEgid checks that the
answers keep their quality, else the GGUF is not used for the model (one line in the log): a speculative draft (its
MTP head or a draft file: it changes no answer at temperature 0, every drafted token is checked by the model), no
adapter applied, the model's tools and thinking, the same architecture and the same quantisation type (Q4_K_M and
Q4_K_M; another one, IQ4_XS or Q8_0, is another model, never a speed proposal), a file of about the same size. Two
files of one type may still mix their tensors differently, so the proposal says that the answers may differ
slightly; a twin without the vision projector (an MTP model is text only) says so too, and a message with attachments
then stays on the model's usual engine. A model already switched on for llama.cpp (`llamacpp.models`) keeps its own
file. The engine menus mark such an engine "(another file of the model)", with the reason in its tooltip.

**A Strata pack of the same model (`remote_models.strata.same_as`).** A Strata pack is another quantisation (SQ-10 is
neither Q4_K_M nor any GGUF type), so its answers are NOT of the same quality as the GGUF's: it is never offered by
itself. You may still declare it, `same_as: {<Strata model_name>: <Ollama or llamacpp.local_models model>}` (e.g.
`{inkling-2-mini-sq-10: <your Inkling-2-Mini GGUF entry>}`): it then becomes that model's Strata engine, chosen by
hand or measured by the calibration (a group of its own, keyed by both files) and proposed when faster. Everywhere it
appears (the engine menus, the proposal) CarlEgid says in plain words that it is another file in another
quantisation and that a faster measure is a change of quality as well as of speed. Nothing switches until you
accept.

**Manual choice.** The turn uses that engine. colibrì, vLLM and Strata are started when they are not running
(below); the chat then answers with the server's name of the same weights (`<id>@colibri`). When the engine cannot
serve the turn (not installed, other weights, a start that failed, llama-server out of memory) the turn goes on as
today and a status line in the chat says why. colibrì, vLLM and Strata are never offered to users connected from the
network.

**Starting colibrì, vLLM and Strata.** One GPU engine at a time on an 8 GB card: before a start CarlEgid frees the
other server it started (a Strata server is unloaded with `POST /unload` and keeps running; colibrì and vLLM, which
cannot give their memory back, are stopped), stops its own llama-server when idle (never in the middle of a request:
then nothing starts) and asks Ollama to unload its own models (never another program's: then nothing starts). The
unload must be confirmed: Ollama's own list shows nothing left on the GPU and, with an NVIDIA card, the free VRAM has
grown by what those models held, within 20 s; otherwise nothing starts and the turn goes on with Ollama, the reason in
its status line. Then it runs the start command on the loopback address and the port of the server's `url`, and waits
until `GET /health` answers AND the server lists the model it was started for (`engines.start_timeout_s`, 600 s; a
server listing another model is stopped and reported). Then it proves the server can serve a turn: the file its
model list names for the model (vLLM's `root`) must be the one it was started with, and one real request in the turn's
own format (one tool, thinking off, 16 tokens) must generate; a server that refuses tool calls (vLLM without
`--enable-auto-tool-choice`), errs or answers nothing is stopped and the turn goes on with the reason. The outcome is
in `GET /api/engines` (`owned.ready`). A model of colibrì, vLLM or Strata whose server is stopped is not refused by
the chat: CarlEgid starts its server for it (with "Auto" too); `GET /api/models/{model}/engine` says where a model
stands (`state`: configured, startable, loaded, ready) and, for each engine, the name it serves the weights as
(`target`) and their identity (`weights`: the same token for the same bytes). Every request record of
`GET /api/system/metrics-live` says the engine requested, the engine that answered, the real model, a fallback and
its reason (`requested_model`, `requested_engine`, `fallback`, `fallback_reason`, `weights`), and the turn's trace
has an "engine" decision. A Strata server it unloaded is used again without a start: the GPU is freed the same way
first, and its next answer loads the model. A start that exits or does not answer in time is
stopped and the turn goes on with Ollama. A server it started that is still running but no longer answers (for
`engines.stop_timeout_s`) is stopped before a new start, so two servers never hold the GPU. A turn answered by Ollama
or llama.cpp gives back the GPU of the server CarlEgid started (Strata unloads, colibrì and vLLM stop; a busy Strata
is left alone). CarlEgid unloads and stops
ONLY the processes it started itself (their pid and start time are in `data/engines/owned.json`; their output in
`data/engines/<name>.log`): `SIGINT` to the process group, `SIGTERM` after `engines.stop_timeout_s`; a server you
started by hand is used when it serves the wanted model and is never unloaded or stopped. The engine's shutdown stops
the servers it started.

With `engines.runtime_coordinator: true` (off by default, RT-2) one coordinator handles every runtime: Ollama,
llama.cpp, colibrì, vLLM, Strata and the GPU helpers (embedding, reranker, Docling / Parakeet, background jobs). Each
has a state (stopped, starting, loading, ready, busy, draining, suspended, unloading, failed, recovering, unknown) and
declared capabilities (suspend, resume, unload, stop). Every model request is counted per runtime while it streams,
and a turn's engine is reserved until the turn ends, tools included: a runtime answering a request is waited for
(`engines.stop_timeout_s`) and never cut, one another turn uses is not moved at all. A release counts only once the
runtime confirms it and the free VRAM is steady and enough for the next model (vLLM: its `--gpu-memory-utilization`
share of the card); otherwise nothing starts and the turn re-plans: the busy server that serves the same weights
answers it, or it goes on with a status saying why. A server that fails before serving gives the turn back to the
engine that served the model last. Before a start, the port must not be taken by another program; the program a
server really is (after any wrapper's exec) is recorded once it answers and checked before any signal. Off, everything
works as described above.

With `engines.native_suspend: true` as well (off by default, RT-8) the coordinator gives the GPU back by the cheapest
action each engine has natively, chosen on what was measured on this machine: llama-server is started with
`--sleep-idle-seconds` at its idle limit (when the build lists it, b13043 does) and may then stay asleep instead of being
stopped; Strata's `POST /unload` is weighed against a stop the same way. vLLM is only ever stopped, as before: its own
sleep mode needs its development API, so CarlEgid never starts it with that API open and never asks it to sleep
(owner's decision, 2026-12-19); colibrì is stopped too. For each
engine and model it compares the action now plus its way back (the wake, the reload, or the measured cold start of
RT-5) and picks another action than before only when all its numbers were measured and it is clearly cheaper (10% and
0.5 s); never while a request runs; a suspend counts only once the process's own GPU memory is measured down (else it
is stopped), and one that leaves too little for the next model is stopped after all and remembered. Every action and
every wake is timed into `data/engines/native_suspend.json`; `GET /api/engines` shows the table, the costs and the last
decisions under `runtime.native_suspend`. With no measures yet everything happens as before.

Four throughput options of CarlEgid's llama-server (RT-9), each off by default, each byte-identical to before when
off, and each waiting for its measurement on this machine (RT-10):
- `engines.llamacpp_router`: llama-server in llama.cpp's own router mode (b13043 lists `--models-preset`,
  `--models-max`, `--models-memory-margin`, `--no-models-autoload`) instead of one server per model. CarlEgid writes the
  preset from its catalogue (`data/engines/llamacpp_router/preset.ini`: each model's weights, draft, chat template, KV
  type and catalogue context, never its own VRAM plan: llama.cpp's `--fit` places each load), gives the reserve it
  keeps on the GPU as the memory margin, lets it keep two models and loads one only when asked. A swap leaves the
  previous model to llama.cpp, which unloads the least recently used one when the next would not leave the margin
  free; an idle stop, a generation that needs the GPU or the engine's stop ends the whole router. A build without
  router mode, a model the preset cannot describe, a larger context than the catalogue's or an unmeasured GPU: the
  usual server, as before.
- `engines.adaptive_parallel`: more slots than `llamacpp.parallel` only where the last start of the same model left
  the measured room for their measured KV cache (`data/engines/adaptive_slots.json`), at most four; a slot count that
  failed (start, out of memory, crash) is never used again.
- `engines.drafter_per_task` (with `llamacpp.draft_rule`): a drafter (MTP, DFlash) is kept for a kind of turn only
  where its measured net gain is above zero, counting the time before the first token as well as the generation, its
  extra VRAM measured with it; not measured that way, the draft rule decides as before.
- `engines.param_autocalibration`: each start uses the last good threads, batch, ubatch, flash attention, KV type and
  layer split found for its build, weights and GPU (`data/engines/param_tuning.json`) by a bounded search that changes
  one option at a time and keeps only measured gains with the same answers to four check questions. The search runs
  only when the GPU campaign or the calibration starts it with the GPU free, never by itself; a failure goes back to
  today's options.

With `engines.total_time_selector: true` (off by default, RT-6) "Auto" no longer asks only which engine decodes
faster: among today's engine and the engines you accepted, it picks the one that finishes THIS turn first, counting the
wait for running requests, giving the GPU back, the cold load (the calibration's median), the first token, reading the
prompt (only the new part on the engine that holds the chat's prompt cache), writing the answer and the likely
restarts of an engine that failed recently (a penalty that fades). The prompt is estimated from the chat's last
request plus the new message; the answer's length from the last turns of the same kind (chat, coding, reasoning,
documents, tools, agents) in the live metrics, 400 tokens until there are three. An engine that lacks what the turn
needs (tools, pictures, thinking, a large enough context) is never compared. It does not jump back and forth: the
engine holding the model is left only for at least 10% and 0.5 s less per turn, is kept at least 120 s once switched
to, and an agent's turn keeps to it more firmly (25%) when it reads the same weights. Each decision is in the turn's
"engine" decision with its numbers (`selection`), and each request record of `GET /api/system/metrics-live` then
carries its `task_kind` and `turn`. A manual engine is always used as chosen.
Every start of a server CarlEgid runs itself (its llama-server, colibrì, vLLM, Strata) is measured from its parts
(`engines.load_profile`, on: it only reads, RT-5): how much of the weights was already in the page cache (sampled, and
how much of it was evicted), what the load read from the disk and how fast, its major page faults, the free memory and
the memory stalls during it, the phases its own log prints (llama-server's timestamped lines, vLLM's "Loading weights
took"), and its first request (prompt tokens and time, and the disk reads during it). `GET /api/engines` "loads" gives
per model the load seconds (median, p95), the causes the numbers show (`cold_cache`, `slow_disk`, `memory_pressure`,
`gpu_transfer_or_init`, `lazy_weight_reads`, `long_first_prompt`) and the switch they point to, never changed by
itself. With `engines.page_cache_warm: true` (off by default) the GGUFs whose loads were cold are read back into the
page cache while CarlEgid is idle, within `engines.page_cache_budget_mb`, stopped at once by a chat or a request and
never under memory pressure.

```yaml
engines:
  selector: true
remote_models:
  colibri:
    enabled: true
    url: http://127.0.0.1:8788/v1                          # the port CarlEgid starts it on
    model_path: ~/colibri-models                           # one .colibri folder, or a folder of them
  vllm:
    enabled: true
    url: http://127.0.0.1:8787/v1
    model_path: ~/00_MODELLI_LLM/<hugging-face-folder>
    model_id: <name>                                       # its --served-model-name ("" = the folder's name)
  strata:
    enabled: true
    url: http://127.0.0.1:8797/v1
    model_path: ~/.local/share/strata/install              # one run config (strata-<model>.json), or a folder of them
    model_id: ""                                           # "" = the run config's model_name
    same_as: {}                                            # {<Strata model>: <model>}: a pack, declared by you
```

The start commands default to the ones tested on this machine (`remote_models.<name>.start_command`, run without a
shell; `{model_path}`, `{model_id}`, `{host}`, `{port}` are filled in): colibrì
`cd ~/colibri/c && /usr/bin/python3 ./coli serve --model {model_path} --host {host} --port {port} --model-id {model_id}
--ctx 16384 --gpu auto --auto-tier`, vLLM the `vllm serve` command above, Strata
`~/strata/bin/strata serve --profile {model_path} --host {host} --port {port} --offline` (`model_path` is then the
run config serving the wanted model, picked by its `model_name`).

The routes (owner only unless noted):

| Route | What it does |
|---|---|
| `GET /api/engines` | each engine: installed, switched on, running, its models, VRAM when known, the process CarlEgid owns |
| `POST /api/engines/{colibri,vllm,strata}/start`, `.../stop` | start (the other GPU models leave first) / stop one CarlEgid started |
| `GET /api/models/{model}/engine` (every user) | the user's own choice, today's engine, each engine's option with its reason when unavailable and `other_file` when it reads another file of the model |
| `PUT /api/models/{model}/engine` (every user) | `{"engine": "auto" \| "ollama" \| "llamacpp" \| "colibri" \| "vllm" \| "strata"}`; refused (409) when off or when that engine cannot serve the model |
| `GET /api/engines/proposals` | the calibration (running, last run, why it stopped) and its proposals, the open ones first |
| `POST /api/engines/proposals/{id}/accept`, `.../dismiss` | the owner's answer; refused (409) when off or already decided |

The choices live in `data/engine_preferences.json` (per user; Auto is never stored).

**The coding model.** The same page proposes, on its "coding" row, another coding model (`router.agent_model`) when
the coding bench (`scripts/bench/run_coding_bench.py --suite v2`, `data/bench/results.jsonl`) measured one on this
computer that clearly beats the current one: the latest complete v2 run of each model (every task of
`bench/suite_v2`, CarlEgid's harness, the same setup and time budgets, this machine's hardware, the two runs at most
30 days apart), at least 20 tasks graded in both, at least 5 more passed, no more false "done" claims, a one-sided
exact McNemar test p <= 0.05 on the tasks only one of the two passed, and at most twice the median seconds per task;
the model installed (Ollama or `llamacpp.local_models`) and fitting the GPU plus the usable RAM (the memory planner's
estimate at a 32k context). Nothing changes until `POST /api/models-and-engines/coding-proposal/{id}/accept` (owner
only: `router.agent_model` written into `config/settings.local.yaml` after a backup, and given to the running router);
`.../dismiss` hides it until a new run of either model. The answers are in `data/coding_model_proposal.json`. Runs
measured in another copy (a staging copy) are brought in with `scripts/bench/import_bench_results.py`.

Reasoning with vLLM: as with colibrì, its models think when CarlEgid would let an Ollama model think. Each request
that decides it carries `chat_template_kwargs: {"enable_thinking": true | false}` (a template without that switch
ignores it; Qwen3 thinks by default); no `reasoning_effort` is sent. Serve the model with its Hugging Face tokenizer:
vLLM's Mistral tokenizer mode (`--tokenizer-mode mistral`) refuses `chat_template_kwargs`. Strata takes
`reasoning_effort` instead, `none` when the turn does not think (its section above).

### Fine-tuning with the OpenAI API (`/v1/files`, `/v1/fine_tuning/jobs`)

A program written for OpenAI's fine-tuning API runs unchanged against CarlEgid (owner only: a client on this computer,
or an admin account's full key; a read-only key may read). The job is a Training page run: it is started by the same
`finetune_run start` (model file scan, one GPU job at a time, VRAM kept for the chat model, disk margin, heat /
energy / time caps, pauses for the chat), or it joins the page's queue, and it is listed on the Training page.

```python
from openai import OpenAI
client = OpenAI(base_url="https://localhost:8780/v1", api_key="local")       # a key only when one is set
file = client.files.create(file=open("train.jsonl", "rb"), purpose="fine-tune")
job = client.fine_tuning.jobs.create(model="Qwen/Qwen2.5-0.5B-Instruct", training_file=file.id,
                                     hyperparameters={"n_epochs": 2}, suffix="brief")
client.fine_tuning.jobs.list_events(job.id)            # lifecycle + one "metrics" event per logged step
```

- **Files**: `POST /v1/files` (`purpose="fine-tune"`, the chat format `{"messages": [...]}`, `tools` kept, `developer`
  read as `system`, text parts joined) is checked line by line at once: a bad line is refused with its number and
  why, never accepted and failed later. Images (vision: on hold), preference pairs (DPO: on hold) and `weight: 0`
  turns are refused, never dropped in silence. `DELETE` moves the file to the Trash.
- **Jobs**: `validating_files` (the dataset importer: duplicate count, split, the base model's own token lengths,
  card and manifest), `queued`, `running`, `paused`, `succeeded`, `failed`, `cancelled`. `cancel`, `pause` (a
  checkpoint first) and `resume` go through `finetune_run stop` / `resume`. `n_epochs`, `batch_size` (gradient
  accumulation over the plan's micro-batch), `learning_rate_multiplier` (x 2e-4) and `seed` map onto the run; once
  planned the job reports the values it trains with. CarlEgid's own options go in `carlegid` (`rank`, `max_seq`,
  `lora_alpha`, `log_to`, ... and the import's `validation_ratio`, `dedupe`).
- **Results**: `/events` and `/checkpoints` carry the logged train / valid loss, learning rate and gradient norm of
  each step; a succeeded job has OpenAI's step-metrics CSV as its result file. `fine_tuned_model` is the name of the
  run's Ollama export once one finished (Training page > Export): CarlEgid names only a model it really serves. The
  job's `carlegid` object holds the live step, loss, tokens/s, ETA, energy, memory and temperatures.
- `model` is a base model the Training page lists (its name or folder); nothing is downloaded.

### Vector stores and file search (`integrations.openai_api.vector_stores`, off by default)

With the switch on, `/v1/vector_stores` puts CarlEgid's document collections behind OpenAI's vector-store shape. A store
is a collection of the key's account (`POST /v1/vector_stores {"name"}`); `POST /v1/vector_stores/{id}/files`
(multipart `file`, at most 64 MB) saves the file in the store's own folder (`data/vector_stores/<collection>`) and starts
the usual indexing job; `GET .../files/{file_id}` answers `in_progress`, `completed` or `failed` (with the import
report's reason); `POST .../search {"query", "max_num_results"}` runs the Documents panel's hybrid search and returns
passages with their citation (`file_id`, `filename`, `score`, `attributes.location`). The collection's sharing applies
on every call: a group with read access searches, its owner or a writing group adds files, and an account outside it
(or a reader just removed from the group) gets 404, as for a store that does not exist. Off, every route answers 404.

### Python sessions and code_interpreter (`integrations.openai_api.python_sessions`, off by default)

With the switch on, a local model answering `/v1/responses` can run Python on this computer: add `{"type":
"code_interpreter", "container": {"type": "auto"}}` to `tools` and the model is offered one function,
`code_interpreter {code}`. Each call it makes runs in a persistent kernel of the caller's account (the chat's
`python_session` kernel, with its sandbox, memory and CPU limits, the time limit of one call `agent.command_timeout_s`
and its 30-minute idle reaper; network off, no GPU) and its result goes back to the model, at most 8 runs per
response. Each run is an output item `{"type": "code_interpreter_call", "status", "code", "container_id", "outputs":
[{"type": "logs", "logs"}, {"type": "image", "url"}], "files": [...]}`: the logs are the kernel's own words, `files`
lists what the run wrote in the working folder. Pass `"container": "<container_id>"` (or send the earlier
`code_interpreter_call` back in `input`, or continue with `previous_response_id`) and the next request finds the same
variables. `POST /v1/python_sessions` makes a session first; `POST /v1/python_sessions/{id}/files` (multipart `file`,
at most `python_sessions_upload_mb`, 50 MB) puts a file in its working folder; `GET /v1/python_sessions/{id}` lists
its files; `GET /v1/python_sessions/{id}/files/{file_id}` downloads one (always as an attachment); `DELETE
/v1/python_sessions/{id}` releases it now. A session unused for `python_sessions_expire_minutes` (20) is released: its
kernel closed and its folder removed; at most `python_sessions_max` (4) per account (429 past it). A session runs only
when the sandbox isolates it (bubblewrap or a container backend), otherwise nothing runs and the run's item is
`failed` with the reason in its logs; the engine reads and writes the session's folder only through descriptors that
never follow a link (Linux and macOS: elsewhere the routes stay off). Another account's session or file, and an
expired one, answer 404; a key bound to a project or a collection is refused. The `carlegid` model keeps its own
`python_session` and ignores the tool. Off, every route answers 404 and the tool reaches no model, as before.

## Continue

`~/.continue/config.yaml`:

```yaml
models:
  - name: CarlEgid agent
    provider: openai
    model: carlegid
    apiBase: https://127.0.0.1:8780/v1
    apiKey: local                  # the api_key when one is set
  - name: Local coder (via CarlEgid)
    provider: anthropic
    model: qwen3-coder:30b
    apiBase: https://127.0.0.1:8780/v1/     # trailing slash: Continue appends "messages"
    apiKey: local
```

## Cline

Settings → API Provider **OpenAI Compatible**: Base URL `https://127.0.0.1:8780/v1`, API key `local`
(or the configured key), Model ID `carlegid` or an Ollama model name. The **Anthropic** provider also
works with "Use custom base URL" = `https://127.0.0.1:8780`.

## OpenCode

`opencode.json`:

```json
{
  "$schema": "https://opencode.ai/config.json",
  "provider": {
    "carlegid": {
      "npm": "@ai-sdk/openai-compatible",
      "name": "CarlEgid",
      "options": { "baseURL": "https://127.0.0.1:8780/v1", "apiKey": "local" },
      "models": { "carlegid": {}, "qwen3-coder:30b": {} }
    }
  }
}
```

## Scripts and CI (`carlegid ask` / `run` headless)

The `carlegid` command (integrations/cli/carlegid_cli, `carlegid <command> --help`) runs one turn without a terminal
UI, like `claude -p`. `ask`, `run` and `chat` take these flags (carlegid_cli/headless.py):

| Flag | What it does |
|---|---|
| `--allowed-tools RULES` | allow rules of this request: names (`Read`, `run_shell`, `mcp__github`) or Claude Code rules (`"Bash(git status:*)"`, `"Read(src/**)"`, `"WebFetch(domain:example.com)"`); repeatable, or comma / space separated |
| `--disallowed-tools RULES` | deny rules of this request; a whole-tool deny takes the tool out of the turn |
| `--permission-mode ask\|accept_edits\|plan\|full` | `ask` (default): the engine's dialogs; `accept_edits`: file edits inside the project need no dialog (allow rules `Edit(./**)`, `Write(./**)`, `NotebookEdit(./**)`); `plan`: the chat's plan mode (read-only tools, the answer is a plan); `full`: the chat's "approve all" |
| `--system-prompt TEXT`, `--append-system-prompt TEXT` | instructions appended to CarlEgid's system prompt (a section of its stable part); they never replace it |
| `--max-turns N` | at most N agent steps in the turn (only lowers the engine's limit) |
| `--model NAME` | the model of the turn |
| `--cwd DIR` | run in DIR: the chat's code folder (unless `--project` names another) and the base of relative paths |
| `--continue` / `-c`, `--resume ID` / `--chat ID` | continue the last CLI chat / the chat ID |
| `--fork-session` | with `--continue`, `--resume` or `--chat`: the turn goes into a fork of that chat made at its last message; the original stays as it is |
| `--worktree` | the chat works in an isolated git worktree of its code folder (`--project PATH` or `--cwd`) from its first turn; the end of the run prints the branch, the changed files and how to merge or discard them |
| `--remote TARGET` | the chat works on a folder of another computer over SSH from its first turn: `host:/path`, `user@host:/path`, `ssh://user@host/path` or a name of `remote_workspace.folders`; the host must be in `remote_workspace.hosts`. A host seen for the first time shows its key's fingerprint: the terminal chat asks, the other commands need `--accept-host-key SHA256:...` (never `--yes`). [The manual](manual/capabilities.md#working-on-another-computer-ssh) |
| `--output-format text\|json\|stream-json` | `text` (default); `json`: one object at the end (`type: "result"`, `result`, `conversation_id`, `exit_code`, `is_error`, `denied`, `interrupted`, `error`, `stats`); `stream-json`: every SSE event of the turn as one JSON line (as `--json`) |
| `--output-schema FILE`, `--image FILE`, `--yes` | the final answer as JSON following a schema; an attachment; every plain dialog approved |

The rules travel on `POST /api/chat` as `permission_rules` ({allow, deny, ask}) and join the chat's other rule
sources as "this request" (engine/security/permissions/request_rules.py) until the chat's next turn. They can only
restrict, or allow within the existing policy: deny > ask > allow over every source (a settings or project deny
always wins), and an allow skips only a plain dialog, never the dialogs that always ask (pushes, PRs, e-mails and the
other outward actions, package installs, the destructive confirmation, hardware actions, sensitive files, paths
outside the project, a network user's restrictions). A network user's allow rules are dropped. Entries that are not
rules are refused with 400 before the turn starts. `system_prompt_append` and `max_steps` are the other two fields;
pass the same instructions on every turn of a chat to keep the prompt cache (the REPL does).

Exit codes: `0` the answer completed (a call refused by a deny rule fails, the turn goes on), `1` an error (engine
not reachable, error in the turn, interrupted, an answer that does not follow `--output-schema`, a stream that closed
before the end of the turn), `2` a permission request was denied (non-interactive runs deny every dialog unless
`--yes`), or a usage error before anything ran; `carlegid review`: `3` a confirmed high finding.

A turn ends with its `done` event. When the stream closes before it (the connection dropped), the CLI follows the
turn again while the engine still runs it (`GET /api/chat/{id}/stream`, as the web page reconnects; nothing is shown
twice), shows the answer the engine saved when the turn ended meanwhile, and otherwise prints the chat's id with an
error (exit code 1): never an empty success (carlegid_cli/turn_follow.py).

```bash
carlegid run --cwd . --permission-mode accept_edits --allowed-tools "Bash(pytest:*)" \
  --disallowed-tools "Bash(git push:*)" --max-turns 30 --output-format json "make the failing test pass"
```

### The terminal chat (`carlegid chat`)

`carlegid chat` takes the same flags and keeps one chat open; a line starting with `/` is a command. Each command
calls the engine's own route, the one the web interface and VS Code call, so the checks are the same: your chats
only, nothing while an answer is running, and what writes asks you to type `yes` first
(carlegid_cli/session_commands.py).

| Command | What it does |
|---|---|
| `/new`, `/list`, `/switch <id\|number>` | a new chat, the recent chats, another chat |
| `/fork [title]` | go on in a new chat copied up to the last answer; this chat stays as it is |
| `/project <name\|path>`, `/model [name]`, `/effort <level>`, `/plan` | the code folder or project, the model, the effort, plan mode |
| `/continue`, `/dismiss` | resume, or forget, the work a shutdown interrupted |
| `/commands` | the file commands, skills and workflows of the project and yours (`.claude/commands`, `.agents/skills`...) |
| `/<name> [arguments]` | runs one of them: the engine resolves it as in the web composer (its `allowed-tools` only narrow the turn; every permission is asked as always). A command of this table keeps its name |
| `/worktree [start\|status\|merge\|discard]` | the chat in an isolated git worktree; `merge` writes the changed files into your folder (a restore point first) and `discard` moves the copy to CarlEgid's trash, each after `yes` |
| `/rewind [point]` | the restore points of the file changes, newest first; with a point, its files go back to before it after `yes` (the later turns' changes too) |
| `/compact` | the conversation summarised now; the messages stay in the history |
| `/tasks [stop <id>]` | the chat's background tasks (running, exited, failed, stopped) and their output file; stop one |
| `/remote [TARGET\|off]` | where the chat works and the sandbox there; with a target the chat moves to that remote folder (an unknown host's fingerprint is asked), `off` brings it back to this computer |
| `/help`, `/quit` | this list; exit (also Ctrl+D) |

### Many tasks at once (`carlegid batch`)

`carlegid batch` runs a list of coding tasks on one git repository, each in its own chat and its own git worktree,
as many at once as the machine allows (carlegid_cli/batch.py; the engine side is engine/coding/batch/ and
engine/integrations/forge/batch_items.py):

```bash
carlegid batch tasks.txt --project ~/code/app                  # one prompt per line (# comments skipped)
carlegid batch tasks.jsonl --summary result.json               # {"prompt": ..., "title": ...} or {"issue": 12}
carlegid batch --issue 12,14 --project ~/code/app --open-prs   # issues of the repository, draft pull requests
carlegid batch tasks.yaml --jobs 1 --permission-mode accept_edits --allowed-tools "Bash(pytest:*)"
```

- **Each item**: a new chat on the project; a worktree on its own branch `carlegid/batch-<batch>-<n>-<title>` made
  from the last commit (your uncommitted work stays out, your folder is never touched); one headless turn, the same
  request as `carlegid run`; then one local commit of what it changed on that branch, with its diff stat and the
  tests CarlEgid recorded (never what the model says). An issue is read with `gh` / `glab` (your own sign-in) and
  given to the model as quoted, untrusted data; its chat is marked tainted, so sensitive actions ask.
- **Pull requests only with `--open-prs`**: for each item that is done and has a commit, the branch is pushed (refused
  if it adds something that looks like a secret) and a DRAFT pull request is opened ("Closes #N" for an issue).
  Without the flag every item ends as a local branch: `git log -p <branch>`.
- **Permissions**: the same as every headless run. Nobody answers a dialog here, so whatever the engine would ask is
  denied (the item ends `denied`, exit code 2) unless your rules allow it: `--allowed-tools`, `--disallowed-tools`,
  `--permission-mode`, or `--yes` (as in `carlegid run`; a destructive action is still refused).
- **Sandbox**: with `sandbox.session_container` on, each item's commands run in its own container (one per chat);
  otherwise in the usual sandbox (bubblewrap).
- **The queue**: `GET /api/coding-batches/capacity` measures how many items may run at once: the batch model's
  server slots plus one (the model stays busy while another item runs its tests), the free RAM (MemAvailable minus
  4 GB, divided by 1.5 GB per session, or `--session-ram-mb`), the engine's free turn slots
  (`server.max_parallel_turns`); the free VRAM is reported. `--jobs` lowers the count, never raises it. On one GPU
  with one Ollama slot that is 2. Before another item starts beside running ones the RAM is measured again.
- **Progress**: one line per change on stderr, and a BATCH line in `carlegid monitor` (items ended, failed, denied,
  the running ones' branches; "no news" when the CLI stopped reporting).
- **Ctrl+C**: the queued items do not start and the running turns are stopped (a second Ctrl+C leaves at once);
  the summary still lists every item. Worktrees are kept: `carlegid chat --resume <chat>`, then `/worktree discard`,
  removes one (the branch stays).
- **Result**: a table on stdout, or with `--json` the summary (also saved with `--summary FILE`): per item its
  `state` (done, denied, failed, stopped, not_started), `branch`, `worktree`, `commit`, `files`, `insertions`,
  `deletions`, `tests` ({status, runs}), `pr_url`, `error` and the final answer; plus the measured `capacity`.
  Exit codes: `0` every item done, `2` a permission was denied (or a usage error), `1` an item failed or was stopped.

### One goal, several agents (`carlegid project`)

`carlegid project` drives a project run by several agents (carlegid_cli/project.py; the engine side is
engine/agents/projects/ and `/api/projects/agents`): `new`, `list`, `show`, `run`, `stop`, `reopen`, `apply`. A
project id can be shortened to its first characters, as in `git`. The tasks of one project overlap with the rule of
the batch queue above (model slots, free RAM, free turn slots), with one model generation at a time
(`agent.project_gpu_generations`). `run --wait` follows it until it ends; `show --diff` prints the combined patch;
`apply` asks before writing (`--yes` does not ask) and is refused while the patch has conflicts; `reopen <id> <task>
--rebase` runs the later task of a conflict again on top of the other one's changes. Running and applying use this
computer: only its owner can. In `carlegid chat` and the ACP editors `/agents-board [id]` shows the same project and
task ids, and so does `/board [id]` unless the folder has its own command or skill named `board`, which then wins
(the same rule in the browser chat and VS Code);
the details are in [the manual](manual/capabilities.md#projects-run-by-several-agents).

### GitHub Actions

integrations/github-action is a composite action running `carlegid ask` / `run` headless with these flags as inputs
(`prompt`, `model`, `permission-mode`, `allowed-tools`, `max-turns`, `output-format`, `engine-url`, `token`...) and
the answer as outputs (`result`, `json`, `conversation-id`, `exit-code`). The engine never listens to the Internet,
so it runs on a self-hosted runner of the owner's computer; integrations/github-action/README.md has the setup and
examples/review-pr.yml a "review this PR" workflow that posts the review with `gh` in its own step (the action never
pushes or comments by itself). examples/issue-to-pr.yml turns a labelled issue into a draft pull request; the rest of
the loop (the evidence tied to the PR's exact commit, CI failures compared with the base, a bounded targeted fix)
runs in a CarlEgid chat on that branch, every push and comment asking first: see
[the manual](manual/capabilities.md#from-an-issue-to-a-pull-request-and-back-from-ci).

## Python scripts (`carlegid_sdk`)

integrations/python-client/carlegid_sdk (README there; the design is docs/SDK_PLAN.md) gives scripts the same
options as typed Python: `query()` and the `CarlEgidClient` session yield typed messages (assistant text, tool use,
tool result, permission request, a result with usage and duration), the permission callback `can_use_tool` answers
the chat's dialogs through `POST /api/permissions/{id}` (never a destructive one), and custom tools written in Python
reach the agent as an MCP server the SDK hosts on 127.0.0.1: `POST /api/chat` `mcp_servers` registers it for that
chat's turn only (engine/integrations/mcp_chat.py: owner only, loopback Streamable HTTP only, every call asks).

The SDK has its own semantic version (1.0.0; the README's "Versioning" says what a major, minor or patch step means
for scripts). Its public API is frozen in integrations/python-client/public_api.json:
tests/clients/test_sdk_public_api.py fails on a removal or an incompatible change, and checks every route the SDK
calls against docs/openapi.json and every event field it reads against docs/stream_events.schema.json
(`python scripts/dev/sdk_public_api.py --write` records an addition after a minor bump). Runnable examples (run a
task, stream events, approve a permission step, batch): integrations/python-client/EXAMPLES.md.

## Zed, JetBrains, Neovim, Emacs (Agent Client Protocol)

`carlegid acp` runs CarlEgid as an ACP agent on stdin/stdout (JSON-RPC, one message per line). The editor starts
it; each editor session is a CarlEgid chat whose code folder is the editor's working folder (and which belongs to the
CarlEgid project whose folder contains it). CarlEgid's permission dialogs appear in the editor; no answer, a
cancelled dialog or an unknown option is a refusal, and a destructive action offers only "Yes, do it" / "No".

The editor can reopen an earlier thread (`session/load`, carlegid_cli/acp_sessions.py): CarlEgid replays that chat's
messages into the editor and the next prompt goes on in it (a chat with no code folder gets the editor's folder; one
that has its own keeps it; another user's chat is refused). After a new or reopened session the editor's "/" menu
lists the file commands, skills and workflows of the project and yours (`available_commands_update`): choosing one
sends `/<name> [arguments]` and the engine resolves it as in the web composer. `/compact` is there too: it summarises
the conversation without a turn of the model.

A folder of another computer: `carlegid acp --remote host:/path` (add `--accept-host-key SHA256:...` once for a host
seen the first time) binds every new or reopened session to that remote folder instead of the editor's one; an editor
can also choose per session with `"_meta": {"carlegid": {"remote": "host:/path"}}` in `session/new` /
`session/load`. The tool calls then carry no editor locations (the paths are on the other computer).

Zed (`~/.config/zed/settings.json`):

```json
{ "agent_servers": { "CarlEgid": { "type": "custom", "command": "carlegid", "args": ["acp"], "env": {} } } }
```

JetBrains (`~/.jetbrains/acp.json`): the same `agent_servers` entry without `"type"`. Without the `carlegid` launcher
(scripts/install/install_cli.sh) use CarlEgid's Python: `"command": "<python>", "args": ["-m", "carlegid_cli", "acp"]` with
`"env": {"PYTHONPATH": "<CarlEgid>/integrations/cli"}`.

## Any MCP client (CarlEgid's tools as an MCP server)

`carlegid mcp-serve` offers a subset of CarlEgid's tools to an MCP client over stdio (JSON-RPC, one message per line,
standard library only). It runs only while a client has started it. The tools come from `integrations.mcp_serve` in
settings.yaml: by default a read-only set (read_file, list_directory, find_files, search_code, file_outline,
inspect_file, git_status / git_diff / git_log, search_documents, chart_check, pdf_info); a tool that can change something is offered only
when it is also named in `allow_modifying`. Fine-tuning (D116): name `finetune_read` (plan, status, list, compare, checkpoints) and
`finetune_run` (start, resume, stop; also in `allow_modifying`, start / resume confirmed by the client's dialog), e.g.
`tools: [finetune_read, finetune_run]`, `allow_modifying: [finetune_run]`; both return structuredContent. CodiCEBooks (`codicebook: true`, off by default): `notebook_list`, `notebook_read` (cells with their outputs, each output saying whether it ran on this machine or was only stored in the file) and `notebook_runs`; `notebook_edit` and `notebook_run` only when `allow_modifying` names them, each asked every time; `notebook_run` keeps the notebook's rules (`interface.notebook_kernel` on, the notebook allowed by the owner, a cell the destructive guard flags stops the run). Every call runs through CarlEgid's own permission path (policies, path
rules, destructive guard, deletion guard, protected paths, audit log, secret masking). Permission dialogs are asked to
the client with MCP elicitation; a client without elicitation, or no answer, means a refusal. The calls of a session
share one CarlEgid chat ("MCP: <client>") whose code folder is the folder the server was started in (`--folder`).
Protocol revisions 2024-11-05 to 2025-11-25 (the `initialize` handshake) are served, and the stateless 2026-07-28
while `integrations.mcp_serve.revision_2026` is true (the default). Arguments are always checked against the tool's
schema (an invalid call is an `isError` result from 2025-11-25, JSON-RPC -32602 before); a tool that declares an
output schema returns a conforming `structuredContent`. Settings and annotations: README "Tools and MCP";
details: docs/TOOL_MODEL.md "MCP import and export".

```json
{ "mcpServers": { "carlegid": { "command": "carlegid", "args": ["mcp-serve", "--folder", "/path/to/project"] } } }
```

### Over local HTTP (Streamable HTTP)

The same server also speaks the MCP Streamable HTTP transport, for clients that connect to a URL instead of starting a
program. It is off until the owner turns it on, and every request needs one of the owner's API keys (or, with
`http_oauth` on, an OAuth sign-in the owner approved: "Signing in with OAuth" below):

1. In settings.yaml (or settings.local.yaml): `integrations: {mcp_serve: {http: true}}`. The address is
   `http_host: 127.0.0.1`, `http_port: 8789`; a network address is refused unless `http_allow_network: true`.
2. Settings > Integrations > API keys: make a key with scope `full` (the offered tools, every dialog asked through the
   client) or `read_only` (only the tools that change nothing). Any other scope, or another user's key, is refused.
3. Start it: `carlegid mcp-serve --http --folder /path/to/project` (or `--http 127.0.0.1:9000`); Ctrl+C stops it.

```json
{ "mcpServers": { "carlegid": { "type": "http", "url": "http://127.0.0.1:8789/mcp",
                                "headers": { "Authorization": "Bearer gk_..." } } } }
```

Claude Code: `claude mcp add --transport http carlegid http://127.0.0.1:8789/mcp --header "Authorization: Bearer
gk_..."`. What it checks on every request: the Host header must be one of the server's own addresses and an Origin
header (a web page) must be listed in `http_origins` (both against DNS rebinding); `Content-Type: application/json`
only; the key is checked by the engine and remembered 15 s (a revoked key stops within that time). `initialize` opens
a session (`Mcp-Session-Id`, at most `http_sessions`, an idle one closes after an hour; DELETE ends it); a `tools/call`
answers as an event stream that carries its permission questions (elicitation) before the result; the stateless
revision 2026-07-28 needs no session. GET has no standalone stream (405). Code: integrations/cli/carlegid_cli/
mcp_http.py, mcp_http_session.py.

#### Signing in with OAuth (instead of copying a key)

A client that supports the MCP authorization spec (2025-06-18 onward; the same rules in 2025-11-25 and 2026-07-28)
can sign in without a key: it asks, you approve it once in CarlEgid, and it gets short-lived tokens that you can
revoke. Off by default; API keys keep working beside it.

1. In settings.local.yaml: `integrations: {mcp_serve: {http: true, http_oauth: true}}`, then start
   `carlegid mcp-serve --http` as above (it says "OAuth sign-in on").
2. In the client, add only the address, with no header: `http://127.0.0.1:8789/mcp` (Claude Code: `claude mcp add
   --transport http carlegid http://127.0.0.1:8789/mcp`).
3. The client opens your browser: CarlEgid's interface shows "An MCP client asks to use CarlEgid" with the name the
   client gives itself (not verified), the address the browser returns to (a warning when it is not this computer),
   the tools (read only, or full when the client asked for it) and how long the permission lasts (one day to a year,
   30 days proposed). Approve or Deny; closing the dialog denies. You must be signed in as the owner.
4. Settings > Integrations > "MCP clients signed in with OAuth" lists the approved clients; Revoke signs one out
   within 15 seconds.

How it works (CarlEgid is its own small authorization server, on the same address as /mcp):

- A request without a token gets `401` with `WWW-Authenticate: Bearer resource_metadata="http://127.0.0.1:8789/
  .well-known/oauth-protected-resource/mcp", scope="mcp:read mcp:full"`. That document (RFC 9728, also at the root
  well-known path) names this server's `/mcp` as the resource and this origin as the authorization server, whose
  metadata (RFC 8414, `/.well-known/oauth-authorization-server`) gives `/authorize`, `/token`, `/register` (dynamic
  client registration, RFC 7591) and `/revoke` (RFC 7009).
- Clients are public (no secret): authorization code with PKCE, S256 only (plain or no method is refused). A redirect
  address must be https, http on a loopback address (any port, RFC 8252) or an app's own scheme (`com.example.app:/`).
  A wrong client or redirect address gets an error page, never a redirect; other errors go back to the client.
- Scopes: `mcp:read` (the tools that change nothing, as a read_only key) and `mcp:full` (the offered tools; every
  confirmation is still asked through the client). You never grant more than the client asked.
- Tokens are bound to this server (`resource`, RFC 8707): `/mcp` accepts an access token only when it was issued for
  one of its own addresses, so a token for another server is refused. Access tokens live 15 minutes
  (`http_oauth_access_minutes`) and never beyond the grant; refresh tokens rotate at every use, and a used one
  presented again revokes the whole grant. An authorization code lives one minute and is single-use (a second use
  revokes its grant). A token is checked by the engine and remembered at most 15 s, like a key.
- Only sha256 digests are stored, in `data/mcp_authorization.json` (mode 600); an engine restart signs nobody out.
- The approval is never relayed by the HTTP server: it happens in the interface, where you are signed in. Its address
  is `http://127.0.0.1:8781/?mcp_approve=...`; `http_approve_url` changes it (e.g. the interface's network address).
- Over the network: OAuth refuses to start on a network address unless `http_public_url` is an https address (a TLS
  proxy in front of the server): tokens never travel in clear. The public address is then the only accepted audience.
- Not supported: client ID metadata documents (the server would have to fetch addresses chosen by the client), client
  secrets, the RFC 9207 `iss` parameter (the server and its authorization server are one origin), OpenID Connect.

Code: engine/integrations/mcp_authorization.py (the rules and the store), integrations/cli/carlegid_cli/
mcp_oauth_server.py (the public endpoints), interface/js/components/mcp_approval.js (approval and Settings list).
Tests: tests/unit/integrations/test_mcp_authorization.py, tests/unit/api/test_mcp_serve_oauth_routes.py,
tests/clients/test_clients_mcp_oauth.py (the official SDK client signing in end to end, and the refusals).

### Example: fine-tuning from Claude Code (or any MCP client)

In settings.yaml (owner only; nothing of it is on by default):

```yaml
integrations:
  mcp_serve:
    tools: [finetune_read, finetune_run]
    allow_modifying: [finetune_run]
```

Then add the server to the client, e.g. Claude Code: `claude mcp add carlegid -- carlegid mcp-serve --folder
/path/to/project` (the engine must be running; the folder becomes the session chat's code folder). A session then
goes like this:

1. `finetune_read` `{"operation": "plan", "args": {"base_model": "/models/Qwen3-0.6B", "data": "/data/examples"}}`:
   method, batch, memory, disk, and why it cannot run if it cannot.
2. `finetune_run` `{"operation": "start", "args": {...the same...}}`: CarlEgid asks you through the client's dialog
   (MCP elicitation; no answer or "Deny" = nothing starts). The answer comes at once with `job` (an opaque handle,
   `ftj_...`, valid 30 days) and the job record; the run continues in the background under its supervisor.
3. `finetune_read` `{"operation": "status", "args": {"handle": "ftj_..."}}`: step, loss, tokens/s, memory,
   temperature, ETA, energy; at the end the results as resource links (adapter folder, merged GGUF, metrics.json,
   loss chart, plan.json), which the client opens with `resources/read` (model weights are never sent: a link with
   their size and path).
4. `finetune_run` `{"operation": "stop", "args": {"handle": "ftj_..."}}`: a checkpoint, then the GPU is freed;
   `resume` continues it later (asked again) with a new handle.

A client of the 2026-07-28 revision that declares the `io.modelcontextprotocol/tasks` extension gets `start` as a
task (task id = the job handle): `tasks/get` polls it, `tasks/cancel` stops it (its permission question appears as
the task's `input_required`, answered with `tasks/update`). Every call is the owner's, audited, through the same
permission path as a chat turn; a chat in "Plan first" (read-only) mode refuses `start`.

Settings > Integrations > Coding clients writes every configuration of this page with the URL, the key (masked
until you press "Show the key") and the chosen model filled in, and "Test connection" checks that `/v1/models`
answers with the key and lists the model.

### Checking a client for real: "Check this client" and `carlegid connect`

"Test connection" only asks for the model list. **Check this client** (on each client's row, owner only) goes as far
as the client would: the model list, **one short prompt** and **one tool call**, sent with that client's own
protocol (`POST /api/system/client-configs/check {client, model}`, engine/integrations/client_check.py):

| Client | Protocol checked | Request sent |
|---|---|---|
| Continue, Cline, OpenCode, Aider | OpenAI Chat Completions | `POST /v1/chat/completions`, streamed, with `tools` (a `read_file` function) |
| Codex CLI | OpenAI Responses | `POST /v1/responses`, streamed, with a `function` tool |
| Claude Code-compatible clients | Anthropic Messages | `POST /v1/messages`, streamed, `anthropic-version`, with a tool's `input_schema` |
| Zed, JetBrains | Agent Client Protocol | no model call: whether the launcher command the editor starts exists |

Each step reports whether it answered, whether the tool call came back **well formed** (the tool's name, arguments
that parse as a JSON object, the required `path`), and its latency (with the first streamed event). The answers are
short (`max_tokens` 64 for the prompt, 256 for the tool call), and the check runs only when you press the button:
it runs the model, so a model that is not loaded is loaded first. The verdict comes first: **Ready** (every step
well), **Watch** (it works, with a point to look at: for instance the `carlegid` agent model, which runs its own
tools and never hands a client's tool call back, so its tool step is not sent) or **Not working** (the first failed
step says why: the key refused, the model not listed, the engine not answering, a malformed tool call). A step after
a failed one is not tried. Each prompt is one request like the client's: on the `carlegid` model it is one turn of
one conversation (the same chat each time).

The terminal twin, in the `carlegid` command (integrations/cli/carlegid_cli/connect.py), owner only as on the page:

```
carlegid connect                               # the clients, the file each one reads, its protocol
carlegid connect continue --model qwen3.5:4b   # its configuration, ready to paste (the key masked)
carlegid connect codex --reveal                # the same with the key
carlegid connect cline --model qwen3.5:4b --check [--output json]
```

```
OK  Cline works with qwen3.5:4b: it answers and its tool calls come back well formed.
      OpenAI Chat Completions at https://127.0.0.1:8780

  OK     model list  3 ms
         qwen3.5:4b is listed and the key is accepted.
  OK     a short prompt  412 ms (first event 180 ms)
         Answered: "OK"
  OK     a tool call  655 ms (first event 240 ms)
         read_file({"path": "README.md"}) came back well formed.
```

Exit codes: 0 every step ok, 3 it works with a point to look at, 1 a check that does not pass (or the engine not
reachable), 2 an unknown client.

## Monitoring: OpenTelemetry (push) and Prometheus (pull)

CarlEgid measures every chat turn: its duration, each model call's time to first token and tokens/s, and the tool
calls that failed or were denied (never a message's text). Two outputs, both off by default
(`config/settings.local.yaml`, section `telemetry:`; engine/core/telemetry):

- `enabled: true` with `otlp_endpoint`: traces and metrics are pushed over OTLP/HTTP to the owner's collector after
  every turn (needs the optional `opentelemetry-sdk` package).
- `prometheus: true`: `GET /metrics` on the engine port (8780) answers in the Prometheus text format 0.0.4: the same
  metrics (histograms as `_bucket` / `_sum` / `_count`, e.g. `carlegid_turn_duration_seconds`; the tool errors as the
  counter `carlegid_tool_errors_total`) plus gauges read from memory (`carlegid_chat_turns_running`,
  `carlegid_chat_turns_waiting`, `carlegid_gpu_generations_queued`, `carlegid_gpu_admission_waiters`). Off it
  answers 404. It is owner-only: a scraper on this computer reads it as it is; from the network only with an admin
  account's session token (`authorization: {credentials: ...}` in the scrape config), never for a network user.
  A scrape reads memory and shared caches only (see below). The two outputs can be on together and share the same
  counts, cumulative since the engine started (a restart resets them, as Prometheus expects of counters).
- After those, the same `GET /metrics` writes every model call (the chat, background work, API clients) under
  **vLLM's names**, so the dashboards and alerts written for a vLLM server read CarlEgid unchanged. The labels are
  `engine` (ollama, llama-server, colibri, vllm, an endpoint's name) and `model_name`:
  `vllm:num_requests_running`, `vllm:num_requests_waiting`, `vllm:kv_cache_usage_perc`, `vllm:prompt_tokens_total`,
  `vllm:generation_tokens_total`, `vllm:request_success_total{finished_reason="stop"|"abort"}`,
  `vllm:prefix_cache_queries_total`, `vllm:prefix_cache_hits_total`, `vllm:spec_decode_num_draft_tokens_total`,
  `vllm:spec_decode_num_accepted_tokens_total`, and the histograms `vllm:time_to_first_token_seconds`,
  `vllm:inter_token_latency_seconds`, `vllm:e2e_request_latency_seconds`, `vllm:request_queue_time_seconds`,
  `vllm:request_prefill_time_seconds`, `vllm:request_decode_time_seconds`. CarlEgid's own facts use `carlegid:`
  names: `carlegid:request_failure_total`, `carlegid:prompt_cached_tokens_total`,
  `carlegid:prompt_fresh_tokens_total`, `carlegid:model_load_seconds`, `carlegid:live_tokens_per_second`; the GPUs
  (`carlegid:gpu_utilization_percent`, `..._memory_used_bytes`, `..._temperature_celsius`, `..._power_watts`,
  `..._clock_sm_mhz`...), CPU and RAM, CarlEgid's processes, the MoE placement (`carlegid:moe_gpu_layers`,
  `carlegid:moe_ram_layers`) and a Strata server's expert cache (`carlegid:strata_expert_hit_rate`...). A value the
  engine does not know is not written (no invented zero). The older `carlegid_` names above stay as they were.
  The GPU is read at most every 2 s and the servers' own figures (llama-server's `/metrics` and `/slots`, vLLM's,
  Strata's) at most every 3 s, in shared caches: a scrape never waits for them twice.
- `docs/monitoring/prometheus.yml` is a ready scrape configuration and `docs/monitoring/grafana-dashboard.json` a
  Grafana dashboard for these names (Dashboards > New > Import, then pick the Prometheus data source).

```yaml
scrape_configs:
  - job_name: carlegid
    static_configs: [{targets: ["127.0.0.1:8780"]}]
```

### Live in the terminal: `carlegid monitor`

`carlegid monitor` shows what the running engine does now on one screen, redrawn in place every `--interval`
seconds (default 2, at least 0.5); `q` or Ctrl-C quits and gives the terminal back as it was.

- **Header**: version, ready state (with the reason when something is not ready), uptime, address, the engine's clock.
- **GPU**: each NVIDIA GPU's name, VRAM used / total, utilisation, temperature and power; who holds it (model
  requests in progress, an image / video generation, a training run's or a calibration's lease, on the GPU or
  paused); what is resident: CarlEgid's llama-server, Ollama's models (CarlEgid's own or another program's) and
  the colibrì / vLLM servers CarlEgid started. Live, two sparklines: VRAM and tokens/s.
- **CPU**: the computer's CPU and RAM, and CarlEgid's processes (the engine and what it started) with their CPU and RAM.
- **TURN**: each turn running now: model, engine, phase (reading the prompt, thinking, generating, a tool...), the
  tokens/s it generates now, the prompt reading speed, tokens so far, time; then the last turns' speeds.
- **API**: the newest `/v1` requests (time, method, path, status, latency, tokens in → out, model, client), newest
  first; `--requests N` (0-100, default 10; a short terminal shows fewer).
- **JOBS**: indexing, automations, batches and the other background jobs with their progress, and the engine
  calibration.

`--once` prints one snapshot and exits (also when the output is not a terminal); `--once --json` prints the engine's
answer as it is. `--color auto|always|never` (auto: on a terminal, unless `NO_COLOR`), `--glyphs unicode|ascii`
(default: unicode on a UTF-8 terminal). A narrow terminal clips the lines and drops table columns; a value the
engine could not read is shown as `unknown`, never guessed.

Each refresh is one request, `GET /api/system/monitor?requests=N` (owner-only, like `carlegid doctor`: from another
device it needs an admin account's token, `carlegid login` or `CARLEGID_TOKEN`; `--engine URL` for another address).
The engine answers it from memory and shared caches (nvidia-smi at most every 2 s, Ollama's model list at most every
5 s, the CPU figures at most every second, the slow parts in a worker thread), so watching does not slow a running
turn: about 1 ms of the engine's time per refresh, 30 ms in a worker thread when nvidia-smi runs. It never changes
anything. An older engine without the route is read from its older routes with fewer details, at most every 5 s.

### Live in the browser: More > System > Live metrics

The same facts and every inference metric, on one page of the interface (`#/metrics`, owner only): More > System >
Live metrics. The biggest numbers come first, with live sparklines; every number explains itself in plain words
when the pointer rests on it or the keyboard moves to it (Tab), and a state word with its icon (good, watch, bad)
says whether it needs a look, with the reason. The page refreshes every 1, 2 or 5 s (chosen in its header, kept in
the browser), pauses when hidden or when "Pause" is pressed, and follows the light / dark theme and the system's
reduced motion.

- **Now**: live tokens/s of every model call together (last 3 s), time to first token, drafting acceptance, GPU use
  with its VRAM; then calls running and waiting, totals, success, prompt cache hits, prompt reading speed and the
  page's own refresh cost.
- **Speed and latency**: TTFT, time between tokens, end to end, queue wait and model load as p50 / p90 / p99;
  writing speed (tokens over the engine's own writing time) and prompt reading speed (only the new tokens the engine
  really read, over its prompt time; the cached ones are not counted); vLLM-style histograms for TTFT, time between
  tokens and end to end (each with a hidden table for screen readers); every engine side by side.
- **Requests**: the calls running now (chat turns with their context fill), the waiting ones, and the newest calls
  with a filter by engine and "Problems only"; a call opens into a waterfall (waited, loading, prompt, writing) and
  every number measured. Only numbers are kept, in memory: never a prompt or an answer. `/v1` requests sent straight
  to an engine count only while the API monitor (Settings) is on.
- **Cache and drafting**: prompt cache hits, llama-server's prefix cache and KV cache per slot, speculative decoding
  per drafter (MTP, n-gram lookup, a draft model, DFlash 2) with its acceptance and the speed it bought against the
  same model without a drafter, and what was saved across restarts.
- **Machine**: each GPU (use, VRAM, temperature, power against its limit, core and memory clocks), who holds it,
  the models loaded (CarlEgid's own or another program's), CPU, RAM, CarlEgid's processes, the jobs running.
- **Engines**: one card each for Ollama, CarlEgid's llama-server (its `/slots` and `/metrics`; the MoE placement:
  which layers keep their experts on the GPU and which in RAM), colibrì, vLLM (its `/metrics`) and a Strata server
  (its `GET /metrics` JSON, by default `http://127.0.0.1:8797`, when `remote_models.strata` is on). A value an
  engine does not report reads "unknown", never an invented number.

Each refresh is one request, `GET /api/system/metrics-live?requests=50` (owner-only). The engine answers it from
memory and the same shared caches as `carlegid monitor` and `GET /metrics` (nvidia-smi at most every 2 s, the
servers' own figures at most every 3 s with a 0.8 s limit, a stale reading answered while a fresh one is fetched).
The page shows what the answer cost the engine ("Refresh cost"). CarlEgid's llama-server is started with
`--metrics` when its build has it (from the next model load); without it the KV and prefix cache read "unknown".

## Context window of the local model

In CarlEgid's model menu the owner can choose the context window (auto / 8k / 16k / 32k / 64k / model
max). The context is decided once per load of the model: a change reloads it at the next request (a few
seconds, and its prompt cache is lost); a warning appears when the chosen size will not fit in VRAM.
