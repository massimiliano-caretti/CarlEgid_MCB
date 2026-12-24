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

206 settings are off by default (2026-12-11). Each is listed with what it does, why it is off and the measurement that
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
| `draft` | speculative decoding: `{type: dflash2 \| dflash \| dspark \| eagle3 \| simple \| mtp, path: draft.gguf, n_max, n_min}`. `type: mtp` with no `path` uses the multi-token-prediction head inside the model's own GGUF (`--spec-type draft-mtp`, no `--model-draft`); `n_max` / `n_min` = `--spec-draft-n-max` / `-n-min` (0 = `llamacpp.draft_max`, else, for a DFlash drafter, its trained block size less one, else llama.cpp's default, 3). A type the installed llama-server does not list in `--help` is never passed: the model runs without it and Settings > Models says why |
| `mmproj` | vision projector (loaded while `llamacpp.vision` is on) |
| `adapters`, `default_adapter` | LoRA adapters, one name per adapter (`<name>-<key>`, `<name>-base`) |
| `same_as` | the Ollama model this GGUF is another file of (`same_as: qwen3.5:9b`): with `engines.selector` on it is that model's llama.cpp engine, measured by the engine calibration and proposed only when it passes the calibration's rule (decode at least 15 % faster, the first token not later: `engine/llm/engines/proposals.py`; [CLIENTS.md](../CLIENTS.md) "Another file of the same model") |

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

A DFlash drafter (`dflash2`, `dflash`, `dspark`: a small block-diffusion model trained for one target, reading the
target's hidden states) is passed with `--spec-type draft-<type> --model-draft <path> --spec-draft-ngl 999` (all of
it on the GPU) and, unless `n_max` says otherwise, `--spec-draft-n-max` = its trained block size less one (7 for a
block of 8). Its VRAM is counted before the layers are placed: the file, about 1.8 times the file for its buffers,
and its own small KV cache (Inkling 2 Mini's 538 MB Q8_0 drafter: about 1.47 GB at 16k), so a MoE model keeps one or
two expert layers fewer on the GPU, and the drafter is left out, with a log line, when even then it does not fit.
Example (one file of one computer, so it goes in `config/settings.local.yaml`):

```yaml
llamacpp:
  local_models:
    inkling-2-mini:
      gguf: ~/00_MODELLI_LLM/Inkling-2-Mini/Inkling-2-Mini.gguf          # 18.7 GB looped MoE
      context: 16384
      draft: {type: dflash2, path: ~/00_MODELLI_LLM/Inkling-2-Mini/Inkling-2-Mini-DFlash2-Draft-Q8_0.gguf}
```

**The drafter rule** (`llamacpp.draft_rule`, on by default; `llamacpp.draft_min_gain`, default `0.10`): a drafter
(a draft file, an MTP head or n-grams) stays on only for the kinds of request where a measurement on this computer
shows it at least 10% faster. The kinds are chat and free text, code, code edit and quoting a long context. The
measure runs only where the owner asked for it: with `engines.selector` on, or for a local model whose entry
declares a `draft` (with the selector off, only that draft is measured; the default n-gram speculation alone never
starts a GPU measure). While the GPU is free, the engine calibration (the same idle rules and lease as
`engines.calibration`, which must stay on) starts the model once without and once with its drafter, sends two prompts
of each kind (256 tokens, temperature 0) and keeps the tokens per second in `data/drafter_gain.json`, per model and
computer; a new drafter file, other speculation settings or a new llama.cpp build are measured again. The b13043
server cannot switch a drafter on or off per request (the per-request fields are compiled out), so the choice is made
when llama-server starts, by the kind of the request that starts it; a running server is never restarted for it. A
`/v1` request that carries tools (the coding harnesses: OpenCode, Hermes, pi, Codex through `/v1/responses`) counts
as code; one without tools, or the warm-up, has no kind and uses the mean of the measured gains. A drafter below the
threshold for every kind is not loaded at all; a model not yet measured runs its drafter as configured. Only this
on / off is automatic: changing the model or the engine stays a proposal for the owner. Settings > Models (llama.cpp)
shows, for each local model, its drafter, the gain measured per kind, whether it is on for that kind and when it was
measured; `GET /api/llamacpp` gives the same numbers in `drafters` and in each `local_models[].drafter`.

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
| the cloud step of a stuck coding turn | only after the local models failed, within a daily budget | `agent.escalation_cloud` (off) |
| e-mail, calendar (CalDAV), chat channels, push notifications, connectors | only when configured | their sections (empty by default) |
| telemetry (OpenTelemetry, Prometheus) | only when enabled; never the message text | `telemetry.enabled` (off) |

`agent.never_leaves: true` wins over every row about models: no cloud step, expert call, remote role or remote model
for any chat. A project can say the same for its own chats (the project dialog's "Never leaves this computer", or
`never_leaves: true` in the front matter of its `CarlEgid.md`); the turn says why when it skips one. A chat that read
health, legal or financial files always asks before anything leaves, and its personal identifiers are masked.

### The cloud step (local -> cloud escalation)

A coding turn that gets stuck climbs `agent.escalation_models`: a bigger local model first, then, only when the local
steps are done and the turn is stuck again, the LAST entry when it names a remote model (`<model>@<endpoint>`, an
endpoint of `remote_models` or a provider switched on in Settings > Models). The rest of the turn runs there, then
back to the local model after `agent.cloud_max_steps` steps or when the budget is used up. Off by default; it needs
all of these, in `config/settings.local.yaml`:

```yaml
agent:
  escalation_cloud: on
  escalation_models: [qwen3-coder:30b, claude-sonnet-4-5@anthropic]   # the last one: the cloud step
  cloud_daily_budget: 2.00            # per day, in cloud_currency; 0 = never sent
  cloud_currency: USD                 # the owner's currency (prices and budget in it)
  cloud_prices:                       # per million tokens [input, output]: declared, never guessed
    "claude-sonnet-4-5@anthropic": [3.0, 15.0]
  cloud_approval: ask                 # ask (default): a dialog with what would be sent; auto: no dialog
```

The key stays in the secret store or in an environment variable (`CARLEGID_REMOTE_MODEL_<NAME>_KEY`), never in a
settings file. Before each request: the owner's turn only, never-leaves, health data under `medimaging.remote_calls:
refuse`, a declared price, a budget, today's spend under it, then the approval. Every request is masked (secrets, the
home folder, and a confidential chat's identifiers), shown on a card, logged in `data/expert_calls.jsonl`, and its
reported tokens priced into `data/cloud_spend.json`. The answer shows a badge (model, why, tokens, cost); Settings >
Programming, `GET /api/system/cloud-step` and `carlegid monitor` show today's spend against the budget.

## The sandbox: one container per coding session

Commands the agent runs (tests, scripts, shell commands, the persistent terminal) run under bubblewrap by default.
With `sandbox.session_container: on` and Podman (preferred, rootless) or Docker installed, the commands of a coding
session (a chat with an open project) run instead in ONE container that lives for the whole session: started at the
first command that needs it, reused by every later command and turn, stopped after `sandbox.container_idle_s`
without use, when the chat is deleted and when CarlEgid stops. A container left by a crash is removed at the next
start (they carry CarlEgid's labels). Off by default, waiting for its A/B (`eval/plans/pc3-session-container.yaml`).

```yaml
sandbox:
  session_container: on
  container_idle_s: 900               # stopped after 15 minutes without use
  container_setup_timeout_s: 600      # the project's setup commands, once per new container
```

The image comes from the project, in this order:

1. `.devcontainer/devcontainer.json` (or `.devcontainer.json`): its `"image"`. A `"build"` with a Dockerfile is used
   only when its image is already built, as `localhost/carlegid-devcontainer-<folder>:latest`: Settings > Programming
   shows the exact `podman build` command.
2. `.carlegid/sandbox.yaml`:

   ```yaml
   image: docker.io/library/python:3.12-slim
   mounts: [/opt/datasets]            # extra read-only folders (never secret folders, never the rest of HOME)
   env: {PIP_INDEX_URL: "https://pypi.org/simple"}   # no secrets, no reserved names (HOME, PATH...)
   setup:                             # run once in every new container, in the project folder, offline
     - pip install --user --no-index --find-links wheels/ -r requirements.txt
   setup_network: false               # true = the setup needs the Internet: asked first, then run once per chat
   ```

   The setup commands run with the container's own network: none for the offline container. Install from files
   the project holds (as above), or bake the packages into the image. A project whose setup needs the Internet
   (`pip install`, `uv sync`, `npm ci`) adds `setup_network: true`: before the first command of a chat, CarlEgid
   shows the commands and asks you (full access does not skip this question; with nobody to ask, the answer is no).
   With your OK they run once for that chat, in a short container of the same image with the network, where they can
   write only the project and the cache volume, so the offline session container finds what they installed. With a
   no, the chat's commands stay in bubblewrap and the tool card says why.
3. Otherwise `agent.sandbox_container_image`.

**CarlEgid never pulls nor builds an image.** A missing image keeps the session in bubblewrap; the turn says so once
with the command to get it (for example `podman pull docker.io/library/python:3.12-slim`) and its size when known,
and Settings > Programming shows every open project's image as present or missing.

What the container sees: the project and the chat's working folder, read-write at their own paths; the declared
read-only folders; a private `/tmp`; and a named volume per project (`carlegid-cache-...`) as its HOME, where pip, uv
and npm keep their downloads between sessions. Nothing else of HOME. It runs as your user (Podman `--userns
keep-id`; Docker `--user <uid>:<gid>`), with no capabilities, no new privileges, the sandbox's memory, process and
file limits, and no network. A command that asks for the network with a reason (the same permission step as under
bubblewrap) runs in the session's networked twin: a second container of the same image, folders and volume. The
permission rules and the deletion guard apply exactly as under bubblewrap. A command that needs a folder outside
the project, the GPU, a network limited to some sites, or a program of this computer that the image lacks runs under
bubblewrap, and its tool card says why.

Where it shows: each command's tool card has a badge (Session container and its image, or Bubblewrap); Settings >
Programming has the state, the runtime found and the projects' images; the Machine group of the live metrics and
`carlegid monitor` list the containers running now. Code: `engine/sandbox/session/`.

## Hooks: the opt-in events and MCP handlers

Hooks (commands run at fixed moments of a turn) are declared in `CarlEgid.md`, the project dialog, `agent.hooks` or
the project's `.claude/settings.json`; the events and the JSON protocol are described at the top of
`engine/coding/workspace/project_hooks.py` and `hook_protocol.py`. Two parts are off by default, and with them off the
entries that use them are ignored exactly as before (same commands asked, same approvals, nothing more read in a turn):

```yaml
agent:
  hook_extra_events: true    # post_compact, subagent_start, model_request
  hook_mcp_handler: true     # a hook whose action calls a tool of a connected MCP server
```

- `post_compact` runs after a compaction (a report only); `subagent_start` when a delegated agent starts (its
  context lines become that agent's notes, a block ends its run with the reason); `model_request` before each model
  request: it sees the model, the request's number and its size, never its text, and may block (the turn ends with
  the reason). Nothing a `model_request` hook prints is added to the request.
- An MCP handler is written `{mcp_tool: mcp__<server>__<tool>, arguments: {...}}` in place of `command`. It is asked
  with the rest of the hooks (the dialog shows the tool and its arguments), then the call goes through the tool's own
  permission, like a call of the model. Only tools of a connected MCP server, never in events nobody can answer
  (session_end, notification, /compact); its "allow" is ignored, its "block" and its rewritten arguments are checked
  like any hook's. Code: `engine/coding/workspace/hook_mcp.py`.

## Accounts, groups and the company sign-in

Several people can use one CarlEgid (`server.lan_access`). The owner (an administrator account, or this computer with
nobody signed in) creates the accounts, or lets people sign up with an invite code; **groups** decide what an
ordinary account may use (Settings > Users and network > Groups: chat models, tool groups, shared document
collections). A group that lists nothing of a kind limits nothing of that kind; the owner is never limited.
`server.account_required` (on in the shipped settings) makes the web interface open on the sign-in dialog on this
computer too; it does not lock the computer itself: the local programs (the terminal client, VS Code, MCP, the API on
127.0.0.1) keep working without a sign-in, as the owner's (with the local owner proof below they prove it by
themselves). A
document collection can also be shared with whole groups, to read or to write
([Collections shared with people and groups](capabilities.md#collections-shared-with-people-and-groups)).

### Proof of the owner on this computer (`server.local_owner_proof`)

A request that comes from this computer counts as you, the owner, with no sign-in. A reverse proxy is handled by
`server.trusted_proxy`, but a tunnel that adds no header of its own (`ssh -R`, `socat`, some TCP forwards, a
container's port forward) makes every remote request look like it comes from this computer. With the local owner
proof on, a request from this computer is the owner only when it also proves it comes from your own user account here:

- **Local programs** (the terminal client `carlegid`, the VS Code extension, `carlegid mcp-serve`, the launchers)
  read a random key from `data/run/local_owner.key`, a file only your user account can read (mode 0600, an
  owner-only permission on Windows), and send it in the `X-CarlEgid-Local-Proof` header. They send it only to an
  engine on 127.0.0.1, never to another host. CarlEgid makes the key at its first start; it is never logged.
- **The browser** cannot read files, so the launcher (`start_carlegid.sh`, `open_carlegid.sh`, `carlegid open`, the
  desktop icon, `python -m engine.launch open`) asks the engine for a one-time code (valid 60 seconds, usable once)
  and opens the interface with it in the part of the address after `#`, which is never sent to a server. The page
  removes it from the address bar and the history at once and trades it for a local session, kept in the browser like
  an account's session and valid 30 days. Opening CarlEgid with the launcher again gives a fresh one. The VS Code
  extension does the same whenever it opens a page of the interface in the browser (a chat, the agents board, a "/"
  dialog, the companion window): it asks for a code with the key and opens `#local_code=<code>&next=<page>`, and
  the page shows that place.
- **Without the proof** a request from this computer is treated exactly like one from the local network: it needs an
  account, and only an administrator account has the owner's powers. The sign-in dialog then says how to open
  CarlEgid with its launcher. The public addresses (health, version, the sign-in itself) stay public.
- **A sandboxed program** of CarlEgid is never the owner, and a client named by a trusted proxy follows the network
  rules, with or without the proof, as before.
- **Artifact pages** (`/a/...`) still open by the key in their address; their calls back to CarlEgid go through the
  interface, so they need the same proof as any other request. WebSockets follow the same rule as HTTP.

| Value | Meaning |
|---|---|
| `auto` (default) | on when `lan_access` is true or `trusted_proxy` is not empty (CarlEgid can be reached from other devices), off otherwise: the personal setup on 127.0.0.1 works exactly as before |
| `on` | always, also on the personal setup |
| `off` | never |

What to do once after turning it on (or after setting `lan_access`): restart CarlEgid, then open it with its launcher
(the desktop icon, `open_carlegid.sh` or `carlegid open`). A bookmark or an installed app window opened before has no
proof: sign in with your administrator account there, or open CarlEgid once with the launcher. The terminal client
and the VS Code extension need nothing (VS Code installed from Settings > Integrations knows where the key is; one run
from the engine folder finds it by itself; `CARLEGID_LOCAL_KEY_FILE` names another place). An OpenAI-compatible
program that calls `/v1` without the header uses an API key (Settings > Integrations > API keys), as from the network;
a coding agent started with `carlegid start AGENT` while `integrations.openai_api.api_key` is empty gets the local key
as its API key by itself (the engine accepts the key also as `Authorization: Bearer <key>`, from this computer only).

A new key: `carlegid rotate-key` (or `python -m engine.launch rotate-key`). The running engine uses it at once, every
local session ends (open CarlEgid again with its launcher) and the local programs read the new file by themselves. If
the engine is not running the new key is written for its next start. Code: `engine/security/auth/local_proof.py`.

A company can bring its own accounts, all off by default and set in Settings > Users and network > **Company sign-in**
(or in `config/settings.local.yaml`):

| Way in | What it does | Settings |
|---|---|---|
| OpenID Connect (SSO) | a "Sign in with ..." button: Microsoft Entra, Google Workspace, Keycloak, Authentik, Okta... (code flow with PKCE, the ID token verified with the provider's keys) | `integrations.oidc` |
| LDAP directory | the usual sign-in form also accepts the directory's password (Active Directory, OpenLDAP, FreeIPA), over `ldaps://` or StartTLS only | `integrations.ldap` |
| SCIM 2.0 | the provider creates, updates and disables accounts and keeps groups in step by itself, at `/scim/v2` (local network only) | `integrations.scim` |

`create_accounts: true` gives a first sign-in an ordinary account (OIDC: only a verified e-mail of
`allowed_domains`); otherwise the owner links an account first. A secret (the OIDC client secret, the LDAP service
account's password, the SCIM token) is never in a settings file: the setting holds the **name** of an environment
variable (`secret_env_var`, `password_env_var`, `token_env_var`), or the page keeps the value once in
`data/secrets/` (sealed at rest when that switch is on); it is never shown again. "Test connection" tries the values
in the form before saving: the provider's discovery document and keys, or the directory's connection and the service
account's bind.

**Groups from the provider.** At every sign-in the provider's groups keep CarlEgid's groups in step, through a map
you write: `group_map` {provider's value: CarlEgid group}.

```yaml
integrations:
  oidc:
    groups_claim: groups              # the ID token's claim ("" = off); nested: realm_access.roles
    group_map: {carlegid-devs: Developers, interns: Interns}
  ldap:
    group_base_dn: ou=groups,dc=example,dc=org   # optional search; memberOf is always read
    group_filter: (member={dn})                  # posixGroup: (memberUid={username})
    group_map: {"cn=developers,ou=groups,dc=example,dc=org": Developers, interns: Interns}   # a DN or its cn
```

- The account joins the mapped groups its claim names (a missing group is created empty) and leaves the mapped groups
  it no longer names. A value without a row is ignored; `group_map_all: true` makes it the group of the same name
  (OIDC) or of its cn (LDAP), which from then on follows the claim too.
- A group no map names, chosen by the owner, is never touched; a group SCIM keeps is left to SCIM.
- A sign-in whose token carries no groups claim at all (or a directory entry with no memberOf and no group search)
  changes nothing; an empty list is an answer and leaves every mapped group. The provider may need a mapper or the
  `groups` scope to send the claim (the test says whether it lists it).
- **The administrator role is never given or taken by a sign-in**, whatever the token or the directory says, and an
  administrator's groups are never changed: in CarlEgid the "roles" of SSO are the groups and what each may use.

Code: `engine/security/auth/` (`oidc.py`, `ldap_auth.py`, `scim.py`, `sso_groups.py`, `sso_settings.py`).

## The admin panel

Everything about the people who use this CarlEgid, in one place: More > System > **Admin panel**, the button at the
top of Settings > Users and network, or the address `#/admin` (`#/admin/quotas`, `#/admin/audit`...). Only the owner
and the administrators open it.

- **The cards on top**: how many people (and how many disabled or administrators), who was active today, the groups,
  the quota refusals of today and the last changes made by an administrator. A click opens the tab behind each.
- **People**: every account with its role, its groups, how it signs in (its own password, the company sign-in, the
  directory, provisioned by SCIM), its last sign-in and activity. Change a role or disable an account (it is signed
  out at once; nothing of it is deleted). The owner's own account keeps its role and is never disabled, nobody
  changes their own role or disables themselves here, and the last administrator always stays. A company sign-in
  never makes anyone an administrator.
- **Groups**: the same editor as Settings > Users and network > Groups (members, and the models, tools and shared
  collections each group may use).
- **Quotas**: daily limits of messages and tokens, per person and per group, and a default for everyone. See below.
- **Collections**: every document collection on this computer, whoever owns it, with its folders, the people and
  groups it is shared with and their access; "Shared with groups..." opens the collection's own sharing editor.
- **Usage**: over today, 7, 30, 90 days or a year, and for one group if you choose: messages, chats, tokens, the time
  the answers took and the model each person used most, per person, per group and per model (the same figures as
  More > Statistics). The GPU's own time is not recorded apart.
- **Audit log**: what every account did (the tools, the sign-ins with an invite code, the quota refusals, every
  administrator change), filtered by person, action, outcome, words and dates; each row opens to its details;
  "Export CSV" downloads the same filter (at most 50,000 rows). Each person still sees their own actions in Activity.

**Quotas.** Off by default: with the switch off nobody is limited, whatever the panel lists, so a CarlEgid used by its
owner alone changes nothing. Turn them on in the Quotas tab (it writes `config/settings.local.yaml`):

```yaml
integrations:
  quotas:
    enabled: false          # true = the limits apply from the next message
    messages_per_day: 0     # everyone without a limit of their own or of a group (0 = none)
    tokens_per_day: 0       # tokens read and written by the chats and by the agents they start (0 = none)
```

For each kind the person's own limit wins; else the most generous limit among their groups; else the default. The
owner and every administrator are never limited. The day starts at midnight on this computer. A chat turn over the
limit is refused before it starts with a message that says when the quota starts again (the API answers `429` with
`Retry-After`), and so is an agent the chat would start; every refusal is a `quota:refused` line of the audit log (at
most one a minute per person). A turn counts when it ends, so a person may start one or two more just under the limit.
Each person reads their own quota at `GET /api/quotas/mine`.

Code: `engine/api/routes/system/admin.py`, `engine/security/auth/admin_people.py`, `engine/security/auth/quotas.py`,
`engine/maintenance/audit_query.py`; the page `interface/js/components/admin_panel.js`.

## Memories as files you can edit

`memory.memory_files: true` (off by default; restart to apply) keeps every long-term memory also as a Markdown file in
your account's folder: `data/accounts/<you>/memory_files/` (without an account, `data/CARLEGID_SYSTEM/memory_files/`).
Each file has a front matter (`name`, `type`, `description`, `created`, `updated`) and the memory below it; `MEMORY.md`
is the index, one `[[name]]` link per memory, so an editor such as Obsidian follows them. Both ways:

- edit a file in any editor: the memory takes its type, description and text and is embedded again; it counts from
  the next turn (the history says "Edited, by you");
- add a `.md` file: it becomes a new memory (no front matter: its first line is the description);
- rename a file: it stays that memory's file;
- delete a file: nothing is deleted yet. A "Delete this memory too?" card in the memory panel asks once; Dismiss (or
  no answer within `memory.proposal_expiry_days`) writes the file again.

The database stays the search index. Nothing runs at start-up: the folder is checked when the memories are used (a
turn's recall, the memory panel), at most once every `memory.memory_files_debounce_s` seconds, and written that long
after a change. The first check writes every memory (2,000 memories: well under a second). Deleting an account deletes
its memory files. Code: `engine/memory/long_term_memory/files.py`.

## Generated media: the AI-generated mark

Every image, video, piece of music, voice and 3D mesh CarlEgid generates carries a machine-readable
"AI-generated" mark in the file's own metadata, as the EU AI Act asks of generated media (art. 50(2), from
2 August 2026). There is no visible watermark and nothing is re-encoded: the pixels, the audio frames and the
geometry stay exactly the same bytes.

| File | Where the mark is |
|---|---|
| PNG | XMP (IPTC `DigitalSourceType` = `trainedAlgorithmicMedia`), a `Comment`: "Generated with AI (CarlEgid)" |
| JPEG, WEBP (animated too) | the same XMP: a JPEG APP1 segment, a WEBP `XMP ` chunk |
| MP3, WAV | ID3: `TXXX:DigitalSourceType` and a comment |
| FLAC | a Vorbis comment `DIGITALSOURCETYPE` and a `COMMENT` (only when the file has no comment of its own) |
| MP4, M4A, M4V, MOV | iTunes-style tags (`DigitalSourceType`, `©cmt` when there is none) and an XMP packet |
| OGG / Opus | their Vorbis comments (`DIGITALSOURCETYPE`, a `COMMENT` when there is none) |
| GLB, glTF | the glTF `asset.extras` (the same IPTC `DigitalSourceType`) and `asset.generator`, which keeps the exporter's own name and gains CarlEgid's |

Every format is marked without any package (`engine/storage/ai_mark_formats.py`, `ai_mark_containers.py`,
`ai_mark_3d.py`, and for OGG / Opus the writer of `engine/formats/audio/ogg.py`, registered at start-up). A video's chunk offsets follow its
media data, so a "faststart" MP4 plays as before. A layout these writers do not handle (a fragmented MP4, a chained
Ogg file) goes to `mutagen` when it is installed, else it stays unmarked and the log says so.

Where: every ComfyUI output (images, edits, upscales, videos, music) as it reaches the chat's folder, the MP4 and the
soundtracked or extended videos made from it, every voice (Piper, Kokoro, Qwen3-TTS, WhisperSpeech, Chatterbox) in
the text_to_audio and speak_with_voice tools, the read-aloud answers, the voices of the AppliCE, and the `/v1` images,
audio and videos answers (marked after their own encoding), and the meshes of `create_3d_model` and of a 3D scene
(the GLB and the `.blend` beside the MP4 and the poster). A mesh a 3D file of the user's own is only read or converted from is never
marked: only what CarlEgid generated is. Metadata already in a file is kept. Chatterbox's own
watermark, inside its audio, is left as it is. A mark that cannot be written never stops the generation.

The switch is `media.ai_mark` (on by default), or Settings > Generated media, which only the owner sees. Off leaves
only the owner's own generations unmarked, for his personal use: whoever shares them must then say they are
AI-generated. What a person on the network generates is always marked, whatever the switch says.

A 3D mesh is marked whichever way it was built, and `asset.extras["carlegid:route"]` says which way when the
caller gives it: `library` (a procedural builder), `code` (Blender code written by the model) or `photo` (rebuilt
from a photograph). Only the last invents geometry the request never described — the sides the photograph does not
show — and the user is told so where it is used. A `.blend` file carries the same fields, written by Blender itself
in the run that saves it, as a scene custom property and a text block
([how to read them](../SCENE3D.md#the-ai-mark-inside-a-blend)).

Code: `engine/storage/ai_mark.py`, `engine/storage/ai_mark_formats.py`, `engine/storage/ai_mark_3d.py`,
`engine/formats/scene3d/blender_side/ai_mark_blend.py`; the switch
`engine/api/routes/integrations/media_mark.py` and `interface/js/components/media_settings.js`.

## Updates

Settings > Updates (or `carlegid update [--check] [--yes]`) brings the installed copy to the latest version of the
repository's `main` branch; data migrations run by themselves. Details and the signed-release check:
[docs/UPDATES.md](../UPDATES.md).

## Reference

- Every setting, with its comment: `config/settings.yaml`; a template for the local file:
  `config/settings.local.example.yaml`; other paths: `CARLEGID_CONFIG`, `CARLEGID_LOCAL_CONFIG`.
- Health checks that read the configuration: `carlegid doctor`, Settings > Health.
- Backups: daily, `data/backups/` (the last 14), optional AES-256-GCM encryption (`backup.encrypt`).
