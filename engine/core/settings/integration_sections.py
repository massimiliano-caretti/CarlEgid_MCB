"""
Typed shapes of the settings sections that stay free mappings at run time (AR-15): every integrations.<name>
subsection, calendar, agent.specialists.<name>, each mcp_servers.<name> connector, remote_models.endpoints.<name> and
llamacpp.local_models.<name>.

The engine keeps reading these sections as dicts (integration_options(), settings.calendar, the channel adapters'
config...): the dataclasses below are the reference config_problems() checks them against, nothing else. A problem
(an unknown section or key, with the nearest valid one; a wrong type; a connector with neither command nor url) is
a WARNING: logged when the settings are loaded and listed by the doctor, so an existing local overlay with a typo
never stops the engine. A message names keys and types, never a value (tokens and passwords live in these sections).

The defaults here are the documented ones (config/settings.yaml); INTEGRATION_DEFAULTS (loading.py) must agree with
them, a test checks it. A new key read by the code is added to its dataclass, or the doctor reports it as unknown.
agent.specialists accepts any agent name (custom agents are defined at run time): only the keys of each are checked.
"""

from __future__ import annotations

import dataclasses
import difflib
import types
import typing
from dataclasses import dataclass, field
from typing import Any, Union


# --------------------------------------------------------------------------- #
# integrations.<name>
# --------------------------------------------------------------------------- #

@dataclass
class OpenAiApiSection:
    api_key: str = ""
    agent_model: str = ""
    computer_access: bool = True
    auto_approve: bool = False
    model_aliases: dict[str, str] = field(default_factory=dict)
    monitor_size: int = 500              # the API monitor's kept /v1 requests (engine/api/compat/monitor.py); 0 = off
    gpu_wait_s: float = 600              # longest wait of a /v1 GPU request for the chat turns (compat/gpu_admission.py)
    stored_responses: bool = False       # /v1/responses stays stateless (A63-04, engine/api/compat/responses_state.py)
    stored_responses_days: float = 30    # retention of a stored response
    stored_responses_max: int = 200      # stored responses per account (the oldest finished make room)
    prompt_cache_retention: bool = False  # /v1 chat: a client's prompt_cache_retention checked against its engine (A63-08)
    compaction: bool = False             # POST /v1/responses/compact and its item (A63-06, compat/responses_compaction.py)
    responses_websocket: bool = False    # WS /v1/responses, multiplexed and steerable (A63-05, compat/responses_streams.py)
    responses_websocket_streams: int = 4  # streams running at once per caller
    responses_websocket_resume_s: float = 600  # how long a stream without a connection waits for a reconnect
    vector_stores: bool = False          # /v1/vector_stores and file search over the collections (compat/vector_stores.py)
    batches: bool = False                # /v1/batches (A63-07, engine/api/compat/batches.py): off = 404
    batches_days: float = 30             # retention of a finished batch
    batches_max: int = 20                # batches kept per account (the oldest finished make room)
    batches_max_requests: int = 500      # requests in one batch
    event_webhooks: list[str] = field(default_factory=list)   # webhook endpoints (ids or names) of the /v1 events
    python_sessions: bool = False        # /v1/python_sessions and the code_interpreter tool (A63-10, compat/python_sessions.py)
    python_sessions_expire_minutes: float = 20   # a session unused this long: its kernel closed, its folder removed
    python_sessions_max: int = 4         # live sessions per account
    python_sessions_upload_mb: int = 50  # largest upload into a session


@dataclass
class BrowserExtensionSection:
    enabled: bool = True
    model: str = "auto"
    effort: str = "normal"
    computer_access: bool = False
    allowed_origins: list[str] = field(default_factory=list)
    browsing_memory: bool = False
    annotations: bool = False          # "Annotate an element" (A63-18): a picked element + comment reaches the model


@dataclass
class ChannelTasksSection:
    """integrations.<channel>.tasks: agent tasks started from the channel (engine/integrations/channels/agent_tasks.py)."""
    enabled: bool = False
    mention: str = "@carlegid"
    dedicated: list[str] = field(default_factory=list)
    allowed_senders: list[str] = field(default_factory=list)
    project_id: str = ""
    folder: str = ""
    permission_mode: str = "plan"
    permission_rules: dict[str, list[str]] = field(default_factory=dict)
    approval_channel: str = ""
    approval_timeout_s: float = 600
    progress_every_s: float = 60
    report_max_chars: int = 3000
    model: str = ""


@dataclass
class ChannelSection:
    """The keys every chat channel reads (engine/integrations/channels/base.py, inbound.py)."""
    enabled: bool = True
    model: str = "auto"
    max_messages_per_minute: int = 6
    tasks: dict[str, Any] = field(default_factory=dict)


@dataclass
class TelegramSection(ChannelSection):
    token_env_var: str = "CARLEGID_TELEGRAM_TOKEN"
    poll_timeout_s: float = 50
    stream_drafts: bool = False              # the answer streams into a draft with Stop (telegram_drafts.py)
    approval_buttons: bool = False           # approvals with buttons, friction by risk (telegram_buttons.py)
    topics: bool = False                     # one topic per chat in the private chat (telegram_topics.py)
    rich_messages: bool = False              # reports and long answers as rich messages (telegram_rich.py)
    applice_widgets: bool = False            # small AppliCE as widgets in the chat (telegram_widgets/)
    voice_replies: bool = False              # an answer also as an AI-marked voice note (telegram_voice.py)
    command_menu: bool = False               # the commands in the menu, the suggestions as buttons (telegram_menu.py)
    reactions_feedback: bool = False         # a 👍 / 👎 reaction = the thumbs feedback (telegram_reactions.py)
    attentive_notices: bool = False          # agent tasks: one notice at the end, quiet hours (telegram_notices.py)
    quiet_hours: str = ""                    # "HH:MM-HH:MM" local time, "" = none (attentive_notices)
    continue_on_phone: bool = False          # "Continue on the phone": a PC chat bound here (telegram_phone.py)


@dataclass
class DiscordSection(ChannelSection):
    token_env_var: str = "CARLEGID_DISCORD_TOKEN"
    gateway_url: str = ""


@dataclass
class MatrixSection(ChannelSection):
    token_env_var: str = "CARLEGID_MATRIX_TOKEN"
    homeserver: str = ""
    sync_timeout_ms: int = 30000
    oauth_client_uri: str = ""               # https page about CarlEgid named at the OAuth sign-in (MAS); "" = no sign-in


@dataclass
class SignalSection(ChannelSection):
    cli_path: str = ""
    receive_timeout_s: float = 30


@dataclass
class EmailChannelSection(ChannelSection):
    poll_interval_s: float = 60
    subject_tag: str = "[CarlEgid]"
    require_authentication: str = "paired"


@dataclass
class SlackSection(ChannelSection):
    token_env_var: str = "CARLEGID_SLACK_TOKEN"
    app_token_env_var: str = "CARLEGID_SLACK_APP_TOKEN"
    poll_interval_s: float = 20


@dataclass
class TeamsSection(ChannelSection):
    secret_env_var: str = "CARLEGID_TEAMS_CLIENT_SECRET"
    poll_interval_s: float = 15


@dataclass
class LinearSection(ChannelSection):
    token_env_var: str = "CARLEGID_LINEAR_API_KEY"
    poll_interval_s: float = 30


@dataclass
class ForgeSection:
    provider: str = "auto"
    hosts: dict[str, str] = field(default_factory=dict)
    remote: str = "origin"
    branch_template: str = "{type}/{issue}-{slug}"
    draft: bool = True
    max_ci_rounds: int = 3
    ci_wait_timeout_s: float = 1200
    ci_poll_initial_s: float = 15
    ci_poll_max_s: float = 60
    merge_method: str = "squash"
    verified_commits: str = "off"        # off | warn | require: files changed after the last passing tests (forge/verified.py)
    # PC-8.15: the PR description (and forge_pr action=evidence) names the commit the recorded tests cover and the
    # environment they ran in (forge/commit_evidence.py); False = the description as before
    pr_evidence: bool = True
    # PC-8.15: after a CI failure, compare each failing check with the base branch and send a targeted fix attempt
    # for the failures the PR brought (forge/ci_compare.py), at most ci_fix_attempts times; False = as before
    ci_fix_loop: bool = False
    ci_fix_attempts: int = 2
    gh_path: str = ""                    # the CLI's path when it is not on PATH (forge/detect.py "<cli>_path")
    glab_path: str = ""


@dataclass
class ForgeWatchSection:
    enabled: bool = False
    interval_s: float = 900
    min_severity: str = "high"
    review_drafts: bool = False
    # RG-6 (engine/coding/approvals): after the review, a pull request its repository's .carlegid/approvals.yml allows
    # is merged by CarlEgid and logged with its rule; false = no policy is read and nothing is ever merged
    auto_merge: bool = False


@dataclass
class WebhooksSection:
    enabled: bool = False
    max_attempts: int = 3
    timeout_s: float = 10
    max_report_chars: int = 2000


@dataclass
class AutomationGitSection:
    """integrations.automation_git (FEAT-7): every change of an automation committed to a local Git repository."""
    enabled: bool = False
    folder: str = ""                       # "" = data/automations_git
    remote: str = ""                       # where "Send to the remote" pushes (a pull request is reviewed there)


@dataclass
class UsagePricesSection:
    """integrations.usage_prices (FEAT-21): {model pattern: [USD per million input tokens, per million output]}."""
    models: dict = field(default_factory=dict)


@dataclass
class QuotasSection:
    """integrations.quotas (PC-4.4, engine/security/auth/quotas.py): the accounts' daily limits, off by default."""
    enabled: bool = False                  # false = nobody is limited, whatever the admin panel lists
    messages_per_day: int = 0              # every account without a limit of its own or of its groups (0 = none)
    tokens_per_day: int = 0                # input + output tokens of its turns and agent runs (0 = none)


@dataclass
class LdapSection:
    """integrations.ldap (FEAT-20): sign-in with the company directory's password; the bind password never here."""
    enabled: bool = False
    url: str = ""                                  # ldaps://ldap.example.org (or ldap:// with start_tls)
    start_tls: bool = False
    ca_file: str = ""                              # the company's CA certificate when the system does not trust it
    bind_dn: str = ""                              # CarlEgid's service account ("" = an anonymous search)
    password_env_var: str = "CARLEGID_LDAP_BIND_PASSWORD"    # or data/secrets/ldap_bind_password
    base_dn: str = ""
    user_filter: str = "(uid={username})"          # Active Directory: (sAMAccountName={username})
    create_accounts: bool = False                  # a directory user without a linked account gets an ordinary one
    timeout_s: float = 10
    group_base_dn: str = ""                        # PC-4.2: where the groups are ("" = memberOf only)
    group_filter: str = "(member={dn})"            # {dn} / {username} escaped; posixGroup: (memberUid={username})
    group_map: dict = field(default_factory=dict)  # a group's DN (or its cn) -> a CarlEgid group (sso_groups.py)
    group_map_all: bool = False                    # an unmapped group -> the CarlEgid group of its cn


@dataclass
class ScimSection:
    """integrations.scim (FEAT-20): the identity provider creates, updates and disables accounts and groups."""
    enabled: bool = False
    token_env_var: str = "CARLEGID_SCIM_TOKEN"     # or data/secrets/scim_token (at least 32 characters)


@dataclass
class OidcSection:
    """integrations.oidc (FEAT-20): sign-in with the company's identity provider; the secret never here."""
    enabled: bool = False
    label: str = ""                        # the button: "Sign in with <label>"
    issuer: str = ""                       # e.g. https://login.example.org/realms/acme
    client_id: str = ""
    secret_env_var: str = "CARLEGID_OIDC_CLIENT_SECRET"   # or data/secrets/oidc_client_secret; none = PKCE only
    scopes: str = "openid email profile"
    create_accounts: bool = False          # a verified identity of an allowed domain gets an ordinary account
    allowed_domains: list = field(default_factory=list)
    groups_claim: str = "groups"           # PC-4.2: the ID token's groups claim ("" = off; a.b = a nested claim)
    group_map: dict = field(default_factory=dict)   # claim value -> CarlEgid group (sso_groups.py)
    group_map_all: bool = False            # an unmapped value -> the CarlEgid group of that name


@dataclass
class TriggersSection:
    max_per_minute: int = 6
    max_payload_bytes: int = 16384
    dedupe_window_s: float = 600         # a delivery key seen again within this window starts nothing (0 = off)


@dataclass
class McpServeSection:
    tools: list[str] | str = field(default_factory=list)          # a comma-separated text works too
    allow_modifying: list[str] | str = field(default_factory=list)
    ask_agent: bool = False
    codicebook: bool = False        # the owner's CodiCEBooks as notebook_* tools (engine/integrations/mcp_notebooks.py)
    agents: list[str] | str = field(default_factory=list)
    agents_modifying: list[str] | str = field(default_factory=list)
    prompts: bool = True            # prompts/list + prompts/get: saved prompts and custom agents (mcp_prompts.py)
    revision_2026: bool = True
    http: bool = False
    http_host: str = "127.0.0.1"
    http_port: int = 8789
    http_origins: list[str] | str = field(default_factory=list)
    http_allow_network: bool = False
    http_sessions: int = 8
    http_oauth: bool = False        # MCPP-C4: also sign clients in with OAuth (engine/integrations/mcp_authorization.py)
    http_oauth_access_minutes: int = 15
    http_public_url: str = ""       # the https address of a TLS proxy in front of it ("" = the address asked)
    http_approve_url: str = ""      # where the owner approves ("" = CarlEgid's interface on this computer)


@dataclass
class McpBridgeSection:
    reconnect: bool = True
    reconnect_attempts: int = 6
    reconnect_max_s: float = 60
    follow_list_changed: bool = True
    description_chars: int = 600
    destructive_hint_confirms: bool = False
    discover_probe: bool = True
    http_check_s: float = 30
    timeout_s: float = 300
    parallel_reads: bool = True
    sampling: str = "ask"           # ask | auto | off (engine/integrations/mcp_client_features.py)
    elicitation: str = "ask"        # ask | off
    pin_tools: bool = True          # a tool whose definition changed since its approval asks again (mcp_pinning.py)
    pin_programs: bool = True       # a local connector's changed program asks again (mcp_provenance.py)
    sandbox_new_connectors: bool = True   # a local connector added by hand starts sandboxed (mcp_isolation.py)
    builtin_duplicates: str = "both"    # both | builtin | mcp (engine/integrations/mcp_duplicates.py)
    duplicate_ranking: str = "latency"  # latency | off


@dataclass
class McpWebSection:
    enabled: bool = True
    search: str = "auto"
    parallel_url: str = "https://search.parallel.ai/mcp"
    registry_url: str = "https://registry.modelcontextprotocol.io"
    install_dir: str = ""
    timeout_s: float = 20


@dataclass
class PackageCatalogSection:
    sources: list[str] = field(default_factory=list)
    timeout_s: float = 120
    max_repo_mb: float = 50


@dataclass
class ConnectorsSection:
    """The native connectors (engine/integrations/connectors/hub.py): services.<name> is a ConnectorServiceSection."""
    services: dict[str, dict] = field(default_factory=dict)


@dataclass
class ConnectorServiceSection:
    """One native connector (engine/integrations/connectors/config.py ServiceConfig): off until enabled."""
    enabled: bool = False
    url: str = ""
    account: str = ""
    secret_env_var: str = ""
    writes: bool = False
    permission: str = "ask"
    timeout_s: float = 30.0
    verify_tls: bool = True
    ca_file: str = ""
    options: dict[str, Any] = field(default_factory=dict)


@dataclass
class AvatarPhotoSection:                      # engine/integrations/avatar_photo.py (the avatar app)
    enabled: bool = False                      # the animated photograph (or 3D head) beside the chat; off = none
    url: str = ""                              # "" = CarlEgid's own instance; set: an avatar app it does not start
    port: int = 8786                           # CarlEgid's own instance (never the owner's studio, 8765)
    command: str = ""                          # the avatar app's program ("" = its own, avatar_instance.COMMAND)
    storage_dir: str = ""                      # its 3D state; "" = the media folder's avatar/heads
    head_3d: str = ""                          # a saved 3D head loaded read-only into it (the 3D button)
    embed_path: str = "/embed"
    mode: str = "2d"                           # "2d" the animated photograph, "3d" the 3D head
    gaze: str = "ahead"                        # "ahead", "pointer" or "face" (the speaker's face, webcam)
    photo: str = ""                            # the configured frontal photograph (empty: the avatar app's own portrait)
    visemes: bool = True                       # the lips' shapes of what is said (lipsync/); false = loudness only
    visemes_aligned: bool = False              # ...also for voices without phoneme timings (the saved voices)
    lipsync_lead_s: float = 0.03               # the mouth's track this much earlier (request + picture latency)
    carlegid_photo: str = "~/facce di CarlEgid/1_frontale.png"   # CarlEgid's own face
    carlegid_head_3d: str = ""                 # CarlEgid's saved 3D head; "" = <storage_dir>/carlegid_head.npz if built


@dataclass
class HuggingFaceSection:                      # the Model Hub's token (engine/domains/science/mlresearch/model_hub/hub_token.py)
    token_enabled: bool = False                # the owner's token, only for a gated file the Model Hub downloads (UNS-D1)


INTEGRATION_SECTIONS: dict[str, type] = {
    "openai_api": OpenAiApiSection, "browser_extension": BrowserExtensionSection, "telegram": TelegramSection,
    "discord": DiscordSection, "matrix": MatrixSection, "signal": SignalSection, "email": EmailChannelSection,
    "slack": SlackSection, "teams": TeamsSection, "linear": LinearSection,
    "forge": ForgeSection, "forge_watch": ForgeWatchSection, "webhooks": WebhooksSection, "triggers": TriggersSection,
    "automation_git": AutomationGitSection, "usage_prices": UsagePricesSection, "quotas": QuotasSection,
    "oidc": OidcSection, "scim": ScimSection, "ldap": LdapSection,
    "mcp_serve": McpServeSection, "mcp_bridge": McpBridgeSection, "mcp_web": McpWebSection,
    "package_catalog": PackageCatalogSection, "connectors": ConnectorsSection, "avatar_photo": AvatarPhotoSection,
    "huggingface": HuggingFaceSection,
}


# --------------------------------------------------------------------------- #
# calendar, agent.specialists.<name>, mcp_servers.<name>
# --------------------------------------------------------------------------- #

@dataclass
class CalendarSection:
    caldav_url: str = ""
    url: str = ""                        # the store's own name of caldav_url (container.py merges both)
    username: str = ""
    password_env_var: str = "CARLEGID_CALDAV_PASSWORD"
    calendar_name: str = ""


@dataclass
class SpecialistSection:
    """agent.specialists.<name> (specialist_runner.py, delegation/model_policy.py, delegation/budget.py)."""
    model: str = ""
    effort: str = ""
    think: bool | str | None = None          # true / false (or the words on / off)
    max_steps: int = 0
    model_required: bool | str = False
    model_fallback: str = "wait"


@dataclass
class PermissionProfileSection:
    """agent.permission_profiles.<name> (engine/security/permissions/permission_modes.py)."""
    mode: str = "ask"
    allow: list[str] = field(default_factory=list)
    deny: list[str] = field(default_factory=list)
    ask: list[str] = field(default_factory=list)
    description: str = ""


@dataclass
class McpServerSection:
    """One connector (engine/integrations/mcp_bridge.py): command (stdio) or url (Streamable HTTP or SSE)."""
    command: str = ""
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    env_file: str = ""
    url: str = ""
    oauth: dict[str, str] = field(default_factory=dict)
    permission: str = "ask"
    enabled: bool = True
    template: str = ""
    start: str = "always"                 # always | on_demand (engine/integrations/mcp_on_demand.py, I217 M4 c)
    idle_stop_s: float = 300.0            # on_demand: stopped after this many seconds without a call
    transport: str = ""                   # url: streamable-http (default) | sse (engine/integrations/mcp_http.py)
    headers: dict[str, str] = field(default_factory=dict)   # url: sent with every request (an API key), stored 0600
    cwd: str = ""                         # command: its working folder (an MCP-W install: MCP_W/<name>)
    sandbox: bool = False                 # command: run inside the task sandbox (engine/integrations/mcp_sandbox.py)
    agents: list[str] = field(default_factory=list)   # delegated agents that also get its tools ("*" = every agent)
    builtin_duplicates: str = ""          # both | builtin | mcp for this connector ("" = integrations.mcp_bridge's)
    duplicate_group: str = ""             # connectors with the same value offer interchangeable tools (mcp_duplicates.py)
    source: str = ""                      # mcp_registry = added by MCP-W from the official registry
    registry_name: str = ""
    version: str = ""
    size_bytes: int = 0


@dataclass
class RemoteEndpointSection:
    """remote_models.endpoints.<name> (engine/llm/backends/openai_compatible/endpoints.py Endpoint)."""
    base_url: str = ""
    models: list[str] = field(default_factory=list)
    list_models: bool = True
    context_window: int = 0
    router: bool = False
    network_users: bool = False
    tools: bool = True
    vision: bool = False
    timeout_s: float = 120
    provider: str = "openai"              # openai (chat completions) | anthropic (Messages API)


@dataclass
class LocalModelSection:
    """llamacpp.local_models.<name> (engine/llm/backends/llamacpp/local_models.py LocalModel)."""
    gguf: str = ""
    adapters: dict = field(default_factory=dict)
    default_adapter: str = ""
    draft: dict = field(default_factory=dict)
    n_gpu_layers: Union[int, str] = "auto"
    thinking: bool = True
    context: int = 0
    mmproj: str = ""                     # the vision projector GGUF (loaded when llamacpp.vision is on)
    same_as: str = ""                    # the Ollama model this GGUF is another file of (same base model and quantisation,
                                         # e.g. with its MTP head): offered as its llama.cpp engine ("" = none)


@dataclass
class LocalDraftSection:
    """llamacpp.local_models.<name>.draft: a draft file, or (type mtp, no path) the MTP head inside the model's GGUF."""
    type: str = ""                       # draft-mtp (mtp) | draft-dflash | draft-eagle3 | draft-simple | none
    path: str = ""
    n_max: int = 0                       # tokens drafted per step (0 = llamacpp.draft_max, else llama.cpp's default)
    n_min: int = 0


# --------------------------------------------------------------------------- #
# Checking
# --------------------------------------------------------------------------- #

def config_problems(settings: Any) -> list[str]:
    """Every problem of the free sections of loaded Settings, as warnings naming keys and types (never values)."""
    problems: list[str] = []
    integrations = getattr(settings, "integrations", None) or {}
    for name, values in integrations.items():
        shape = INTEGRATION_SECTIONS.get(name)
        if shape is None:
            problems.append(_unknown(f"integrations.{name}", name, INTEGRATION_SECTIONS, "section"))
        else:
            problems += section_problems(f"integrations.{name}", values, shape)
            if issubclass(shape, ChannelSection) and isinstance(values, dict):
                problems += section_problems(f"integrations.{name}.tasks", values.get("tasks"), ChannelTasksSection)
    services = (integrations.get("connectors") or {}).get("services") if isinstance(
        integrations.get("connectors"), dict) else None
    for name, values in (services if isinstance(services, dict) else {}).items():
        problems += section_problems(f"integrations.connectors.services.{name}", values, ConnectorServiceSection)
    problems += section_problems("calendar", getattr(settings, "calendar", None) or {}, CalendarSection)
    specialists = getattr(getattr(settings, "agent", None), "specialists", None) or {}
    for name, values in specialists.items():
        problems += section_problems(f"agent.specialists.{name}", values, SpecialistSection)
    profiles = getattr(getattr(settings, "agent", None), "permission_profiles", None) or {}
    for name, values in (profiles.items() if isinstance(profiles, dict) else ()):
        problems += section_problems(f"agent.permission_profiles.{name}", values, PermissionProfileSection)
    for name, values in (getattr(settings, "mcp_servers", None) or {}).items():
        found = section_problems(f"mcp_servers.{name}", values, McpServerSection)
        if isinstance(values, dict) and not (values.get("command") or values.get("url")):
            found.append(f"mcp_servers.{name}: needs `command` (a program) or `url` (an http address)")
        problems += found
    remote = getattr(getattr(settings, "remote_models", None), "endpoints", None) or {}
    for name, values in remote.items() if isinstance(remote, dict) else ():
        problems += section_problems(f"remote_models.endpoints.{name}", values, RemoteEndpointSection)
    local = getattr(getattr(settings, "llamacpp", None), "local_models", None) or {}
    for name, values in local.items() if isinstance(local, dict) else ():
        problems += section_problems(f"llamacpp.local_models.{name}", values, LocalModelSection)
        if isinstance(values, dict) and isinstance(values.get("draft"), dict):
            problems += section_problems(f"llamacpp.local_models.{name}.draft", values["draft"], LocalDraftSection)
    return problems


def section_problems(path: str, values: Any, shape: type) -> list[str]:
    """The unknown keys and wrong types of one mapping against its dataclass."""
    if values is None:
        return []
    if not isinstance(values, dict):
        return [f"{path}: expected a mapping of keys, found {_kind(values)}"]
    hints = typing.get_type_hints(shape)
    known = {item.name for item in dataclasses.fields(shape)}
    problems = []
    for key, value in values.items():
        if key not in known:
            problems.append(_unknown(f"{path}.{key}", str(key), known, "key"))
        elif not _accepts(hints[key], value):
            problems.append(f"{path}.{key}: expected {_expected(hints[key])}, found {_kind(value)}")
    return problems


def _unknown(path: str, name: str, valid, what: str) -> str:
    nearest = difflib.get_close_matches(name, sorted(valid), n=1, cutoff=0.6)
    return f"{path}: unknown {what}" + (f" (did you mean `{nearest[0]}`?)" if nearest else "")


_NAMES = {bool: "true / false", int: "a whole number", float: "a number", str: "text", list: "a list",
          dict: "a mapping", type(None): "nothing"}


def _accepts(hint: Any, value: Any) -> bool:
    origin = typing.get_origin(hint) or hint
    if origin in (Union, types.UnionType):
        return any(_accepts(option, value) for option in typing.get_args(hint))
    if value is None:
        return origin in (str, list, dict, type(None))       # an empty YAML value: the code reads `or default`
    if origin is bool:
        return isinstance(value, bool)
    if origin is int:
        return isinstance(value, int) and not isinstance(value, bool)
    if origin is float:
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if origin is list:
        return isinstance(value, (list, tuple))
    return isinstance(value, origin) if isinstance(origin, type) else True


def _expected(hint: Any) -> str:
    origin = typing.get_origin(hint) or hint
    if origin in (Union, types.UnionType):
        return " or ".join(_expected(option) for option in typing.get_args(hint) if option is not type(None))
    return _NAMES.get(origin, str(origin))


def _kind(value: Any) -> str:
    for kind in (bool, int, float, str, dict):
        if isinstance(value, kind):
            return _NAMES[kind]
    return "a list" if isinstance(value, (list, tuple)) else "nothing" if value is None else type(value).__name__
