"""
Schemas of the orchestration tools (arena, explore, show_to_user, view_webpage, team_task, project_knowledge,
ask_user, load_instructions, think) under strict argument validation:

  - calls real models made still pass;
  - the operation catalogues (arena, project_knowledge) refuse a call missing that operation's arguments, and a call
    without `action` (the tool's default) passes;
  - ask_user with the previews variant on still accepts the previews;
  - every tool, think included (installed per turn, not in the registry), has no description-lint finding.
"""

from __future__ import annotations

from types import SimpleNamespace

from engine.tools.framework.arguments import tool_argument_check
from engine.tools.orchestration.arena import ArenaTool
from engine.tools.orchestration.explore import ExploreTool
from engine.tools.orchestration.presentation import ShowToUserTool, ViewWebpageTool
from engine.tools.orchestration.team import ProjectKnowledgeTool, TeamTaskTool
from engine.tools.orchestration.turn_control import AskUserTool, LoadInstructionsTool, ThinkTool, with_previews
from tests.unit.tools.framework.test_tool_descriptions import _catalogue_args, findings_of

TOOLS = (ArenaTool(), ExploreTool(), ShowToUserTool(), ViewWebpageTool(), TeamTaskTool(), ProjectKnowledgeTool(),
         AskUserTool(), LoadInstructionsTool(), ThinkTool())


def violations(tool, arguments: dict) -> list[str]:
    return tool_argument_check(tool, arguments, True).violations


def test_recorded_real_calls_still_pass():
    calls = [
        (ExploreTool(), {"question": "How is monthly recurrence implemented?", "scope": "planner/recurrence.py"}),
        (ExploreTool(), {"question": "How does training work?", "scope": "TROPHY_2026", "thoroughness": "medium"}),
        (ShowToUserTool(), {"kind": "webpage", "title": "Weather", "url": "https://www.cl.cam.ac.uk/weather/"}),
        (ShowToUserTool(), {"kind": "file", "path": "/tmp/outputs/chart.png", "title": "Chart"}),
        (ViewWebpageTool(), {"question": "What is the price?", "url": "https://example.com/product"}),
        (AskUserTool(), {"question": "Which file did you read?", "options": ["README.md", "app.py"]}),
        (AskUserTool(), {"question": "Which method?", "options": ["A", "B", "C", "D", "E", "F"]}),
        (LoadInstructionsTool(), {"name": "illustrated-books"}),
    ]
    for tool, arguments in calls:
        assert violations(tool, arguments) == [], (tool.name, arguments)


def test_cards_and_team_parts_shapes():
    cards = {"kind": "cards", "items": [{"title": "Flat", "url": "https://x.example", "price": 120},
                                        {"title": "House", "price": "300k EUR", "source": "site"}]}
    assert violations(ShowToUserTool(), cards) == []
    parts = {"goal": "Split the service", "parts": [{"name": "api", "files": ["src/api/"]}, {"files": "web/"}]}
    assert violations(TeamTaskTool(), parts) == []
    assert violations(TeamTaskTool(), {"goal": "x", "parts": [{"name": "api"}]})      # run() refuses it too


def test_arena_catalogue():
    arena = ArenaTool()
    assert violations(arena, {"task": "Fix the parser"}) == []                       # action defaults to run
    assert violations(arena, {"action": "run", "task": "Fix the parser", "attempts": "3"}) == []
    assert violations(arena, {"action": "run"})
    assert violations(arena, {"action": "apply", "arena_id": "abc"})                 # attempt missing
    assert violations(arena, {"action": "apply", "arena_id": "abc", "attempt": 2}) == []
    assert violations(arena, {"action": "status"})
    assert violations(arena, {"action": "discard", "arena_id": "abc"}) == []


def test_project_knowledge_catalogue():
    tool = ProjectKnowledgeTool()
    assert violations(tool, {}) == []                                                 # action defaults to generate
    assert violations(tool, {"action": "generate"}) == []
    assert violations(tool, {"action": "decision"})
    assert violations(tool, {"action": "incident", "text": "2026-10-14: the cache broke the build"}) == []


def test_ask_user_previews_variant_validates():
    settings = SimpleNamespace(agent=SimpleNamespace(ask_user_previews=True))
    extended = with_previews([AskUserTool()], settings)[0]
    assert violations(extended, {"question": "Layout?", "options": ["Grid", "List"], "previews": ["[ ][ ]", ""]}) == []
    assert "previews" not in AskUserTool().input_schema["properties"]


def test_no_description_lint_findings():
    for tool in TOOLS:
        assert findings_of(tool.definition(), _catalogue_args(tool)) == set(), tool.name
