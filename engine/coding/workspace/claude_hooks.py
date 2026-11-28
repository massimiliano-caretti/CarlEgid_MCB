"""
Hooks of Claude Code's format, read from the project's .claude/settings.json "hooks" block:

    {"hooks": {"PreToolUse": [{"matcher": "Bash|Edit", "hooks": [{"type": "command", "command": "./guard.sh",
                                                                  "timeout": 30}]}]}}

Each Claude Code event becomes the CarlEgid event of engine/coding/workspace/hook_protocol.py (PreToolUse ->
before_tool, Stop -> turn_stop, ...); the matcher of the tool events becomes globs on CarlEgid's tool names
(Bash -> run_shell / shell_session, Edit / Write / MultiEdit -> the edit tools, Read -> read_file, Grep ->
search_code, Glob -> find_files, WebFetch -> fetch_webpage, WebSearch -> web_search, mcp__* as it is; "*" or none =
every tool). The matchers of the other events are not used (every hook of the event runs). Only "command" hooks.

A plugin's hooks/hooks.json has the same shape (plugin_hooks): only an enabled plugin's, only once the owner approved
its hooks for its exact files (engine/storage/plugins/registry.py), for every chat of the owner.

These hooks are project files like CarlEgid.md: they join the project's hook set and run only through its
authorization (project_hooks.authorize: the exact commands shown and asked like run_shell; in a cloned or downloaded
project always asked, also with "approve everything", until the owner trusts it). agent.claude_hooks off = never read.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import replace
from pathlib import Path
from typing import Any

from engine.coding.workspace.hook_protocol import CARLEGID_EVENTS
from engine.core.service_views import SettingsView

logger = logging.getLogger(__name__)

SETTINGS_FILE = ".claude/settings.json"
CLAUDE_SOURCE = ".claude/settings.json"
MAX_FILE_BYTES = 256 * 1024
TOOL_EVENTS = ("before_tool", "after_tool")
# Claude Code's tool names -> CarlEgid's
TOOL_NAMES = {
    "Bash": ("run_shell", "shell_session"),
    "Edit": ("edit_file", "multi_edit", "replace_symbol", "apply_patch", "edit_notebook"),
    "MultiEdit": ("multi_edit", "edit_file"),
    "Write": ("write_file",),
    "NotebookEdit": ("edit_notebook",),
    "Read": ("read_file",),
    "Grep": ("search_code",),
    "Glob": ("find_files",),
    "WebFetch": ("fetch_webpage",),
    "WebSearch": ("web_search",),
}
EVERY_TOOL = ("", "*", ".*")


# --------------------------------------------------------------------------- #
# Tool names
# --------------------------------------------------------------------------- #

def tool_patterns(matcher: str) -> list[str]:
    """
    CarlEgid tool-name globs of a Claude Code matcher ("Bash|Edit", "mcp__github__.*", "Read"); [] = every tool.
    A name CarlEgid does not know is kept as it is (it matches a CarlEgid tool of that very name, or nothing).
    """
    patterns: list[str] = []
    for token in str(matcher or "").split("|"):
        token = token.strip().strip("^$")
        if token.startswith("(") and ")" not in token:          # "(Bash|Edit)": the group's parentheses
            token = token[1:]
        if token.endswith(")") and "(" not in token:
            token = token[:-1]
        if token in EVERY_TOOL:
            return []
        name = re.sub(r"\(.*\)$", "", token).strip()            # Bash(git status:*) -> Bash
        for pattern in TOOL_NAMES.get(name) or (name.replace(".*", "*").replace("\\", ""),):
            if pattern and pattern not in patterns:
                patterns.append(pattern)
    return patterns


# --------------------------------------------------------------------------- #
# The settings file
# --------------------------------------------------------------------------- #

def read_settings_hooks(root: Path) -> dict[str, Any]:
    """The "hooks" block of <root>/.claude/settings.json ({} when absent, not readable or not valid)."""
    path = Path(root) / SETTINGS_FILE
    try:
        if not path.is_file() or path.is_symlink() or path.stat().st_size > MAX_FILE_BYTES:
            return {}
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError) as exc:
        logger.info("Hooks of %s not read: %s", path, exc)
        return {}
    hooks = data.get("hooks") if isinstance(data, dict) else None
    return hooks if isinstance(hooks, dict) else {}


def hooks_from_claude(raw: dict[str, Any], source: str = CLAUDE_SOURCE) -> list:
    """CarlEgid Hooks (marked claude_format) of a Claude Code "hooks" block; unknown events and types are skipped."""
    from engine.coding.workspace.project_hooks import MAX_HOOKS_PER_EVENT, Hook, _timeout

    hooks: list = []
    for claude_event, groups in (raw or {}).items():
        event = CARLEGID_EVENTS.get(str(claude_event))
        if event is None or not isinstance(groups, list):
            continue
        for group in groups:
            if not isinstance(group, dict) or not isinstance(group.get("hooks"), list):
                continue
            pattern = ", ".join(tool_patterns(group.get("matcher") or "")) if event in TOOL_EVENTS else ""
            for entry in group["hooks"]:
                if not isinstance(entry, dict) or entry.get("type", "command") != "command":
                    continue
                command = " ".join(str(entry.get("command") or "").split("\n")).strip()
                if command and sum(1 for h in hooks if h.event == event) < MAX_HOOKS_PER_EVENT:
                    hooks.append(Hook(event, command, _timeout(entry.get("timeout"), event), pattern, source,
                                      claude_format=True))
    return hooks


def claude_hooks(services: SettingsView, root: Path) -> list:
    """The project's Claude Code hooks ([] with agent.claude_hooks off or without the file)."""
    agent = getattr(getattr(services, "settings", None), "agent", None)
    if getattr(agent, "claude_hooks", True) is False:
        return []
    return hooks_from_claude(read_settings_hooks(root))


# --------------------------------------------------------------------------- #
# Plugins
# --------------------------------------------------------------------------- #

def plugin_hooks(services: SettingsView) -> list:
    """The hooks of the enabled plugins whose hooks the owner approved ([] with agent.claude_hooks off)."""
    from engine.storage.plugins.manifest import PluginError, hooks_block
    from engine.storage.plugins.registry import active_plugins

    agent = getattr(getattr(services, "settings", None), "agent", None)
    if getattr(agent, "claude_hooks", True) is False:
        return []
    hooks: list = []
    for plugin in active_plugins(getattr(services, "settings", None)):
        if not plugin.hooks:
            continue
        try:
            block = hooks_block(plugin.root, plugin.manifest)
        except PluginError as exc:
            logger.info("Hooks of the plugin %s not read: %s", plugin.name, exc)
            continue
        hooks += [replace(hook, plugin_root=str(plugin.root))
                  for hook in hooks_from_claude(block, source=f"plugin {plugin.name}")]
    return hooks
