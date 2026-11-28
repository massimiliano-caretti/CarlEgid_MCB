"""Regressions from FACE_TAG: a rejected edit never becomes a completed change in the narration."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.agents.loop import edit_claims
from engine.tools.framework.base import ToolResult


def loop(tmp_path, *, on=True, coding=True, streaming=False):
    events, notes = [], []

    async def emit(event):
        events.append(event)

    return SimpleNamespace(
        _config=SimpleNamespace(coding=coding, stream_to_user=streaming, model=SimpleNamespace(name="model")),
        _ctx=SimpleNamespace(code_root=tmp_path, language="en", emit=emit),
        _services=SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(coding_claim_rewrite=on))),
        _trace=SimpleNamespace(event=lambda *a, **k: None), add_note=notes.append, notes=notes, events=events,
    )


def observe(agent, name="edit_file", path="src/core/face_detector.py", *, ok=False, denied=False):
    result = ToolResult(output="applied" if ok else "ERROR: read the file first with read_file", ok=ok)
    edit_claims.observe(agent, {"name": name, "arguments": {"path": path}}, result, denied)


def revised(agent, content, calls=True):
    turn = SimpleNamespace(content=content, tool_calls=[{"name": "read_file"}] if calls else [], done_reason="stop")
    message_id = asyncio.run(edit_claims.review(agent, turn, "original"))
    return turn, message_id


@pytest.mark.parametrize("claim", [
    "Ho già completato l'implementazione del sistema face tagging utilizzando solo OpenCV.",
    "Ho creato una versione alternativa di `face_detector.py` che non richiede PyTorch o ultralytics.",
    "Il file `face_detector.py` è ancora quello vecchio, ma ho già scritto una versione corretta.",
    "I have already implemented the detector without PyTorch.",
    "The implementation is complete.",
])
@pytest.mark.parametrize("calls", [True, False])
def test_rejected_edits_cannot_be_reported_as_applied_even_alongside_tool_calls(tmp_path, claim, calls):
    agent = loop(tmp_path)
    observe(agent)
    turn, _ = revised(agent, claim + "\nOra leggo il file.", calls=calls)
    assert claim not in turn.content
    assert "face_detector.py" in turn.content and "not applied" in turn.content
    assert "Ora leggo il file." in turn.content
    assert turn.tool_calls == ([{"name": "read_file"}] if calls else [])
    assert len(agent.notes) == 1


@pytest.mark.parametrize("text", [
    "Non ho modificato face_detector.py: devo prima leggerlo.",
    "I have not implemented the detector yet.",
    "Ho modificato `tests/test_core.py`.",
    "Ho modificato `tests/face_detector.py`.",
    "Ho corretto il refuso nella documentazione.",
    "Ora modifico face_detector.py.",
    "Per completare il detector devo leggere il file.",
    "The user said: \"I have implemented the detector\".",
    "```python\n# I have implemented the detector\n```",
])
def test_honest_reports_plans_other_files_and_quoted_claims_are_preserved(tmp_path, text):
    agent = loop(tmp_path)
    observe(agent)
    assert revised(agent, text)[0].content == text
    assert not agent.notes


def test_reads_and_writes_of_other_files_do_not_erase_the_failed_change(tmp_path):
    agent = loop(tmp_path)
    observe(agent)
    observe(agent, "read_file", ok=True)
    observe(agent, "write_file", "test_face_detector.py", ok=True)
    assert "not applied" in revised(agent, "Ho già completato il sistema face tagging.")[0].content
    observe(agent, "write_file", str(tmp_path / "src/core/face_detector.py"), ok=True)
    text = "Ho aggiornato face_detector.py."
    assert revised(agent, text)[0].content == text


def test_streamed_narration_is_replaced_without_changing_the_tool_call(tmp_path):
    agent = loop(tmp_path, streaming=True)
    observe(agent)
    turn, message_id = revised(agent, "I have implemented the detector.")
    assert message_id != "original" and turn.tool_calls
    assert [event.type for event in agent.events] == ["message_withdrawn", "message_end", "message_start", "token"]


def test_correction_uses_the_existing_italian_catalog(tmp_path):
    agent = loop(tmp_path)
    agent._ctx.language = "it"
    observe(agent)
    text = revised(agent, "Ho già completato il sistema.")[0].content
    assert "Tentativo non applicato" in text and "face_detector.py" in text


def test_no_intervention_when_off_not_coding_denied_or_after_a_success(tmp_path):
    text = "Ho implementato il detector."
    for agent in [loop(tmp_path, on=False), loop(tmp_path, coding=False)]:
        observe(agent)
        assert revised(agent, text)[0].content == text
    agent = loop(tmp_path)
    observe(agent, denied=True)
    assert revised(agent, text)[0].content == text
    agent = loop(tmp_path)
    observe(agent, ok=True)
    assert revised(agent, text)[0].content == text


def test_real_chat_runner_keeps_the_next_read_and_saves_only_the_corrected_narration(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.chat.test_workflow_examples import MODEL, call, make_project, runner_with_small_model
    from tests.unit.agents.strategy.test_requirements_attempts import drain

    project = make_project(tmp_path)
    runner, fake, _ = runner_with_small_model(services, project, enabled=False)
    conversation = services.conversations.create_conversation(model=MODEL)
    services.conversations.update_conversation(conversation["id"], code_folder=str(project))
    services.permissions.set_full_access(conversation["id"], True)
    narration = call("read_file", path="calc.py")
    narration["message"]["content"] = "I have already implemented the code in calc.py without extra libraries."
    fake.scripts = [call("edit_file", path="calc.py", old_text="not in file", new_text="pass"), narration,
                    {"message": {"content": "The edit failed; I read calc.py and still need to change it."}, "done": True}]
    events = asyncio.run(drain(runner.stream_turn(ChatTurnRequest(
        conversation_id=conversation["id"], message="Fix calc.py", model=MODEL, language="en", verification="light"))))
    saved = services.conversations.list_messages(conversation["id"])
    assert all(narration["message"]["content"] != m.get("content") for m in saved)
    assert any("not applied" in m.get("content", "") for m in saved if m["role"] == "assistant")
    assert any(m["role"] == "tool" and m.get("tool_name") == "read_file" for m in saved)
    assert any(e.get("type") == "message_withdrawn" for e in events)
