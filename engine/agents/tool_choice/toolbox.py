"""
Permission presets and toolbox per project.

A project can carry
  tool_preset   one of PRESETS: a named bundle of the switches that already exist
                  read_only        "Plan first" rules: the read-only tools only, writes refused at run time
                  computer_access  False = off for the project's chats (a preset never turns it ON)
                  full_access      False = "approve all" is ignored in the project's chats (never forced ON)
                  network          True / False = tests, scripts and shells of the project get / never get the
                                   network (the per-project switch of agent.sandbox_network_projects); None = as set
                  deny / allow     tool groups (below)
  toolbox       {"allow": [groups], "deny": [groups]}: the user's own list, merged with the preset's
                (deny = union, allow = the project's list when given, otherwise the preset's); it may also carry
                "permission_rules" {allow, deny, ask} by tool and command (engine/security/permissions/rule_sources.py)
                and the "permission_profile" chosen (engine/security/permissions/permission_modes.py)

Tool groups are the registry's groups (Tool.group: code, files, web, email, calendar, computer, mcp...), a few
finer groups named after what the user recognises, derived from the tool names (SUBGROUPS: git, python, shell,
browser, desktop), and the features (engine/core/features.py) as "feature:<name>" — so a project picks the modules
of its job: allow ["feature:core", "feature:coding"], or deny ["feature:media", "feature:voice"] (I217 M4). A tool is permitted when none of its groups is denied and, with an allow list, one of its groups
is allowed (ALWAYS_AVAILABLE meta tools stay: asking the user, the to-do list, loading instructions).

Where it applies
  - before tool selection: the selector only ranks permitted tools (fewer schemas = shorter prompt), and the final
    tool list of the turn is filtered once more (assistants, plan mode, fixed tools, project / media tools);
  - find_tools never lists nor enables a tool outside the toolbox;
  - at run time every call is checked again by conversation (sub-agents, arena candidates, hidden tools included):
    a tool outside the toolbox is refused like a denied permission.

What a preset or a toolbox can NEVER do: remove an explicit confirmation. Nothing here touches the permission
policies, the destructive-action guard, EXTERNAL_TOOLS / agent.confirm_external_actions, path rules or protected
paths; every switch of a preset only restricts (read-only, computer access off, approve-all off) except `network`,
which is the existing per-project network switch the user chooses by picking the preset. No preset and no toolbox
on the project = nothing changes (same tools, same prompts, byte-identical).
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Iterable

from engine.core.i18n import mark
from engine.core.service_views import ConversationStorage, SettingsView, ToolCatalogue

if TYPE_CHECKING:
    from engine.tools.framework.base import Tool

logger = logging.getLogger(__name__)

# Finer groups the user recognises, derived from the tool names (registry groups are coarse: git is in "code")
SUBGROUPS: dict[str, tuple[str, ...]] = {
    "git": ("git_", "forge_", "changelog_entry"),
    "python": ("run_python", "python_session", "reset_python_session", "install_package"),
    "shell": ("run_shell", "shell_session", "wait_for"),
    "browser": ("browser",),
    "desktop": ("take_screenshot", "mouse_click", "keyboard_type", "keyboard_key", "system_volume", "hardware_sensors", "open_path"),
}
# Meta tools an allow list never removes (they act on nothing): asking the user, the to-do list, instructions
ALWAYS_AVAILABLE = frozenset({"ask_user", "update_todos", "load_instructions", "find_tools"})

# Model-facing (English): result of a call outside the project's toolbox
TOOLBOX_REFUSAL = ("the tool {name} is not available in this project: the project's toolbox does not allow it. "
                   "Do the task with the tools you have, or tell the user which tool you would need.")
READ_ONLY_PRESET_REFUSAL = ("the tool {name} is not available in this project: the project is set to analysis only "
                            "(read-only tools). Describe the changes you would make instead.")
# Model-facing (English): one line of the turn note of a read-only project
READ_ONLY_PROJECT_NOTE = "This project is set to analysis only: read-only tools; propose changes in the answer."


@dataclass(frozen=True)
class Preset:
    key: str
    label: str
    description: str
    read_only: bool = False
    computer_access: bool | None = None       # only False is meaningful (never turns it on)
    full_access: bool | None = None           # only False is meaningful (never turns it on)
    network: bool | None = None               # tests / scripts / shells of the project
    allow: tuple[str, ...] = ()
    deny: tuple[str, ...] = ()

    def public(self) -> dict[str, Any]:
        return {"key": self.key, "label": self.label, "description": self.description, "read_only": self.read_only,
                "computer_access": self.computer_access, "full_access": self.full_access, "network": self.network,
                "allow": list(self.allow), "deny": list(self.deny)}


PRESETS: dict[str, Preset] = {preset.key: preset for preset in (
    Preset("analysis_only", mark("Analysis only"),
           mark("Read and explain: read-only tools, no computer access, no approve-all, no network for scripts."),
           read_only=True, computer_access=False, full_access=False, network=False, deny=("email", "scheduler")),
    Preset("sandboxed_coding", mark("Sandboxed coding"),
           mark("Edit and test the code in the sandbox: no git, no email or desktop, no approve-all, tests offline."),
           full_access=False, network=False, deny=("git", "email", "desktop", "calendar", "scheduler")),
    Preset("coding_git", mark("Coding + Git"),
           mark("Coding with git and the forge; tests of the project get the network. Pushes and PRs still ask."),
           network=True, deny=("email", "desktop", "calendar")),
    Preset("personal_automation", mark("Personal automation"),
           mark("Email, calendar, browser and scheduled tasks; no code execution, no approve-all."),
           full_access=False, deny=("code",)),
)}


@dataclass(frozen=True)
class ProjectPolicy:
    """The preset and the toolbox of one project, merged."""
    preset: Preset | None = None
    allow: frozenset[str] = field(default_factory=frozenset)
    deny: frozenset[str] = field(default_factory=frozenset)
    chat: "ProjectPolicy | None" = None       # the chat's own toolbox (I217 M4): it only narrows the project's

    @property
    def read_only(self) -> bool:
        return bool(self.preset and self.preset.read_only)

    @property
    def filters_tools(self) -> bool:
        return bool(self.allow or self.deny or self.read_only or (self.chat is not None and self.chat.filters_tools))

    def permits(self, tool: "Tool") -> bool:
        labels = groups_of(tool)
        if labels & self.deny:
            return False
        if self.allow and not (labels & self.allow) and tool.name not in ALWAYS_AVAILABLE:
            return False
        return self.chat is None or self.chat.permits(tool)

    def filter(self, tools: Iterable["Tool"]) -> list["Tool"]:
        return [tool for tool in tools if self.permits(tool)]

    def refusal(self, tool: "Tool") -> str | None:
        """Model-facing refusal of a call outside the project's rules (None: allowed)."""
        if not self.permits(tool):
            return TOOLBOX_REFUSAL.format(name=tool.name)
        if self.read_only and not tool.read_only:
            return READ_ONLY_PRESET_REFUSAL.format(name=tool.name)
        return None


FEATURE_PREFIX = "feature:"      # a feature as a toolbox group (I217 M4): "feature:coding" = every coding tool


def groups_of(tool: "Tool") -> set[str]:
    """Registry group of the tool, the finer groups its name belongs to and its feature ("feature:<name>")."""
    from engine.tools.framework.catalogue import feature_of

    labels = {str(getattr(tool, "group", "") or "")}
    feature = feature_of(tool)
    if feature:
        labels.add(FEATURE_PREFIX + feature)
    if type(tool).__module__.startswith("engine.domains."):      # a domain tool of its own feature stays in "agents"
        labels.add(FEATURE_PREFIX + "agents")
    name = str(getattr(tool, "name", "") or "")
    for group, prefixes in SUBGROUPS.items():
        if any(name == prefix or (prefix.endswith("_") and name.startswith(prefix)) for prefix in prefixes):
            labels.add(group)
    return labels


def known_groups(services: ToolCatalogue | None = None) -> list[str]:
    """Every group a toolbox can name: the registry's (live: MCP tools included), SUBGROUPS and the features."""
    from engine.core.features import FEATURES

    groups = set(SUBGROUPS) | {"mcp"} | {FEATURE_PREFIX + name for name in FEATURES}
    tools = getattr(services, "tools", None) if services is not None else None
    if tools is not None:
        groups |= {str(t.group) for t in tools.all() if getattr(t, "group", "")}
    return sorted(groups)


def parse_toolbox(raw: Any) -> dict[str, list[str]]:
    """The stored toolbox ({"allow": [...], "deny": [...]}) from JSON text or a dict; malformed = empty."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw) if raw.strip() else {}
        except ValueError:
            return {"allow": [], "deny": []}
    if not isinstance(raw, dict):
        return {"allow": [], "deny": []}

    def names(key: str) -> list[str]:
        value = raw.get(key) or []
        return sorted({str(item).strip().lower() for item in value if str(item).strip()}) if isinstance(value, list) else []

    return {"allow": names("allow"), "deny": names("deny")}


def validate_toolbox(raw: Any, groups: Iterable[str], previous: Any = None) -> str:
    """
    JSON to store ("" = no toolbox); ValueError naming an unknown group, PermissionRuleError a permission rule not
    understood. The toolbox also keeps the project's / chat's "permission_rules" {allow, deny, ask} (engine/security/
    permissions/rule_sources.py): they filter no group, they judge each call. A body without that key keeps the
    rules of `previous` (the stored toolbox): the dialog that edits the groups never clears them.
    """
    from engine.security.permissions.permission_rules import validate_entries
    from engine.security.permissions.rule_sources import TOOLBOX_KEY, toolbox_rules

    toolbox: dict[str, Any] = dict(parse_toolbox(raw))
    known = set(groups)
    unknown = sorted({g for g in toolbox["allow"] + toolbox["deny"] if g not in known})
    if unknown:
        raise ValueError(", ".join(unknown))
    rules = toolbox_rules(raw) if isinstance(raw, dict) and TOOLBOX_KEY in raw else toolbox_rules(previous)
    if rules:
        rules = validate_entries(rules)
        if any(rules.values()):
            toolbox[TOOLBOX_KEY] = rules
    from engine.security.permissions.permission_modes import PROFILE_KEY, toolbox_profile

    profile = toolbox_profile(raw) if isinstance(raw, dict) and PROFILE_KEY in raw else toolbox_profile(previous)
    if profile:                                       # the permission profile chosen (permission_modes.py): kept too
        toolbox[PROFILE_KEY] = profile[:80]
    if not toolbox["allow"] and not toolbox["deny"] and TOOLBOX_KEY not in toolbox and PROFILE_KEY not in toolbox:
        return ""
    return json.dumps(toolbox, sort_keys=True)


def policy_of(project: dict[str, Any] | None) -> ProjectPolicy | None:
    """The project's merged policy; None when it has neither a preset nor a toolbox (nothing changes)."""
    if not project:
        return None
    preset = PRESETS.get(str(project.get("tool_preset") or ""))
    toolbox = parse_toolbox(project.get("toolbox"))
    if preset is None and not toolbox["allow"] and not toolbox["deny"]:
        return None
    allow = toolbox["allow"] or list(preset.allow if preset else ())
    deny = set(toolbox["deny"]) | set(preset.deny if preset else ())
    return ProjectPolicy(preset, frozenset(allow), frozenset(deny))


def policy_for_conversation(services: ConversationStorage, conversation: dict[str, Any] | str | None) -> ProjectPolicy | None:
    """
    Policy of the chat (conversation dict or id): its project's preset and toolbox, narrowed by the chat's own toolbox
    (I217 M4: a tool must be permitted by both; the chat can never widen what its project denies). None when neither
    has one, or on any lookup error.
    """
    try:
        if isinstance(conversation, str):
            conversation = services.conversations.get_conversation(conversation)
        project_id = conversation.get("project_id") if conversation else None
        project = policy_of(services.projects.get(project_id)) if project_id else None
        chat = policy_of({"toolbox": conversation.get("toolbox")}) if conversation and conversation.get("toolbox") else None
        if chat is None:
            return project
        if project is None:
            return chat
        return ProjectPolicy(project.preset, project.allow, project.deny, chat=chat)
    except Exception as exc:                          # a lookup problem never blocks a turn
        logger.debug("Project policy not read: %s", exc)
        return None


def blocks(policy: ProjectPolicy | None, switch: str) -> bool:
    """True when the project's preset turns this switch ("computer_access" / "full_access") off."""
    return bool(policy and policy.preset and getattr(policy.preset, switch) is False)


def network_override(services: SettingsView, project: dict[str, Any] | None) -> bool | None:
    """The preset's network switch for tests / scripts of the project (None: as the settings and grants say)."""
    policy = policy_of(project)
    return policy.preset.network if policy and policy.preset else None


def catalog(services: ToolCatalogue | None = None) -> dict[str, Any]:
    """What the interface shows: the presets with their switches and the groups a toolbox can name."""
    return {"presets": [preset.public() for preset in PRESETS.values()], "groups": known_groups(services),
            "subgroups": {name: list(prefixes) for name, prefixes in SUBGROUPS.items()}}


def _give_to_the_sandbox() -> None:
    """The sandbox plan reads a project preset's network switch through this module (engine/sandbox/core/plan.py)."""
    from engine.sandbox.core import plan

    plan.PROJECT_NETWORK = network_override


_give_to_the_sandbox()
