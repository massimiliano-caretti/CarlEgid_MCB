"""
A turn that made a file always ends with a short answer (engine/agents/loop/file_answer.py, agent.files_answer on by
default). The real case of 2026-10-16 (chat 00000000..., messages 8935-8936): generate_music made the file, the chat
model had been unloaded by ComfyUI and had to re-read the whole prompt mostly on the CPU; after 6 minutes the owner
pressed stop and the turn ended with no answer at all after the tool result.

Through the real ChatRunner with a scripted model and a fake music tool:
  - stopped while the model is still silent after the file -> one saved short answer naming the file, in the turn's
    language; with the setting off -> nothing, as before;
  - stopped after a partial answer -> the partial answer only (the existing "*[answer interrupted]*" copy);
  - an empty final answer after the file (the one reminder did not help) -> the short answer;
  - a turn whose answer follows the file is unchanged.
"""

from __future__ import annotations

import asyncio

import pytest

from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
from engine.tools.framework.base import Tool, ToolResult
from tests.support.reliability_chat import MODEL, call_chunk, drain, final_chunk, offline


class FakeMusicTool(Tool):
    name = "fake_music"
    description = "Composes a piece of music"
    input_schema = {"type": "object", "properties": {"style": {"type": "string"}}, "required": []}
    read_only = True

    def __init__(self, folder):
        self.folder = folder

    async def run(self, arguments, context):
        path = self.folder / "music_00006.mp3"
        path.write_bytes(b"ID3")
        return ToolResult(output=f"Piece of music created: {path}", files=[path])


def _turn(services, tmp_path, scripts, language="it", setting=True):
    services.settings.agent.files_answer = setting
    services.permissions.set_policy(FakeMusicTool.name, "auto")
    offline(services, scripts, [FakeMusicTool(tmp_path)])
    runner = ChatRunner(services)
    chat = services.conversations.create_conversation(model=MODEL)

    async def main():
        return await drain(runner.stream_turn(ChatTurnRequest(
            conversation_id=chat["id"], message="fammi una piccola melodia", model=MODEL, language=language,
            verification="light")))

    events = asyncio.run(main())
    messages = services.conversations.list_messages(chat["id"])
    return runner, chat, events, messages


def _stop_here(runner_box):
    """A model chunk that stands for the silent minutes of the real case: the person presses stop meanwhile."""
    async def silent():
        runner_box[0].stop(runner_box[1])
        await asyncio.sleep(3600)
    return silent


def _stopped_turn(services, tmp_path, monkeypatch, second_step, setting=True):
    box = []
    original = ChatRunner.__init__

    def remember(self, *args, **kwargs):
        original(self, *args, **kwargs)
        box.append(self)

    monkeypatch.setattr(ChatRunner, "__init__", remember)
    created = services.conversations.create_conversation

    def create(*args, **kwargs):
        chat = created(*args, **kwargs)
        box.append(chat["id"])
        return chat

    monkeypatch.setattr(services.conversations, "create_conversation", create)
    return _turn(services, tmp_path, [[call_chunk(FakeMusicTool.name, {"style": "orchestral"})],
                                      second_step(box)], setting=setting)


def _assistant_texts(messages):
    return [m["content"] for m in messages if m["role"] == "assistant" and (m.get("content") or "").strip()]


def test_a_stop_after_the_file_saves_a_short_answer(services, tmp_path, monkeypatch):
    _, _, _, messages = _stopped_turn(services, tmp_path, monkeypatch, lambda box: [_stop_here(box)])
    assert [m["role"] for m in messages] == ["user", "assistant", "tool", "assistant"]
    assert _assistant_texts(messages) == [
        "Interrotto prima che la risposta fosse scritta. Creato in questo turno: music_00006.mp3."]


def test_the_setting_off_leaves_the_stopped_turn_as_before(services, tmp_path, monkeypatch):
    _, _, _, messages = _stopped_turn(services, tmp_path, monkeypatch, lambda box: [_stop_here(box)], setting=False)
    assert [m["role"] for m in messages] == ["user", "assistant", "tool"] and _assistant_texts(messages) == []


def test_a_partial_answer_is_kept_alone(services, tmp_path, monkeypatch):
    partial = {"message": {"content": "Ecco la melodia"}, "done": False}
    _, _, _, messages = _stopped_turn(services, tmp_path, monkeypatch, lambda box: [partial, _stop_here(box)])
    assert _assistant_texts(messages) == ["Ecco la melodia\n\n*[answer interrupted]*"]


def test_an_empty_final_answer_after_the_file_gets_the_short_answer(services, tmp_path):
    _, _, events, messages = _turn(services, tmp_path, [[call_chunk(FakeMusicTool.name, {})], [final_chunk("")],
                                                        [final_chunk("")]], language="en")
    assert _assistant_texts(messages) == ["Here is what I made in this turn: music_00006.mp3."]
    assert any(event["type"] == "token" and "music_00006.mp3" in str(event.get("text")) for event in events)


@pytest.mark.parametrize("setting", [True, False])
def test_an_answer_after_the_file_is_unchanged(services, tmp_path, setting):
    _, _, _, messages = _turn(services, tmp_path, [[call_chunk(FakeMusicTool.name, {})],
                                                   [final_chunk("Ecco il brano.")]], setting=setting)
    assert _assistant_texts(messages) == ["Ecco il brano."]


# --- 2026-11-17 (chat 00000000, messages 13715 / 13720): two EMPTY answers in plan mode ------------------------

class FakeEditTool(Tool):
    name = "fake_edit"
    description = "Changes a file"
    input_schema = {"type": "object", "properties": {"path": {"type": "string"}}, "required": []}
    read_only = False

    async def run(self, arguments, context):
        return ToolResult(output="changed")


def _silent_turn(services, scripts, plan_mode=False, setting=True, language="en"):
    services.settings.agent.files_answer = setting
    services.permissions.set_policy(FakeEditTool.name, "auto")
    tool = FakeEditTool()
    if services.tools.get(tool.name) is None:
        services.tools.register(tool)
    offline(services, scripts, [tool])
    runner = ChatRunner(services)
    chat = services.conversations.create_conversation(model=MODEL)

    async def main():
        return await drain(runner.stream_turn(ChatTurnRequest(
            conversation_id=chat["id"], message="riprendi", model=MODEL, language=language, verification="light",
            plan_mode=plan_mode)))

    asyncio.run(main())
    return services.conversations.list_messages(chat["id"])


def test_an_empty_answer_after_plan_mode_refusals_is_never_empty(services):
    # a chat turn: the failure report (failure_report.py) names the refused tool
    messages = _silent_turn(services, [[call_chunk(FakeEditTool.name, {"path": "a.py"})], [final_chunk("")],
                                       [final_chunk("")]], plan_mode=True)
    texts = _assistant_texts(messages)
    assert texts and "fake_edit" in texts[-1] and "PLAN MODE" in texts[-1]


def _coding_loop(log, outputs, setting=True, language="it"):
    # a coding turn, as in the real case: the failure report does not run there (failure_report.open_failures)
    from types import SimpleNamespace
    return SimpleNamespace(tool_log=log, tool_outputs=outputs, produced_files=[],
                           _config=SimpleNamespace(stream_to_user=True, coding=True),
                           _ctx=SimpleNamespace(language=language),
                           _services=SimpleNamespace(settings=SimpleNamespace(
                               agent=SimpleNamespace(files_answer=setting))))


def test_an_empty_coding_answer_after_plan_mode_refusals_says_why_nothing_changed():
    from engine.agents.loop import file_answer
    from engine.agents.modes.plan_mode import PLAN_MODE_REFUSAL

    refusal = "ERROR: " + PLAN_MODE_REFUSAL.format(name="edit_file")
    loop = _coding_loop([("read_file", True), ("install_package", False), ("edit_file", False), ("edit_file", False)],
                        ["1 x", "ERROR: " + PLAN_MODE_REFUSAL.format(name="install_package"), refusal, refusal])
    text = file_answer.empty_answer(loop, "")
    assert text == ('Non è stato modificato nulla: in questa chat è attivo "Prima il piano", quindi questi strumenti '
                    'sono stati rifiutati: install_package, edit_file. Disattiva "Prima il piano" per farmi fare le '
                    'modifiche, oppure chiedimi il piano.')
    assert file_answer.empty_answer(loop, "Ecco il piano") == ""
    used = _coding_loop([("read_file", True), ("run_tests", False)], ["x", "1 failed"], language="en")
    assert file_answer.empty_answer(used, " ") == ("The model ended this step without writing an answer. Tools used "
                                                   "in this turn: read_file, run_tests. Send the request again, or "
                                                   "tell me how to proceed.")
    assert file_answer.empty_answer(_coding_loop([], [], setting=False), "") == ""


def test_an_empty_answer_without_files_is_never_shown_empty(services):
    messages = _silent_turn(services, [[final_chunk("")], [final_chunk("")]], language="it")
    texts = _assistant_texts(messages)
    assert len(texts) == 1 and texts[0] != "" and "risposta" in texts[0].lower()
    off = _silent_turn(services, [[final_chunk("")], [final_chunk("")]], setting=False)
    assert _assistant_texts(off) == []
