"""
Progress of running sub-agents kept on disk (engine/agents/delegation/progress.py): a restart of the engine in the
middle of a delegation no longer loses what the sub-agent did. The run writes its progress at every safe point and
deletes it when it ends normally; the turn journal's repair adds the saved progress to the synthetic result of the
interrupted delegate_task call.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from types import SimpleNamespace

from engine.agents.runs import turn_journal as tj
from engine.agents.chat.runner import ChatRunner
from engine.agents.delegation import progress


def _loop(steps=3, text="Found two candidate files.", files=()):
    return SimpleNamespace(tool_log=[("read_file", True), ("run_python", False)], steps=steps,
                           _config=SimpleNamespace(max_steps=20), _last_answer_text=text,
                           produced_files=[{"path": f} for f in files])


def test_update_finish_and_report(tmp_path):
    record = progress.ProgressFile.for_run(tmp_path, "chat1", "researcher", "find the ticket prices")
    record.update(_loop(files=["/w/out.pdf"]))
    found = progress.left_behind(tmp_path, "chat1")
    assert len(found) == 1 and found[0][1]["steps"] == 3 and found[0][1]["tools"] == [["read_file", True],
                                                                                      ["run_python", False]]
    text = progress.summary([data for _, data in found])
    assert text.startswith(progress.SUMMARY_TITLE)
    assert "- agent researcher: 3/20 steps; task: find the ticket prices" in text
    assert "read_file ok, run_python failed" in text and "files produced: /w/out.pdf" in text
    assert "its latest text: Found two candidate files." in text

    report = progress.take_report(tmp_path, "chat1")
    assert report == text and progress.left_behind(tmp_path, "chat1") == []      # reported once
    assert list((tmp_path / "chat1" / ".subagents").glob("*.reported"))
    record.finish()                                                               # already gone: no error

    finished = progress.ProgressFile.for_run(tmp_path, "chat1", "coder", "x")
    finished.update(_loop())
    finished.finish()
    assert progress.left_behind(tmp_path, "chat1") == [] and progress.take_report(tmp_path, "chat1") == ""


def test_invalid_chat_and_no_workspace_are_harmless(tmp_path):
    record = progress.ProgressFile.for_run(tmp_path, "../escape", "x", "y")
    record.update(_loop())
    record.finish()
    assert record.path is None and progress.left_behind(tmp_path, "../escape") == []
    assert progress.take_report(None, "chat1") == "" and progress.summary([]) == ""


def test_old_reported_files_are_pruned(tmp_path):
    folder = tmp_path / "chat2" / ".subagents"
    folder.mkdir(parents=True)
    old = folder / "a.json.reported"
    old.write_text("{}")
    past = time.time() - (progress.REPORTED_KEEP_DAYS + 1) * 86400
    os.utime(old, (past, past))
    recent = folder / "b.json.reported"
    recent.write_text("{}")
    progress.take_report(tmp_path, "chat2")
    assert not old.exists() and recent.exists()


def test_interrupted_delegation_gets_the_saved_progress(services):
    runner = ChatRunner(services)
    conversation = services.conversations.create_conversation()
    chat = conversation["id"]
    services.conversations.add_message(chat, "user", "run the tests with two agents")
    runner.journal.begin(chat, None, {"model": "m"})
    services.conversations.add_message(chat, "assistant", "", tool_calls=[
        {"id": "call-1", "name": "delegate_parallel", "arguments": {"tasks": []}},
        {"id": "call-2", "name": "read_file", "arguments": {"path": "x"}}])
    workspace = services.settings.paths.workspace_dir
    progress.ProgressFile.for_run(workspace, chat, "coder", "run all the tests").update(
        _loop(steps=14, text="412 passed, 2 failed so far"))
    runner.journal._live.clear()                                                 # the engine "dies"
    tj.recover_interrupted_work(services, runner.journal)
    results = {m["tool_call_id"]: m["content"] for m in services.conversations.list_messages(chat) if m["role"] == "tool"}
    assert results["call-1"].startswith(tj.SYNTHETIC_TOOL_RESULT)
    assert "- agent coder: 14/20 steps; task: run all the tests" in results["call-1"]
    assert "412 passed, 2 failed so far" in results["call-1"]
    assert results["call-2"] == tj.SYNTHETIC_TOOL_RESULT                         # not a delegation: unchanged
    assert progress.left_behind(workspace, chat) == []


def test_a_normal_run_leaves_no_progress_file(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist_outcome
    from tests.unit.agents.chat.test_agents_turns import setup
    from tests.unit.agents.delegation.test_delegation import _context

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    updates = []
    original = progress.ProgressFile.update

    def spy(self, loop):
        original(self, loop)
        updates.append(json.loads(self.path.read_text()) if self.path and self.path.exists() else None)

    monkeypatch.setattr(progress.ProgressFile, "update", spy)
    fake.scripts = [{"message": {"content": "Done reading."}, "done": True}]
    context = _context(services, project)
    outcome = asyncio.run(run_specialist_outcome("email", "read the notes", context))
    assert outcome.report == "Done reading." and updates and updates[0]["agent"] == "email"
    assert progress.left_behind(services.settings.paths.workspace_dir, context.conversation_id) == []
