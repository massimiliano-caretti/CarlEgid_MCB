"""
Registry of the domain agents: which exist, which a turn may be offered, how one runs.

Built-in agents are modules listed in BUILTIN_MODULES, each exporting `AGENT`: the DomainAgent (spec.py) that
agent_files.load_agent() builds from the agent's `<name>.md` (the declaration and the playbook) and the code its
agent.py passes (tools, dependencies, online services). They are imported lazily the first time the registry is read
(all_agents; get(name) imports only that agent's module); a module that fails to import is skipped with a warning
(one broken agent never breaks a turn), but a malformed `<name>.md` (agent_files.AgentSpecError, naming the file and
the field) is raised: a built-in agent never disappears silently. register() adds an agent at run time (tests,
packages). Offering, the "@" menu and the main-loop tools read the agents' MANIFESTS (manifests(): the `<name>.md`
files alone, I217 M2 f), so no agent.py is imported until an agent is offered, delegated or the registry read whole.
An OPT-IN agent (OPTIONAL_MODULES, a boolean setting, off by default) is imported only when on (load_optional).

Offering: candidates() turns the active agents into engine/domains/framework/on_demand.py candidates
(agent.domain_agents, default true; agent.domain_agents_disabled lists names turned off; owner-only agents are never
offered to network users, except the users the owner opened such an agent to: DomainAgent.network_access). Unrelated
turns get nothing: their prompts and tool schemas stay byte-identical.

Running (engine/agents/specialists/specialist_runner.py run_specialist -> domain_run): the agent runs as a specialist
sub-agent with its own context (the delegated task only), its tools = the registered tools it names + the tools that
exist only in its runs (agent_tools, never seen by the main loop; a feature's only while it runs, with their variants:
tool_variants.py), its prompt = description + playbook (read only now; features.feature_blocks) + online services
declared + the dependency report of this computer, its model = agent.specialists.<name>.model, else the first of its
preferred models installed with tools, else the chat's model. Nested delegation only to its can_call helpers (depth 1).

Main-loop tools (simple reads that stay available without delegating): install() registers `main_tools` in the tool
registry as KEYWORD-ONLY tools, offered only when `main_keywords` matches the request (never as a semantic extra),
so an unrelated turn never sees them.
"""

from __future__ import annotations

import importlib
import logging
import re
import threading
from dataclasses import dataclass
from typing import Any

from engine.domains.framework.agent_files import AgentSpecError
from engine.domains.framework.spec import KINDS, OSES, DomainAgent, switched_triggers
from engine.core.features import active, feature_blocks, gated
from engine.core.service_views import ModelAccess, SettingsView, ToolTurn

logger = logging.getLogger(__name__)

# Built-in domain agents: the agent.py of each engine/domains/<family>/<name>/, by its <name>.md (keep sorted)
BUILTIN_MODULES: tuple[str, ...] = (
    "engine.domains.arts.film.agent",
    "engine.domains.arts.graphics.agent",
    "engine.domains.arts.music.agent",
    "engine.domains.arts.writing.agent",
    "engine.domains.computing.julia.agent",
    "engine.domains.computing.security.agent",
    "engine.domains.computing.sysadmin.agent",
    "engine.domains.engineering.aeronautics.agent",
    "engine.domains.engineering.architecture.agent",
    "engine.domains.engineering.astronautics.agent",
    "engine.domains.engineering.electrical.agent",
    "engine.domains.engineering.electronics.agent",
    "engine.domains.engineering.fabrication.agent",
    "engine.domains.engineering.mechanics.agent",
    "engine.domains.engineering.naval.agent",
    "engine.domains.engineering.robotics.agent",
    "engine.domains.engineering.vehicles.agent",
    "engine.domains.everyday.agriculture.agent",
    "engine.domains.everyday.cameras.agent",
    "engine.domains.everyday.cooking.agent",
    "engine.domains.everyday.fitness.agent",
    "engine.domains.everyday.football.agent",
    "engine.domains.everyday.garmin.agent",
    "engine.domains.everyday.health.agent",
    "engine.domains.everyday.homeassistant.agent",
    "engine.domains.everyday.presence.agent",
    "engine.domains.everyday.travel.agent",
    "engine.domains.humanities.argus.agent", "engine.domains.humanities.geography.agent",
    "engine.domains.humanities.history.agent",
    "engine.domains.humanities.psychology.agent",
    "engine.domains.humanities.social_science.agent",
    "engine.domains.humanities.society.agent",
    "engine.domains.humanities.teacher.agent",
    "engine.domains.humanities.translation.agent",
    "engine.domains.professional.business.agent",
    "engine.domains.professional.finance.agent",
    "engine.domains.professional.legal.agent",
    "engine.domains.science.academic.agent",
    "engine.domains.science.astronomy.agent",
    "engine.domains.science.bioinformatics.agent",
    "engine.domains.science.biology.agent",
    "engine.domains.science.chemistry.agent",
    "engine.domains.science.mathematics.agent",
    "engine.domains.science.mlresearch.agent",
    "engine.domains.science.physics.agent",
)

# Opt-in domain agents: module -> the dotted boolean setting that switches it on (off by default). Such an agent is
# imported and registered only once its setting is true (install() at start, active_agents() / domain_run() after a
# change) and never offered or run while it is false: with the setting off every registry view, prompt and tool
# schema is byte-identical to a CarlEgid without it (the agents' snapshot and the schema ratchet never see it). An
# agent moves to BUILTIN_MODULES when the owner adopts it, with its schema-token baseline. Keep sorted. None today.
OPTIONAL_MODULES: dict[str, str] = {}

NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_-]{1,39}$")
# Never available inside a domain agent's run: no nested delegation, no way to enable other tools
EXCLUDED_TOOLS = frozenset({"delegate_task", "delegate_parallel", "find_tools", "arena", "team_task"})
MAX_AGENT_TOOLS = 40
_TRUNCATION_LOGGED: set[str] = set()         # agents whose tool list was cut at MAX_AGENT_TOOLS (logged once)

_agents: dict[str, DomainAgent] = {}
_optional: dict[str, DomainAgent] = {}         # the opt-in agents imported so far, by module (OPTIONAL_MODULES)
_switches: dict[str, str] = {}                 # opt-in agent name -> its setting
_loaded = False
_lock = threading.Lock()


def validate(agent: DomainAgent) -> list[str]:
    """Problems of a declaration ([] = valid). The tests of every agent assert this is empty."""
    from engine.agents.specialists.specialists import SPECIALISTS

    problems = []
    if not NAME_PATTERN.match(agent.name or ""):
        problems.append(f"name {agent.name!r}: lower-case letters, digits, - and _ (2-40 characters)")
    if agent.name in SPECIALISTS:
        problems.append(f"name {agent.name!r} is a built-in specialist")
    if not agent.description.strip():
        problems.append("no description")
    if not (agent.triggers or agent.files or agent.examples):
        problems.append("no way to be offered: give triggers, files or examples")
    from engine.agents.custom.definition import AGENT_EFFORTS

    if agent.effort and agent.effort not in AGENT_EFFORTS:
        problems.append(f"effort {agent.effort!r}: one of {', '.join(AGENT_EFFORTS)} (or empty)")
    if agent.max_steps < 0:
        problems.append("max_steps must be 0 (the default budget) or more")
    if agent.main_tools and not agent.main_keywords:
        problems.append("main_tools without main_keywords (they would never be offered)")
    if agent.main_keywords:
        try:
            re.compile(agent.main_keywords)
        except re.error as exc:
            problems.append(f"main_keywords is not a valid regex: {exc}")
    keys = [dep.key for dep in agent.dependencies]
    if len(keys) != len(set(keys)):
        problems.append("duplicate dependency keys")
    for dep in agent.dependencies:
        if dep.kind not in KINDS:
            problems.append(f"dependency {dep.key}: unknown kind {dep.kind!r}")
        if not dep.licence:
            problems.append(f"dependency {dep.key}: no licence")
        for os_name in dep.oses or OSES:
            if os_name not in OSES:
                problems.append(f"dependency {dep.key}: unknown OS {os_name!r}")
            elif not (dep.install.get(os_name) or dep.install.get("any") or dep.url):
                problems.append(f"dependency {dep.key}: no install hint or URL for {os_name}")
    for helper in agent.can_call:
        if not NAME_PATTERN.match(str(helper or "")) or helper == agent.name:
            problems.append(f"can_call {helper!r}: not a valid helper name")
    services = [service.key for service in agent.online]
    if len(services) != len(set(services)):
        problems.append("duplicate online service keys")
    return problems


def register(agent: DomainAgent) -> DomainAgent:
    """Adds (or replaces) an agent; ValueError when the declaration is invalid."""
    problems = validate(agent)
    if problems:
        raise ValueError(f"domain agent {agent.name!r}: " + "; ".join(problems))
    _load_builtin()
    with _lock:
        _agents[agent.name] = agent
    return agent


def unregister(name: str) -> None:
    with _lock:
        _agents.pop(name, None)


def setting_on(settings: Any, dotted: str) -> bool:
    """A dotted boolean setting ("agent.some_switch") of `settings`; missing = False."""
    value: Any = settings
    for part in dotted.split("."):
        value = getattr(value, part, None)
        if value is None:
            return False
    return value is True


def load_optional(settings: Any) -> list[str]:
    """
    Imports and registers the opt-in agents whose setting is on (once; again after an unregister): the names added.
    A module that fails to import is skipped with a warning; a malformed <name>.md is raised, as for the built-ins.
    """
    added = []
    for module_name, dotted in OPTIONAL_MODULES.items():
        if not setting_on(settings, dotted):
            continue
        agent = _optional.get(module_name)
        if agent is None:
            try:
                agent = getattr(importlib.import_module(module_name), "AGENT")
            except AgentSpecError:
                raise
            except Exception as exc:                 # one broken agent never breaks the others
                logger.warning("Domain agent %s not loaded: %s", module_name, exc)
                continue
            problems = validate(agent)
            if problems:
                logger.warning("Domain agent %s not loaded: %s", module_name, "; ".join(problems))
                continue
            _optional[module_name] = agent
            _switches[agent.name] = dotted
        with _lock:                                  # the built-ins stay unimported (manifests(), I217 M2 f)
            if agent.name not in _agents:
                _agents[agent.name] = agent
                added.append(agent.name)
    return added


_imported: dict[str, DomainAgent | None] = {}     # built-in module -> its AGENT (None: not loaded), once each


def builtin_agent(module_name: str) -> DomainAgent | None:
    """
    The AGENT of one built-in module, imported now (once): None when it fails to import or is invalid (logged; one
    broken agent never breaks the others); a malformed <name>.md raises AgentSpecError (loud, with the file and field).
    """
    if module_name in _imported:
        return _imported[module_name]
    agent = None
    try:
        agent = getattr(importlib.import_module(module_name), "AGENT")
        problems = validate(agent)
        if problems:
            logger.warning("Domain agent %s not loaded: %s", module_name, "; ".join(problems))
            agent = None
    except AgentSpecError:                           # a malformed <name>.md: loud, with the file and the field
        raise
    except Exception as exc:                         # one broken agent never breaks the others
        logger.warning("Domain agent %s not loaded: %s", module_name, exc)
    _imported[module_name] = agent
    return agent


def _load_builtin() -> None:
    global _loaded
    if _loaded:
        return
    with _lock:
        if _loaded:
            return
        loaded = [agent for agent in (builtin_agent(name) for name in BUILTIN_MODULES) if agent is not None]
        for agent in sorted(loaded, key=lambda item: item.name):    # in the order of the names, not of the folders
            _agents.setdefault(agent.name, agent)
        _loaded = True


def all_agents() -> list[DomainAgent]:
    _load_builtin()
    with _lock:
        return list(_agents.values())


def get(name: str) -> DomainAgent | None:
    """The agent in full (its code fields too): before the registry is read whole, only its own module is imported."""
    key = str(name or "").strip().lower()
    if not _loaded:
        from engine.domains.framework.manifests import module_of

        module = module_of(key)
        if module is not None:
            return builtin_agent(module)
        if not key or key not in _agents:
            return None
        with _lock:                                  # registered (an opt-in agent switched on): no built-in import
            optional = _agents.get(key)
        if optional is not None and optional in _optional.values():
            return optional
    _load_builtin()
    return _agents.get(key)


def manifests() -> list[DomainAgent]:
    """
    Every agent as declared (I217 M2 f): the built-in ones from their `<name>.md` (agent.py not imported; code fields
    empty, main tools as references) until the registry is read whole, then the registry itself (registered agents
    included). For what reads the data fields only: offering, the "@" menu, the main-loop tools, names and labels.
    """
    if _loaded:
        return all_agents()
    from engine.domains.framework.manifests import declared

    with _lock:                                      # the opt-in agents switched on (load_optional) are registered
        optional = [agent for agent in _optional.values() if _agents.get(agent.name) is agent]
    names = {agent.name for agent in optional}
    return [agent for agent in declared() if agent.name not in names] + optional


def domain_names() -> set[str]:
    return {agent.name for agent in manifests()}


# --------------------------------------------------------------------------- #
# Settings and offering
# --------------------------------------------------------------------------- #

def enabled(settings: Any) -> bool:
    """agent.domain_agents on and the "agents" feature in the profile (a reduced profile imports no agent)."""
    return bool(getattr(getattr(settings, "agent", None), "domain_agents", True)) and "agents" in active(settings)


def disabled_names(settings: Any) -> set[str]:
    value = getattr(getattr(settings, "agent", None), "domain_agents_disabled", None) or []
    return {str(name).strip().lower() for name in value}


def opened_to(agent: DomainAgent, settings: Any, user_id: str | None) -> bool:
    """An owner-only agent the owner opened to this network user (DomainAgent.network_access; errors = closed)."""
    if not user_id:
        return False
    if agent.network_access is None:
        from engine.domains.framework.manifests import is_manifest

        if is_manifest(agent):                       # the rule is code: only this agent's agent.py is imported
            agent = get(agent.name) or agent
    if agent.network_access is None:
        return False
    try:
        return bool(agent.network_access(settings, user_id))
    except Exception as exc:
        logger.warning("Network access of the %s agent not checked: %s", agent.name, exc)
        return False


def usable(agent: DomainAgent, settings: Any, restricted: bool, user_id: str | None = None) -> bool:
    """The agent may be offered / run in this context."""
    if not enabled(settings) or agent.name in disabled_names(settings):
        return False
    switch = _switches.get(agent.name)
    if switch and _agents.get(agent.name) is agent and not setting_on(settings, switch):
        return False                                 # an opt-in agent whose setting is off
    return not (agent.owner_only and restricted) or opened_to(agent, settings, user_id)


def active_agents(settings: Any, restricted: bool, user_id: str | None = None) -> list[DomainAgent]:
    if not enabled(settings):
        return []                                    # switched off or not in the profile: not even imported
    load_optional(settings)
    return [agent for agent in all_agents() if usable(agent, settings, restricted, user_id)]


def active_manifests(settings: Any, restricted: bool, user_id: str | None = None) -> list[DomainAgent]:
    """active_agents() from the manifests (names, labels, offers: no agent.py imported, I217 M2 f)."""
    if not enabled(settings):
        return []
    load_optional(settings)
    return [agent for agent in manifests() if usable(agent, settings, restricted, user_id)]


def candidates(settings: Any, restricted: bool, user_id: str | None = None) -> list:
    """The on-demand candidates of the active domain agents (engine/domains/framework/on_demand.py)."""
    from engine.domains.framework.on_demand import Candidate

    return [Candidate(agent.name, agent.description, "domain",
                      agent.triggers + switched_triggers(agent.name, settings), agent.files, agent.examples,
                      summary=agent.offer_line, boundary=agent.boundary, label=agent.label)
            for agent in active_manifests(settings, restricted, user_id)]


MENU_DESCRIPTION_CHARS = 160                    # = descriptor.SUMMARY_CHARS


def menu_description(agent: DomainAgent) -> str:
    """The line of an agent in the "@" menu: its descriptor's summary (one sentence, never cut mid-word)."""
    from engine.domains.framework.descriptor import cut, domain_summary

    return cut(domain_summary(agent), MENU_DESCRIPTION_CHARS)


def menu_entries(settings: Any, restricted: bool, user_id: str | None = None) -> list[dict]:
    """
    The domain agents of the interfaces' "@" menu (GET /api/agents `domain_agents`): the same availability as the
    offers (agent.domain_agents on, agent.domain_agents_disabled out, an owner-only agent only for the owner or a
    network user it was opened to), with the name, the label and a short description from each agent's .md.
    """
    return [{"name": agent.name, "label": agent.label, "description": menu_description(agent),
             "owner_only": agent.owner_only}
            for agent in sorted(active_manifests(settings, restricted, user_id), key=lambda item: item.name)]


def reference_texts() -> list[str]:
    """
    What a request is also compared with (the margin of the similarity): the built-in specialists' summaries and the
    explore tool's explorer (no longer a specialist since D49, still a reference: code questions are not domain work).
    """
    from engine.agents.specialists.specialists import EXPLORER, SPECIALISTS
    return [f"{spec.name}: {spec.summary}" for spec in (*SPECIALISTS.values(), EXPLORER)]


# --------------------------------------------------------------------------- #
# Main-loop tools
# --------------------------------------------------------------------------- #

def install(services: ToolTurn) -> None:
    """
    Registers the main-loop tools of the active agents (keyword-only) and the default "auto" policy of their read-only
    tools (only where settings.yaml does not set one). Called when the services are built; safe to call again.
    """
    settings = getattr(services, "settings", None)
    if not enabled(settings):
        return                                       # agent.domain_agents off: not even imported (I217 M1 i, -0.67 s)
    load_optional(settings)
    selector, permissions = getattr(services, "tool_selector", None), getattr(services, "permissions", None)
    for agent in manifests():                        # the files' main tools: no agent.py imported (I217 M2 f)
        if agent.name in disabled_names(settings):
            continue
        names = []
        for factory in agent.main_tools:
            try:
                tool = factory()
            except Exception as exc:
                logger.warning("Main-loop tool of the %s agent not created: %s", agent.name, exc)
                continue
            tool.keyword_only = True                        # never a semantic extra (tool_selector.py)
            tool.owner_only = tool.owner_only or agent.owner_only   # refused in network users' turns (access_guard)
            services.tools.register(tool)
            names.append(tool.name)
        if names and selector is not None and hasattr(selector, "add_keyword_tools"):
            selector.add_keyword_tools(agent.main_keywords, tuple(names))
        if permissions is not None and hasattr(permissions, "set_default_policy"):
            for name in agent.auto_tools:
                permissions.set_default_policy(name, "auto")


# --------------------------------------------------------------------------- #
# Running an agent
# --------------------------------------------------------------------------- #

@dataclass
class DomainRun:
    spec: Any                                  # specialists.SpecialistSpec (name, summary, role prompt, tool names)
    agent: DomainAgent
    extra_tools: list                          # tool instances that exist only in this run
    helpers: tuple[str, ...] = ()              # agents this run may delegate to (nested delegation)

    @property
    def effort(self) -> str:
        return self.agent.effort

    @property
    def think(self) -> bool | None:
        return self.agent.think


_playbooks: dict[str, str] = {}


def playbook_text(agent: DomainAgent) -> str:
    """The method guide: the body of the agent's <name>.md, a text, or a Path read once when the agent first runs."""
    from pathlib import Path

    source = agent.playbook
    if not isinstance(source, Path):
        return str(source or "").strip()
    key = str(source)
    if key not in _playbooks:
        try:
            _playbooks[key] = source.read_text(encoding="utf-8").strip()
        except OSError as exc:
            logger.warning("Playbook of the %s agent not readable: %s", agent.name, exc)
            return ""
    return _playbooks[key]


def role_prompt(agent: DomainAgent, settings: Any) -> str:
    """The sub-agent's role: who it is, its method, the online services it declares, what is installed here."""
    from engine.domains.framework.dependencies import check, report_text
    from engine.domains.framework.descriptor import role_lines

    parts = [f'You are CarlEgid\'s "{agent.label}" agent: {agent.description}',
             "You work on ONE delegated task with your own tools and return a complete report. Numbers, measures and "
             "results come from your tools (computed), never made up; say what you could not compute."]
    if agent.boundary:                                  # the links between the agents, the same for every one
        parts.append(f"Your scope: {agent.boundary}. A part of the task that belongs to another agent: "
                     + ("delegate it to your helper agents or " if agent.can_call else "")
                     + "say so in your report, with the agent that owns it.")
    lines = role_lines(agent)                           # the descriptor: inputs, what to return, limits
    if lines:
        parts.append("\n".join(lines))
    playbook = feature_blocks(playbook_text(agent), settings)     # a block of a feature that is off: left out
    if playbook:
        parts.append(playbook)
    if agent.file_formats:
        parts.append("File formats of your field: " + ", ".join(agent.file_formats) + ".")
    if agent.online:
        lines = [f"- {service.label}: {service.purpose}" + (" (needs the user's OK: your tool asks for it)"
                                                             if service.consent else "")
                 + (f". {service.note}" if service.note else "") for service in agent.online]
        parts.append("## Online services (always tell the user when you use one)\n" + "\n".join(lines))
    report = report_text(check(agent.dependencies, settings))
    if report:
        parts.append(report)
    return "\n\n".join(parts)


async def probe_dependencies(name: str, settings: Any) -> None:
    """
    Probes the dependencies of the agent in a worker thread (subprocesses of the agent's Python, Rscript): domain_run
    then reads them from the cache instead of blocking the event loop. Never raises.
    """
    import asyncio

    from engine.domains.framework.dependencies import check

    agent = get(name)
    if agent is None or not agent.dependencies:
        return
    try:
        await asyncio.to_thread(check, agent.dependencies, settings)
    except Exception as exc:                             # the report is a help: domain_run probes again
        logger.debug("Dependencies of the %s agent not probed: %s", agent.name, exc)


def domain_run(name: str, context: Any) -> DomainRun | None:
    """The run of a domain agent for delegate_task, or None (unknown, turned off, or owner-only for a network user)."""
    from engine.agents.specialists.specialists import SpecialistSpec
    from engine.tools.framework.registry import COMPUTER_ACCESS_GROUPS
    from engine.tools.framework.tool_variants import apply_variants

    services: SettingsView = context.services
    if enabled(services.settings):
        load_optional(services.settings)                 # an opt-in agent switched on after the start
    agent = get(name)
    if agent is None or not usable(agent, services.settings, bool(context.restricted), getattr(context, "user_id", None)):
        return None
    extra = []
    for factory in gated(agent.agent_tools, services.settings):      # a tool of a feature that is off: none
        try:
            tool = factory()
        except Exception as exc:
            logger.warning("Tool of the %s agent not created: %s", agent.name, exc)
            continue
        if context.computer_access or tool.group not in COMPUTER_ACCESS_GROUPS:
            extra.append(tool)
    apply_variants(extra, services.settings)            # a description that follows a feature (ml_train's)
    from engine.agents.delegation.helpers import helper_tool, helpers_for
    helpers = helpers_for(agent, context)                # nested delegation: only its declared helpers, depth 1
    if helpers:
        extra.append(helper_tool(helpers))
    own = {tool.name for tool in extra}
    names = tuple(n for n in dict.fromkeys(agent.tools) if n not in EXCLUDED_TOOLS and n not in own)
    room = max(MAX_AGENT_TOOLS - len(extra), 0)
    if len(names) > room and agent.name not in _TRUNCATION_LOGGED:   # said once per agent, never silent
        _TRUNCATION_LOGGED.add(agent.name)
        logger.warning("The %s agent declares %d tools: only the first %d (the most one run gets) are offered; "
                       "left out: %s", agent.name, len(names) + len(extra), MAX_AGENT_TOOLS, ", ".join(names[room:]))
    names = names[:room]
    spec = SpecialistSpec(agent.name, agent.description, role_prompt(agent, services.settings), names)
    return DomainRun(spec, agent, extra, tuple(helpers))


def declared_tool_names(agent: DomainAgent) -> set[str]:
    """
    The tools an agent's run may have, read from its declaration without creating anything: the registered tools it
    names + the names of its run-only tool classes (a factory that is not a class with a `name` is not counted).
    """
    names = {name for name in agent.tools if name not in EXCLUDED_TOOLS}
    names |= {factory.name for factory in agent.agent_tools if isinstance(getattr(factory, "name", None), str)}
    return names


_IGNORED_MODELS_LOGGED: set[tuple[str, str]] = set()


async def choose_model(agent: DomainAgent, context: Any):
    """
    agent.specialists.<name>.model, else the first preferred model installed with tools, else the chat's model.
    Only Ollama models run a domain agent (its tools, its context planning): a model of another backend set by the
    owner is ignored, and the log says so once per agent and model.
    """
    services: ModelAccess = context.services
    configured = ((getattr(services.settings.agent, "specialists", None) or {}).get(agent.name) or {}).get("model")
    for name in ([configured] if configured else []) + list(agent.models):
        try:
            model = await services.models.get(name)
        except Exception as exc:                         # an unknown / unreachable model: the next choice
            logger.debug("Model %s of the %s agent not available: %s", name, agent.name, exc)
            model = None
        source = getattr(model, "source", "ollama") if model is not None else "ollama"
        if model is not None and source not in ("ollama", "llamacpp"):     # llamacpp: a local GGUF
            if (agent.name, name) not in _IGNORED_MODELS_LOGGED:
                _IGNORED_MODELS_LOGGED.add((agent.name, name))
                logger.warning("Model %s (%s) ignored for the %s agent: domain agents run only on local models",
                               name, source, agent.name)
            continue
        if model is not None and model.has_tools:
            return model
    return await services.models.get(context.model_name)
