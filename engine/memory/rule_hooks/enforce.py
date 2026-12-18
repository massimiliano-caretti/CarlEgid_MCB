"""
Where the installed rule hooks act in a turn (all of them read the store's per-user lookups: a user without hooks
costs a dict lookup, nothing is parsed or read from disk on a call):

  permission_rules()  guards: the user's learned deny / ask rules join the chat's permission rules
                      (engine/security/permissions/rule_sources.rules_for), so the shell command is matched parsed, the
                      paths as the call reaches them, a whole-tool deny takes the tool out of the turn, the dialog of an
                      ask names the rule, and the audit log says it decided
  note_fired()        a learned rule that decided a call (engine/agents/loop/rule_check.py), recorded once per call
  check_written()     checks: after a call that wrote files (engine/agents/loop/tool_hooks.py _after_tool_hooks), the
                      report the model reads to fix what breaks the rule
  shell_hooks()       runs: project hooks (engine/coding/workspace/project_hooks.load_hooks), in their sandbox and
                      behind their run_shell permission; run_hook records that one fired
"""

from __future__ import annotations

import fnmatch
import logging
import os
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any

from engine.core.service_views import MemoryKnowledge
from engine.memory.rule_hooks.checks import problems
from engine.memory.rule_hooks.spec import EVENT_AFTER_EDIT, KIND_CHECK, KIND_RUN, HookSpec
from engine.memory.rule_hooks.store import rule_hook_store
from engine.security.permissions.permission_rules import LEARNED_SOURCE

if TYPE_CHECKING:
    from engine.tools.framework.base import ToolContext

logger = logging.getLogger(__name__)

PYTHON_SUFFIXES = (".py", ".pyi")
MAX_REPORT = 2000
CHECK_REPORT = ("[Rule check] The user's lasting rule \"{rule}\" is checked by code after every write. {file} does "
                "not follow it: {problems}. Fix it now (only what the rule asks), then go on.")


# --------------------------------------------------------------------------- #
# Guards
# --------------------------------------------------------------------------- #

def permission_rules(services: MemoryKnowledge, context: "ToolContext") -> list:
    """The learned deny / ask rules of this turn's user, in this chat's project ([] = none)."""
    return rule_hook_store(services).permission_rules(getattr(context, "user_id", None),
                                                      getattr(context, "project_root", None))


def note_fired(loop: Any, rule: Any, arguments: Any) -> None:
    """A learned rule decided a call: its hook fired (counted once per call, however many times it is judged)."""
    if not str(getattr(rule, "source", "")).startswith(LEARNED_SOURCE):
        return
    store = getattr(getattr(loop, "_services", None), "rule_hooks", None)
    hook_id = store.owner_of(rule) if store is not None else None
    if hook_id is None:
        return
    seen = loop.__dict__.setdefault("_learned_rules_fired", set())
    key = (hook_id, id(arguments))
    if key not in seen:
        seen.add(key)
        store.fired(hook_id)


# --------------------------------------------------------------------------- #
# Checks of written files
# --------------------------------------------------------------------------- #

def matches(spec: HookSpec, path: Path, root: Path | None) -> bool:
    """The file is one the hook reads: its globs (on the name or the relative path) and its folder."""
    try:
        relative = path.relative_to(root).as_posix() if root is not None else path.as_posix()
    except ValueError:
        relative = path.as_posix()
    globs = [glob.strip() for glob in spec.files.split(",") if glob.strip()]
    name = PurePosixPath(relative).name
    if globs and not any(fnmatch.fnmatch(name, glob) or fnmatch.fnmatch(relative, glob) for glob in globs):
        return False
    folder = spec.folder.strip().rstrip("/")
    if not folder:
        return True
    if folder.startswith(("/", "~")):
        absolute = os.path.realpath(os.path.expanduser(folder))
        return str(path).startswith(absolute.rstrip("/") + "/")
    folder = folder.removeprefix("./")
    return relative == folder or relative.startswith(folder + "/")


def _texts(path: Path, result: Any) -> tuple[str | None, str | None]:
    """(before, after) of a written file: from the tool's edit_texts when it gave them, else the file as it is now."""
    edit = getattr(result, "edit_texts", None)
    if isinstance(edit, (tuple, list)) and len(edit) == 3:
        try:
            same = Path(str(edit[0])).resolve() == path
        except OSError:
            same = False
        if same and isinstance(edit[2], str):
            return (edit[1] if isinstance(edit[1], str) else None), edit[2]
    try:
        return None, path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None, None


def check_written(services: MemoryKnowledge, context: "ToolContext", name: str, arguments: dict, result: Any) -> str:
    """The report of the check hooks on the files this call wrote ("" = none applies, or every file follows them)."""
    hooks = rule_hook_store(services).active(getattr(context, "user_id", None), KIND_CHECK,
                                             getattr(context, "project_root", None))
    if not hooks:
        return ""
    from engine.agents.modes.edits import changed_paths
    from engine.coding.workspace.paths import resolve_code_path

    written = changed_paths(name, arguments if isinstance(arguments, dict) else {}, result)
    if not written:
        return ""
    root_text = getattr(context, "project_root", None) or getattr(context, "workspace", None)
    root = Path(root_text).resolve() if root_text else None
    store, lines = rule_hook_store(services), []
    for raw in written[:20]:
        try:
            path = resolve_code_path(str(raw), context)
        except Exception as exc:                          # a path the turn cannot resolve: nothing to check
            logger.debug("Written path not resolved for the rule checks: %s", exc)
            continue
        applying = [(spec, record) for spec, record in hooks if matches(spec, path, root)]
        if not applying:
            continue
        before, after = _texts(path, result)
        if after is None:
            continue
        for spec, record in applying:
            found = problems(spec.checks, after, before, spec.text, python=path.suffix in PYTHON_SUFFIXES)
            if found:
                store.fired(record["id"])
                inside = root is not None and path.is_relative_to(root)
                shown = path.relative_to(root).as_posix() if inside else str(path)
                lines.append(CHECK_REPORT.format(rule=record.get("rule") or "", file=shown, problems="; ".join(found)))
    return "\n".join(lines)[:MAX_REPORT]


# --------------------------------------------------------------------------- #
# Commands to run
# --------------------------------------------------------------------------- #

def _pattern(spec: HookSpec) -> str:
    """The project hook's pattern (globs on the name or the relative path) from the files and the folder."""
    globs = [glob.strip() for glob in spec.files.split(",") if glob.strip()]
    folder = spec.folder.strip().rstrip("/").removeprefix("./")
    if not folder:
        return ", ".join(globs)
    return ", ".join(f"{folder}/{glob}" for glob in globs) if globs else f"{folder}/*"


def shell_hooks(services: MemoryKnowledge, context: "ToolContext") -> list:
    """The run hooks of this turn's user as project hooks (after_edit / before_finish; [] = none)."""
    hooks = rule_hook_store(services).active(getattr(context, "user_id", None), KIND_RUN,
                                             getattr(context, "project_root", None))
    if not hooks:
        return []
    from engine.coding.workspace.project_hooks import DEFAULT_TIMEOUT_S, Hook

    return [Hook(spec.event, spec.command, DEFAULT_TIMEOUT_S[spec.event],
                 _pattern(spec) if spec.event == EVENT_AFTER_EDIT else "", LEARNED_SOURCE, rule_id=record["id"])
            for spec, record in hooks]


def run_fired(services: MemoryKnowledge, rule_id: str) -> None:
    """A run hook's command ran (project_hooks.run_hook)."""
    store = getattr(services, "rule_hooks", None)
    if store is not None and rule_id:
        store.fired(rule_id)
