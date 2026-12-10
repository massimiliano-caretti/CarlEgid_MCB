"""
The callable roles of CarlEgid (PC-7.3): job names, never characters. One Markdown file each, builtin/<name>.md:

    ---
    name: planner                      the role's name (= the file name): "@planner", delegate_task, the coordinator
    description: <one sentence>        its summary in list_agents, the "@" menu and the descriptor inventory
    tools: [read_file, ...]            its allowlist (only restricts the tools of the turn or of the delegated run)
    permissionMode: plan               optional: read-only tools only (the planner, the reviewer)
    role:                              CarlEgid only: the rest of its descriptor and what its code checks
      boundary / inputs / produces / limits   the descriptor parts (engine/domains/framework/descriptor.py)
      artefact: plan                   the kind of the JSON artefact its result must hold (contract.py)
      binds_snapshot: true             its verdict is bound to the snapshot it checked (tester, reviewer)
    ---
    <role prompt>                      how it works; the hand-off contract (contract.py) is added after it

The keys besides `role` are the custom agent file keys (engine/agents/custom/definition.py), so a role IS an agent
definition (source "role"): the same turn and delegation machinery runs it. A role file is CarlEgid's own code: an
unknown key or a missing part raises AgentSpecError at the first use. The roles are read once, lazily (no cost at
start-up), and offered only by name: they never enter the delegation list of a turn's prompt (byte-identical
prompts), so a turn only meets one when the user, list_agents or the coordinator names it.
"""

from __future__ import annotations

import functools
from dataclasses import dataclass, replace
from pathlib import Path

from engine.agents.custom.definition import KNOWN_KEYS, SOURCE_ROLE, AgentDefinition, parse_agent_file
from engine.domains.framework.agent_files import AgentSpecError, read_frontmatter

FOLDER = Path(__file__).with_name("builtin")
# The order of list_agents, the "@" menu and the inventory: plan, reproduce, integrate, test, review, check, release
ORDER = ("planner", "bug-reproducer", "patch-integrator", "tester", "reviewer", "frontend-qa", "performance-analyst",
         "release-reviewer")
ROLE_KEYS = ("boundary", "inputs", "produces", "limits", "artefact", "binds_snapshot", "label")
PARTS = ("boundary", "inputs", "produces", "limits")


@dataclass(frozen=True)
class Role:
    name: str
    label: str
    definition: AgentDefinition          # what the turn / delegation machinery runs (instructions = prompt + contract)
    summary: str
    boundary: str
    inputs: str
    produces: str
    limits: str
    artefact: str                        # the kind of its JSON artefact (contract.SCHEMAS)
    binds_snapshot: bool = False
    path: str = ""

    @property
    def read_only(self) -> bool:
        return self.definition.read_only

    def menu_entry(self) -> dict:
        return {"name": self.name, "label": self.label, "description": self.summary}


def load_role(path: Path | str) -> Role:
    """The Role of a builtin/<name>.md; AgentSpecError when it is missing, malformed or incomplete."""
    from engine.agents.roles.contract import SCHEMAS, contract_text

    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise AgentSpecError(path, "", f"not readable: {exc}") from exc
    data, body = read_frontmatter(text, path)
    for key in data:
        if key not in KNOWN_KEYS | {"role"}:
            raise AgentSpecError(path, str(key), "unknown key")
    extra = data.get("role")
    if not isinstance(extra, dict):
        raise AgentSpecError(path, "role", "missing (a mapping with the descriptor parts and the artefact)")
    for key, value in extra.items():
        if key not in ROLE_KEYS:
            raise AgentSpecError(path, f"role.{key}", f"unknown key (known: {', '.join(ROLE_KEYS)})")
        if not isinstance(value, bool if key == "binds_snapshot" else str):
            raise AgentSpecError(path, f"role.{key}", "must be " + ("true or false" if key == "binds_snapshot"
                                                                       else "a string"))
    for key in PARTS:
        if not str(extra.get(key) or "").strip():
            raise AgentSpecError(path, f"role.{key}", "missing")
    artefact = str(extra.get("artefact") or "")
    if artefact not in SCHEMAS:
        raise AgentSpecError(path, "role.artefact", f"{artefact!r} is not one of {', '.join(SCHEMAS)}")
    definition = parse_agent_file(text, source=SOURCE_ROLE, path=str(path), fallback_name=path.stem)
    ignored = [item for item in definition.ignored if item != "key 'role'"]
    if ignored:
        raise AgentSpecError(path, "", "not used: " + ", ".join(ignored))
    if definition.name != path.stem:
        raise AgentSpecError(path, "name", f"{definition.name!r} differs from the file name {path.stem!r}")
    if definition.tools is None or not definition.tools:
        raise AgentSpecError(path, "tools", "a role lists its tools")
    if not body.strip():
        raise AgentSpecError(path, "", "no role prompt (the body is empty)")
    label = str(extra.get("label") or definition.name.replace("-", " ").capitalize())
    summary = " ".join(definition.description.split())
    instructions = body.strip() + "\n\n" + contract_text(artefact, bool(extra.get("binds_snapshot")))
    definition = replace(definition, label=label, instructions=instructions, ignored=())
    return Role(definition.name, label, definition, summary,
                *(" ".join(str(extra[key]).split()) for key in PARTS), artefact=artefact,
                binds_snapshot=bool(extra.get("binds_snapshot")), path=str(path))


@functools.cache
def all_roles(folder: Path = FOLDER) -> dict[str, Role]:
    """{name: Role} in ORDER; AgentSpecError for a missing file or one not in ORDER."""
    extra = sorted(path.stem for path in folder.glob("*.md") if path.stem not in ORDER)
    if extra:
        raise AgentSpecError(folder, "", f"role files not listed in roles.registry.ORDER: {', '.join(extra)}")
    return {name: load_role(folder / f"{name}.md") for name in ORDER}


def get(name: str) -> Role | None:
    return all_roles().get(str(name or "").strip().lower().lstrip("@"))


def definitions() -> list[AgentDefinition]:
    """The roles as agent definitions (the library's last source, engine/agents/custom/library.py)."""
    return [role.definition for role in all_roles().values()]


def names() -> tuple[str, ...]:
    return ORDER


def menu_entries(taken: set[str] | frozenset[str] = frozenset()) -> list[dict]:
    """The roles of the "@" menu (GET /api/agents `roles`); a name the user's own agent takes is left out."""
    return [role.menu_entry() for role in all_roles().values() if role.name not in taken]
