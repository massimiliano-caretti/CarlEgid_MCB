"""
Which agents can write the folder they work in, for delegate_parallel's one-writer rule (engine/tools/orchestration/
delegation.py plan_writers).

Every tool declares it once (Tool.project_writes, engine/tools/framework/base.py project_writes_of; a write or shell
path scope counts by default):

  PROJECT_EDITS  it changes the project's existing files in place: edit_file, multi_edit, apply_patch, replace_symbol,
                 refactor, edit_notebook, undo_changes, try_candidates, arena / team_task (they apply a diff)
  PROJECT_FILES  it may write files where it works: write_file, run_python, run_shell, python / shell sessions, tests,
                 git, extract_archive, compile_latex, install_package, the in-place modes of edit_sqlite / audio_file,
                 desktop control, every MCP tool (its hints are unverified), and every domain tool with a write or shell scope
  ""             it never writes there (it reads, or writes only new files into the chat's outputs folder)

An agent's kind is the strongest of its tools' (EDITS over FILES) and of the helpers it may call, which work in the
same folder. Only declarations are read, never a run built: building one would start subprocesses on the event loop
before any run starts.
"""

from __future__ import annotations

from typing import Any, Iterable

from engine.core.service_views import SettingsView, ToolCatalogue
from engine.tools.framework.base import PROJECT_EDITS, PROJECT_FILES, ToolContext, project_writes_of

EXPLORER = "explorer"


def strongest(kinds: Iterable[str]) -> str:
    found = set(kinds)
    return PROJECT_EDITS if PROJECT_EDITS in found else PROJECT_FILES if PROJECT_FILES in found else ""


def _registered(names: Iterable[str], context: ToolContext) -> list:
    services: ToolCatalogue = context.services
    registry = services.tools
    return [tool for tool in (registry.get(name) for name in names) if tool is not None]


def _factory_kind(factory: Any) -> str:
    """A run-only tool of a domain agent: its class declaration; a factory that is not a class may write (unknown)."""
    return project_writes_of(factory) if isinstance(factory, type) else PROJECT_FILES


def _domain_kind(domain: Any, context: ToolContext, helpers: bool) -> str:
    from engine.agents.delegation.options import nested_enabled
    from engine.domains.framework.registry import EXCLUDED_TOOLS

    kinds = [project_writes_of(tool) for tool in _registered(
        (name for name in domain.tools if name not in EXCLUDED_TOOLS), context)]
    kinds += [_factory_kind(factory) for factory in domain.agent_tools]
    services: SettingsView = context.services
    if helpers and nested_enabled(services.settings):
        kinds += [agent_write_kind(name, context, helpers=False) for name in domain.can_call if name != domain.name]
    return strongest(kinds)


def agent_write_kind(agent: str, context: ToolContext, helpers: bool = True) -> str:
    """PROJECT_EDITS, PROJECT_FILES or "" for a built-in, domain or custom agent (unknown or not usable: "")."""
    from engine.agents.specialists.specialists import SPECIALISTS

    if agent == EXPLORER:
        return ""
    spec = SPECIALISTS.get(agent)
    if spec is None:
        from engine.domains.framework.registry import get, usable

        domain = get(agent)
        if domain is not None:
            services: SettingsView = context.services
            if not usable(domain, services.settings, bool(context.restricted), getattr(context, "user_id", None)):
                return ""
            return _domain_kind(domain, context, helpers)
        from engine.agents.custom.turn import custom_specialist
        try:
            found = custom_specialist(agent, context)
        except Exception:
            found = None
        if found is None:
            return ""
        spec = found[0]
    return strongest(project_writes_of(tool) for tool in _registered(spec.tool_names, context))
