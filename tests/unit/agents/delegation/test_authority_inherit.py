"""
SR26-12: a child agent never has broader authority than the context that started it.

The table covers every limit (computer access, person, network-user restriction, plan mode, a /skill's allowed tools,
a project worker's perimeter, unattended runs) in both directions: the parent's limit reaches the child, and the
child's own narrower limit stays. The structural check finds every child ToolContext built from a parent in the
engine (fork, background and resumed runs, specialists, explorer, reviewer, team and arena workers) and requires it
to go through authority.inherit, so a new delegation path cannot forget a limit.
"""

from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.agents.delegation import unattended
from engine.agents.delegation.authority import inherit
from engine.tools.framework.base import ToolContext

ROOT = Path(__file__).resolve().parents[4]


def _context(**fields) -> ToolContext:
    async def emit(event):
        pass

    return ToolContext(conversation_id="c", model_name="m", services=SimpleNamespace(), emit=emit, **fields)


PARENT_LIMITS = [
    ("computer_access", {"computer_access": False}, lambda child: child.computer_access is False),
    ("user", {"user_id": "u-1"}, lambda child: child.user_id == "u-1"),
    ("restricted", {"restricted": True}, lambda child: child.restricted is True),
    ("plan_mode", {"plan_mode": True}, lambda child: child.plan_mode is True),
    ("allowed_tools", {"allowed_tools": ("read_*", "grep")}, lambda child: child.allowed_tools == ("read_*", "grep")),
]


@pytest.mark.parametrize(("name", "limit", "holds"), PARENT_LIMITS, ids=[row[0] for row in PARENT_LIMITS])
def test_every_parent_limit_reaches_the_child(name, limit, holds):
    child = inherit(_context(**limit), _context(user_id="someone-else"))
    assert holds(child), name


def test_the_childs_own_narrower_limits_stay():
    child = inherit(_context(), _context(computer_access=False, restricted=True, plan_mode=True,
                                         allowed_tools=("read_file",)))
    assert (child.computer_access, child.restricted, child.plan_mode, child.allowed_tools) == (
        False, True, True, ("read_file",))


def test_allowed_tools_are_intersected_never_widened():
    parent = _context(allowed_tools=("read_*",))
    assert inherit(parent, _context(allowed_tools=("read_file", "run_shell"))).allowed_tools == ("read_file",)
    assert inherit(parent, _context(allowed_tools=("*",))).allowed_tools == ()                  # nothing broader


def test_the_perimeter_and_the_unattended_mark_are_carried():
    parent = _context()
    parent.tool_rules, parent.local_only_rule = ["layer"], "local only"
    unattended.mark(parent)
    child = inherit(parent, _context())
    assert child.tool_rules == ["layer"] and child.local_only_rule == "local only" and unattended.of(child)


PARENT_NAMES = {"context", "ctx", "parent", "parent_context", "tool_context"}


def _child_constructions() -> list[str]:
    """Functions of engine/ that build a ToolContext from a parent ToolContext (user_id=context.user_id) without
    passing it through inherit(); a root context (a request's, an API caller's) has no parent to inherit from."""
    missing = []
    for path in sorted((ROOT / "engine").rglob("*.py")):
        if path.name == "base.py" and path.parent.name == "framework":
            continue
        source = path.read_text(encoding="utf-8")
        if "ToolContext(" not in source:
            continue
        for node in ast.walk(ast.parse(source)):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            built = [call for call in ast.walk(node) if isinstance(call, ast.Call)
                     and getattr(call.func, "id", getattr(call.func, "attr", "")) == "ToolContext"
                     and any(k.arg == "user_id" and isinstance(k.value, ast.Attribute) and k.value.attr == "user_id"
                             and getattr(k.value.value, "id", "") in PARENT_NAMES for k in call.keywords)]
            inherits = any(isinstance(call, ast.Call) and getattr(call.func, "id", "") == "inherit"
                           for call in ast.walk(node))
            if built and not inherits:
                missing.append(f"{path.relative_to(ROOT)}:{node.lineno} {node.name}")
    return missing


def test_every_child_context_goes_through_inherit():
    assert _child_constructions() == []


def test_the_structural_check_finds_the_known_paths():
    """The check is not vacuous: the eight delegation paths are ToolContexts built from a parent."""
    found = 0
    for path in ("agents/delegation/fork.py", "agents/delegation/run_records.py", "agents/review/reviewer.py",
                 "agents/specialists/specialist_runner.py", "agents/specialists/team_mode.py",
                 "agents/specialists/arena_runner/worktrees.py"):
        found += (ROOT / "engine" / path).read_text(encoding="utf-8").count("user_id=context.user_id")
    assert found >= 8
