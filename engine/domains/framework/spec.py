"""
Declaration of a domain agent: what one module under engine/domains/ exports as `AGENT`, built by
agent_files.load_agent() from the agent's `<name>.md` (the data fields and the playbook) and the code of its agent.py.

Everything is data: the registry (registry.py) offers the agent on demand, the dependency checker (dependencies.py)
says what is installed, the online helper (online.py) declares the network use and asks the user's consent, and the
specialist runner runs the agent with its own tools, playbook and model. See scripts/dev/DOMAIN_AGENT_GUIDE.md.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

# Kinds of dependency (dependencies.py probes each one; nothing is ever installed)
PYTHON = "python"            # a module of the AGENT's Python environment (agent.python_executable: run_python, sandbox)
ENGINE = "engine"            # a module of the ENGINE's environment (tools that run inside CarlEgid itself)
PROGRAM = "program"          # an executable (engine/core/program_paths.which: PATH, extra dirs, carlegid_tools env)
R_PACKAGE = "r"              # an R package (probed with Rscript)
PATH = "path"                # a file or folder (a model, a SoundFont, an SDK); "~" expanded
JULIA_PACKAGE = "julia"      # a Julia package loadable by the user's Julia (default environment or stdlib; engine/domains/computing/julia)
KINDS = (PYTHON, ENGINE, PROGRAM, R_PACKAGE, PATH, JULIA_PACKAGE)

# Operating systems of the install hints (dependencies.current_os())
LINUX, WINDOWS, MACOS = "linux", "windows", "macos"
OSES = (LINUX, WINDOWS, MACOS)


@dataclass(frozen=True)
class Dependency:
    """A free library / program the agent uses when it is installed (CarlEgid never installs it by itself)."""
    key: str                                  # id used by the agent's tools: require(agent, "ffmpeg")
    label: str                                # shown to the user: "FFmpeg"
    kind: str                                 # one of KINDS
    target: str                               # module / executable ("a|b": any of them) / R package / path
    purpose: str                              # what it is for, one short sentence
    licence: str                              # e.g. "LGPL-2.1+", "MIT", "Apache-2.0"
    install: dict[str, str] = field(default_factory=dict)   # {"linux": cmd, "windows": cmd, "macos": cmd, "any": cmd}
    url: str = ""                             # home page / download page
    optional: bool = True                     # False = the agent cannot work at all without it
    oses: tuple[str, ...] = ()                # only on these OSes ((): every OS); the best free tool per OS (see guide)
    python_setting: str = ""                  # PYTHON kind: dotted setting naming the interpreter that runs it
                                              # (e.g. "mlresearch.python"); empty / unset = agent.python_executable


@dataclass(frozen=True)
class OnlineService:
    """A network service the agent uses: always declared to the user; `consent` = the user's OK first (online.py)."""
    key: str                                  # "blink"
    label: str                                # "Blink (Amazon cloud)"
    purpose: str                              # "camera list, arm / disarm, clips"
    consent: bool = True                      # ask once (permanent / this chat / a time window), revocable in Settings
    note: str = ""                            # e.g. "unofficial API: may break when Amazon changes it"


@dataclass(frozen=True)
class DomainAgent:
    """
    One built-in expert agent. Only `name`, `description` and one way to be offered (triggers / files / examples)
    are required; the rest has safe defaults (owner only, no own tools, the chat's model).
    """
    name: str                                 # lower-case id: delegate_task(agent=name), "@name"
    label: str                                # display name ("Home Assistant")
    description: str                          # what it does, its scope (shown when offered, embedded for similarity)
    # The descriptor (descriptor.py renders every view from these; see scripts/dev/DOMAIN_AGENT_GUIDE.md)
    summary: str = ""                         # ONE sentence, at most 160 characters: list_agents, "@" menu, MCP list
    inputs: str = ""                          # what the task must give it (files, data, prerequisites)
    produces: str = ""                        # what it returns: report, files written, devices changed
    limits: str = ""                          # approximations, what it cannot do, what needs optional programs
    # Offering (engine/domains/framework/on_demand.py)
    triggers: tuple[str, ...] = ()            # words / phrases, Italian AND English (+ other languages when useful);
                                              # specific terms only, never common words; "re:<regex>" for patterns
    files: tuple[str, ...] = ()               # extensions / globs of its file formats: ".fit", "*.eaf"
    examples: tuple[str, ...] = ()            # a few typical requests (IT / EN) embedded next to the description
    # Running (engine/agents/specialists/specialist_runner.py)
    tools: tuple[str, ...] = ()               # names of REGISTERED tools it may use (registry / keyword-only tools)
    agent_tools: tuple[Callable[[], object], ...] = ()   # factories of tools that exist ONLY in this agent's runs
    playbook: str | Path = ""                 # method guide: text, or a Path to a .md file read when the agent runs
    models: tuple[str, ...] = ()              # preferred models (first installed with tools); then the chat's model
    effort: str = ""                          # "" | fast | normal | deep | heavy (agent.specialists.<name>.effort wins)
    think: bool | None = None
    max_steps: int = 0                        # 0 = the specialists' default
    # Main loop (simple reads that stay available without delegating: keyword-only, see the guide)
    main_tools: tuple[Callable[[], object], ...] = ()    # factories of tools registered for the main loop
    main_keywords: str = ""                   # regex (lower-cased text) that offers main_tools in a turn
    # What it needs
    dependencies: tuple[Dependency, ...] = ()
    online: tuple[OnlineService, ...] = ()
    file_formats: tuple[str, ...] = ()        # read / write formats of its field (documentation + the playbook)
    owner_only: bool = True                   # network users never get it (offered or run)...
    # ...unless the owner opened it to some of them: (settings, user_id) -> True for a network user who may use it
    # (the agent's tools still limit what that user sees and does, e.g. Home Assistant's allowed areas)
    network_access: Callable[[Any, str | None], bool] | None = None
    auto_tools: tuple[str, ...] = ()          # its read-only tools that run without a dialog (policy "auto")
    # Delegation (engine/agents/delegation)
    can_call: tuple[str, ...] = ()            # helper agents it may delegate to (depth 1, agent.nested_delegation)
    boundary: str = ""                        # one line: what it owns vs its neighbours, shown when several agents
                                              # are offered together (tie-break); "" = only its description
    # Acceptance check of its runs (engine/agents/delegation/acceptance.py): (final report, outputs of the run's
    # tools) -> problems ([] = none), e.g. the Legal agent's citations that no tool returned. None = no extra check
    report_check: Callable[[str, list[str]], list[str]] | None = None

    @property
    def offer_line(self) -> str:
        """The line the model reads when the agent is offered (on-demand candidate, Agent Gate)."""
        return f"domain agent ({self.label}): {self.description}"


# --------------------------------------------------------------------------- #
# Triggers an agent gains only while one of its switches is on
# --------------------------------------------------------------------------- #

# agent -> (dotted boolean setting, "module:attribute" of the triggers), imported only when the switch is on, so with
# it off an agent's offers are exactly its .md's (DI26: the Linux technician's cases of the sysadmin agent)
SWITCHED_TRIGGERS: dict[str, tuple[str, str]] = {
    "sysadmin": ("sysadmin.technician", "engine.domains.computing.sysadmin.technician.routing:TRIGGERS"),
}


def switched_triggers(name: str, settings: Any) -> tuple[str, ...]:
    """The extra triggers of agent `name` under these settings (() when it has none or its switch is off)."""
    import importlib

    entry = SWITCHED_TRIGGERS.get(name)
    value: Any = settings
    for part in (entry[0].split(".") if entry else ()):
        value = getattr(value, part, None)
    if entry is None or value is not True:
        return ()
    module, _, attribute = entry[1].partition(":")
    return tuple(getattr(importlib.import_module(module), attribute))
