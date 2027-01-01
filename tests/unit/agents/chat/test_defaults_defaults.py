"""
The defaults decided by the user: background exit notes, long outputs saved, the model queue per chat, the briefing's
"Picking up where you left off" and the photo memories are ON by default (settings.py and config/settings.yaml agree).

With all of them on, as a fresh engine has them (nothing set by the test):
  - ChatRunner, multi-turn: the notes and the saved outputs keep the prompt-cache contract (the system prompt is
    byte-identical between the requests of a turn, every request extends the previous one, no extra model call);
  - the photo-memory tools registered at ChatRunner init never reach the tool list of an unrelated turn: the
    selection of such a turn is identical to the one of a registry without them.
The "off = unchanged" tests of each feature set it off explicitly (test_agentic_i103 / i104, test_vision_I113,
test_record_i115, test_multichat_i85, test_models_i9).
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import yaml

from engine.core.settings import AgentSettings, MemorySettings, ServerSettings
from engine.storage.temporary_chat import chat_folder

PROJECT_ROOT = Path(__file__).resolve().parents[4]


def test_defaults_are_on_in_the_code_and_in_the_configuration():
    assert AgentSettings().background_exit_notes is True and AgentSettings().save_long_outputs is True
    assert ServerSettings().model_queue_scope == "chats"
    assert MemorySettings().briefing_pick_up is True and MemorySettings().photo_memories is True
    assert AgentSettings().wrap_up_note is False                       # stays off (not part of the decision)
    raw = yaml.safe_load((PROJECT_ROOT / "config" / "settings.yaml").read_text(encoding="utf-8"))
    assert raw["agent"]["background_exit_notes"] is True and raw["agent"]["save_long_outputs"] is True
    assert raw["server"]["model_queue_scope"] == "chats"
    assert raw["memory"]["briefing_pick_up"] is True and raw["memory"]["photo_memories"] is True


def test_fresh_engine_has_them_on(services):
    assert services.settings.agent.background_exit_notes and services.settings.agent.save_long_outputs
    assert services.settings.server.model_queue_scope == "chats"
    assert services.settings.memory.briefing_pick_up and services.settings.memory.photo_memories


def test_chat_with_the_defaults_keeps_the_prompt_cache_contract(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.loop.test_agentic_background_exit import crash, notices
    from tests.unit.tools.framework.test_agentic_long_outputs import LONG, LongOutputTool
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, call, make_project, runner_with_small_model

    project = make_project(tmp_path)
    runner, fake, _ = runner_with_small_model(services, project, enabled=False)
    tool = LongOutputTool()

    async def select(*args, **kwargs):
        return [tool, services.tools.get("read_file")]

    services.tool_selector.select = select
    services.permissions.set_policy(tool.name, "auto")
    conversation = services.conversations.create_conversation(model=MODEL)
    services.conversations.update_conversation(conversation["id"], code_folder=str(project))
    crash(services, conversation, tmp_path)

    def turn(message):
        fake.scripts = [call("long_output"), {"message": {"content": "Done."}, "done": True}]
        start = len(fake.calls)
        asyncio.run(drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message=message,
                                                             model=MODEL, language="en", verification="off"))))
        return fake.calls[start:]

    for number, message in enumerate(("Show me the long text", "Show it again")):
        calls = turn(message)
        if number == 0:
            assert "exited with code 1" in notices(calls)[0]               # the exit note is on by default
        assert len(calls) == 2                                          # no extra model call
        assert calls[1][:len(calls[0])] == calls[0]                     # the next request extends this one
        assert calls[1][0] == calls[0][0]                               # system prompt byte-identical in the turn
        tool_output = [str(m.get("content")) for m in calls[1] if m.get("role") == "tool"][-1]
        assert "[full output:" in tool_output                           # the output was saved
    first = turn("And once more")
    assert len(notices([first[-1]])) <= 1                               # the exit note is never repeated
    saved = list((chat_folder(services.settings.paths.workspace_dir, conversation["id"], "workspace")).rglob("*.txt"))
    assert any(p.read_text(encoding="utf-8") == LONG for p in saved)


def test_photo_tools_on_by_default_leave_unrelated_selections_unchanged(services):
    from engine.agents.chat.runner import ChatRunner
    from engine.agents.tool_choice.tool_selector import ToolSelector
    from engine.tools.framework.registry import ToolRegistry

    ChatRunner(services)                                                # registers the two tools (default on)
    assert services.tools.get("remember_where") is not None and services.tools.get("recall_where") is not None
    without = ToolRegistry([t for t in services.tools.all() if t.name not in ("remember_where", "recall_where")])
    texts = ["what is the capital of Peru?", "write a python function that sorts a list",
             "look at this photo and tell me what you see", "remember that my sister is called Anna"]

    def names(registry, prefix):
        selector = ToolSelector(registry, services.ollama, "missing-model")
        return [[t.name for t in asyncio.run(selector.select(text, True, conversation_id=f"{prefix}-{i}"))]
                for i, text in enumerate(texts)]

    assert names(services.tools, "on") == names(without, "off")
    matching = names(services.tools, "match")
    assert matching and all("remember_where" not in n for n in matching)
    hit = ToolSelector(services.tools, services.ollama, "missing-model")
    selected = [t.name for t in asyncio.run(hit.select("where did I put my keys?", True, conversation_id="keys"))]
    assert {"remember_where", "recall_where"} <= set(selected)
