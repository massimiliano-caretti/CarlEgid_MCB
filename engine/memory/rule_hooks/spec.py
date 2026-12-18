"""
What a learned rule's hook enforces: the closed set of hook kinds a rule compiles to (compiler.py), stored as JSON with
the hook (store.py) and validated whenever it is read back, so a stored spec can never become anything else.

  guard   before a call: the user's permission rules it becomes ("Bash(git push:*)", "Edit(data/**)", "web_search"),
          with effect deny (refused, the model told why) or ask (the dialog every time, naming the rule); matched by
          engine/security/permissions/permission_rules.py (the parsed command, the paths of the call)
  check   after a call that wrote files: in-process checks of the written text (checks.py: Python functions without
          type hints or docstrings, a word the user never wants written), reported to the model to fix
  run     a shell command the user typed or confirmed verbatim, after an edit of matching files (after_edit) or before
          the final answer of a turn that changed files (before_finish): a project hook (project_hooks.py), in its
          sandbox and behind its run_shell permission
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

KIND_GUARD, KIND_CHECK, KIND_RUN = "guard", "check", "run"
KINDS = (KIND_GUARD, KIND_CHECK, KIND_RUN)
DENY, ASK = "deny", "ask"
TARGET_COMMAND, TARGET_PATH, TARGET_TOOL, TARGET_WEB = "command", "path", "tool", "web"
EVENT_AFTER_EDIT, EVENT_BEFORE_FINISH = "after_edit", "before_finish"
MAX_COMMAND = 400
PY_TYPE_HINTS, PY_DOCSTRINGS, TEXT_ABSENT = "py_type_hints", "py_docstrings", "text_absent"
ALL_CHECKS = frozenset({PY_TYPE_HINTS, PY_DOCSTRINGS, TEXT_ABSENT})

# Why a rule stays a sentence (the interface says it in the user's language)
NOT_A_RULE = "not_a_rule"              # no "never / always / every time" in it
ABOUT_ANSWERS = "about_answers"        # it is about how to answer or write: only the model can follow it
NO_ACTION = "no_action"                # it names nothing code can watch (a command, a folder, a tool, a kind of file)


@dataclass(frozen=True)
class HookSpec:
    kind: str
    effect: str = ""                                   # guard: deny | ask
    rules: tuple[str, ...] = ()                        # guard: permission rules in Claude Code's format
    target: str = ""                                   # guard: what it watches, as shown ("git push", "data/")
    target_kind: str = ""                              # guard: command | path | tool | web
    checks: tuple[str, ...] = ()                       # check: py_type_hints | py_docstrings | text_absent
    files: str = ""                                    # check / run: globs on the file name ("*.py, *.pyi"; "" = any)
    folder: str = ""                                   # check / run: only files under this folder ("" = any)
    text: str = ""                                     # check text_absent: the exact text never to write
    event: str = ""                                    # run: after_edit | before_finish
    command: str = ""                                  # run: the command, verbatim ("" = the user types it)

    def public(self) -> dict[str, Any]:
        data = asdict(self)
        return {key: list(value) if isinstance(value, tuple) else value for key, value in data.items()}


def spec_from(data: Any) -> HookSpec | None:
    """A stored spec read back, or None when it is not one of the closed set (never trusted as it is)."""
    if not isinstance(data, dict) or data.get("kind") not in KINDS:
        return None
    text = lambda key, limit=200: " ".join(str(data.get(key) or "").split())[:limit]   # noqa: E731
    items = lambda key: tuple(str(item)[:200] for item in (data.get(key) or ()) if str(item).strip())[:8]   # noqa: E731
    spec = HookSpec(kind=data["kind"], effect=text("effect"), rules=items("rules"), target=text("target"),
                    target_kind=text("target_kind"), checks=items("checks"), files=text("files"),
                    folder=text("folder"), text=text("text", 160), event=text("event"),
                    command=text("command", MAX_COMMAND))
    return spec if valid(spec) else None


def valid(spec: HookSpec) -> bool:
    from engine.security.permissions.permission_rules import parse_rule

    if spec.kind == KIND_GUARD:
        return (spec.effect in (DENY, ASK) and bool(spec.rules)
                and all(parse_rule(rule, spec.effect, "check") is not None for rule in spec.rules))
    if spec.kind == KIND_CHECK:
        texts = TEXT_ABSENT not in spec.checks or bool(spec.text)
        return bool(spec.checks) and set(spec.checks) <= ALL_CHECKS and texts
    return spec.event in (EVENT_AFTER_EDIT, EVENT_BEFORE_FINISH)
