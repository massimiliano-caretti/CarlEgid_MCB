"""
Response contracts of the owner's maintenance pages: the trash, the sandbox's limited network, the llama.cpp backend,
API keys, the operations view, the terminal's live monitor, the model catalogue, the client configurations and the
release of idle components (engine/api/routes/system/{trash,sandbox_network,llamacpp,api_keys,health}.py).
"""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract, Number


class TrashEntry(Contract):
    """An entry still in the trash (engine/storage/trash.py TrashEntry)."""

    id: str
    original: str
    kind: str                    # file | folder | link
    trashed_at: str


class TrashList(Contract):
    entries: list[TrashEntry]
    days: int                    # how long an entry stays (safety.trash_days)


class TrashEmptied(Contract):
    removed: int


class TrashRestored(Contract):
    restored_to: str


class SandboxNetwork(Contract):
    """The sandbox's limited network (engine/sandbox/network/settings.py) with the allowlist in force."""

    mode: str                    # off | offline | all
    presets: list[str]
    hosts: list[str]
    checked_presets: list[str]
    modes: list[str]
    groups: list[dict[str, Any]]
    allowlist: list[str]
    enforced: dict[str, bool]    # bubblewrap, https
    max_hosts: int


class LlamaCppUpdateOffer(Contract):
    """OWN-2: the latest official llama.cpp build for this computer (engine/llm/backends/llamacpp/updates.py offer)."""
    tag: str
    number: int
    backend: str
    system: str
    assets: list[dict[str, Any]]       # name, size, url, digest
    bytes: int
    licence: str
    release_url: str = ""
    newer: bool
    installed: int
    target: str
    cuda: str = ""                     # the CUDA version of a CUDA build (the newest the driver runs)
    version: str = ""                  # the versioned release that names this build (v1.1.1), "" = a plain build


class LlamaCppHardware(Contract):
    """GET /api/llamacpp/hardware (engine/llm/backends/llamacpp/detection.py hardware_view): the accelerators, every
    GPU card with its memory (gpu_cards.py), the split over several cards, the builds and whether one is needed."""

    accelerators: list[dict[str, Any]]
    binary: str | None
    backend: str
    wanted: str
    matches: bool
    builds: list[dict[str, Any]]
    missing: dict[str, Any] | None = None
    configured: bool
    needs_build: bool = False
    cards: list[dict[str, Any]] = []
    split: dict[str, Any] | None = None


class LlamaCppUpdated(Contract):
    installed: str
    folder: str
    bytes: int


class LlamaCppStatus(Contract):
    """GET /api/llamacpp (engine/llm/backends/llamacpp/detection.py status)."""

    binary: str | None
    docs_url: str
    models: list[dict[str, Any]]
    speculation: dict[str, Any]
    # the accelerator, the llama.cpp builds found, the one in use and a missing one's release asset (hardware.py)
    hardware: dict[str, Any] | None = None


class ApiKeyRecord(Contract):
    """A key as the list shows it, never its hash (engine/security/auth/api_keys.py _public)."""

    id: str
    name: str
    prefix: str
    scope: str
    target: str | None
    expires_at: str | None
    created_at: str
    expired: bool


class ApiKeyList(Contract):
    keys: list[ApiKeyRecord]
    scopes: list[str]


class ApiKeyCreated(Contract):
    key: str                     # the plain key: shown only here
    record: ApiKeyRecord


class OperationsView(Contract):
    """GET /api/system/operations (engine/maintenance/doctor.py operations_view)."""

    models: list[Any]
    users: list[dict[str, Any]]
    turns: dict[str, Any]
    jobs: list[dict[str, Any]]
    automations: list[dict[str, Any]]
    mcp: list[Any]
    backups: dict[str, Any]
    recent_errors: list[Any]


class LiveMonitor(Contract):
    """GET /api/system/monitor (engine/maintenance/live_monitor.py snapshot), read by `carlegid monitor`: None = a
    part that could not be read (shown as unknown)."""

    version: str
    time: Number
    ready: dict[str, Any] | None
    uptime_s: Number | None
    ollama: str                              # ok | unreachable | slow | unknown
    gpu: dict[str, Any]                      # devices (None = no nvidia-smi), holders, resident
    machine: dict[str, Any] | None
    processes: dict[str, Any] | None
    turns: dict[str, Any] | None
    requests: dict[str, Any] | None
    jobs: list[dict[str, Any]] | None
    calibration: dict[str, Any] | None
    cloud: dict[str, Any] | None = None      # the cloud step's spend today (None while it is off, PC-2.1)
    containers: dict[str, Any] | None = None  # the session containers running (None while off and none, PC-3.1)


class LiveMetrics(Contract):
    """GET /api/system/metrics-live (engine/maintenance/live_metrics.py snapshot), read by the Metrics page: None = a
    part that could not be read (shown as unknown)."""

    version: str | None
    time: Number
    monitor: dict[str, Any] | None           # GET /api/system/monitor's snapshot
    inference: dict[str, Any]                # live, running, waiting, totals, engines, histograms, drafters, records
    servers: dict[str, Any]                  # llama_server, vllm, strata (None: not running / not configured)
    moe: dict[str, Any] | None
    saved: list[dict[str, Any]] | None       # the drafters' saved acceptance and speed (speeds/speculation.py)
    api_monitor: dict[str, Any]
    cost_ms: Number                          # the engine's own time for this answer


class TokenSpeed(Contract):
    """GET /api/system/token-speed (inference_metrics.speed_now), the top bar's live meter: None = not measured."""

    phase: str                                # reading, writing, idle
    running: int
    writing_tokens_per_s: Number | None       # pieces streamed over the last seconds (None: nothing streaming)
    reading_tokens_per_s: Number | None       # the newest call's prompt-reading speed (fresh tokens / prompt time)
    reading_tokens: int | None                # the fresh tokens that call read
    last_writing_tokens_per_s: Number | None  # the newest call's own writing speed
    model: str | None
    idle_s: Number | None                     # seconds since the newest call ended (None while one runs)
    calls: int                                # calls kept (0: nothing ran since the start)


class ModelCatalogue(Contract):
    """GET /api/system/model-catalogue (engine/llm/catalogue/model_catalogue.py catalogue_report)."""

    machine: dict[str, Any]
    ollama: bool
    installed: list[str]
    has_chat_model: bool
    uses: dict[str, Any]
    models: list[dict[str, Any]]
    proposals: Any
    source: str


class ClientConfigs(Contract):
    """GET /api/system/client-configs (engine/integrations/client_configs.py): never the key unless revealed."""

    base_url: str
    model: str
    key_set: bool
    key_masked: str
    revealed: bool
    acp: dict[str, Any]
    clients: list[dict[str, Any]]
    # the context the engine gives the chosen model (tokens; None: no model or not installed): `carlegid start claude`
    # sets Claude Code's window and compaction from it, so it compacts before the engine refuses a long request
    context_window: int | None = None


class ClientConfigProbe(Contract):
    """POST /api/system/client-configs/test: /v1/models of this engine as a client would call it."""

    ok: bool
    status: int
    url: str
    detail: str
    elapsed_ms: int


class ClientConfigCheck(Contract):
    """POST /api/system/client-configs/check (engine/integrations/client_check.py): /v1/models, one short prompt and
    one tool call sent the way that client sends them; each step's state, code and latency."""

    client: str
    protocol: str
    model: str
    url: str
    state: str                         # ok | watch | bad: the worst step
    ok: bool
    steps: list[dict[str, Any]]


class ReleasedComponent(Contract):
    name: str
    freed: Any                   # what was freed, or "error: ..."


class Released(Contract):
    released: list[ReleasedComponent]


class ProjectTrustEntry(Contract):
    """One project's answer about the programs found inside it (engine/coding/workspace/project_trust.py)."""

    root: str
    allowed: bool
    at: int                      # when it was answered (epoch seconds)
    reason: str


class ProjectTrustList(Contract):
    projects: list[ProjectTrustEntry]
    mode: str                    # agent.project_local_tools: ask_downloaded | trust


class LlamaCppSwitches(Contract):
    """GET / PUT /api/llamacpp/switches (engine/llm/backends/llamacpp/switch_settings.py page_state): every switch
    with its saved value, the value in use and this llama-server's support, the local models' own fields, the
    guarded restart's state; a save adds the keys written and the backup of the old file."""

    binary: str | None
    version: str
    switches: list[dict[str, Any]]
    added: list[str]
    extra_args: list[Any]
    overlap: list[str]
    pending: list[str]
    local_models: list[dict[str, Any]]
    restart: dict[str, Any]


class IdleRestart(Contract):
    """GET / POST / DELETE /api/system/restart-when-idle (engine/app/idle_restart.py): the guarded restart's state."""

    state: str


class CloudStepState(Contract):
    """GET /api/system/cloud-step (engine/agents/strategy/cloud_step/report.py): the cloud step of the escalation
    chain, today's spend against the daily budget (in `currency`) and the reason it would not run now (problem)."""

    on: bool
    model: str                               # the last entry of agent.escalation_models when remote, else ""
    chain: list[str]
    usable: bool
    problem: str                             # "" | off | escalation_off | no_cloud_model | not_set_up | no_price ...
    never_leaves: bool                       # agent.never_leaves: nothing leaves this computer
    approval: str                            # ask | auto
    max_steps: int
    currency: str
    budget: Number
    today: dict[str, Any]                    # date, spent, left, calls, turns, input/output tokens, estimated_calls
    price: dict[str, Any] | None             # {input, output, per}: None = no price declared (never guessed)
    recent: list[dict[str, Any]]             # the last days: date, spent, currency, calls


class SessionContainerState(Contract):
    """GET /api/system/session-container (engine/sandbox/session/report.py): the session container's setting, the
    container runtime found, each open project's image (where it is declared, present or missing, how to get it) and
    the containers running now."""

    on: bool                                 # sandbox.session_container
    idle_s: int
    setup_timeout_s: int
    runtime: dict[str, Any]                  # name (podman | docker | ""), path, rootless (None = unknown)
    default_image: str                       # agent.sandbox_container_image
    projects: list[dict[str, Any]]           # name, path, image, source, file, present, size_mb, get, error, refused...
    running: list[dict[str, Any]]            # name, runtime, image, project, network, busy, runs, uptime_s, idle_s


class UpdateCheck(Contract):
    """POST /api/system/updates/check (engine/app/updates.py): what an update from GitHub brings and what blocks it."""

    state: str
    can_update: bool = False
    # GitHub's history was rewritten and this copy, with no commit of its own, can follow it (state available;
    # rewrite and rewrite_note say how: engine/app/updates_rewrite.py)
    rewritten: bool = False


class UpdateApply(Contract):
    """POST / DELETE /api/system/updates/apply (engine/app/update_apply.py): the update under way, or the last one."""

    state: str


class UpdateStatus(Contract):
    """GET /api/system/updates: this version, the last check and the last update (no network)."""

    version: str
    check: dict[str, Any]
    apply: dict[str, Any]
    back: dict[str, Any] | None = None       # {target, version, migrated}: before the last update; None = no way back
    notify: bool = False                     # updates.notify: GitHub asked once a day, the interface's notice (FEAT-2)
    # {text, key, params} while config/allowed_signers lists no release key: the signature is not checked (a note,
    # never a blocker); None once a key is listed (engine/app/updates.py signature_note)
    signature_note: dict[str, Any] | None = None


class DesktopCapturePart(Contract):
    """One part of the desktop app capture on this computer: available | unavailable | not_verified, and why."""

    status: str
    detail: str
    backend: str = ""                        # the image part: xdotool+import | xdotool+maim | ""


class DesktopCaptureState(Contract):
    """GET /api/system/desktop-capture (engine/tools/desktop/app_capture.py capability(), A63-17): the switches and
    what this computer offers now, checked here; macOS / Windows answer not_verified (no real check on them)."""

    system: str                              # Linux | macOS | Windows
    session: str                             # x11 | wayland | "" (Linux only)
    verified: bool                           # False = this system's support was never checked: not_verified
    capture: bool                            # agent.desktop_app_capture
    background: bool                         # agent.desktop_background_input (and capture on)
    image: DesktopCapturePart
    text: DesktopCapturePart
    background_input: DesktopCapturePart


class DesktopAgentChat(Contract):
    """GET / PUT /api/system/desktop-agent/chat (engine/tools/desktop/session.py, DESK-02): the chat's Desktop chip."""

    chat_id: str
    on: bool                                 # this chat may open a desktop session (each action still through the gate)
    session: dict[str, Any] | None = None    # its running session: id, state, apps, kinds, seconds_left, steps
    mode: str = "guide"                      # the mode the owner picked: guide | simulation | background | direct
    direct: str = ""                         # why Diretta is greyed out: "" offered | off | takeover | platform
    direct_why: str = ""                     # the same in words (English)
    background: str = ""                     # why In background is greyed out: "" offered | platform (DESK-15)
    background_why: str = ""                 # the same in words (English)
    platform: dict[str, Any] | None = None   # this desktop's capability matrix: id, label, offered, capabilities


class DesktopVoiceFile(Contract):
    """POST /api/system/desktop-agent/voice/file (engine/tools/desktop/voice_control.py, DESK-10): an audio file heard
    as one or more utterances of the Desktop voice; the interface sends each "final" goal as the owner's message."""

    events: list[dict[str, Any]]             # speech_start, partial, paused, final (decision, text, timing), stopped...
    heard: bool                              # any speech was found in the file


class DesktopNotes(Contract):
    """GET / POST / PUT / DELETE /api/system/desktop-agent/notes (engine/tools/desktop/app_notes.py, DESK-13): the
    owner's personal desktop instructions, the notes per program (sent to the model only when that program is the
    target) and the habits (desktop_agent.habit_memory)."""

    instructions: str
    apps: list[dict[str, Any]]               # {app, key, notes: [{id, text, source, at}], habits: [{what, count}]}
    recent_apps: list[str]                   # programs the desktop sessions targeted lately (newest first)
    habit_memory: bool                       # desktop_agent.habit_memory
    limits: dict[str, Any] | None = None     # the chat's limits and what it spent (with ?conversation_id=)


class DesktopCommandAnswer(Contract):
    """POST /api/system/desktop-agent/command (the owner's `carlegid desktop ...`) and POST /api/desktop-clients/command
    (an external client): one desktop command's answer (engine/tools/desktop/surface.py, DESK-14); the other fields
    depend on the command (status: the chip, mode, pause, last step; act: sent, target, verdict, message...)."""

    command: str
    chat_id: str = ""
    status: str = ""                         # ok | done | guided | simulated | needs_confirmation | found | ...


class DesktopClient(Contract):
    """One external desktop client the owner created (engine/tools/desktop/surface_clients.py): never its token."""

    id: str
    name: str
    chat_id: str                             # the one chat whose desktop session it may use
    scopes: list[str]                        # observe status locate verify history annotate act
    created: Number | None = None
    last_used: Number | None = None


class DesktopClients(Contract):
    """GET /api/system/desktop-agent/clients: the clients, the scopes that exist, what no client ever does, the log."""

    clients: list[DesktopClient]
    scopes: list[str]
    default_scopes: list[str]
    never: list[str]
    log: list[dict[str, Any]] = []


class DesktopClientCreated(Contract):
    """POST /api/system/desktop-agent/clients: the new client and its token, shown this once (only its digest is kept)."""

    client: DesktopClient
    token: str


class DesktopClientCapabilities(Contract):
    """GET /api/desktop-clients/capabilities: what this client's token may call (its scopes, plus pause and stop)."""

    name: str
    chat_id: str
    scopes: list[str]
    commands: list[str]
    never: list[str]


class DesktopOverlay(Contract):
    """GET /api/system/desktop-agent/overlay and its changes (engine/tools/desktop/overlay.py, DESK-05): the ink drawn
    over the screen and the state always in view; the interface waits on `version` (long poll)."""

    version: int
    items: list[dict[str, Any]]              # {id, kind: pointer|arrow|box|circle|highlight|note, x, y, w, h, x2, y2, r,
                                             # label|text: {key, params}} in screen pixels
    status: dict[str, Any]                   # mode, listening, capturing, target, next, last ({key, params[, prefix]}),
                                             # speed, chat, bar
    screen: list[int] | None = None          # the X screen's size (the ink's coordinates), when known
    fence: int = 0                           # > 0: a frame is being grabbed, the interface hides its ink and says so
    speeds: list[str] = []                   # deliberate | balanced | fast
    x11: bool = False                        # the ink is drawn on the screen: the X11 click-through window or the GNOME
                                             # Shell extension (DESK-D1) runs
    x11_why: str = ""                        # why neither does ("" = one does, or not tried yet)
    keys: dict[str, str] = {}                # the shortcuts: clear / bar / stop -> "ctrl+alt+k" (desktop_agent.overlay_keys)


class SecurityLine(Contract):
    """One line of the Security status (engine/maintenance/security_status.py, SR26-38): never a secret value."""

    id: str                                  # sandbox | local_proof | seal | backups | disk | private_files | ...
    state: str                               # ok | off | unavailable | unknown | failed
    reason: str                              # a code the interface explains ("" = nothing to add)
    data: dict[str, Any]                     # the line's evidence (paths, modes, counts, check verdicts)


class SecurityStatus(Contract):
    """GET /api/system/security: every line, how many per state, when it was read."""

    lines: list[SecurityLine]
    counts: dict[str, int]
    checked_at: Number


class SetupRow(Contract):
    """One row of the Setup check (engine/maintenance/setup_advice.py, EV-10): a subject, its state and why."""

    id: str                                  # ollama | chat_model | coding_model | embedding_model | ollama_tuning | ...
    state: str                               # ok | suggest | yours | applied | unknown | info
    reason: str                              # a code the interface explains in words
    params: dict[str, Any]                   # the measured figures the reason cites
    setting: str                             # the setting it is about ("" = none)
    current: Any                             # its value in force
    value: Any                               # the value an explicit click writes (None = nothing to apply)
    command: str                             # a command to copy and run yourself ("" = none); never run by CarlEgid
    restart: bool                            # the value applies at the next start
    internet: bool                           # the command needs the Internet
    origin: str                              # default | card | yours ("" = no setting)


class SetupCheck(Contract):
    """GET /api/system/setup-check: the facts read (None = unknown) and the rows; a skipped card has none."""

    skipped: bool
    skipped_at: Number | None
    applied: int                             # values the card wrote that the reset would take back
    facts: dict[str, Any]
    rows: list[SetupRow]
    counts: dict[str, int]


class SetupCheckChanged(SetupCheck):
    """POST /api/system/setup-check/apply | reset | skip: the card again, with what the action changed."""

    written: str = ""                        # apply: the setting written
    restart: bool = False                    # apply: it takes effect at the next start
    removed: list[str] = []                  # reset: the settings taken back (settings.yaml's default again)


class PrivateFilesFixed(Contract):
    """POST /api/system/security/private-files: the previewed changes applied, and those that could not be."""

    changed: list[dict[str, Any]]            # path, mode (before), target, rollback
    failed: list[dict[str, Any]]


class AuditCheckpointAccepted(Contract):
    """POST /api/system/security/audit-checkpoint: the chain as it is now kept as its checkpoint (SR26-37)."""

    lines: int
    written_at: Number
