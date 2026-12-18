"""
diagnose_turn (engine/tools/personal/diagnose.py): read-only, keyword-only, its policy and schema, and a real call
through a ToolContext on real-shaped records: the user's own chat read, another user's refused.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.tools.framework.arguments import check_arguments
from engine.tools.framework.base import ToolContext
from engine.tools.media.scene3d import Create3DSceneTool
from engine.tools.personal.diagnose import DiagnoseTurnTool
from tests.support.diagnosis_fixture import DiagnosisFixture, noon_yesterday
from tests.unit.tools.framework.test_tool_descriptions import _catalogue_args, findings_of


def context(fx: DiagnosisFixture, chat_id: str, user_id=None) -> ToolContext:
    statuses = []

    async def emit(event):
        statuses.append(event)

    registry = {"create_3d_scene": Create3DSceneTool()}
    services = SimpleNamespace(conversations=fx.chats, settings=fx.settings, database=fx.db, task_store=fx.tasks,
                               tools=SimpleNamespace(get=registry.get))
    return ToolContext(conversation_id=chat_id, model_name="m", services=services, emit=emit, user_id=user_id)


def run(arguments, ctx):
    tool = DiagnoseTurnTool()
    checked = check_arguments(arguments, tool.definition().input_schema, strict=True, tool=tool)
    assert not checked.violations, checked.violations
    return asyncio.run(tool.run(checked.arguments, ctx))


def test_read_only_keyword_only_automatic_and_lint_clean():
    from engine.agents.tool_choice.tool_selector import CODING_TOOLS, CORE_TOOLS, KEYWORD_ONLY_TOOLS
    from engine.core.settings import get_settings
    from engine.tools.framework.catalogue import TOOLS

    tool = DiagnoseTurnTool()
    assert tool.read_only and tool.keyword_only and "diagnose_turn" in KEYWORD_ONLY_TOOLS
    assert "diagnose_turn" not in CORE_TOOLS and "diagnose_turn" not in CODING_TOOLS
    assert [spec for _, spec in TOOLS if spec.endswith(":DiagnoseTurnTool")]
    assert get_settings().agent.permissions["diagnose_turn"] == "auto"
    assert findings_of(tool.definition(), _catalogue_args(tool)) == set()
    assert check_arguments({"turns_back": "x"}, tool.definition().input_schema, strict=True, tool=tool).violations
    assert Create3DSceneTool.diagnostic_files == ("scene3d/*/plan.json", "scene3d/*/control.json")


def test_a_call_reads_the_users_own_turn_and_refuses_anothers(tmp_path):
    fx = DiagnosisFixture(tmp_path)
    base = noon_yesterday()
    mine = fx.chat("Video", user_id="alice")
    fx.turn(mine["id"], "Un video 3D di 20 secondi di un cavallo", [
        {"name": "create_3d_scene", "arguments": {"seconds": 10}, "output": "3D video made, 10 s"}],
        "Ecco il video", at=base, seconds=60)
    fx.turn(mine["id"], "perché il video è venuto male?", [], "", at=base + 600, seconds=5)
    other = fx.chat("Bob's", user_id="bob")
    fx.turn(other["id"], "secret plans", [], "ok", at=base, seconds=5)
    result = run({}, context(fx, mine["id"], user_id="alice"))
    assert result.ok and "asked 20 s; create_3d_scene call 1 was told seconds=10" in result.output
    refused = run({"chat": other["id"]}, context(fx, mine["id"], user_id="alice"))
    assert not refused.ok and "secret plans" not in refused.output
    assert not run({"turns_back": 5}, context(fx, mine["id"], user_id="alice")).ok
