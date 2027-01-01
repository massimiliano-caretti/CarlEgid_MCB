"""
The built-in domain agents' manifests (I217 M2 f): each agent as its `<name>.md` declares it, read without importing
its agent.py, so offering the agents, the "@" menu and their main-loop tools cost the files and the main tools'
modules only; an agent's agent.py (its own tools, dependencies, online services, access rule) is imported when that
agent is needed (offered by the Agent Gate, delegated, its code fields read: registry.get), and every agent's when
the whole registry is read (registry.all_agents).

  agent_file(module)   the one `<name>.md` next to a built-in agent's module, found on disk (nothing imported)
  declared()           every built-in agent from its manifest, sorted by name (an agent whose file names
                       `computed` fields without their values, or a folder without one file, comes from its agent.py)
  module_of(name)      the built-in module of an agent (None: not a built-in)
  is_manifest(agent)   the agent is a manifest (its code fields are not loaded)

A manifest equals its agent in every data field, the playbook and the main tools (tests/unit/domains/framework/
test_manifests.py checks every built-in), so nothing a turn sees changes.
"""

from __future__ import annotations

import importlib.util
import threading
from pathlib import Path

from engine.domains.framework.agent_files import read_manifest
from engine.domains.framework.spec import DomainAgent

ENGINE = Path(__file__).resolve().parents[2]

_lock = threading.Lock()
# (the BUILTIN_MODULES they were read for, the agents by name in name order, the module of each, the manifests' ids)
_cache: tuple[tuple[str, ...], dict[str, DomainAgent], dict[str, str], frozenset[int]] | None = None


def agent_file(module_name: str) -> Path | None:
    """The single `<name>.md` of the folder of a built-in agent's module, or None (no single file)."""
    package = module_name.rpartition(".")[0]
    if module_name.startswith("engine."):
        folder = ENGINE.joinpath(*package.split(".")[1:])
    else:                                            # an agent package outside the engine (a test, a plug-in)
        spec = importlib.util.find_spec(package)
        locations = list(getattr(spec, "submodule_search_locations", None) or [])
        if not locations:
            return None
        folder = Path(locations[0])
    files = sorted(folder.glob("*.md"))
    return files[0] if len(files) == 1 else None


def _load() -> tuple[dict[str, DomainAgent], dict[str, str], frozenset[int]]:
    global _cache
    from engine.domains.framework import registry

    modules = registry.BUILTIN_MODULES
    cached = _cache
    if cached is not None and cached[0] == modules:
        return cached[1], cached[2], cached[3]
    with _lock:
        if _cache is not None and _cache[0] == modules:
            return _cache[1], _cache[2], _cache[3]
        agents: dict[str, DomainAgent] = {}
        module_of: dict[str, str] = {}
        light: set[int] = set()
        for module in modules:
            path = agent_file(module)
            agent = read_manifest(path) if path is not None else None   # a malformed file raises (loud)
            if agent is not None:
                light.add(id(agent))
            else:                                   # unrecorded `computed` fields or no single file: agent.py
                agent = registry.builtin_agent(module)
            if agent is not None and agent.name not in agents:
                agents[agent.name], module_of[agent.name] = agent, module
        ordered = {name: agents[name] for name in sorted(agents)}
        _cache = (modules, ordered, module_of, frozenset(light))
        return ordered, module_of, _cache[3]


def declared() -> list[DomainAgent]:
    """Every built-in agent from its manifest, in the order of the names (the registry's order)."""
    return list(_load()[0].values())


def module_of(name: str) -> str | None:
    """The module of a built-in agent (None: not a built-in)."""
    return _load()[1].get(str(name or "").strip().lower())


def is_manifest(agent: DomainAgent) -> bool:
    """The agent is a manifest built from its file (its code fields empty until registry.get imports agent.py)."""
    loaded = _load()
    return id(agent) in loaded[2] and loaded[0].get(agent.name) is agent
