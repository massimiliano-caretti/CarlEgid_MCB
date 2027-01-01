"""
Portable agent definition: one Markdown file with a YAML frontmatter, the format shared by Claude Code
(.claude/agents/), goose (.goose/agents/) and the generic .agents/agents/ folder:

    ---
    name: test-writer
    description: writes focused unit tests for the changed code
    model: qwen3:8b                 # optional; used when installed and it fits this computer ("inherit", "sonnet"... are ignored)
    tools: Read, Grep, run_tests    # optional; a comma-separated string or a YAML list
    verification: thorough          # CarlEgid only, optional: off | light | standard | thorough
    effort: deep                    # optional: fast | normal | deep | heavy (absent = the turn's effort as today)
    think: true                     # optional: true | false (absent = as today: a delegated agent does not think)
    triggers: [unit test, pytest]   # CarlEgid only, optional: words / phrases that make delegate_task offer it
    disallowedTools: [run_shell]    # optional (Claude Code): tools or groups taken away (also "mcp__server__*")
    maxTurns: 12                    # optional (Claude Code): most steps of its runs (only lowers the budget)
    permissionMode: plan            # optional (Claude Code): plan = read-only tools only; the others never loosen
    mcpServers: [github]            # optional (Claude Code): configured connectors whose tools its runs get
    skills: [release-notes]         # optional (Claude Code): SKILL.md skills whose instructions it starts with
    files: ["*.py", .ipynb]         # CarlEgid only, optional: file types / patterns (attached or named) that offer it
    carlegid:                       # CarlEgid only, optional (written by the export of a custom assistant)
      emoji: "🧪"
      starters: ["Write tests for calc.py"]
      collection: ""
      options: {temperature: 0.3}
    ---
    You are a test engineer. ...    # the body: the agent's instructions (its persona / method)

The file is UNTRUSTED project data. What it can change is limited by construction:
  - tools: an allowlist that can only RESTRICT the tools of the turn (unknown names match nothing; the Claude Code
           names Read/Edit/Bash/... are mapped to CarlEgid's; an empty mapped list means no tools at all);
  - verification: can only RAISE the coding verification level of the turn, never lower it;
  - model: a preference, used only when that model is installed and fits this computer (else the chat's model);
  - effort / think: how hard the model works (thinking, depth), never what it may do: on a chat turn the effort
           replaces only the "auto" estimate (an explicit effort of the user wins) and think: true turns thinking on;
           on a delegated run they set the sub-agent's effort and think flag;
  - disallowedTools / permissionMode plan: only take tools away (a denylist, read-only tools only); the other
           permission modes (acceptEdits, bypassPermissions, dontAsk...) are recorded as ignored: no file loosens one;
  - maxTurns: can only lower the step budget of its runs (as a recipe's max_turns);
  - mcpServers: NAMES of connectors the owner configured (their tools join its runs, under every permission of
           theirs); a server defined inside the file (command / url) is ignored: a file never starts a program;
  - skills: names of SKILL.md skills (project, home, plugins) whose instructions are added to its own, fenced as
           untrusted data like every skill;
  - triggers / files: when the agent is offered to delegate_task with agent.custom_agents_delegate: on_demand
           (engine/domains/framework/on_demand.py); they never change what the agent may do;
  - the instructions enter the prompt in a labelled section that states they cannot change any rule.
Permission policies, confirmations, the sandbox and the network gate are never touched by an agent.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from typing import Any

import yaml

from engine.agents.review.levels import LEVELS, normalize_level
from engine.core import yaml_fast

FRONTMATTER = re.compile(r"\A﻿?---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)
NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
MAX_FILE_BYTES = 64 * 1024
MAX_INSTRUCTIONS_CHARS = 6000
MAX_DESCRIPTION_CHARS = 300
MAX_TOOLS = 40
MAX_STARTERS = 6
MAX_TRIGGERS = 40
MAX_TRIGGER_CHARS = 80
ALLOWED_OPTIONS = {"temperature", "top_p", "top_k", "repeat_penalty", "min_p", "seed", "num_predict"}
KNOWN_KEYS = {"name", "description", "model", "tools", "verification", "carlegid", "color", "effort", "think",
              "triggers", "files", "disallowedTools", "disallowed_tools", "maxTurns", "max_turns", "permissionMode",
              "permission_mode", "mcpServers", "mcp_servers", "skills"}
MAX_TURNS = 200
# Claude Code's permission modes: "plan" restricts (read-only tools), "default" changes nothing; the others would
# loosen a permission and are never applied
RESTRICTING_MODES = {"plan"}
NEUTRAL_MODES = {"", "default"}
# Efforts an agent file may ask for (engine/agents/strategy/difficulty.py EXPLICIT_EFFORTS)
AGENT_EFFORTS = ("fast", "normal", "deep", "heavy")
# Models that mean "the chat's model" in other tools' agent files
INHERIT_MODELS = {"", "inherit", "default"}

# Claude Code tool names -> CarlEgid tools (lower-case keys); a name that is not here is kept as it is (a CarlEgid
# tool or group name) and simply matches nothing when it does not exist
FOREIGN_TOOL_NAMES: dict[str, tuple[str, ...]] = {
    "read": ("read_file",),
    "write": ("write_file",),
    "edit": ("edit_file",),
    "multiedit": ("multi_edit",),
    "bash": ("run_shell",),
    "grep": ("search_code",),
    "glob": ("find_files",),
    "ls": ("list_directory",),
    "webfetch": ("fetch_webpage",),
    "websearch": ("web_search",),
    "todowrite": ("update_todos",),
    "task": ("delegate_task",),
    "notebookedit": (),
    "notebookread": (),
}

SOURCE_ASSISTANT, SOURCE_PROJECT, SOURCE_HOME, SOURCE_RECIPE = "assistant", "project", "home", "recipe"
SOURCE_PLUGIN = "plugin"                         # an enabled plugin's agents/ (engine/storage/plugins/)
SOURCE_ROLE = "role"                             # a callable role built into CarlEgid (engine/agents/roles/builtin/)


class AgentFileError(ValueError):
    """The agent file cannot be read (no frontmatter, invalid YAML, no usable name, too big)."""


@dataclass
class AgentDefinition:
    name: str                                   # lower-case id: "@name", delegate_task(agent=name)
    description: str = ""
    instructions: str = ""
    model: str = ""                             # "" = the chat's model
    tools: tuple[str, ...] | None = None        # None = no restriction; () = no tools at all
    verification: str = ""                      # "" = unchanged; a level can only raise the turn's level
    source: str = SOURCE_ASSISTANT              # assistant | project | home | recipe | plugin | role
    path: str = ""                              # agent file it was read from ("" for assistants)
    label: str = ""                             # display name (assistants: their label)
    emoji: str = ""
    starters: tuple[str, ...] = ()
    collection: str = ""                        # document collection searched on its turns (if the user can use it)
    options: dict[str, Any] = field(default_factory=dict)   # sampling (ALLOWED_OPTIONS only)
    max_steps: int | None = None                # recipes: settings.max_turns (can only lower the step budget)
    effort: str = ""                            # "" = unchanged; fast | normal | deep | heavy
    think: bool | None = None                   # None = unchanged; True / False = the think flag of its runs
    triggers: tuple[str, ...] = ()              # words / phrases that offer it to delegate_task (on_demand mode)
    files: tuple[str, ...] = ()                 # file types / patterns that offer it to delegate_task (on_demand mode)
    disallowed: tuple[str, ...] = ()            # tools / groups / fnmatch patterns taken away (disallowedTools)
    read_only: bool = False                     # permissionMode: plan -> only the tools that change nothing
    mcp_servers: tuple[str, ...] = ()           # configured connectors whose tools its runs get (mcpServers)
    skills: tuple[str, ...] = ()                # SKILL.md skills preloaded into its instructions (skills)
    ignored: tuple[str, ...] = ()               # what was not used: unknown keys, unknown tools, unusable values

    @property
    def trusted(self) -> bool:
        """Assistants (the owner's) and roles (CarlEgid's own code) are trusted; agent files and recipes are data."""
        return self.source in (SOURCE_ASSISTANT, SOURCE_ROLE)

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "label": self.label or self.name, "description": self.description,
                "instructions": self.instructions, "model": self.model,
                "tools": list(self.tools) if self.tools is not None else None, "verification": self.verification,
                "source": self.source, "path": self.path, "emoji": self.emoji, "starters": list(self.starters),
                "collection": self.collection, "options": dict(self.options), "effort": self.effort, "think": self.think,
                "triggers": list(self.triggers), "files": list(self.files), "disallowed": list(self.disallowed),
                "read_only": self.read_only, "mcp_servers": list(self.mcp_servers), "skills": list(self.skills),
                "max_steps": self.max_steps, "ignored": list(self.ignored)}


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9_-]+", "-", str(text or "").strip().lower()).strip("-_")[:40]


def _text_list(value) -> list[str]:
    """A YAML list or a comma-separated string, as clean strings."""
    if value is None:
        return []
    items = value if isinstance(value, (list, tuple)) else str(value).split(",")
    return [str(item).strip() for item in items if str(item).strip()]


def map_tool_names(names: list[str]) -> tuple[tuple[str, ...], list[str]]:
    """CarlEgid tool/group names for the names of an agent file, and the foreign names with no equivalent."""
    mapped: list[str] = []
    dropped: list[str] = []
    for name in names:
        bare = name.split("(", 1)[0].strip()                 # Claude Code "Bash(git:*)": the tool, not the pattern
        foreign = FOREIGN_TOOL_NAMES.get(bare.lower())
        if foreign is not None:
            mapped += list(foreign)
            if not foreign:
                dropped.append(bare)
        elif re.fullmatch(r"[a-z][a-z0-9_]{0,63}", bare):
            mapped.append(bare)
        else:
            dropped.append(bare)
    unique = tuple(dict.fromkeys(mapped))[:MAX_TOOLS]
    return unique, dropped


def clean_effort(value) -> str | None:
    """The effort of an agent definition ("" when absent), None when the value is not one of AGENT_EFFORTS."""
    if value is None or str(value).strip() == "":
        return ""
    from engine.agents.strategy.effort_names import normalize_effort

    text = normalize_effort(value)                  # Claude's names (low / medium / high / xhigh / max) too
    return text if text in AGENT_EFFORTS else None


def clean_think(value) -> bool | None:
    """True / False for a YAML boolean (or the words true / false / on / off), None otherwise."""
    if isinstance(value, bool):
        return value
    text = str(value or "").strip().lower()
    return True if text in ("true", "yes", "on") else False if text in ("false", "no", "off") else None


def clean_words(value) -> tuple[str, ...]:
    """The triggers / files of an agent file: short, distinct, non-empty strings (at most MAX_TRIGGERS)."""
    words = [word[:MAX_TRIGGER_CHARS] for word in _text_list(value)]
    return tuple(dict.fromkeys(words))[:MAX_TRIGGERS]


def clean_options(options) -> dict[str, Any]:
    if not isinstance(options, dict):
        return {}
    return {k: v for k, v in options.items() if k in ALLOWED_OPTIONS and isinstance(v, (int, float)) and not isinstance(v, bool)}


def split_frontmatter(text: str) -> tuple[dict, str]:
    """(frontmatter as a dict, body) of a Markdown file; AgentFileError when the frontmatter is missing or invalid."""
    match = FRONTMATTER.match(text or "")
    if not match:
        raise AgentFileError("no YAML frontmatter (the file must start with ---)")
    try:
        data = yaml_fast.safe_load(match.group(1)) or {}
    except yaml.YAMLError as exc:
        raise AgentFileError(f"invalid YAML frontmatter: {str(exc).splitlines()[0]}") from exc
    if not isinstance(data, dict):
        raise AgentFileError("the frontmatter is not a mapping")
    return data, text[match.end():]


def parse_agent_file(text: str, *, source: str = SOURCE_PROJECT, path: str = "", fallback_name: str = "") -> AgentDefinition:
    """The definition in an agent file. The name comes from the frontmatter, else from the file name."""
    if len(text.encode("utf-8", errors="replace")) > MAX_FILE_BYTES:
        raise AgentFileError(f"file larger than {MAX_FILE_BYTES // 1024} KB")
    data, body = split_frontmatter(text)
    ignored = [f"key '{key}'" for key in data if key not in KNOWN_KEYS]
    name = slug(data.get("name") or fallback_name)
    if not NAME_PATTERN.match(name or ""):
        raise AgentFileError("no usable name (letters, digits, - and _ only)")
    tools = None
    if "tools" in data and data.get("tools") is not None:
        tools, dropped = map_tool_names(_text_list(data.get("tools")))
        ignored += [f"tool '{tool}'" for tool in dropped]
    model = str(data.get("model") or "").strip()
    if model.lower() in INHERIT_MODELS:
        model = ""
    verification = ""
    if data.get("verification") is not None:
        verification = normalize_level(data.get("verification")) or ""
        if not verification:
            ignored.append(f"verification '{data.get('verification')}' (use one of {', '.join(LEVELS)})")
    effort = clean_effort(data.get("effort"))
    if effort is None:
        ignored.append(f"effort '{data.get('effort')}' (use one of {', '.join(AGENT_EFFORTS)})")
        effort = ""
    think = None
    if data.get("think") is not None:
        think = clean_think(data.get("think"))
        if think is None:
            ignored.append(f"think '{data.get('think')}' (use true or false)")
    claude = claude_code_keys(data)
    ignored += claude.pop("ignored")
    extras = data.get("carlegid") if isinstance(data.get("carlegid"), dict) else {}
    triggers, files = clean_words(data.get("triggers")), clean_words(data.get("files"))
    instructions = body.strip()
    if len(instructions) > MAX_INSTRUCTIONS_CHARS:
        instructions = instructions[:MAX_INSTRUCTIONS_CHARS].rstrip() + "\n[... instructions cut]"
        ignored.append(f"instructions beyond {MAX_INSTRUCTIONS_CHARS} characters")
    return AgentDefinition(
        name=name, description=str(data.get("description") or "").strip()[:MAX_DESCRIPTION_CHARS],
        instructions=instructions, model=model[:120], tools=tools, verification=verification, source=source, path=path,
        label=str(extras.get("label") or data.get("name") or name)[:80], emoji=str(extras.get("emoji") or "")[:8],
        starters=tuple(_text_list(extras.get("starters") if isinstance(extras.get("starters"), list) else [])[:MAX_STARTERS]),
        collection=str(extras.get("collection") or "")[:80], options=clean_options(extras.get("options")),
        effort=effort, think=think, triggers=triggers, files=files, ignored=tuple(ignored), **claude,
    )


def _either(data: dict, *keys: str):
    return next((data[key] for key in keys if data.get(key) is not None), None)


def claude_code_keys(data: dict) -> dict[str, Any]:
    """
    The Claude Code subagent keys of a frontmatter (camelCase or snake_case), each restrict-only (module docstring):
    {disallowed, read_only, max_steps, mcp_servers, skills, ignored: [what was not used]}.
    """
    ignored: list[str] = []
    disallowed: tuple[str, ...] = ()
    raw = _either(data, "disallowedTools", "disallowed_tools")
    if raw is not None:
        names = _text_list(raw)
        patterns = [name for name in names if "*" in name and re.fullmatch(r"[a-z0-9_*]{1,80}", name)]
        mapped, dropped = map_tool_names([name for name in names if name not in patterns])
        disallowed = tuple(dict.fromkeys([*mapped, *patterns]))[:MAX_TOOLS]
        ignored += [f"disallowed tool '{tool}'" for tool in dropped]
    max_steps = None
    raw = _either(data, "maxTurns", "max_turns")
    if raw is not None:
        if isinstance(raw, int) and not isinstance(raw, bool) and raw > 0:
            max_steps = min(raw, MAX_TURNS)
        else:
            ignored.append(f"maxTurns '{raw}' (a positive whole number)")
    read_only = False
    raw = _either(data, "permissionMode", "permission_mode")
    if raw is not None:
        mode = str(raw).strip()
        if mode in RESTRICTING_MODES:
            read_only = True
        elif mode not in NEUTRAL_MODES:
            ignored.append(f"permissionMode '{mode}' (an agent file never loosens CarlEgid's permissions; plan applies)")
    servers: list[str] = []
    raw = _either(data, "mcpServers", "mcp_servers")
    if raw is not None:
        entries = list(raw.items()) if isinstance(raw, dict) else [(item, None) for item in (
            raw if isinstance(raw, list) else _text_list(raw))]
        for entry, config in entries:
            if isinstance(entry, dict):                       # [{name: {command...}}]: a definition, not a name
                ignored += [f"mcpServers '{name}' defined in the file (add it in Settings > Connectors)" for name in entry]
                continue
            name = str(entry).strip()
            if isinstance(config, dict) and config:
                ignored.append(f"mcpServers '{name}' defined in the file (add it in Settings > Connectors)")
            elif re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", name):
                servers.append(name)
            else:
                ignored.append(f"mcpServers '{name}'")
    skills = tuple(dict.fromkeys(word for word in clean_words(data.get("skills"))
                                 if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}", word)))
    return {"disallowed": disallowed, "read_only": read_only, "max_steps": max_steps,
            "mcp_servers": tuple(dict.fromkeys(servers))[:MAX_TOOLS], "skills": skills[:MAX_TOOLS], "ignored": ignored}


def render_agent_file(definition: AgentDefinition) -> str:
    """The agent file of a definition (export): readable by Claude Code / goose, CarlEgid extras under `carlegid:`."""
    data: dict[str, Any] = {"name": definition.name, "description": definition.description}
    if definition.model:
        data["model"] = definition.model
    if definition.tools is not None:
        data["tools"] = list(definition.tools)
    if definition.verification:
        data["verification"] = definition.verification
    if definition.effort:
        data["effort"] = definition.effort
    if definition.think is not None:
        data["think"] = definition.think
    if definition.triggers:
        data["triggers"] = list(definition.triggers)
    if definition.files:
        data["files"] = list(definition.files)
    if definition.disallowed:
        data["disallowedTools"] = list(definition.disallowed)
    if definition.max_steps and definition.source != SOURCE_RECIPE:
        data["maxTurns"] = definition.max_steps
    if definition.read_only:
        data["permissionMode"] = "plan"
    if definition.mcp_servers:
        data["mcpServers"] = list(definition.mcp_servers)
    if definition.skills:
        data["skills"] = list(definition.skills)
    extras = {key: value for key, value in (
        ("label", definition.label if definition.label and definition.label != definition.name else ""),
        ("emoji", definition.emoji), ("starters", list(definition.starters)), ("collection", definition.collection),
        ("options", dict(definition.options))) if value}
    if extras:
        data["carlegid"] = extras
    header = yaml.safe_dump(data, sort_keys=False, allow_unicode=True).strip()
    return f"---\n{header}\n---\n\n{definition.instructions.strip()}\n"


def with_overrides(definition: AgentDefinition, **changes) -> AgentDefinition:
    return replace(definition, **changes)
