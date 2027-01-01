"""
The descriptor of an agent: ONE structure built from the agent's own definition, rendered into every view that
describes the agent to a model or a person. Every view derives from it, and a text that must be shortened is cut at a
sentence (or clause) boundary, never mid-word.

Sources (the definition stays CarlEgid configuration: role, model, playbook, budget, tools and delegation are never
in an MCP format):
  domain agent      its `<name>.md` frontmatter (spec.DomainAgent): summary, description, boundary, inputs, produces,
                    limits, written by hand and reviewed against the code; online services, optional programs and the
                    tools that can change something are READ from its code, never written as text;
  built-in          engine/agents/specialists/builtin/<name>.md: `description` is its summary line, plus the same
  specialist        optional boundary / inputs / produces / limits keys;
  custom agent      the user's own file or assistant (never rewritten): its description, cut at a sentence for the
                    summary; what it may change is read from its tool allowlist;
  role              engine/agents/roles/builtin/<name>.md: `description` is its summary, the `role:` block its boundary
                    / inputs / produces / limits; what it may change is read from its tool allowlist (read-only mode
                    keeps only the tools that change nothing).

Views:
  summary           one sentence, at most SUMMARY_CHARS: list_agents, the "@" menu (GET /api/agents), MCP ask_agent's
                    compact list;
  offer_line        what the Agent Gate / on-demand offer shows (unchanged: label + scope description);
  role_lines        the descriptor part of a delegated run's role prompt (inputs, what to return, limits);
  details()         the full description on demand (MCP ask_agent with describe=true, the inventory);
  flags             reads only / can change, online use: derived from the tools and the declared services.

What is installed on THIS computer is never static text: it comes from the dependency check
(engine/domains/framework/dependencies.py, capability_map.py), added by the views that show availability.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any, Callable, Iterable

from engine.core.service_views import ToolCatalogue

logger = logging.getLogger(__name__)

SUMMARY_CHARS = 160
DOMAIN, SPECIALIST, CUSTOM, ROLE = "domain", "specialist", "custom", "role"
ANY_TOOL = ("*",)                              # write_tools of a custom agent without an allowlist
# The parts a reviewed descriptor must have (scripts/dev/agent_descriptor_inventory.py, the descriptor tests)
REQUIRED_PARTS = ("summary", "description", "boundary", "inputs", "produces", "limits")
_SENTENCE_END = re.compile(r"[.!?](?=\s|$)")
_CLAUSE_END = re.compile(r"[;:,](?=\s)|\s[-–—](?=\s)")


def one_line(text: str) -> str:
    return " ".join(str(text or "").split())


def cut(text: str, limit: int = SUMMARY_CHARS) -> str:
    """
    The text in at most `limit` characters: whole when it fits, else up to its last complete sentence that fits,
    else up to the last clause boundary (";", ":", ",", " - ") past half the limit, else the last whole word; a text
    cut inside a sentence ends with "…".
    """
    line = one_line(text)
    if len(line) <= limit:
        return line
    window = line[:limit]
    ends = [match.end() for match in _SENTENCE_END.finditer(window)]
    if ends and ends[-1] >= limit // 3:
        return window[:ends[-1]]
    window = line[:limit - 1]
    clauses = [match.start() for match in _CLAUSE_END.finditer(window) if match.start() >= limit // 2]
    head = window[:clauses[-1]] if clauses else window.rsplit(" ", 1)[0]
    return head.rstrip(" ,;:(-–—") + "…"


def first_sentence(text: str, limit: int = SUMMARY_CHARS) -> str:
    """The first sentence of a text (cut at a clause when even that is longer than the limit)."""
    line = one_line(text)
    match = _SENTENCE_END.search(line)
    return cut(line[:match.end()] if match else line, limit)


@dataclass(frozen=True)
class AgentDescriptor:
    name: str
    label: str
    kind: str                                  # DOMAIN | SPECIALIST | CUSTOM | ROLE
    summary: str                               # one sentence, <= SUMMARY_CHARS
    description: str                           # what it does: its scope
    boundary: str = ""                         # when to use it instead of its neighbours
    inputs: str = ""                           # what the task must give it
    produces: str = ""                         # what it returns: report, files, changes
    limits: str = ""                           # approximations, what it cannot do
    write_tools: tuple[str, ...] = ()          # its tools that can change files, data or devices (read_only False)
    tool_count: int = 0
    online: tuple[str, ...] = ()               # declared online services (labels); consent asked by their tools
    web: bool = False                          # it has tools that reach the network (web, mail: NETWORK_GROUPS)
    programs: tuple[str, ...] = ()             # optional programs / libraries it can use (availability: discovery)
    owner_only: bool = True

    # ------------------------------------------------------------------ views
    @property
    def reads_only(self) -> bool:
        return not self.write_tools

    @property
    def network(self) -> bool:
        return bool(self.online) or self.web

    @property
    def offer_line(self) -> str:
        if self.kind == DOMAIN:
            return f"domain agent ({self.label}): {self.description}"
        if self.kind == CUSTOM:
            return custom_offer_line(self)
        return self.summary

    def flags(self) -> str:
        """The short marks of the compact views: what it may change and whether it uses the network."""
        marks = ["reads only" if self.reads_only else "can change files/data"]
        if self.network:
            marks.append("online")
        return "[" + ", ".join(marks) + "]"

    def list_line(self) -> str:
        """The line of list_agents (the call hint is added by list_agents)."""
        label = f" ({self.label})" if self.label and self.label != self.name else ""
        return f"{self.name}{label}: {self.summary or 'no description'} {self.flags()}"

    def menu_line(self) -> str:
        return self.summary

    def role_lines(self) -> list[str]:
        return role_lines(self)

    def details(self, availability: str = "", allowed_to_modify: bool | None = None) -> str:
        """
        The full description: every part of the descriptor, the tools that can change something and the network use.
        `availability`: a line from the dependency check (what is installed here); `allowed_to_modify`: False when
        the caller runs it read-only (MCP without agents_modifying), None when no such limit applies.
        """
        parts = [f"{self.name} ({self.label}): {self.summary}"]
        for title, text in (("Does", self.description), ("Use it for / not for", self.boundary),
                            ("Needs", self.inputs), ("Returns", self.produces), ("Limits", self.limits)):
            if text and text != self.summary:
                parts.append(f"{title}: {one_line(text)}")
        if self.reads_only:
            parts.append("Changes: none (all its tools only read).")
        elif self.write_tools == ANY_TOOL:
            parts.append("Changes: no tool allowlist, so it uses the general tools (the turn's own in a chat, code / "
                         "files / git / web when delegated), writing ones included; CarlEgid's permissions apply.")
        else:
            shown = ", ".join(self.write_tools[:12]) + (" ..." if len(self.write_tools) > 12 else "")
            limit = (" Here it runs READ-ONLY: these tools are not given to it." if allowed_to_modify is False
                     else " Each change follows CarlEgid's permissions (a confirmation when the policy asks).")
            parts.append(f"Changes: can write files / data through {len(self.write_tools)} of its {self.tool_count} "
                         f"tools ({shown}).{limit}")
        if self.online:
            parts.append("Network: online services " + ", ".join(self.online)
                         + " (declared; the ones that need it ask the user's OK first)"
                         + ("; also its web / mail tools." if self.web else "."))
        elif self.web:
            parts.append("Network: yes, through its web / mail tools.")
        else:
            parts.append("Network: none (works offline).")
        if self.programs:
            parts.append(f"Optional programs ({len(self.programs)}): " + ", ".join(self.programs[:20])
                         + (" ..." if len(self.programs) > 20 else "")
                         + ". What is installed on this computer comes from the dependency check, not from this text.")
        if availability:
            parts.append(availability)
        return "\n".join(parts)

    def missing_parts(self) -> list[str]:
        """The REQUIRED_PARTS this descriptor lacks, and a summary that breaks the one-sentence rule."""
        missing = [part for part in REQUIRED_PARTS if not str(getattr(self, part) or "").strip()]
        if self.summary and not summary_ok(self.summary):
            missing.append("summary (one sentence ending with '.', at most %d characters)" % SUMMARY_CHARS)
        return missing


# Cheap views (no tool is read): what runs on every turn or API call uses these, not a whole descriptor

def domain_summary(agent: Any) -> str:
    """A domain agent's summary: its declared one, else the first sentence of its description."""
    return one_line(agent.summary) or first_sentence(agent.description)


def role_lines(source: Any) -> list[str]:
    """The descriptor part of a delegated run's role prompt (a DomainAgent or a descriptor; [] when none declared)."""
    lines = []
    for key, title in (("inputs", "What a task gives you"), ("produces", "What you return"),
                       ("limits", "Your limits (state them in the report when they apply)")):
        text = one_line(getattr(source, key, ""))
        if text:
            lines.append(f"{title}: {text}")
    return lines


def custom_offer_line(definition: Any) -> str:
    """The offer line of a custom agent (a definition or its descriptor): cheap, no tool is read."""
    return f"custom agent: {one_line(definition.description) or definition.label or definition.name}"


def summary_ok(text: str) -> bool:
    """One complete sentence of at most SUMMARY_CHARS: ends with '.', no cut mark, no second sentence."""
    line = one_line(text)
    return (0 < len(line) <= SUMMARY_CHARS and line == str(text).strip() and line.endswith(".")
            and "…" not in line and not _SENTENCE_END.search(line[:-1]))


# --------------------------------------------------------------------------- #
# Tools: which can change something (read from the tools themselves)
# --------------------------------------------------------------------------- #

_DEFAULT_TOOLS: dict[str, tuple[bool, str]] = {}
# Tool groups whose tools reach the network (web pages, a mail server)
NETWORK_GROUPS = frozenset({"web", "email"})


def _default_tool(name: str) -> tuple[bool, str] | None:
    """(read_only, group) of a tool of CarlEgid's default registry (built once, without services); None = unknown."""
    if not _DEFAULT_TOOLS:
        try:
            from engine.tools.framework.registry import default_tools

            _DEFAULT_TOOLS.update({tool.name: (bool(tool.read_only), str(tool.group)) for tool in default_tools()})
        except Exception as exc:                       # a description is a help: never a reason to fail
            logger.debug("Default tools not read for the agent descriptors: %s", exc)
    return _DEFAULT_TOOLS.get(name)


def tool_lookup(services: ToolCatalogue | None = None) -> Callable[[str], tuple[bool, str] | None]:
    """name -> (read_only, group), None = no such tool: the services' registry when given, else the default tools."""
    registry = getattr(services, "tools", None)

    def lookup(name: str) -> tuple[bool, str] | None:
        tool = registry.get(name) if registry is not None and hasattr(registry, "get") else None
        if tool is not None:
            return bool(tool.read_only), str(getattr(tool, "group", ""))
        return _default_tool(name)

    return lookup


def _writes(names: Iterable[str], lookup: Callable[[str], tuple[bool, str] | None]) -> list[str]:
    return [name for name in names if (lookup(name) or (True, ""))[0] is False]


def _network(names: Iterable[str], lookup: Callable[[str], tuple[bool, str] | None]) -> bool:
    return any((lookup(name) or (True, ""))[1] in NETWORK_GROUPS for name in names)


# --------------------------------------------------------------------------- #
# Builders
# --------------------------------------------------------------------------- #

def for_domain(agent: Any, services: ToolCatalogue | None = None) -> AgentDescriptor:
    """The descriptor of a domain agent (spec.DomainAgent): its frontmatter + what its code declares."""
    from engine.domains.framework.registry import EXCLUDED_TOOLS

    lookup = tool_lookup(services)
    own = {factory.name: (bool(getattr(factory, "read_only", False)), str(getattr(factory, "group", "")))
           for factory in agent.agent_tools if isinstance(getattr(factory, "name", None), str)}
    names = [name for name in dict.fromkeys(agent.tools) if name not in EXCLUDED_TOOLS and name not in own]
    writes = _writes(own, own.get) + _writes(names, lookup)
    return AgentDescriptor(
        name=agent.name, label=agent.label, kind=DOMAIN,
        summary=domain_summary(agent),
        description=one_line(agent.description), boundary=one_line(agent.boundary), inputs=one_line(agent.inputs),
        produces=one_line(agent.produces), limits=one_line(agent.limits), write_tools=tuple(sorted(writes)),
        tool_count=len(own) + len(names), online=tuple(service.label for service in agent.online),
        web=_network(own, own.get) or _network(names, lookup), programs=tuple(dep.label for dep in agent.dependencies), owner_only=agent.owner_only)


def for_specialist(spec: Any, services: ToolCatalogue | None = None) -> AgentDescriptor:
    """The descriptor of a built-in specialist (specialists.SpecialistSpec)."""
    lookup = tool_lookup(services)
    names = list(spec.tool_names)
    summary = one_line(spec.summary)
    return AgentDescriptor(
        name=spec.name, label=spec.name, kind=SPECIALIST, summary=summary,
        description=one_line(getattr(spec, "description", "") or summary), boundary=one_line(spec.boundary),
        inputs=one_line(spec.inputs), produces=one_line(spec.produces), limits=one_line(spec.limits),
        write_tools=tuple(sorted(_writes(names, lookup))), tool_count=len(names), web=_network(names, lookup),
        owner_only=False)


def for_custom(definition: Any, services: ToolCatalogue | None = None) -> AgentDescriptor:
    """
    The descriptor of a custom agent (custom/definition.AgentDefinition, the user's file: read, never rewritten).
    Without a tool allowlist it may use the tools of the turn, so it is not marked as reading only.
    """
    lookup = tool_lookup(services)
    description = one_line(definition.description)
    tools = definition.tools
    writes: tuple[str, ...]
    if tools is None:
        writes, count = ANY_TOOL, 0
    else:
        writes = tuple(sorted(name for name in tools if (lookup(name) or (False, ""))[0] is not True))
        count = len(tools)
    return AgentDescriptor(
        name=definition.name, label=definition.label or definition.name, kind=CUSTOM,
        summary=first_sentence(description) if description else "",
        description=description, write_tools=writes, tool_count=count,
        web=tools is None or _network(tools, lookup), owner_only=False)


def for_role(role: Any, services: ToolCatalogue | None = None) -> AgentDescriptor:
    """The descriptor of a callable role (engine/agents/roles/registry.Role)."""
    lookup = tool_lookup(services)
    names = list(role.definition.tools or ())
    writes = [] if role.read_only else _writes(names, lookup)
    return AgentDescriptor(
        name=role.name, label=role.label, kind=ROLE, summary=one_line(role.summary),
        description=one_line(role.summary), boundary=one_line(role.boundary), inputs=one_line(role.inputs),
        produces=one_line(role.produces), limits=one_line(role.limits), write_tools=tuple(sorted(writes)),
        tool_count=len(names), web=_network(names, lookup), owner_only=True)
