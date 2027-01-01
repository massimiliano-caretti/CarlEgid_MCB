"""
Coverage of the tool and agent inventories (TODO TM-6): the runtime descriptor census compared with
docs/inventory/tools/*.md and docs/inventory/AGENT_DESCRIPTORS.md.

The census is every descriptor CarlEgid can show a model or an MCP client:

  registry        default_tools() (engine/tools/framework/registry.py; the artifact tools artifact_publish /
                  artifact_read / artifact_list of engine/tools/artifacts among them, keyword-only)
  setting         tools registered into the registry only when a setting is on (list_open_chats / send_to_chat:
                  engine/tools/personal/chats.py; remember_where / recall_where: memory.photo_memories;
                  investigation: agent.investigation; wiki_read / wiki_search / wiki_add / wiki_check:
                  llm_wiki.enabled;
                  delegate_to_harness: coding_harnesses.enabled; mod_create: interface.mods; create_3d_scene:
                  scene3d.enabled; find_3d_asset / fetch_3d_asset: scene3d.enabled and assets3d.enabled;
                  game_playtest: games.godot_bridge)
  domain:<agent>  a domain agent's main-loop and own tools (DomainAgent.main_tools / agent_tools)
  turn            tools installed for one turn (engine/agents/loop/turn_tools.py: run_helper, code_mode, think,
                  run_skill)
  channel         the remote channels' own tool (schedule_reminder, engine/integrations/channels/common.py)
  assistant       the project assistant's tool (remember_for_project, engine/agents/specialists/project_assistant.py)
  mcp             tools only `carlegid mcp-serve` offers (ask_agent and its ask_agent_status / ask_agent_stop,
                  engine/integrations/mcp_agents.py; the CodiCEBook tools, engine/integrations/mcp_notebooks.py)
  specialist / domain agent   the agent descriptors (engine/domains/framework/descriptor.py)
  role            the callable roles (engine/agents/roles/builtin/*.md: planner, tester, reviewer...)

The MCP bridge's tools (`mcp__<server>__<tool>`) are the user's servers' descriptors, read at run time: not part of
any inventory. "MCP export" marks the tools `carlegid mcp-serve` can offer when the owner names them
(engine/integrations/mcp_server.exposed_tools: never NEVER_EXPOSED, never a bridge tool).

Rules: every census tool has exactly one row in a `Tool` column of a table in docs/inventory/tools/*.md, every agent
exactly one row in AGENT_DESCRIPTORS.md, and every inventory row names a census entry. A source scan (every class in
engine/ deriving from a *Tool base with a literal `name`) checks the census itself: a Tool class it does not reach
is a census gap. tests/tooling/test_tool_inventory_coverage.py runs the same checks.

    python scripts/dev/tool_inventory_coverage.py            # the table (Markdown) and the problems
    python scripts/dev/tool_inventory_coverage.py --check    # exit 1 on any problem, problems only

Read only: nothing is started, no model is called.
"""

from __future__ import annotations

import argparse
import ast
import importlib
import logging
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
TOOLS_INVENTORY = ROOT / "docs" / "inventory" / "tools"
AGENTS_INVENTORY = ROOT / "docs" / "inventory" / "AGENT_DESCRIPTORS.md"
_LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")


@dataclass
class Entry:
    name: str
    kind: str                     # "tool" / "agent"
    sources: list[str] = field(default_factory=list)
    mcp_export: bool = False
    rows: list[str] = field(default_factory=list)     # "file:line" of each inventory row naming it


def _setting_tools() -> list:
    from engine.tools.personal.chats import ListOpenChatsTool, SendToChatTool
    from engine.tools.personal.investigation import InvestigationTool
    from engine.tools.media.assets3d import FetchAssetTool, FindAssetTool
    from engine.tools.media.scene3d import Create3DSceneTool
    from engine.tools.personal.mod_create import ModCreateTool
    from engine.tools.personal.photo_memory import RecallWhereTool, RememberWhereTool
    from engine.assistant.llm_wiki.tools.wiki_add import WikiAddTool
    from engine.assistant.llm_wiki.tools.wiki_check import WikiCheckTool
    from engine.assistant.llm_wiki.tools.wiki_read import WikiReadTool
    from engine.assistant.llm_wiki.tools.wiki_search import WikiSearchTool
    from engine.tools.code.game_playtest import GamePlaytestTool
    from engine.tools.code.harness_delegation import DelegateToHarnessTool
    from engine.tools.orchestration.external_chats import ExternalChatSendTool, ExternalChatsTool

    return [ListOpenChatsTool, SendToChatTool, RememberWhereTool, RecallWhereTool, InvestigationTool,
            WikiReadTool, WikiSearchTool, WikiAddTool, WikiCheckTool, DelegateToHarnessTool,
            ExternalChatsTool, ExternalChatSendTool, ModCreateTool, Create3DSceneTool,
            FindAssetTool, FetchAssetTool, GamePlaytestTool]


def _turn_tools() -> list:
    from engine.tools.code.code_mode import CodeModeTool
    from engine.tools.code.helpers import RunHelperTool
    from engine.tools.orchestration.turn_control import ThinkTool
    from engine.tools.personal.skills import RunSkillTool

    return [RunHelperTool, CodeModeTool, ThinkTool, RunSkillTool]


def census() -> dict[str, Entry]:
    """name -> Entry for every runtime tool and built-in agent (module docstring)."""
    from engine.agents.roles import registry as roles
    from engine.agents.specialists.project_assistant import RememberForProjectTool
    from engine.agents.specialists.specialists import SPECIALISTS
    from engine.domains.framework.registry import OPTIONAL_MODULES, all_agents
    from engine.integrations.channels.common import ScheduleReminderTool
    from engine.integrations.mcp_agents import COMPANIONS as ASK_AGENT_COMPANIONS, TOOL_NAME as ASK_AGENT
    from engine.integrations.mcp_server import NEVER_EXPOSED
    from engine.integrations.mcp_notebooks import CHANGE_TOOLS as NOTEBOOK_CHANGE, READ_TOOLS as NOTEBOOK_READ
    from engine.tools.framework.registry import default_tools

    entries: dict[str, Entry] = {}

    def add(name: str, source: str, kind: str = "tool", mcp: bool = False) -> None:
        entry = entries.setdefault(name, Entry(name, kind))
        if source not in entry.sources:
            entry.sources.append(source)
        entry.mcp_export = entry.mcp_export or mcp

    for tool in default_tools():
        add(tool.name, "registry", mcp=tool.name not in NEVER_EXPOSED)
    for cls in _setting_tools():
        add(cls.name, "setting", mcp=cls.name not in NEVER_EXPOSED)
    for agent in all_agents():
        for factory in (*agent.main_tools, *agent.agent_tools):
            add(factory().name, f"domain:{agent.name}")
    for module_name in OPTIONAL_MODULES:                 # opt-in agents: their tools exist once the setting is on
        agent = getattr(importlib.import_module(module_name), "AGENT")
        for factory in (*agent.main_tools, *agent.agent_tools):
            add(factory().name, f"opt-in domain:{agent.name}")
    for cls in _turn_tools():
        add(cls.name, "turn")
    add(ScheduleReminderTool.name, "channel")
    add(RememberForProjectTool.name, "assistant")
    add(ASK_AGENT, "mcp", mcp=True)
    for companion in ASK_AGENT_COMPANIONS:
        add(companion, "mcp", mcp=True)
    for name in (*NOTEBOOK_READ, *NOTEBOOK_CHANGE):        # CodiCEBooks over MCP (integrations.mcp_serve.codicebook)
        add(name, "mcp", mcp=True)
    for name in SPECIALISTS:
        add(name, "specialist", kind="agent")
    for agent in all_agents():
        add(agent.name, "domain agent", kind="agent")
    for name in roles.names():
        add(name, "role", kind="agent")
    return entries


def source_tool_classes() -> dict[str, list[str]]:
    """Tool name -> the classes in engine/ that declare it (a *Tool base and a literal `name = "..."`)."""
    found: dict[str, list[str]] = {}
    for path in sorted((ROOT / "engine").rglob("*.py")):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef) or not any("Tool" in ast.unparse(base) for base in node.bases):
                continue
            for statement in node.body:
                if isinstance(statement, ast.Assign) and isinstance(statement.value, ast.Constant) \
                        and isinstance(statement.value.value, str) \
                        and any(isinstance(target, ast.Name) and target.id == "name" for target in statement.targets):
                    found.setdefault(statement.value.value, []).append(
                        f"{path.relative_to(ROOT)}:{node.name}")
    return found


def _cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _clean(cell: str) -> str:
    return _LINK.sub(r"\1", cell).replace("`", "").replace("*", "").strip()


def table_rows(path: Path, column: str) -> list[tuple[str, int]]:
    """(value, line) of the `column` cell of every row of every Markdown table whose header names that column."""
    rows: list[tuple[str, int]] = []
    index = None
    lines = path.read_text(encoding="utf-8").splitlines()
    for number, line in enumerate(lines, 1):
        if not line.lstrip().startswith("|"):
            index = None
            continue
        cells = _cells(line)
        if index is None:
            lowered = [cell.lower() for cell in cells]
            index = lowered.index(column) if column in lowered else -1
            continue
        if index < 0 or set("".join(cells)) <= set("-: "):
            continue
        if index < len(cells) and _clean(cells[index]):
            rows.append((_clean(cells[index]), number))
    return rows


def inventory_rows() -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """(tool rows, agent rows): name -> ["file:line", ...]."""
    tools: dict[str, list[str]] = {}
    for path in sorted(TOOLS_INVENTORY.glob("*.md")):
        for value, line in table_rows(path, "tool"):
            tools.setdefault(value, []).append(f"{path.relative_to(ROOT)}:{line}")
    agents: dict[str, list[str]] = {}
    for value, line in table_rows(AGENTS_INVENTORY, "agent"):
        agents.setdefault(value, []).append(f"{AGENTS_INVENTORY.relative_to(ROOT)}:{line}")
    return tools, agents


def coverage() -> tuple[dict[str, Entry], list[str]]:
    """The census with its inventory rows, and the problems (empty = covered)."""
    entries = census()
    tool_rows, agent_rows = inventory_rows()
    problems: list[str] = []
    for entry in entries.values():
        entry.rows = list((tool_rows if entry.kind == "tool" else agent_rows).get(entry.name, []))
        where = "docs/inventory/tools/*.md" if entry.kind == "tool" else "docs/inventory/AGENT_DESCRIPTORS.md"
        if not entry.rows:
            problems.append(f"{entry.kind} {entry.name} ({', '.join(entry.sources)}): no row in {where}")
        elif len(entry.rows) > 1:
            problems.append(f"{entry.kind} {entry.name}: {len(entry.rows)} rows ({', '.join(entry.rows)}), one expected")
    for kind, rows in (("tool", tool_rows), ("agent", agent_rows)):
        for name, places in sorted(rows.items()):
            if name not in entries or entries[name].kind != kind:
                problems.append(f"inventory row {name!r} ({', '.join(places)}) names no runtime {kind}")
    for name, classes in sorted(source_tool_classes().items()):
        if name not in entries:
            problems.append(f"Tool class {name} ({', '.join(classes)}) is not in the census: add its source above")
    return entries, problems


def markdown(entries: dict[str, Entry], problems: list[str]) -> str:
    tools = [entry for entry in entries.values() if entry.kind == "tool"]
    agents = [entry for entry in entries.values() if entry.kind == "agent"]
    per_file: dict[str, int] = {}
    for entry in entries.values():
        for row in entry.rows:
            per_file[row.rsplit(":", 1)[0]] = per_file.get(row.rsplit(":", 1)[0], 0) + 1
    out = ["# Inventory coverage", "",
           f"Census: {len(tools)} tools ({sum(e.mcp_export for e in tools)} exportable by mcp-serve), "
           f"{len(agents)} agents. Problems: {len(problems)}.", "",
           "| Inventory file | Rows matched |", "|---|---|"]
    out += [f"| {name} | {count} |" for name, count in sorted(per_file.items())]
    out += ["", "| Name | Kind | Sources | MCP export | Inventory row |", "|---|---|---|---|---|"]
    for entry in sorted(entries.values(), key=lambda item: (item.kind, item.name)):
        out.append(f"| {entry.name} | {entry.kind} | {', '.join(entry.sources)} | "
                   f"{'yes' if entry.mcp_export else '-'} | {', '.join(entry.rows) or 'MISSING'} |")
    if problems:
        out += ["", "## Problems", ""] + [f"- {problem}" for problem in problems]
    return "\n".join(out) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="print only the problems; exit 1 when there are any")
    options = parser.parse_args()
    logging.disable(logging.WARNING)                 # import-time warnings of optional programs are not the point
    entries, problems = coverage()
    if options.check:
        print("\n".join(problems) or f"covered: {len(entries)} census entries, one inventory row each")
    else:
        print(markdown(entries, problems), end="")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
