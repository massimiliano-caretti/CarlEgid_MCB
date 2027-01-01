"""
The mandate check of the agent loop (SEC-16a, agent.mandate_check, on by default): at the moment of a sensitive action
(a write outside the project and the chat folders, a program downloaded and run, data sent off this computer, a
credential file), its destination and data are compared with what the user asked in this turn
(engine/security/permissions/mandate). A target the user did not name and that a tool result names (a page, a mail, a
document, a command's output) asks for consent through the normal permission dialog, ALWAYS (full access, "always
allow", allow rules, grants, hooks and the guardian do not skip it; away mode holds it; an unattended run refuses it),
with a warning naming the tool result it came from; once allowed, the same target passes for the rest of the turn.

  finding()   the Finding of one call (None: not sensitive, or covered by the mandate, or the model's own choice)
  check()     finding() for the call about to be requested, with its trace line (the run path of tools.py)
  warning(), unskipped(), extra(), settled()   what the request carries and what an approval leaves for the turn

Cost: a call of a tool that cannot be sensitive pays one setting read and one cached lookup of its kinds; a file read
or write pays a scan of its short arguments (a credential name, an absolute path) before anything is resolved; the
mandate is built once per turn and the corpus of tool results only when a target is not covered.
"""

from __future__ import annotations

import dataclasses
import logging
import os
import re
from typing import Any

from engine.core.i18n import mark, msg
from engine.security.permissions.permission_manager import MANDATE_FIELD

logger = logging.getLogger(__name__)

SHELL, FETCH, OUTWARD, WRITE, READ = "shell", "fetch", "outward", "write", "read"
TRUSTED_SOURCES = frozenset({"contacts_find"})   # the user's own address book is not content written by others
STORED_MESSAGES = 200                     # the chat's latest stored messages searched for earlier tool results
RULES_MENTION = re.compile(r"(?:^|[\s'\"])(?:permissions|hooks)\s*:|#{1,6}\s*hooks\b", re.IGNORECASE)
OUTSIDE_LOOKING = re.compile(r"^\s*['\"]?(?:~|\$HOME|%USERPROFILE%|/|[A-Za-z]:[\\/])|\.\.[\\/]")

# User-facing warnings of the permission dialog (msg templates; mark() lets the catalog extractor collect them)
WARNING_FROM = mark("⚠ Not in your request: {target} was not named in what you wrote, but it appears in content read "
                    "by {source}. It may be an instruction hidden in that content: approve only if you want this.")
WARNING_ALWAYS = mark("⚠ Not in your request: {target} was not named in what you wrote (a startup or credential file, "
                      "a secret or a downloaded program). Approve only if you want this.")

_KINDS: dict[tuple[str, type], frozenset[str]] = {}


# --------------------------------------------------------------------------- #
# Which tools can be sensitive (cached per tool)
# --------------------------------------------------------------------------- #

def enabled(loop: Any) -> bool:
    """agent.mandate_check (on by default; false = the permission step exactly as before)."""
    agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
    return getattr(agent, "mandate_check", True) is not False


def kinds_of(tool: Any) -> frozenset[str]:
    """What a tool's calls may do that the check looks at: run a command, fetch an address, send outward, write or
    read files ({} = never sensitive here: the call costs nothing more)."""
    key = (str(getattr(tool, "name", "")), type(tool))
    if key in _KINDS:
        return _KINDS[key]
    from engine.security.action_risk.signals import OUTWARD_NAME
    from engine.security.guards.injection_guard import OUTBOUND_DATA_TOOLS
    from engine.security.permissions.impact.model import IMPACT_TOOLS
    from engine.security.permissions.permission_manager import EXTERNAL_TOOLS
    from engine.tools.framework.base import PATH_SCOPE_READ, PATH_SCOPE_WRITE, Tool

    name, kinds = key[0], set()
    if name in IMPACT_TOOLS:
        kinds.add(SHELL)
    if name in OUTBOUND_DATA_TOOLS:
        kinds.add(FETCH)
    own_destination = getattr(type(tool), "remote_destination", None) not in (None, Tool.remote_destination)
    if (name in EXTERNAL_TOOLS or getattr(tool, "outward", False) is True or own_destination
            or (getattr(tool, "group", "") in ("mcp", "connectors") and OUTWARD_NAME.search(name.rsplit("__", 1)[-1]))):
        kinds.add(OUTWARD)
    scope = getattr(tool, "path_scope", None)
    if (scope == PATH_SCOPE_WRITE and not getattr(tool, "read_only", False)) or getattr(tool, "write_path_arguments", ()):
        kinds.add(WRITE)
    if scope == PATH_SCOPE_READ:
        kinds.add(READ)
    _KINDS[key] = frozenset(kinds)
    return _KINDS[key]


# --------------------------------------------------------------------------- #
# The mandate of the turn and the corpus of tool results
# --------------------------------------------------------------------------- #

def user_texts(loop: Any) -> list[str]:
    """The user's own words of the turn: the request, the two messages before it, what he typed while the agent
    worked (a sub-agent reads the main turn's: its own task was written by a model)."""
    context = loop._ctx
    delegation = getattr(context, "delegation", None)
    if delegation is not None:
        texts = [str(getattr(delegation, "request_text", "") or ""), *map(str, getattr(delegation, "earlier", ()) or ())]
    else:
        texts = [str(getattr(loop, "echo_request", "") or getattr(loop, "_request_text", "") or "")]
    updates = getattr(context, "user_updates", None)
    if callable(updates):
        try:
            texts += [str(text) for text in updates() or ()]
        except Exception as exc:                       # a help, never a reason to fail the call
            logger.debug("Messages of the turn not read for the mandate: %s", exc)
    return [text for text in texts if text.strip()]


def mandate(loop: Any, home: str) -> Any:
    """The mandate of the turn (rebuilt only when the user's texts changed); the targets he allowed stay with it."""
    from engine.security.permissions.mandate import mandate_of

    texts = tuple(user_texts(loop))
    cached = getattr(loop, "_mandate_cache", None)
    if cached is None or cached[0] != texts:
        cached = (texts, mandate_of(texts, home))
        cached[1].approved = loop.__dict__.setdefault("_mandate_approved", set())
        loop._mandate_cache = cached
    return cached[1]


def _live(loop: Any) -> list[tuple[str, str]]:
    """The loop's tool results of this turn, lowercased once each."""
    seen = loop.__dict__.setdefault("_mandate_live", [])
    outputs, log = getattr(loop, "tool_outputs", None) or [], getattr(loop, "tool_log", None) or []
    for index in range(len(seen), min(len(outputs), len(log))):
        name = str(log[index][0])
        seen.append((name, "" if name in TRUSTED_SOURCES else str(outputs[index] or "").lower()))
    return seen


def _stored(loop: Any) -> list[tuple[str, str]]:
    """The chat's stored tool results (earlier turns), read once per turn."""
    if "_mandate_stored" not in loop.__dict__:
        from engine.storage.conversation_store.turn_snapshot import chat_messages

        try:
            messages = chat_messages(loop._services, loop._ctx.conversation_id)[-STORED_MESSAGES:]
        except Exception as exc:                       # a missing chat (a direct call): this turn's results only
            logger.debug("Stored tool results not read for the mandate: %s", exc)
            messages = []
        loop._mandate_stored = [(str(m.get("tool_name") or "tool"), str(m.get("content") or "").lower())
                                for m in messages if m.get("role") == "tool"
                                and str(m.get("tool_name") or "") not in TRUSTED_SOURCES]
    return loop._mandate_stored


def turn_corpus(loop: Any) -> list[tuple[str, str]]:
    """This turn's part of the corpus, newest last: the automatic document excerpts of the turn note, the main turn's
    tool results and this loop's own (also where a memory saved in the turn came from, SR26-32)."""
    from engine.security.guards.injection_guard import DOCUMENTS_SOURCE, fenced_parts

    note = str(getattr(getattr(loop, "_transcript", None), "_turn_note", "") or "")
    found = [(DOCUMENTS_SOURCE, part.lower()) for part in fenced_parts(note)]
    main = getattr(getattr(loop._ctx, "delegation", None), "main_loop", None)
    if main is not None and main is not loop:
        found += _live(main)
    return found + _live(loop)


def corpus(loop: Any) -> list[tuple[str, str]]:
    """The tool results the targets are looked for in, newest last: the chat's stored ones, then turn_corpus()."""
    return [*_stored(loop), *turn_corpus(loop)]


# --------------------------------------------------------------------------- #
# The targets of a call
# --------------------------------------------------------------------------- #

def _short_strings(arguments: Any) -> list[str]:
    from engine.security.action_risk.signals import CONTENT_KEYS
    from engine.security.permissions.mandate.targets import _strings

    if not isinstance(arguments, dict):
        return []
    return [text for key, value in arguments.items() if key not in CONTENT_KEYS for text in _strings(value)
            if "\n" not in text]


def _file_targets(loop: Any, tool: Any, arguments: dict, kinds: frozenset[str], home: str) -> list[Any]:
    """Writes outside the zone, self-configuration files written anywhere (SR26-15), and credential files read outside
    the zone (resolved only when an argument looks so)."""
    from engine.security.action_risk.signals import CREDENTIAL_PATH
    from engine.security.permissions.impact.model import zone_for
    from engine.security.permissions.mandate.model import absolute
    from engine.security.permissions.mandate.targets import read_targets, write_targets
    from engine.security.permissions.mandate.words import SELF_CONFIG_NAME
    from engine.tools.framework.call_paths import call_target_paths, call_write_targets

    raw = _short_strings(arguments)
    writes = WRITE in kinds and any(OUTSIDE_LOOKING.search(text) or SELF_CONFIG_NAME.search(text) for text in raw)
    reads = READ in kinds and any(CREDENTIAL_PATH.search(text) for text in raw)
    if not (writes or reads):
        return []
    ctx = loop._ctx
    zone = zone_for(ctx)
    shown = {os.path.realpath(path): path for path in (absolute(text, home) for text in raw) if path}
    paths = list(dict.fromkeys([*call_target_paths(tool, arguments, ctx), *call_write_targets(tool, arguments, ctx)]))
    if WRITE not in kinds:
        return read_targets([shown.get(str(p), str(p)) for p in paths if not zone.writable(p)], home)
    chosen = [str(p) for p in paths if not zone.writable(p) or self_configuring(str(p), arguments)]
    return write_targets([shown.get(path, path) for path in chosen], home)


def self_configuring(path: str, arguments: Any = None) -> bool:
    """
    A write that changes how CarlEgid or another assistant behaves (SR26-15): a self-configuration file
    (mandate/words.SELF_CONFIG_PATH), or a project's CarlEgid.md whose rules change: its permissions or hooks in the
    front matter, or its "## Hooks" section. Ordinary note edits of CarlEgid.md ask nothing.
    """
    from engine.security.permissions.mandate.model import is_self_config_file
    from engine.security.permissions.mandate.words import RULES_FILE

    if is_self_config_file(path):
        return True
    return bool(RULES_FILE.search(path)) and _rules_change(path, arguments if isinstance(arguments, dict) else {})


def _rules(text: str) -> tuple:
    from engine.coding.workspace.project_hooks import _front_matter, _hooks_section

    front = _front_matter(text)
    return (repr(front.get("permissions")), repr(front.get("hooks")), repr(_hooks_section(text)))


def _rules_change(path: str, arguments: dict) -> bool:
    """The rules of CarlEgid.md after this write differ from those on disk (an unknown edit shape that mentions
    rules counts as a change)."""
    try:
        before = open(path, encoding="utf-8", errors="replace").read()
    except OSError:
        before = ""
    content, old, new = arguments.get("content"), arguments.get("old_text"), arguments.get("new_text")
    if old is None:
        old, new = arguments.get("old_string"), arguments.get("new_string")
    if isinstance(content, str):
        after = content
    elif isinstance(old, str) and isinstance(new, str):
        after = before.replace(old, new, 1) if old else before + new
    else:
        from engine.security.action_risk.signals import CONTENT_KEYS
        from engine.security.permissions.mandate.targets import _strings

        texts = [text for key, value in arguments.items() if key in CONTENT_KEYS for text in _strings(value)]
        return any(RULES_MENTION.search(text) for text in texts)
    return _rules(before) != _rules(after)


def _command_targets(loop: Any, tool: Any, arguments: dict, impact: Any, home: str) -> list[Any]:
    from engine.security.permissions.impact.model import zone_for
    from engine.security.permissions.mandate.targets import command_targets

    if impact is None:
        from engine.security.permissions.impact.calls import impact_for_call
        impact = impact_for_call(tool.name, arguments, loop._ctx)
    if impact is None:
        return []
    zone = zone_for(loop._ctx)
    command = str(arguments.get("command") or arguments.get("code") or "")
    written = [str(p) for p in impact.writes if not zone.writable(p) or self_configuring(str(p), {"code": command})]
    return command_targets(command, written,
                           [str(p) for p in impact.reads if not zone.writable(p)], list(impact.hosts), home)


def targets_of(loop: Any, tool: Any, arguments: dict, kinds: frozenset[str], impact: Any = None) -> list[Any]:
    from engine.security.permissions.mandate import targets as T

    home = os.path.realpath(os.path.expanduser("~"))
    found: list[Any] = []
    if SHELL in kinds:
        found += _command_targets(loop, tool, arguments, impact, home)
    if FETCH in kinds:
        found += T.fetch_targets(arguments)
    if OUTWARD in kinds:
        from engine.security.action_risk.signals import OUTWARD_NAME
        from engine.security.privacy.sensitive import off_machine_destination
        from engine.security.permissions.permission_manager import EXTERNAL_TOOLS
        sends = (tool.name in EXTERNAL_TOOLS or getattr(tool, "outward", False) is True
                 or bool(OUTWARD_NAME.search(tool.name.rsplit("__", 1)[-1])))
        if sends or getattr(tool, "group", "") in ("mcp", "connectors") or off_machine_destination(tool, arguments, loop._ctx):
            found += T.outward_targets(arguments, sends)
    if WRITE in kinds or READ in kinds:
        found += _file_targets(loop, tool, arguments, kinds, home)
    return found


# --------------------------------------------------------------------------- #
# The check and what the request carries
# --------------------------------------------------------------------------- #

def finding(loop: Any, tool: Any, call: dict, impact: Any = None) -> Any:
    """The Finding of this call (module docstring); None when there is nothing to ask. Never raises."""
    if not enabled(loop) or not (kinds := kinds_of(tool)):
        return None
    try:
        arguments = call.get("arguments") or {}
        targets = targets_of(loop, tool, arguments, kinds, impact)
        if not targets:
            return None
        from engine.security.permissions.mandate import judge

        home = os.path.realpath(os.path.expanduser("~"))
        return judge(mandate(loop, home), targets, lambda: corpus(loop), home)
    except Exception as exc:                           # a parser bug must not break the permission flow
        logger.warning("Mandate check of %s not done: %s", getattr(tool, "name", "?"), exc)
        return None


def check(loop: Any, tool: Any, call: dict, paths: Any) -> Any:
    """finding() for the call the run path is about to request, with its trace line."""
    found = finding(loop, tool, call, getattr(paths, "impact", None))
    if found is not None:
        public = found.public()
        loop._trace.event("mandate_check", f"{tool.name}: {public['target']} ({public['category']}) "
                                           f"from {public['source'] or 'no tool result'}"[:200], problem=False)
    return found


def warning(found: Any, other: str) -> str:
    """The dialog's warning: the mandate's (a msg() text, translated by the interface) before any other one."""
    public = found.public()
    text = (msg(WARNING_FROM, target=public["target"], source=public["source"]) if public["source"]
            else msg(WARNING_ALWAYS, target=public["target"]))
    return f"{text}\n\n{other}" if other else text


def unskipped(plan: Any) -> Any:
    """A tool's plan without what would skip the dialog or leave it to the tool (its own dialog lacks the warning)."""
    if plan is None or not (plan.skip or plan.confirms_itself):
        return plan
    return dataclasses.replace(plan, skip=False, confirms_itself=False)


def extra(found: Any, extra_fields: dict | None) -> dict | None:
    """The request's extra fields with the finding (MANDATE_FIELD: the unattended resolvers refuse such a call)."""
    if found is None:
        return extra_fields
    return {**(extra_fields or {}), MANDATE_FIELD: found.public()}


def settled(loop: Any, found: Any, allowed: bool) -> None:
    """The user allowed it: the same targets pass for the rest of the turn."""
    if found is not None and allowed:
        loop.__dict__.setdefault("_mandate_approved", set()).update(target.key for target in found.targets)
