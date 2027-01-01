"""Response contracts of the engine itself and the owner's switches: health, models, doctor, power, channels, MCP."""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract


class Health(Contract):
    """Liveness (AR-35): "ollama" / "comfyui" are the last cached probe results, null before the first."""

    engine: str
    ollama: Any
    comfyui: Any


class ReadyReport(Contract):
    """GET /api/ready (engine/app/readiness.py): the overall state and each component's {state, reason, required};
    the same body with HTTP 503 while starting or when a required component failed."""

    status: str
    components: dict[str, Any]


class NetworkActivity(Contract):
    """The WEB icon (engine/core/platform/net_activity.py): the tools and Internet hosts in use right now."""

    active: bool
    recent: bool
    what: list[str]
    since: float | None
    last_at: float | None
    mcp: dict[str, Any]          # MCP-W's own use: {active, recent, what, last_at}
    mcp_enabled: bool            # the MCP-W switch
    blocked: bool = False        # the WEB button of this user: his Internet blocked (net_block.py)
    attempts: dict[str, Any] = {}  # {count, last}: the attempts the button stopped for him (net_attempts.py)


class WebAgent(Contract):
    """One MCP server of the Internet on the Agents-W list (engine/integrations/mcp_web_servers.py)."""

    id: str
    name: str
    role: str                    # search | registry | connector
    reach: str                   # host · transport (never the full address)
    state: str                   # off | idle | in_use
    doing: list[str]             # its tools running now
    last_at: float | None        # when its last use ended


class WebAgents(Contract):
    """GET /api/system/mcp-web: the MCP-W switch and every web agent with its live state."""

    enabled: bool
    now: float
    agents: list[WebAgent]


class NetworkBlock(Contract):
    """The WEB button of the signed-in user (engine/core/platform/net_block.py): his Internet blocked."""

    blocked: bool
    refused: int                 # connections and lookups refused since the start (every user's)
    attempts: dict[str, Any] = {}  # {count, last}: the attempts the button stopped for him (net_attempts.py)


class NetworkAttempt(Contract):
    """One attempt to reach the Internet that the WEB button stopped (engine/core/platform/net_attempts.py)."""

    id: str
    at: float
    kind: str                    # tool | connection | lookup | send | program | code | page
    conversation_id: str = ""
    model: str = ""
    tool: str = ""
    arguments: str = ""          # the tool call's arguments as the model wrote them
    host: str = ""
    port: int | None = None
    url: str = ""
    data: str = ""               # what it was about to send (a bounded preview)
    detail: str = ""
    stopped: str = ""


class NetworkAttempts(Contract):
    """GET /api/system/network-attempts: the signed-in user's attempts after a time, oldest first."""

    attempts: list[NetworkAttempt]
    count: int
    last: float


class NetworkAttemptsCleared(Contract):
    """DELETE /api/system/network-attempts: how many of the user's attempts were forgotten."""

    cleared: int


class AgentsBlock(Contract):
    """The Agenti button of the signed-in user (engine/core/platform/agents_block.py): his sub-agents blocked."""

    blocked: bool


class Resources(Contract):
    kv_cache: Any
    gpu: dict[str, Any]
    ram: dict[str, Any]
    models: list[dict[str, Any]]


class Model(Contract):
    """A model of the list (engine/llm/catalogue/model_registry.py ModelInfo.to_dict)."""

    name: str
    source: str
    capabilities: list[str]
    context_length: int | None
    vision: bool
    tools: bool
    thinking: bool
    provider: str | None = None           # the backend of a non-Ollama model ("openai_compatible": a remote one)
    quantization: str | None = None       # Ollama's quantization_level, a llama.cpp GGUF's file type (UNS-13)
    fine_tuned: str | None = None         # "adapter" / an adapter's key = a fine-tuned model; None = not (UNS-13)
    stays_local: bool = False             # a "remote" model served on this computer (colibrì, vLLM): nothing leaves it


class DoctorCheck(Contract):
    id: str
    group: str
    status: str                        # ok | warn | fail | info
    title: str
    detail: str
    hint: Any
    level: str | None = None           # how far its evidence goes: off | configured | executed | checked | verified |
                                       # not_checked (engine/maintenance/doctor_evidence.py)


class EvidenceLevel(Contract):
    """One evidence level of the checks: its short label and what it means (both localizable)."""

    level: str
    label: str
    meaning: str


class DoctorReport(Contract):
    checks: list[DoctorCheck]
    status: str                        # the worst status of the checks
    counts: dict[str, int] | None = None
    levels: dict[str, int] | None = None                  # how many checks at each evidence level present
    evidence_levels: list[EvidenceLevel] | None = None    # the legend of every level
    project: str | None = None
    elapsed_ms: int | None = None


class PowerState(Contract):
    running: bool
    loaded: list[Any]
    on: bool


class PreparedModel(Contract):
    """The model chosen in the page, loaded for the next message (engine/app/model_choice.py)."""

    state: str                         # ready | skipped | replaced | off
    model: str
    reason: str                        # why it is left to the next turn; "" when ready


class QuietState(Contract):
    """Quiet benchmark mode (engine/llm/residency/quiet.py): on, why, since / until, what was held back."""

    on: bool
    env: bool
    label: str
    since: float | None = None
    until: float | None = None
    deferred: dict
    ended: float | None = None


class Channel(Contract):
    name: str
    label: str
    running: bool


class Channels(Contract):
    channels: list[Channel]


class Agents(Contract):
    enabled: bool
    agents: list[dict[str, Any]]
    errors: list[Any]
    domain_agents: list[dict[str, Any]]
    built_in: list[str] = []          # the built-in specialists usable here (Agents-L's idle menu)
    roles: list[dict[str, Any]] = []  # PC-7.3: the callable roles ({name, label, description}; the owner only)


class McpTools(Contract):
    tools: list[dict[str, Any]]        # MCP tool descriptors (Tool.definition().to_mcp())
    revision_2026: bool
    jobs: dict[str, Any] = {}          # I213 M3: tools whose operations start jobs (mcp_server.jobs)
    http: dict[str, Any] = {}          # UNS-25: the Streamable HTTP transport's settings (mcp_server.http_options)


class McpKey(Contract):
    """UNS-25: an API key presented to `carlegid mcp-serve --http`, checked by the engine."""
    scope: str                         # full | read_only (the only scopes the HTTP transport accepts)
    read_only: bool
    key_id: str


class McpOAuthAnswer(Contract):
    """MCPP-C4: an answer of the OAuth authorization server of `carlegid mcp-serve --http` (mcp_authorization.py),
    relayed by the CLI: `status` is the HTTP status the CLI gives its client, `body` the JSON it sends."""
    status: int
    body: dict[str, Any] = {}
    location: str = ""                 # /authorize: where the browser goes (the owner's approval page, or the client)


class McpOAuthRequest(Contract):
    """MCPP-C4: an authorization request waiting for the owner (the interface's approval dialog)."""
    request_id: str
    client_name: str
    redirect_uri: str
    redirect_host: str
    local: bool                        # the redirect stays on this computer (a loopback address)
    scopes_requested: list[str]
    scopes_allowed: list[str]
    grant_days: list[int]
    default_days: int


class McpOAuthDecision(Contract):
    redirect: str                      # where the owner's browser goes now (the client, with a code or an error)


class McpOAuthGrants(Contract):
    enabled: bool                      # integrations.mcp_serve.http_oauth
    grants: list[dict[str, Any]]       # {id, client_name, scope, resource, created, expires, last_used}


class McpOAuthToken(Contract):
    active: bool                       # introspection for the resource server (the CLI) only


class McpResources(Contract):
    resources: list[dict[str, Any]]    # I213 M4: the fine-tuning runs' results (uri, name, title, mimeType, size)


class McpResourceContents(Contract):
    contents: list[dict[str, Any]]     # resources/read: {uri, mimeType, text | blob}


class McpPrompts(Contract):
    prompts: list[dict[str, Any]]      # prompts/list: {name, title, description, arguments} (mcp_prompts.listed)


class McpPrompt(Contract):
    description: str = ""
    messages: list[dict[str, Any]]     # prompts/get: [{role, content: {type: text, text}}]


class Cancelled(Contract):
    cancelled: bool


class BrowserPing(Contract):
    ok: bool
    name: str
    language: str | None
    interface_port: int
    interface_https: bool
    computer_access: bool


class BrowserAgentPoll(Contract):
    """POST /api/browser/agent/poll: the commands for the user's browser (CarlEgid uses it only while the user switched
    it on in the extension); available=False when the owner turned it off or the pairing is not the owner's."""
    commands: list[dict]
    available: bool


class SignIn(Contract):
    """POST /api/auth/login (the CLI, the Python client and the editors sign in too): the account and its session
    token, or {"totp_required": true} when the account's authenticator code is needed."""

    user: dict[str, Any] | None = None
    token: str | None = None
    totp_required: bool | None = None


class SignedOut(Contract):
    ok: bool


class Me(Contract):
    """GET / PATCH /api/auth/me: the signed-in user, null for a guest (an expired session reads as a guest)."""
    user: dict[str, Any] | None = None



class PermissionRuleEntry(Contract):
    """One allow / ask / deny rule by tool and command (engine/security/permissions/permission_rules.py)."""

    rule: str                    # as written: "Bash(npm test:*)"
    effect: str                  # allow | ask | deny
    tool: str
    specifier: str | None
    source: str                  # settings | project settings | chat settings | CarlEgid.md | .claude/settings.json
    tools: list[str]             # the CarlEgid tools it reaches (registered now)


class EffectiveRules(Contract):
    """GET /api/permission-rules/effective: every rule that judges the calls of a chat, and what was not understood."""

    conversation_id: str
    precedence: list[str]        # ["deny", "ask", "allow"]
    rules: list[PermissionRuleEntry]
    problems: list[str]


class PermissionProfileEntry(Contract):
    """One named permission profile of agent.permission_profiles (engine/security/permissions/permission_modes.py)."""

    name: str
    mode: str                    # ask | accept_edits | plan
    description: str
    allow: list[str]
    deny: list[str]
    ask: list[str]


class PermissionModeState(Contract):
    """GET / PUT /api/permission-modes: a chat's permission mode, its profile and what can be chosen."""

    conversation_id: str
    mode: str                    # ask | accept_edits | plan (full is sent with each message, never remembered)
    modes: list[str]             # ["ask", "accept_edits", "plan", "full"]: the order Shift+Tab cycles them
    profile: str                 # "" = none
    profile_source: str          # chat | project | ""
    profiles: list[PermissionProfileEntry]
    guardian: str                # off | advise | auto (agent.permission_guardian)
    problems: list[str]


class McpServerEntry(Contract):
    """GET / POST /api/mcp/servers (owner only): one connector, running or added disabled; config masked, no secret."""

    name: str
    status: str                  # the bridge's connection status (disabled: added from the interface, not started)
    error: Any = None            # why it is not connected (None = no error)
    tools: list[dict[str, Any]]  # name, title, description of each tool
    isolation: str = ""          # sandboxed | not_sandboxed | remote (engine/integrations/mcp_isolation.py, SR26-28)
    sandbox_note: str = ""       # a sandboxed connector that fails: it runs in the sandbox, how to switch it off
    provenance: dict[str, Any] = {}   # its program pinned: state verified | new | changed | not_verifiable | unknown
