"""
list_agents: the agents CarlEgid really has, read from the registries (never from the model's memory).

Domain agents are offered to delegate_task only in the turns that need them (engine/domains/framework/on_demand.py), so the model
never sees the whole list: asked "which agents do you have?" it used to make some up and forget most. This tool
answers from the same sources the delegation uses, with the same rules for the user of the turn:

  specialists    the built-in specialists (engine/agents/specialists/specialists.py SPECIALISTS): delegate_task(agent=<name>)
  domain agents  engine/domains/framework/registry.py active_agents: agent.domain_agents, agent.domain_agents_disabled and
                 owner-only agents (only the network users the owner opened one to, DomainAgent.network_access);
                 called with "@name" at the start of a message, or delegate_task when a request about its field
                 offers it. The optional programs missing on this computer are reported only from the dependency
                 checker's cache (dependencies.check(cached_only=True)): never a probe, the answer is immediate
  custom agents  agent files and custom assistants (engine/agents/custom) when agent.custom_agents is on; a network
                 user sees only the assistants (as the library does). "@name"; delegate_task too when
                 agent.custom_agents_delegate is on
  roles          the callable roles (engine/agents/roles: planner, tester, reviewer...) with agent.custom_agents on,
                 for the owner only; "@name" or delegate_task(agent=<name>); a user's agent of the same name wins

Every line is the agent's descriptor (engine/domains/framework/descriptor.py): its one-sentence summary (never cut
mid-sentence) and the marks of what it may change and whether it goes online, read from its tools and declared
services; describe=<name> returns one agent's full description.

Read-only (policy auto) and keyword-only (tool_selector.py): offered only when the request asks about the agents, so
every other turn is byte-identical.
"""

from __future__ import annotations

import logging

from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.core.service_views import AgentTools, SettingsView, ToolCatalogue

logger = logging.getLogger(__name__)

KINDS = ("all", "specialists", "domain", "custom")
ROLES_KIND = "roles"                    # accepted by run(); not in the schema's list (the schema stays the same)
MAX_CUSTOM = 40


def specialist_lines(services: ToolCatalogue | None = None) -> list[str]:
    from engine.agents.specialists.specialists import SPECIALISTS, usable
    from engine.domains.framework.descriptor import for_specialist

    registry = getattr(services, "tools", None)                  # one the profile left without its tools: not listed
    return [f"- {for_specialist(spec, services).list_line()} — call: delegate_task(agent=\"{spec.name}\")"
            for spec in SPECIALISTS.values() if usable(spec, registry)]


def _missing_programs(agent, settings) -> str:
    """The optional programs this agent misses here, from the cached dependency check only ("" = none known)."""
    if not agent.dependencies:
        return ""
    from engine.domains.framework.dependencies import check

    try:
        statuses = check(agent.dependencies, settings, cached_only=True)
    except Exception as exc:                          # a broken probe never breaks the list
        logger.debug("Dependencies of %s not read: %s", agent.name, exc)
        return ""
    absent = [status.dependency.label + ("" if status.dependency.optional else " (required)")
              for status in statuses if not status.installed]
    known = {status.dependency.key for status in statuses}
    unchecked = any(dep.key not in known for dep in agent.dependencies)
    text = f" [not installed here: {', '.join(absent)}]" if absent else ""
    if unchecked and not absent:
        text = " [optional programs: not checked yet]"
    return text


def domain_lines(context: ToolContext) -> list[str]:
    from engine.domains.framework.descriptor import for_domain
    from engine.domains.framework.registry import active_agents, enabled

    services: SettingsView = context.services
    settings = services.settings
    if not enabled(settings):
        return []
    lines = []
    for agent in sorted(active_agents(settings, bool(context.restricted), context.user_id), key=lambda a: a.name):
        lines.append(f"- {for_domain(agent, context.services).list_line()} — call: @{agent.name} at the start of a "
                     f"message, or delegate_task(agent=\"{agent.name}\") when offered"
                     f"{_missing_programs(agent, settings)}")
    return lines


def custom_lines(context: ToolContext) -> list[str]:
    from engine.agents.custom.turn import delegation_enabled, enabled, library_of
    from engine.agents.specialists.specialists import SPECIALISTS
    from engine.domains.framework.descriptor import for_custom
    from engine.domains.framework.registry import domain_names

    services: AgentTools = context.services
    if not enabled(services.settings):
        return []
    restricted = bool(context.restricted)
    try:
        found = library_of(services).available(None if restricted else context.project_root,
                                               include_files=not restricted)
    except Exception as exc:                          # an unreadable folder never breaks the list
        logger.warning("Custom agents not read: %s", exc)
        return []
    reserved = set(SPECIALISTS) | domain_names()
    how = "@{name} at the start of a message" + (", or delegate_task(agent=\"{name}\")"
                                                 if delegation_enabled(services.settings) else "")
    lines = []
    for definition in [d for d in found if d.name not in reserved][:MAX_CUSTOM]:
        lines.append(f"- {for_custom(definition, services).list_line()} — call: " + how.format(name=definition.name))
    return lines


def role_lines(context: ToolContext) -> list[str]:
    """The roles the owner may call by name (none for a network user, none with custom agents off)."""
    from engine.agents.custom.turn import enabled, library_of
    from engine.agents.roles import registry
    from engine.domains.framework.descriptor import for_role

    services: AgentTools = context.services
    if context.restricted or not enabled(services.settings):
        return []
    try:
        taken = {d.name for d in library_of(services).available(context.project_root, include_files=True)}
    except Exception as exc:                          # an unreadable folder never breaks the list
        logger.warning("Custom agents not read for the roles: %s", exc)
        taken = set()
    return [f"- {for_role(role, services).list_line()} — call: @{role.name} at the start of a message, or "
            f"delegate_task(agent=\"{role.name}\")" for role in registry.all_roles().values() if role.name not in taken]


def describe(name: str, context: ToolContext) -> str:
    """The full description of one agent the user may call ("" = no such agent here)."""
    from engine.agents.custom.turn import enabled as custom_enabled
    from engine.agents.custom.turn import library_of
    from engine.agents.specialists.specialists import SPECIALISTS
    from engine.domains.framework import descriptor, registry

    services: AgentTools = context.services
    name = str(name or "").strip().lower().lstrip("@")
    if name in SPECIALISTS:
        return descriptor.for_specialist(SPECIALISTS[name], services).details()
    agent = registry.get(name)
    if agent is not None:
        if not registry.usable(agent, services.settings, bool(context.restricted), context.user_id):
            return ""
        return descriptor.for_domain(agent, services).details(_missing_programs(agent, services.settings).strip())
    if not custom_enabled(services.settings):
        return ""
    restricted = bool(context.restricted)
    try:
        definition = library_of(services).get(name, None if restricted else context.project_root,
                                              include_files=not restricted)
    except Exception as exc:                          # an unreadable folder never breaks the answer
        logger.warning("Custom agent %s not read: %s", name, exc)
        return ""
    if definition is not None and definition.source == "role":
        from engine.agents.roles import registry as roles
        return descriptor.for_role(roles.get(definition.name), services).details()
    return descriptor.for_custom(definition, services).details() if definition is not None else ""


class ListAgentsTool(Tool):
    name = "list_agents"
    group = "agents"
    read_only = True
    description = (
        "Lists the agents you can really call (built-in specialists, domain agents, the user's custom agents), each "
        "with a one-sentence summary, whether it only reads or can change files / data, whether it goes online, and "
        "how to call it; describe=<agent name> gives one agent's full description (inputs, results, limits). Use "
        "it to answer which or how many agents exist: never list agents from memory."
    )
    input_schema = {
        "type": "object",
        "properties": {
            # run() reads any other value as "all" (TM-5: no enum that would refuse it)
            "kind": {"type": "string", "default": "all", "description": f"{', '.join(KINDS)}; others: all"},
            "describe": {"type": "string", "description": "An agent's name: its full description instead of the list"},
        },
    }

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        wanted = str(arguments.get("describe") or "").strip()
        if wanted:
            text = describe(wanted, context)
            if text:
                return ToolResult(text)
            return ToolResult.failure(f"no agent named {wanted!r} is available here: call list_agents for the list")
        kind = str(arguments.get("kind") or "all").strip().lower()
        if kind not in (*KINDS, ROLES_KIND):
            kind = "all"
        sections = []
        counts = []
        for key, title, build in (("specialists", "Built-in specialists", lambda: specialist_lines(context.services)),
                                  ("domain", "Domain agents", lambda: domain_lines(context)),
                                  ("custom", "Custom agents of the user", lambda: custom_lines(context)),
                                  (ROLES_KIND, "Roles", lambda: role_lines(context))):
            if kind not in ("all", key):
                continue
            lines = build()
            counts.append(f"{len(lines)} {title.lower()}")
            sections.append(f"## {title} ({len(lines)})\n" + ("\n".join(lines) if lines else "- none"))
        header = "Agents available in this chat: " + ", ".join(counts) + "."
        footer = ("Only these exist: do not mention any other agent. Missing optional programs are reported only when "
                  "already checked; CarlEgid never installs them without the user's OK.")
        return ToolResult("\n\n".join([header, *sections, footer]))
