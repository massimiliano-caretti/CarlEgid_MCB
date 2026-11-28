"""
Long tool outputs saved, not lost (agent.save_long_outputs, engine/tools/framework/base.py truncate + saving_long_outputs,
engine/agents/loop/tools.py):
  - outside a saving block truncate() is exactly as before; short outputs are never saved;
  - inside one the full text goes to a NEW file of the folder and the shortened output names it;
  - ChatRunner, multi-turn: with the setting on, a long tool output is saved in the chat's scratch/outputs folder
    (never the project) and the model sees the path; off = the output and the requests are unchanged.
"""

from __future__ import annotations

import asyncio

from engine.storage.temporary_chat import chat_folder
from engine.tools.framework.base import Tool, ToolContext, ToolResult, saving_long_outputs, truncate

LONG = "".join(f"line {i}: some data\n" for i in range(400))          # ~8 KB


def plain_truncate(text, limit):
    half = limit // 2
    return f"{text[:half]}\n\n... [{len(text) - limit} characters omitted] ...\n\n{text[-half:]}"


def test_unchanged_outside_a_saving_block():
    assert truncate(LONG, 1000) == plain_truncate(LONG, 1000)
    assert truncate("short", 1000) == "short"


def test_saved_inside_a_saving_block(tmp_path):
    folder = tmp_path / "scratch" / "outputs"
    with saving_long_outputs(lambda: folder, "fetch webpage!"):
        assert truncate("short", 1000) == "short"
        assert not folder.exists()                                     # short outputs: nothing written
        out = truncate(LONG, 1000)
    assert truncate(LONG, 1000) == plain_truncate(LONG, 1000)          # the block is over
    files = list(folder.iterdir())
    assert len(files) == 1 and files[0].name.endswith("_fetch_webpage.txt")
    assert files[0].read_text(encoding="utf-8") == LONG
    assert out.startswith(plain_truncate(LONG, 1000))
    assert out.endswith(f"[full output: {files[0]} ({len(LONG)} characters): read it with read_file to see the "
                        "omitted part]")


def test_unwritable_folder_falls_back(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    with saving_long_outputs(lambda: blocker / "outputs", "t"):
        assert truncate(LONG, 1000) == plain_truncate(LONG, 1000)


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

class LongOutputTool(Tool):
    name = "long_output"
    read_only = True
    description = "Returns a long text"
    input_schema = {"type": "object", "properties": {}, "required": []}

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        return ToolResult(truncate(LONG, 1000))


def setup(services, tmp_path, enabled):
    from tests.unit.agents.chat.test_workflow_examples import make_project, runner_with_small_model

    project = make_project(tmp_path)
    runner, fake, _ = runner_with_small_model(services, project, enabled=False)
    tool = LongOutputTool()

    async def select(*args, **kwargs):
        return [tool, services.tools.get("read_file")]

    services.tool_selector.select = select
    services.permissions.set_policy(tool.name, "auto")
    services.settings.agent.save_long_outputs = enabled
    return project, runner, fake


def turn(runner, fake, conversation, message):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, call

    fake.scripts = [call("long_output"), {"message": {"content": "Done."}, "done": True}]
    start = len(fake.calls)
    asyncio.run(drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message=message,
                                                         model=MODEL, language="en", verification="off"))))
    return fake.calls[start:]


def chat(services, project):
    from tests.unit.agents.chat.test_workflow_examples import MODEL

    conversation = services.conversations.create_conversation(model=MODEL)
    services.conversations.update_conversation(conversation["id"], code_folder=str(project))
    return conversation


def tool_result(calls):
    return [str(m.get("content")) for m in calls[-1] if m.get("role") == "tool"][-1]      # this turn's result


def test_chat_saves_in_the_scratch_outputs_folder(services, tmp_path):
    from engine.coding.workspace.scratch import SCRATCH_FOLDER

    project, runner, fake = setup(services, tmp_path, enabled=True)
    before = sorted(p for p in project.rglob("*"))
    conversation = chat(services, project)
    folder = chat_folder(services.settings.paths.workspace_dir, conversation["id"], "workspace") / SCRATCH_FOLDER / "outputs"
    for number, message in enumerate(("Show me the long text", "Show it again"), 1):
        calls = turn(runner, fake, conversation, message)
        saved = sorted(folder.iterdir())
        assert len(saved) == number and saved[-1].read_text(encoding="utf-8") == LONG
        assert f"[full output: {saved[-1]}" in tool_result(calls)
        assert calls[1][:len(calls[0])] == calls[0]
    assert sorted(p for p in project.rglob("*")) == before                # nothing written in the project


def test_chat_off_leaves_the_output_unchanged(services, tmp_path):
    project, runner, fake = setup(services, tmp_path, enabled=False)
    conversation = chat(services, project)
    calls = turn(runner, fake, conversation, "Show me the long text")
    assert plain_truncate(LONG, 1000) in tool_result(calls) and "[full output:" not in tool_result(calls)
    assert not (chat_folder(services.settings.paths.workspace_dir, conversation["id"], "workspace") / "scratch" / "outputs").exists()
