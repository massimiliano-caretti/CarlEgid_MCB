"""
A coding turn of a temporary chat whose project lies in the system's temporary folder, as the latency bench's
coding_task does (bench/latency/whole_request_bench.py: a tempfile.TemporaryDirectory copy of bench/suite_micro). One
real turn (scripted model) edits the project, its verification session is created inside the chat's folder, and the
log has no refused write and no lost verification, audit chain or edit statistics.

Before (staging gm_l21_on, 2026-12-08): every edit of such a project was refused by the temporary chat's write guard
(the system's temporary folder is protected) and every coding turn of a temporary chat ran without its verification
(its work folder was <data>/verification/work).
"""

from __future__ import annotations

import asyncio
import logging
import tempfile

from tests.unit.agents.chat.test_turn_characterisation import MODEL, drain, offline, request, text, tool_call
from tests.unit.coding.verification.test_verification_core import make_project

FIX = {"path": "calc.py", "old_text": "    return x\n", "new_text": "    return max(lo, min(x, hi))\n"}
# What the coding agent lost (other measures of the turn are not kept by design: docs/TEMPORARY_CHAT.md)
LOST = ("Verification session not created", "not chained", "Edit statistics not saved",
        "Verification history not saved")


def test_a_temporary_coding_turn_edits_and_verifies_a_project_in_the_temporary_folder(services, tmp_path, monkeypatch,
                                                                                      caplog):
    from engine.agents.chat.runner import ChatRunner
    from engine.coding.verification import loop_hooks

    system_tmp = tmp_path / "system_tmp"
    system_tmp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(system_tmp))
    monkeypatch.setenv("TMPDIR", str(system_tmp))
    project = make_project(system_tmp / "tmpbench" / "m01")
    sessions = []
    create = loop_hooks.create_session

    def recorded(loop):
        sessions.append(create(loop))
        return sessions[-1]

    monkeypatch.setattr(loop_hooks, "create_session", recorded)
    offline(services, [[tool_call("read_file", {"path": "calc.py"})], [tool_call("edit_file", FIX)],
                       [text("Fixed: clamp keeps x between the bounds.")]], tools=("read_file", "edit_file"))
    cid = services.conversations.create_conversation(model=MODEL, temporary=True)["id"]
    services.conversations.update_conversation(cid, code_folder=str(project))
    runner = ChatRunner(services)

    async def run():
        events = await drain(runner.stream_turn(request(
            cid, message="clamp(5, 0, 3) returns 5 instead of 3. Fix clamp in calc.py.", verification="light")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return events

    with caplog.at_level(logging.INFO):
        events = asyncio.run(run())
    results = [e for e in events if e["type"] == "tool_result"]
    assert [e.get("ok") for e in results][:2] == [True, True], [e.get("output", "")[:300] for e in results]
    assert "return max(lo, min(x, hi))" in (project / "calc.py").read_text(encoding="utf-8")   # before: refused
    assert sessions and sessions[0] is not None                                               # before: None
    chat_folder = services.settings.paths.data_dir / "TEMPORARY_CHAT" / cid
    assert sessions[0].work_dir.is_relative_to(chat_folder)
    assert not (services.settings.paths.data_dir / "verification" / "work").exists()
    lost = [line for line in LOST if line in caplog.text]
    assert lost == [], caplog.text[-3000:]
    refused = [r.getMessage() for r in caplog.records if "was refused" in r.getMessage()]
    assert not [line for line in refused if str(project) in line or "verification" in line], refused
