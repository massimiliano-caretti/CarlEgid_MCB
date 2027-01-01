"""
Exit notices of background processes (agent.background_exit_notes, engine/agents/loop/turn_notices.py,
engine/coding/workspace/shell_sessions.py take_exited):
  - an exited process is handed out once, with its exit code and log tail; running ones, stopped ones and those whose
    end the model already saw (shell_session logs / list) are not;
  - ChatRunner, multi-turn: a server that crashed is reported in one step note at the next step boundary (no extra
    model call), not again in the next turn; off = requests byte-identical to a loop without the notices.
"""

from __future__ import annotations

import asyncio

from engine.agents.loop.turn_notices import TurnNoticesMixin, exit_note
from engine.coding.workspace.shell_sessions import ShellSessionManager


async def started(manager, conversation, name, command, tmp_path):
    process = await manager.start_background(conversation, name, command, tmp_path, tmp_path / "logs")
    if "sleep" not in command:
        await process.process.wait()
    return process


def test_take_exited_once_and_only_exited(tmp_path):
    async def scenario():
        manager = ShellSessionManager()
        await started(manager, "c", "crash", "echo starting; echo 'Error: port in use'; exit 3", tmp_path)
        await started(manager, "c", "server", "sleep 30", tmp_path)
        first = manager.take_exited("c")
        again = manager.take_exited("c")
        other = manager.take_exited("other-chat")
        await manager.close_conversation("c")
        return first, again, other

    first, again, other = asyncio.run(scenario())
    assert [p.name for p in first] == ["crash"] and first[0].process.returncode == 3
    assert again == [] and other == []


def test_logs_and_list_count_as_seen(tmp_path):
    from types import SimpleNamespace

    from engine.tools.code.shell_session import ShellSessionTool

    async def scenario():
        manager = ShellSessionManager()
        await started(manager, "c", "a", "exit 1", tmp_path)
        await started(manager, "c", "b", "exit 2", tmp_path)
        context = SimpleNamespace(services=SimpleNamespace(shells=manager), conversation_id="c")
        await ShellSessionTool().run({"action": "logs", "name": "a"}, context)
        left = manager.take_exited("c")
        await started(manager, "c", "d", "exit 4", tmp_path)
        await ShellSessionTool().run({"action": "list"}, context)
        return left, manager.take_exited("c")

    left, after_list = asyncio.run(scenario())
    assert [p.name for p in left] == ["b"] and after_list == []


def test_note_text(tmp_path):
    note = exit_note("server", "npm run dev", 1, 12.4, tmp_path / "server.log", "a\n\nError: listen EADDRINUSE\n")
    assert note.startswith("[Background process] 'server' (npm run dev) exited with code 1 (started 12 s ago).")
    assert "Log tail: a | Error: listen EADDRINUSE." in note and "\n" not in note
    assert "The log is empty." in exit_note("x", "true", 0, 1, tmp_path / "x.log", "")


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def setup(services, tmp_path, enabled):
    from tests.unit.agents.chat.test_workflow_examples import make_project, runner_with_small_model

    project = make_project(tmp_path)
    runner, fake, _ = runner_with_small_model(services, project, enabled=False)
    services.settings.agent.background_exit_notes = enabled
    services.settings.agent.think_tool = "off"           # its sticky note would sit after the background note
    return project, runner, fake


def turn(runner, fake, conversation, message):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, call

    fake.scripts = [call("search_code", pattern="def"), {"message": {"content": "Done."}, "done": True}]
    start = len(fake.calls)
    asyncio.run(drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message=message,
                                                         model=MODEL, language="en", verification="off"))))
    return fake.calls[start:]


def chat(services, project):
    from tests.unit.agents.chat.test_workflow_examples import MODEL

    conversation = services.conversations.create_conversation(model=MODEL)
    services.conversations.update_conversation(conversation["id"], code_folder=str(project))
    services.permissions.set_full_access(conversation["id"], True)
    return conversation


def crash(services, conversation, tmp_path):
    asyncio.run(started(services.shells, conversation["id"], "server", "echo 'Error: listen EADDRINUSE'; exit 1",
                        tmp_path))


def notices(calls):
    return [str(m.get("content")) for messages in calls for m in messages
            if str(m.get("content") or "").startswith("[Background process]")]


def test_chat_crashed_server_is_reported_once(services, tmp_path):
    project, runner, fake = setup(services, tmp_path, enabled=True)
    conversation = chat(services, project)
    crash(services, conversation, tmp_path)
    calls = turn(runner, fake, conversation, "Check what the code of this project does")
    assert len(calls) == 2                                            # no extra model call
    assert str(calls[0][-1].get("content")).startswith("[Background process] 'server'")   # after the last message
    assert set(notices(calls)) == {notices(calls)[0]} and "exited with code 1" in notices(calls)[0]
    assert "EADDRINUSE" in notices(calls)[0]
    assert calls[1][:len(calls[0])] == calls[0]                       # the next request extends this one
    later = turn(runner, fake, conversation, "And what do the tests check?")
    # not reported again: at most the earlier turn's note in the history, never a new one
    assert len(notices([later[0]])) == len(notices([later[-1]])) <= 1
    assert not any(str(messages[-1].get("content")).startswith("[Background") for messages in later)


def test_chat_off_is_byte_identical(services, tmp_path, monkeypatch, frozen_clock):
    from tests.unit.memory.test_coding_agent_skills import stable
    from tests.unit.agents.chat.test_workflow_examples import system_text

    project, runner, fake = setup(services, tmp_path, enabled=False)
    off_chat = chat(services, project)
    crash(services, off_chat, tmp_path)
    off = turn(runner, fake, off_chat, "Check what the code of this project does")
    assert notices(off) == []
    monkeypatch.setattr(TurnNoticesMixin, "_turn_notices", lambda self, step: None)
    plain_chat = chat(services, project)
    crash(services, plain_chat, tmp_path)
    plain = turn(runner, fake, plain_chat, "Check what the code of this project does")
    ids = (off_chat["id"], plain_chat["id"])
    assert [stable(system_text(m), *ids) for m in off] == [stable(system_text(m), *ids) for m in plain]
