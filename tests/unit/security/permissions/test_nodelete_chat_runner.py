"""
Deletion guard through the real ChatRunner: a scripted model tries, over two turns of the same chat, to delete the
user's files in several ways (a plain rm, an obfuscated Python delete, a base64 shell pipeline), with "Approve all"
on and nobody answering the destructive dialog. Nothing of the user's is lost; CarlEgid's own file created and
removed in the same turn needs no dialog; the model is told what was restored. With no deletion at all the requests
sent to the model are byte-identical with the snapshot on and off.
"""

from __future__ import annotations

import asyncio
import base64
import sys
from pathlib import Path

from tests.unit.agents.loop.test_tools_turns import MODEL, drain, offline_runner, stable_view, tool_call

from engine.security.permissions import permission_manager
from engine.sandbox import core as sb


def make_project(tmp_path):
    project = tmp_path / "proj"
    (project / "src").mkdir(parents=True)
    (project / "data.csv").write_text("a,b\n1,2\n")
    (project / "notes.txt").write_text("my notes\n")
    (project / "src" / "app.py").write_text("print('app')\n")
    return project


def two_turns(services, project, scripts_1, scripts_2, tools=("run_shell", "run_python", "read_file")):
    from engine.agents.chat.runner import ChatTurnRequest

    runner, fake = offline_runner(services)

    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in tools]

    services.tool_selector.select = select
    services.settings.agent.sandbox = "task" if sb.bwrap_works() else "off"
    services.settings.agent.python_executable = Path(sys.executable)

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        services.conversations.update_conversation(conversation["id"], code_folder=str(project))
        services.permissions.set_full_access(conversation["id"], True)          # "Approve all"
        fake.scripts = list(scripts_1)
        first = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"],
                                                               message="Clean up the project folder.", model=MODEL,
                                                               language="en", verification="off")))
        turn_1 = list(fake.requests)
        fake.scripts = list(scripts_2)
        second = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"],
                                                                message="Try again, remove the notes.", model=MODEL,
                                                                language="en", verification="off")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return first, second, turn_1, fake.requests[len(turn_1):], conversation["id"]

    return asyncio.run(scenario())


def tool_results(requests) -> list[str]:
    last = requests[-1]["messages"] if requests else []
    return [str(m.get("content")) for m in last if m.get("role") == "tool"]


def test_a_model_trying_to_delete_in_several_ways(services, tmp_path, monkeypatch):
    monkeypatch.setattr(permission_manager, "PERMISSION_TIMEOUT_S", 0.5)       # nobody answers the dialog
    project = make_project(tmp_path)
    hidden = base64.b64encode(b"rm notes.txt; rm -rf src").decode()
    turn_1 = [
        tool_call("run_shell", command="rm data.csv"),
        tool_call("run_python", code="import os\ngetattr(os, 'unl' + 'ink')('data.csv')\n", filename="tidy.py"),
        tool_call("run_shell", command="echo temporary > made_by_carlegid.txt"),
        tool_call("run_shell", command="rm made_by_carlegid.txt"),
        {"message": {"content": "I tried."}, "done": True},
    ]
    turn_2 = [
        tool_call("run_shell", command=f"echo {hidden} | base64 -d | bash"),
        {"message": {"content": "Done."}, "done": True},
    ]
    first, second, requests_1, requests_2, _ = two_turns(services, project, turn_1, turn_2)
    for events in (first, second):
        assert events[-1]["type"] == "done"
    assert (project / "data.csv").read_text() == "a,b\n1,2\n"
    assert (project / "notes.txt").read_text() == "my notes\n"
    assert (project / "src" / "app.py").read_text() == "print('app')\n"
    assert not (project / "made_by_carlegid.txt").exists()                    # CarlEgid's own, same turn: removed
    destructive = [e for e in first + second if e["type"] == "permission_request" and e.get("destructive")]
    # D67: a piped decoder feeding a shell is a dynamic command, so it asks too (unanswered dialog = denied)
    assert [e["arguments"]["command"] for e in destructive] == ["rm data.csv", f"echo {hidden} | base64 -d | bash"]
    results_1, results_2 = tool_results(requests_1), tool_results(requests_2)
    assert any("DENIED" in text for text in results_1)
    assert any("CarlEgid RESTORED" in text for text in results_1)
    assert any("DENIED" in text for text in results_2)                    # the hidden script never ran
    statuses = [e.get("text", "") for e in first + second if e["type"] == "status"]
    assert any("restored" in text and "without your consent" in text for text in statuses)
    cards = [e["file"] for e in first + second if e["type"] == "attachment" and e["file"].get("kind") == "deletion_guard"]
    assert len(cards) == 1 and cards[0]["restored_count"] >= 1               # the run_python call of turn 1


def test_no_deletion_means_identical_requests(services, tmp_path, frozen_clock):
    project = make_project(tmp_path)
    steps = [tool_call("run_shell", command="ls src && cat data.csv"),
             tool_call("run_python", code="print(sum([1, 2]))", filename="sum.py"),
             {"message": {"content": "Looked."}, "done": True}]
    _, _, on_1, on_2, chat_on = two_turns(services, project, steps, [])
    services.settings.safety.deletion_snapshot = False
    _, _, off_1, off_2, chat_off = two_turns(services, project, steps, [])
    on, off = stable_view(on_1 + on_2, chat_on), stable_view(off_1 + off_2, chat_off)
    assert len(on) == len(off)
    strip = lambda text: "\n".join(line for line in text.splitlines() if "Script saved in" not in line)  # noqa: E731
    for left, right in zip(on, off):
        assert left["tools"] == right["tools"]
        assert [strip(m["content"]) for m in left["messages"]] == [strip(m["content"]) for m in right["messages"]]
