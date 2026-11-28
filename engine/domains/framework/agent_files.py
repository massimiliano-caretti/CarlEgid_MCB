"""
A domain agent as ONE Markdown file (D43, hybrid): the declarative part in `<name>.md`, the code in Python.

    engine/domains/<family>/<folder>/<name>.md     the YAML frontmatter (what the agent IS) + its playbook as the body
    engine/domains/<family>/<folder>/agent.py      AGENT = load_agent(Path(__file__).with_name("<name>.md"),
                                                                      agent_tools=(...), dependencies=(...), ...)

The file has the same shape as the custom agents (engine/agents/custom/definition.py, Claude Code's .claude/agents):
a frontmatter between two `---` lines, then the instructions. Unlike a custom agent it is CarlEgid's own code, so it
is checked strictly: an unknown key, a value of the wrong type or an invalid declaration (registry.validate) raises
AgentSpecError naming the file and the field, and the registry lets it through (a malformed built-in agent fails
loudly at startup instead of silently disappearing). The built-in specialists (coder, researcher, ... email:
engine/agents/specialists/builtin/<name>.md, I173) are read by the same read_frontmatter() with their own, shorter
set of keys (name, description, tools; the body is the role prompt).

Frontmatter keys (the DomainAgent fields of spec.py that are data; omitted = the field's default):

    name, label, description                 required strings
    summary, inputs, produces, limits,       strings (the descriptor: engine/domains/framework/descriptor.py)
    boundary, effort, main_keywords
    triggers, files, examples, tools,        lists of strings
    models, file_formats, auto_tools, can_call
    think                                    true | false (absent = null)
    max_steps                                integer
    owner_only                               true | false

    main_tools                               list of "module:Class" references (the main-loop tools, I217 M2 f)
    computed                                 the data fields agent.py computes: a list of their names, or a
                                             mapping name -> the value it computes, recorded (see below)

What is code stays in agent.py and is passed to load_agent(): agent_tools, dependencies, online (services),
network_access, report_check (functions); main_tools too for an agent outside the built-in files (a test, a package),
never in both places. The body (stripped) is the playbook. A data field that is COMPUTED from code (the health
agent's main_keywords, built from the triage patterns it shares with engine/formats/health) may be passed by agent.py
instead, never in both places, and is then named under `computed`.

The file is the agent's MANIFEST (I217 M2 f): read_manifest() builds the agent from the file alone, without
importing agent.py, for offering it, the "@" menu and its main-loop tools (ToolReference: imported when created).
An agent whose `computed` is a list of names has no manifest (its agent.py is imported); when `computed` is a
mapping (I217 M2 g), it RECORDS the values agent.py computes (the playbook too, when agent.py assembles it): the
manifest takes them, so offering the agent imports no agent.py, while load_agent() ignores them (agent.py still
computes its own). refresh_computed() rewrites the mapping from agent.py; tests/unit/domains/framework/
test_manifests.py fails when a recorded value differs from the computed one. engine/domains/framework/manifests.py.
"""

from __future__ import annotations

import importlib
import re
from dataclasses import fields
from pathlib import Path
from typing import Any

from engine.agents.custom.definition import FRONTMATTER, AgentFileError
from engine.domains.framework.spec import DomainAgent

REQUIRED = ("name", "label", "description")
STRINGS = ("name", "label", "description", "summary", "inputs", "produces", "limits", "boundary", "effort",
           "main_keywords")
STRING_LISTS = ("triggers", "files", "examples", "tools", "models", "file_formats", "auto_tools", "can_call")
BOOLEANS = ("owner_only",)
OPTIONAL_BOOLEANS = ("think",)
INTEGERS = ("max_steps",)
KEYS = STRINGS + STRING_LISTS + BOOLEANS + OPTIONAL_BOOLEANS + INTEGERS
# The fields that are code: given by agent.py, never by the file
CODE_FIELDS = ("agent_tools", "main_tools", "dependencies", "online", "network_access", "report_check")
# The code fields a file may name as "module:Class" references instead (I217 M2 f: the manifest's main-loop tools)
REFERENCE_FIELDS = ("main_tools",)
# Keys of the manifest that are no DomainAgent field
MANIFEST_KEYS = ("computed",)
# The fields a `computed` mapping may record: the data fields and the playbook (an agent.py that assembles it)
COMPUTED_KEYS = KEYS + ("playbook",)
REFERENCE = re.compile(r"^[A-Za-z_][\w.]*:[A-Za-z_]\w*$")
# The order of the keys in a file (agent_file_text)
ORDER = ("name", "label", "summary", "description", "boundary", "inputs", "produces", "limits", "triggers", "files",
         "examples", "tools", "models", "effort", "think", "max_steps", "main_keywords", "file_formats", "owner_only",
         "auto_tools", "can_call")

assert set(ORDER) == set(KEYS)
assert {f.name for f in fields(DomainAgent)} == set(KEYS) | set(CODE_FIELDS) | {"playbook"}


class ToolReference:
    """
    A main-loop tool named in an agent's file ("module:Class"): a factory like the class itself (calling it creates
    the tool, `name` is the tool's name), whose module is imported only when one of them is first used.
    """

    __slots__ = ("spec",)

    def __init__(self, spec: str):
        self.spec = spec

    def resolve(self) -> Any:
        """The tool class (its module imported now)."""
        module, _, attribute = self.spec.partition(":")
        return getattr(importlib.import_module(module), attribute)

    @property
    def name(self) -> str:
        return self.resolve().name

    def __call__(self) -> Any:
        return self.resolve()()

    def __eq__(self, other: object) -> bool:
        return isinstance(other, ToolReference) and other.spec == self.spec

    def __hash__(self) -> int:
        return hash(self.spec)

    def __repr__(self) -> str:
        return f"ToolReference({self.spec!r})"


class AgentSpecError(AgentFileError):
    """A built-in agent file that cannot become a DomainAgent: the message names the file and the field."""

    def __init__(self, path: Path | str, field: str, problem: str):
        self.path, self.field, self.problem = str(path), field, problem
        super().__init__(f"{self.path}: {field}: {problem}" if field else f"{self.path}: {problem}")


def _check_value(path: Path, key: str, value: Any) -> Any:
    """The frontmatter value as the DomainAgent field wants it (tuples for lists), or AgentSpecError."""
    if key in STRINGS:
        if not isinstance(value, str):
            raise AgentSpecError(path, key, f"must be a string, not {type(value).__name__}")
        return value
    if key in STRING_LISTS:
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            raise AgentSpecError(path, key, "must be a YAML list of strings (quote values like yes, no, 1.5)")
        return tuple(value)
    if key in BOOLEANS or key in OPTIONAL_BOOLEANS:
        if not isinstance(value, bool) and not (value is None and key in OPTIONAL_BOOLEANS):
            raise AgentSpecError(path, key, "must be true or false")
        return value
    if isinstance(value, bool) or not isinstance(value, int):
        raise AgentSpecError(path, key, "must be an integer")
    return value


def read_frontmatter(text: str, path: Path | str = "<agent file>") -> tuple[dict[str, Any], str]:
    """
    (the YAML frontmatter as a mapping, the body as written) of a built-in agent file — a domain agent here, a
    specialist in engine/agents/specialists/specialists.py; AgentSpecError when there is no valid frontmatter.
    """
    import yaml

    path = Path(path)
    match = FRONTMATTER.match(text or "")
    if not match:
        raise AgentSpecError(path, "", "no YAML frontmatter (the file must start with ---)")
    try:                                     # libyaml when installed: 44 files load in ~25 ms instead of ~250 ms
        data = yaml.load(match.group(1), Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader)) or {}
    except yaml.YAMLError as exc:
        raise AgentSpecError(path, "", f"invalid YAML frontmatter: {str(exc).splitlines()[0]}") from exc
    if not isinstance(data, dict):
        raise AgentSpecError(path, "", "the frontmatter is not a mapping")
    return data, text[match.end():]


def _references(path: Path, key: str, value: Any) -> tuple[str, ...]:
    """A list of "module:Class" references (main_tools), or AgentSpecError."""
    if not isinstance(value, list) or not all(isinstance(item, str) and REFERENCE.match(item) for item in value):
        raise AgentSpecError(path, key, 'must be a YAML list of "package.module:ClassName" references')
    return tuple(value)


def _computed(path: Path, value: Any) -> tuple[tuple[str, ...], dict[str, Any]]:
    """(the names of the computed fields, the values recorded for them: {} for a list of names), or AgentSpecError."""
    if isinstance(value, list) and all(isinstance(item, str) and item in KEYS for item in value):
        return tuple(value), {}
    if isinstance(value, dict) and value and all(isinstance(key, str) and key in COMPUTED_KEYS for key in value):
        recorded = {}
        for key, item in value.items():
            if key == "playbook" and not isinstance(item, str):
                raise AgentSpecError(path, "computed", "playbook: must be a string")
            try:
                recorded[key] = item.strip() if key == "playbook" else _check_value(path, key, item)
            except AgentSpecError as exc:
                raise AgentSpecError(path, "computed", f"{key}: {exc.problem}") from None
        return tuple(recorded), recorded
    raise AgentSpecError(path, "computed", "must be a YAML list of data field names, or a mapping of data field "
                                           "names (and playbook) to the values agent.py computes")


def _declaration(text: str, path: Path) -> tuple[dict[str, Any], dict[str, Any], str]:
    """
    (the DomainAgent data fields, the manifest's references, `computed` (names) and `recorded` (the computed values
    recorded in the file), the playbook) of an agent file.
    """
    data, body = read_frontmatter(text, path)
    for key in data:
        if key in CODE_FIELDS and key not in REFERENCE_FIELDS:
            raise AgentSpecError(path, str(key), "is code: pass it to load_agent() in agent.py")
        if key not in KEYS + REFERENCE_FIELDS + MANIFEST_KEYS:
            raise AgentSpecError(path, str(key), f"unknown key (known: {', '.join(ORDER)})")
    for key in REQUIRED:
        if key not in data:
            raise AgentSpecError(path, key, "missing")
    extra = {key: _references(path, key, data.pop(key)) for key in REFERENCE_FIELDS if key in data}
    if "computed" in data:
        extra["computed"], extra["recorded"] = _computed(path, data.pop("computed"))
    values = {key: _check_value(path, key, value) for key, value in data.items()}
    return values, extra, body.strip()


def parse_agent_file(text: str, path: Path | str = "<agent file>") -> tuple[dict[str, Any], str]:
    """(the DomainAgent fields declared in the frontmatter, the playbook) of an agent file; AgentSpecError if wrong."""
    values, _, body = _declaration(text, Path(path))
    return values, body


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise AgentSpecError(path, "", f"not readable: {exc}") from exc


def _named_after_file(path: Path, values: dict[str, Any]) -> None:
    if path.stem != values["name"]:
        raise AgentSpecError(path, "name", f"{values['name']!r} differs from the file name {path.stem!r}")


def read_manifest(path: Path | str) -> DomainAgent | None:
    """
    The agent declared by `<name>.md` alone (I217 M2 f), its agent.py NOT imported: the data fields, the playbook and
    the main-loop tools as ToolReferences; the other code fields empty. The values of `computed` fields are the ones
    the file records; None when it names them without values (only agent.py knows them). AgentSpecError as
    load_agent() for a malformed file.
    """
    from engine.domains.framework.registry import validate

    path = Path(path)
    values, extra, playbook = _declaration(_read(path), path)
    recorded = dict(extra.get("recorded") or {})
    if extra.get("computed") and not recorded:
        return None
    playbook = recorded.pop("playbook", playbook)
    values.update(recorded)
    _named_after_file(path, values)
    agent = DomainAgent(**values, playbook=playbook,
                        main_tools=tuple(ToolReference(spec) for spec in extra.get("main_tools", ())))
    problems = validate(agent)
    if problems:
        raise AgentSpecError(path, "", "; ".join(problems))
    return agent


def load_agent(path: Path | str, **code: Any) -> DomainAgent:
    """
    The DomainAgent of `<name>.md` + the code fields of its agent.py (keyword arguments named as in spec.py; a data
    field computed in Python may be given here when the file does not declare it).
    AgentSpecError when the file is missing, malformed, named differently from its agent, or the declaration is invalid.
    """
    from engine.domains.framework.registry import validate

    path = Path(path)
    unknown = sorted(set(code) - set(CODE_FIELDS) - (set(KEYS) - set(REQUIRED)))
    if unknown:
        raise TypeError(f"load_agent({path.name}): not fields agent.py may give: {', '.join(unknown)}")
    values, extra, playbook = _declaration(_read(path), path)
    both = sorted(set(values) & set(code) | set(extra) & set(code) & set(REFERENCE_FIELDS))
    if both:
        raise AgentSpecError(path, both[0], "declared in the file AND given by agent.py: keep one")
    _named_after_file(path, values)
    for key in REFERENCE_FIELDS:          # the full agent holds the classes themselves (imported with agent.py)
        if key in extra:
            try:
                code[key] = tuple(ToolReference(spec).resolve() for spec in extra[key])
            except (ImportError, AttributeError) as exc:
                raise AgentSpecError(path, key, f"a reference does not resolve: {exc}") from exc
    agent = DomainAgent(**values, playbook=playbook, **code)
    problems = validate(agent)
    if problems:
        raise AgentSpecError(path, "", "; ".join(problems))
    return agent


# --------------------------------------------------------------------------- #
# Writing a file (the migration, and new agents generated from a declaration)
# --------------------------------------------------------------------------- #

FOLD_AT = 116


def _scalar(value: Any, indent: str, fold: bool = True) -> str:
    """
    One YAML scalar: a long plain sentence folded (>-) over several lines, anything else as yaml dumps it (a regex,
    "re:..." trigger or main_keywords, always on one line).
    """
    import textwrap

    import yaml

    if (fold and isinstance(value, str) and not value.startswith("re:") and len(indent) + len(value) > FOLD_AT
            and value == value.strip() and "  " not in value and value.isprintable()):
        lines = textwrap.wrap(value, FOLD_AT - len(indent) - 2, break_long_words=False, break_on_hyphens=False)
        if len(lines) > 1 and " ".join(lines) == value:
            return ">-\n" + "\n".join(f"{indent}  {line}" for line in lines)
    dumped = yaml.safe_dump(value, allow_unicode=True, width=10**6, default_flow_style=True)
    return dumped.removesuffix("\n...\n").removesuffix("\n")


def agent_file_text(agent: DomainAgent, playbook: str, header: str = "") -> str:
    """
    The `<name>.md` of a declaration: its data fields that differ from the defaults (name, label, description and
    owner_only always), the playbook as the body. parse_agent_file() of the result gives the same values back.
    """
    defaults = DomainAgent(name="x", label="x", description="x")
    lines = ["---"] + [f"# {line}".rstrip() for line in header.splitlines()]
    for key in ORDER:
        value = getattr(agent, key)
        if key not in REQUIRED + BOOLEANS and value == getattr(defaults, key):
            continue
        if key in STRING_LISTS:
            lines.append(f"{key}:")
            lines += [f"  - {_scalar(item, '  ')}" for item in value]
        else:
            lines.append(f"{key}: {_scalar(value, '', fold=key != 'main_keywords')}")
    lines.append("---")
    return "\n".join(lines) + "\n" + (playbook.strip() + "\n" if playbook.strip() else "")


def computed_text(agent: DomainAgent, names: tuple[str, ...] | list[str]) -> str:
    """The `computed:` mapping of a file: each of `names` (data fields, playbook) with its value in `agent`."""
    lines = ["computed:"]
    for key in names:
        value = agent.playbook if key == "playbook" else getattr(agent, key)
        if key == "playbook":
            lines.append("  playbook: |-")
            lines += [f"    {line}" if line else "" for line in str(value).strip().splitlines()]
        elif key in STRING_LISTS:
            lines.append(f"  {key}:")
            lines += [f"    - {_scalar(item, '    ')}" for item in value]
        else:
            lines.append(f"  {key}: {_scalar(value, '  ', fold=key != 'main_keywords')}")
    return "\n".join(lines)


def refresh_computed(module_name: str) -> Path:
    """
    Rewrites the `computed:` mapping of a built-in agent's file with the values its agent.py computes now (after a
    change to what agent.py computes from: its modules, the shared patterns, the core playbook). The file's other
    lines stay as they are; the mapping keeps its fields. Returns the file.

        python -c "from engine.domains.framework.agent_files import refresh_computed as r; \
                   r('engine.domains.everyday.health.agent')"
    """
    from engine.domains.framework.manifests import agent_file

    path = agent_file(module_name)
    if path is None:
        raise AgentSpecError(module_name, "", "no single <name>.md next to the module")
    text = _read(path)
    _, extra, _ = _declaration(text, path)
    if not extra.get("recorded"):
        raise AgentSpecError(path, "computed", "no `computed` mapping to refresh")
    agent = getattr(importlib.import_module(module_name), "AGENT")
    match = FRONTMATTER.match(text)
    front = match.group(1).splitlines()
    start = front.index("computed:")
    end = next((i for i in range(start + 1, len(front)) if front[i] and not front[i].startswith((" ", "#"))),
               len(front))
    new = front[:start] + computed_text(agent, extra["computed"]).splitlines() + front[end:]
    updated = text[:match.start(1)] + "\n".join(new) + text[match.end(1):]
    path.write_text(updated, encoding="utf-8")
    return path
