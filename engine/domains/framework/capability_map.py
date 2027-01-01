"""
What every domain agent can really do on THIS computer (audit 2026-10-14, item 16): its operations mapped to the
optional backends they need, with the availability of each one. Read-only: it never installs anything.

  requirement   one declared dependency (dependencies.py) with: what it is for (its `purpose`, the operation in the
                user's words), the agent's tools that check it before running (a static scan of the agent's package:
                calls like require(..., ["ffmpeg"]) / _need(context, "inkscape") with the key as a literal, directly in
                the tool's class or in a module function the class calls), required or optional, the status and the
                install command for this OS;
  status        available   found on this computer (a module that imports, a program on the PATH, a file): FOUND,
                            not exercised -- availability is not a proof the backend works;
                missing     not found: the operations it enables are limited (the tool says so and gives the command);
                unchecked   not probed yet (cached_only: list_agents must answer at once).

Shown in the doctor ("Domain agents: optional backends", Settings > Health), GET /api/system/agent-capabilities and
list_agents (which already names the missing ones). The sub-agent's own prompt keeps its "Tools on this computer"
block (dependencies.report_text), unchanged.
"""

from __future__ import annotations

import ast
import logging
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

from engine.domains.framework import dependencies
from engine.domains.framework.spec import DomainAgent

logger = logging.getLogger(__name__)

AVAILABLE, MISSING, UNCHECKED = "available", "missing", "unchecked"
# Names of the helpers the domain tools call with dependency keys (only literals that ARE declared keys count)
REQUIRE_CALLS = frozenset({"require", "_require", "need", "_need", "requires", "_requires", "missing_for"})


def _call_name(node: ast.Call) -> str:
    func = node.func
    return func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""


def _literal_keys(node: ast.Call, keys: frozenset[str]) -> set[str]:
    found = set()
    for arg in [*node.args, *(keyword.value for keyword in node.keywords)]:
        for item in ast.walk(arg):
            if isinstance(item, ast.Constant) and isinstance(item.value, str) and item.value in keys:
                found.add(item.value)
    return found


def _scan(tree: ast.AST, keys: frozenset[str]) -> tuple[dict[str, set[str]], dict[str, set[str]], dict[str, set[str]]]:
    """(tool name -> keys, tool name -> called names, module function -> keys) of one module."""
    tools: dict[str, set[str]] = {}
    calls: dict[str, set[str]] = {}
    functions: dict[str, set[str]] = {}
    for node in getattr(tree, "body", []):
        if isinstance(node, ast.ClassDef):
            name = next((stmt.value.value for stmt in node.body if isinstance(stmt, ast.Assign)
                         and any(isinstance(t, ast.Name) and t.id == "name" for t in stmt.targets)
                         and isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str)), "")
            if not name:
                continue
            found, called = set(), set()
            for item in ast.walk(node):
                if isinstance(item, ast.Call):
                    called.add(_call_name(item))
                    if _call_name(item) in REQUIRE_CALLS:
                        found |= _literal_keys(item, keys)
            tools[name], calls[name] = found, called
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            found = set()
            for item in ast.walk(node):
                if isinstance(item, ast.Call) and _call_name(item) in REQUIRE_CALLS:
                    found |= _literal_keys(item, keys)
            if found:
                functions[node.name] = found
    return tools, calls, functions


def _package_dir(agent: DomainAgent) -> Path | None:
    from engine.domains.framework.registry import BUILTIN_MODULES

    for module_name in BUILTIN_MODULES:
        module = sys.modules.get(module_name)
        if module is not None and getattr(module, "AGENT", None) is agent and getattr(module, "__file__", None):
            return Path(module.__file__).parent
    return None


@lru_cache(maxsize=128)
def _tool_map(folder: str, keys: frozenset[str]) -> dict[str, tuple[str, ...]]:
    tools: dict[str, set[str]] = {}
    calls: dict[str, set[str]] = {}
    functions: dict[str, set[str]] = {}
    for path in sorted(Path(folder).rglob("*.py")):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (OSError, SyntaxError, ValueError) as exc:
            logger.debug("Not scanned for dependencies: %s (%s)", path, exc)
            continue
        found_tools, found_calls, found_functions = _scan(tree, keys)
        for name, found in found_tools.items():
            tools.setdefault(name, set()).update(found)
        for name, called in found_calls.items():
            calls.setdefault(name, set()).update(called)
        for name, found in found_functions.items():
            functions.setdefault(name, set()).update(found)
    by_key: dict[str, set[str]] = {}
    for tool, found in tools.items():
        for called in calls.get(tool, ()):
            found = found | functions.get(called, set())
        for key in found:
            by_key.setdefault(key, set()).add(tool)
    return {key: tuple(sorted(names)) for key, names in by_key.items()}


def tool_requirements(agent: DomainAgent) -> dict[str, tuple[str, ...]]:
    """Dependency key -> the agent's tools that check it before running ({} when the package cannot be scanned)."""
    folder = _package_dir(agent)
    keys = frozenset(dep.key for dep in agent.dependencies)
    if folder is None or not keys:
        return {}
    return _tool_map(str(folder), keys)


def _key(dep: Any) -> tuple[str, str, str]:
    return dep.kind, dep.target, dep.key


def agent_capabilities(agent: DomainAgent, statuses: Iterable[Any], os_name: str | None = None) -> dict[str, Any]:
    """The capability view of one agent from dependency statuses (dependencies.check), missing ones = unchecked."""
    os_name = os_name or dependencies.current_os()
    by_dep = {_key(status.dependency): status for status in statuses}
    tools = tool_requirements(agent)
    rows = []
    for dep in agent.dependencies:
        if not dependencies.applies(dep, os_name):
            continue
        status = by_dep.get(_key(dep))
        state = UNCHECKED if status is None else AVAILABLE if status.installed else MISSING
        rows.append({"key": dep.key, "label": dep.label, "kind": dep.kind, "purpose": dep.purpose,
                     "required": not dep.optional, "status": state, "found": getattr(status, "found", "") or "",
                     "tools": list(tools.get(dep.key, ())), "install": dependencies.install_command(dep, os_name),
                     "url": dep.url, "licence": dep.licence})
    count = {state: sum(1 for row in rows if row["status"] == state) for state in (AVAILABLE, MISSING, UNCHECKED)}
    limited = [f"{row['purpose']} ({row['label']})" for row in rows if row["status"] == MISSING]
    return {"agent": agent.name, "label": agent.label, "requirements": rows, **count,
            "required_missing": [row["label"] for row in rows if row["required"] and row["status"] == MISSING],
            "limited_operations": limited}


def capability_report(settings: Any, agents: Iterable[DomainAgent] | None = None,
                      cached_only: bool = False) -> list[dict[str, Any]]:
    """Every agent's capability view, with ONE probe of all their dependencies together (never installs)."""
    from engine.domains.framework.registry import all_agents

    chosen = sorted(agents if agents is not None else all_agents(), key=lambda a: a.name)
    unique: dict[tuple[str, str, str], Any] = {}
    for agent in chosen:
        for dep in agent.dependencies:
            unique.setdefault(_key(dep), dep)
    try:
        statuses = dependencies.check(list(unique.values()), settings, cached_only=cached_only)
    except Exception as exc:                          # a broken probe: everything unchecked, never an error
        logger.warning("Dependencies of the domain agents not checked: %s", exc)
        statuses = []
    return [agent_capabilities(agent, statuses) for agent in chosen]


def summary_text(report: list[dict[str, Any]], limit: int = 40) -> str:
    """One paragraph for the doctor: how many agents have everything, then the limited ones and what they miss."""
    full = [row for row in report if not row[MISSING] and not row[UNCHECKED]]
    limited = [row for row in report if row[MISSING]]
    parts = [f"{len(report)} domain agents: {len(full)} with every optional backend found (found = present, not "
             f"exercised), {len(limited)} limited here."]
    lines = [f"{row['agent']}: " + ", ".join(r["label"] for r in row["requirements"] if r["status"] == MISSING)
             for row in limited[:limit]]
    if lines:
        parts.append("Missing: " + "; ".join(lines) + ("; ..." if len(limited) > limit else "") + ".")
    unchecked = [row["agent"] for row in report if row[UNCHECKED]]
    if unchecked:
        parts.append("Not checked: " + ", ".join(unchecked) + ".")
    return " ".join(parts)
