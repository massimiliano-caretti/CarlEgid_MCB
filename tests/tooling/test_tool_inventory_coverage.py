"""
scripts/dev/tool_inventory_coverage.py (TM-6): every runtime tool and built-in agent has exactly one inventory row
(docs/inventory/tools/*.md, docs/inventory/AGENT_DESCRIPTORS.md), every row names a runtime entry, and the census
reaches every Tool class of engine/. A new tool without its row fails here. The census tools the description lint
does not walk (it covers the registry and the domain agents' tools) are linted here.
"""

from scripts.dev import tool_inventory_coverage as coverage


def test_every_runtime_tool_and_agent_has_exactly_one_inventory_row():
    entries, problems = coverage.coverage()
    assert not problems, "inventory coverage (python scripts/dev/tool_inventory_coverage.py):\n" + "\n".join(problems)
    kinds = {entry.kind for entry in entries.values()}
    assert kinds == {"tool", "agent"}
    assert entries["ask_agent"].mcp_export and entries["read_file"].mcp_export
    assert entries["ask_agent_status"].mcp_export and entries["ask_agent_stop"].mcp_export
    assert not entries["code_mode"].mcp_export              # NEVER_EXPOSED: a turn's own tool


def test_the_check_sees_missing_duplicate_and_unknown_rows(tmp_path, monkeypatch):
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "a.md").write_text(
        "| Tool | Notes |\n|---|---|\n| `alpha` | x |\n| [beta](../x.py) | y |\n| ghost | stale |\n\n"
        "| tools | paths |\n|---|---|\n| alpha | not an inventory column |\n", encoding="utf-8")
    (tools / "b.md").write_text("| area | tool |\n|---|---|\n| x | beta |\n", encoding="utf-8")
    agents = tmp_path / "AGENTS.md"
    agents.write_text("| Agent | Kind |\n|---|---|\n| coder | specialist |\n", encoding="utf-8")
    monkeypatch.setattr(coverage, "TOOLS_INVENTORY", tools)
    monkeypatch.setattr(coverage, "AGENTS_INVENTORY", agents)
    monkeypatch.setattr(coverage, "ROOT", tmp_path)
    monkeypatch.setattr(coverage, "census", lambda: {
        "alpha": coverage.Entry("alpha", "tool", ["registry"]), "beta": coverage.Entry("beta", "tool", ["registry"]),
        "gamma": coverage.Entry("gamma", "tool", ["turn"]), "coder": coverage.Entry("coder", "agent", ["specialist"]),
        "chemistry": coverage.Entry("chemistry", "agent", ["domain agent"])})
    monkeypatch.setattr(coverage, "source_tool_classes", lambda: {"delta": ["engine/x.py:DeltaTool"]})
    entries, problems = coverage.coverage()
    assert entries["alpha"].rows == ["tools/a.md:3"]
    text = "\n".join(problems)
    assert "tool beta: 2 rows" in text
    assert "tool gamma (turn): no row" in text
    assert "agent chemistry (domain agent): no row" in text
    assert "inventory row 'ghost'" in text
    assert "Tool class delta" in text
    assert len(problems) == 5
    assert "| gamma | tool | turn | - | MISSING |" in coverage.markdown(entries, problems)


def test_census_tools_outside_the_description_lint_are_clean():
    from engine.agents.specialists.project_assistant import RememberForProjectTool
    from engine.domains.framework.registry import all_agents
    from engine.integrations.channels.common import ScheduleReminderTool
    from engine.integrations.mcp_agents import AskAgentStatusTool, AskAgentStopTool, AskAgentTool
    from engine.tools.code.helpers import RunHelperTool
    from engine.tools.orchestration.turn_control import ThinkTool
    from engine.tools.personal.chats import ListOpenChatsTool, SendToChatTool
    from engine.tools.personal.photo_memory import RecallWhereTool, RememberWhereTool
    from engine.tools.personal.skills import RunSkillTool
    from tests.unit.tools.framework.test_tool_descriptions import _catalogue_args, findings_of

    tools = [ListOpenChatsTool(), SendToChatTool(), RememberWhereTool(), RecallWhereTool(), RunSkillTool(["a_skill"]),
             ScheduleReminderTool(), RememberForProjectTool(), RunHelperTool(), ThinkTool(),
             AskAgentTool(list(all_agents())[:3], set()), AskAgentStatusTool(), AskAgentStopTool()]
    found = {tool.name: sorted(findings_of(tool.definition(), _catalogue_args(tool))) for tool in tools}
    assert {name: items for name, items in found.items() if items} == {}
