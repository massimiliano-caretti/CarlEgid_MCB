"""
Where the permission rules of a chat come from (the rule model is permission_rules.py), merged in this order:

  settings              agent.permission_rules {allow, deny, ask} of the settings (every chat)
  profile <name>        the chat's permission profile (agent.permission_profiles, chosen for the chat or its project:
                        permission_modes.py)
  project settings      the chat's project (project dialog): "permission_rules" inside the project's toolbox
  chat settings         the chat's own toolbox: "permission_rules"
  CarlEgid.md           front matter of the open code folder, "permissions: {allow, deny, ask}" (where its hooks live)
  .claude/settings.json the open code folder's Claude Code settings: ONLY its "permissions" block (allow / deny / ask);
                        a malformed file is ignored with a warning
  this request          the rules the chat's current request carried (carlegid --allowed-tools / --disallowed-tools:
                        request_rules.py), kept until the chat's next turn
  learned rule "..."    the deny / ask rules of the turn's user's learned rules installed as guards with his OK
                        (engine/memory/rule_hooks, SG-5; never an allow), in rules_for only (they need the turn's user)

The two files of the folder are written by whoever wrote the project: their deny and ask rules always apply, their
allow rules only in the user's own project (engine/coding/workspace/project_trust.py local_tools_allowed: not cloned
or downloaded, or trusted by the user). In a network user's turn only deny and ask rules count (an allow never widens
what such a user can do). Order inside one effect does not matter: deny > ask > allow (permission_rules.decide).
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

from engine.core.i18n import msg
from engine.security.permissions import request_rules
from engine.security.permissions.permission_modes import profile_for
from engine.security.permissions.permission_rules import ALLOW, Rule, RuleSet, parse_entries
from engine.core.service_views import ConversationStorage

if TYPE_CHECKING:
    from engine.tools.framework.base import ToolContext

logger = logging.getLogger(__name__)

SOURCE_SETTINGS, SOURCE_PROJECT, SOURCE_CHAT = "settings", "project settings", "chat settings"
CARLEGID_FILE = "CarlEgid.md"
CLAUDE_SETTINGS = ".claude/settings.json"
TOOLBOX_KEY = "permission_rules"           # inside a project's / chat's toolbox JSON (engine/agents/tool_choice/toolbox.py)
MAX_FILE_BYTES = 200_000

# (path) -> (mtime_ns, size, rules, problems): the files are read again only when they change
_file_cache: dict[str, tuple[int, int, list[Rule], list[str]]] = {}


# --------------------------------------------------------------------------- #
# The folder's files
# --------------------------------------------------------------------------- #

def _carlegid_rules(text: str, base: str, problems: list[str]) -> list[Rule]:
    from engine.coding.workspace.project_hooks import _front_matter

    block = _front_matter(text).get("permissions")
    return parse_entries(block, CARLEGID_FILE, base, problems) if block is not None else []


def _claude_rules(text: str, base: str, problems: list[str]) -> list[Rule]:
    try:
        data = json.loads(text)
    except ValueError as exc:
        logger.warning("%s of %s not valid JSON, its permission rules are ignored: %s", CLAUDE_SETTINGS, base, exc)
        problems.append(msg("{file} is not valid JSON: its permission rules are ignored.", file=CLAUDE_SETTINGS))
        return []
    block = data.get("permissions") if isinstance(data, dict) else None
    if block is None:
        return []
    if not isinstance(block, dict):
        logger.warning("%s of %s: \"permissions\" is not an object, ignored", CLAUDE_SETTINGS, base)
        problems.append(msg("{file}: the \"permissions\" block is not valid and was ignored.", file=CLAUDE_SETTINGS))
        return []
    only = {key: block.get(key) for key in ("allow", "deny", "ask") if key in block}
    return parse_entries(only, CLAUDE_SETTINGS, base, problems)


def _read_cached(path: Path, parser, base: str) -> tuple[list[Rule], list[str]]:
    try:
        stat = path.stat()
    except OSError:
        return [], []
    key = str(path)
    cached = _file_cache.get(key)
    if cached is not None and cached[:2] == (stat.st_mtime_ns, stat.st_size):
        return cached[2], cached[3]
    problems: list[str] = []
    try:
        text = path.read_text(encoding="utf-8", errors="replace")[:MAX_FILE_BYTES]
        rules = parser(text, base, problems)
    except Exception as exc:                          # rules are a help: a broken file never breaks the turn
        logger.warning("Permission rules of %s not read: %s", path, exc)
        rules, problems = [], [msg("{file} could not be read: its permission rules are ignored.", file=path.name)]
    _file_cache[key] = (stat.st_mtime_ns, stat.st_size, rules, problems)
    if len(_file_cache) > 256:
        _file_cache.pop(next(iter(_file_cache)))
    return rules, problems


def folder_rules(root: Path | str | None, settings: Any = None) -> RuleSet:
    """The rules of CarlEgid.md and .claude/settings.json of a code folder (allow rules only in an own project)."""
    if not root:
        return RuleSet()
    root = Path(os.path.realpath(root))
    base = str(root)
    found = RuleSet()
    for path, parser in ((root / CARLEGID_FILE, _carlegid_rules), (root / CLAUDE_SETTINGS, _claude_rules)):
        rules, problems = _read_cached(path, parser, base)
        found.rules += rules
        found.problems += problems
    if any(rule.effect == ALLOW for rule in found.rules) and not _own_project(root, settings):
        found.rules = [rule for rule in found.rules if rule.effect != ALLOW]
        found.problems.append(msg("The allow rules of the project's files are not applied: the project looks cloned or "
                                  "downloaded. Its deny and ask rules apply."))
    return found


def _own_project(root: Path, settings: Any) -> bool:
    from engine.coding.workspace.project_trust import local_tools_allowed

    try:
        return local_tools_allowed(root, settings)
    except Exception as exc:                          # unsure: the folder's allow rules do not apply
        logger.debug("Project trust not known for %s: %s", root, exc)
        return False


# --------------------------------------------------------------------------- #
# Stored rules (settings, project, chat)
# --------------------------------------------------------------------------- #

def toolbox_rules(raw: Any) -> Any:
    """The "permission_rules" block of a stored toolbox (JSON text or dict), None when it has none."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw) if raw.strip() else None
        except ValueError:
            return None
    return raw.get(TOOLBOX_KEY) if isinstance(raw, dict) else None


def settings_rules(settings: Any) -> Any:
    return getattr(getattr(settings, "agent", None), "permission_rules", None)


def rules_for_conversation(services: ConversationStorage, conversation: dict | None, project_root: Path | str | None,
                           restricted: bool = False) -> RuleSet:
    """Every rule of the chat, merged (module docstring); a lookup problem never blocks a turn."""
    found = RuleSet()
    settings = getattr(services, "settings", None)
    found.rules += parse_entries(settings_rules(settings), SOURCE_SETTINGS, problems=found.problems)
    try:
        profile = profile_for(services, conversation)
        if profile is not None:
            found.rules += parse_entries(profile.rules, f"profile {profile.name}", problems=found.problems)
        project_id = conversation.get("project_id") if conversation else None
        project = services.projects.get(project_id) if project_id else None
        if project:
            found.rules += parse_entries(toolbox_rules(project.get("toolbox")), SOURCE_PROJECT, problems=found.problems)
        if conversation and conversation.get("toolbox"):
            found.rules += parse_entries(toolbox_rules(conversation.get("toolbox")), SOURCE_CHAT, problems=found.problems)
    except Exception as exc:
        logger.debug("Stored permission rules not read: %s", exc)
    if project_root is not None and not restricted:
        folder = folder_rules(project_root, settings)
        found.rules += folder.rules
        found.problems += folder.problems
    found.rules += request_rules.rules_of((conversation or {}).get("id"))
    if restricted:
        found.rules = [rule for rule in found.rules if rule.effect != ALLOW]
    return found


def rules_for(services: ConversationStorage, context: "ToolContext") -> RuleSet:
    """The rules that judge the calls of this turn (its conversation, open folder and user)."""
    conversation = None
    conversations = getattr(services, "conversations", None)
    if conversations is not None and context.conversation_id:
        try:
            conversation = conversations.get_conversation(context.conversation_id)
        except Exception as exc:
            logger.debug("Conversation not read for the permission rules: %s", exc)
    found = rules_for_conversation(services, conversation, context.project_root, bool(context.restricted))
    try:
        from engine.memory.rule_hooks.enforce import permission_rules
        found.rules += permission_rules(services, context)
    except Exception as exc:                          # a help: the chat's own rules still judge the call
        logger.warning("Learned rules not read for the permission rules: %s", exc)
    return found


def denied_tool_names(services: ConversationStorage, context: "ToolContext", names) -> set[str]:
    """The tools a whole-tool deny rule removes from this turn (never raises: {} on any problem)."""
    try:
        ruleset = rules_for(services, context)
        return set(ruleset.whole_tool_denials(names)) if ruleset else set()
    except Exception as exc:
        logger.debug("Whole-tool denials not read: %s", exc)
        return set()


def without_denied_tools(services: ConversationStorage, context: "ToolContext", tools: list) -> list:
    """`tools` without those a whole-tool deny rule names (the model never sees them)."""
    denied = denied_tool_names(services, context, [tool.name for tool in tools])
    return [tool for tool in tools if tool.name not in denied] if denied else tools


def code_folder_of(services: ConversationStorage, conversation: dict) -> Path | None:
    """The chat's open code folder (its own, else its project's), as the turn opens it (without its worktree)."""
    folder = conversation.get("code_folder")
    if not folder and conversation.get("project_id"):
        project = services.projects.get(conversation["project_id"])
        folder = project.get("folder") if project else None
    path = Path(folder) if folder else None
    return path if path is not None and path.is_dir() else None


def reset_cache() -> None:
    _file_cache.clear()
