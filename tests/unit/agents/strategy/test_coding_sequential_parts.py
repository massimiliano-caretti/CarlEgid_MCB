"""
Harness-driven sequential decomposition of a multi-file coding task (engine/agents/strategy/sequential_parts.py,
agent.sequential_decomposition: off by default).

  - the plan: the project files the request names, imported files first, tests last, protected files left out; fewer
    than two files = no plan;
  - progress: the next part is named when the current one is changed, "verify" once when all are;
  - MULTI-TURN through the real ChatRunner: with auto the first step carries the plan note and the following steps the
    progress notes; a one-file turn of the same chat gets none; off sends byte-identical requests (no note anywhere).
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

from engine.agents.strategy import sequential_parts as sp

A = "from b import helper\n\n\ndef run():\n    return helper()\n"
B = "def helper():\n    return 1\n"
C = "VALUE = 1\n"
TEST_A = "from a import run\n\n\ndef test_run():\n    assert run() == 1\n"


def make_project(root: Path) -> Path:
    (root / "tests").mkdir(parents=True)
    for name, text in {"a.py": A, "b.py": B, "c.py": C, "tests/test_a.py": TEST_A}.items():
        (root / name).write_text(text)
    return root


def test_plan_orders_imports_first_tests_last_and_skips_protected_files(tmp_path):
    root = make_project(tmp_path / "proj")
    files = ["a.py", "b.py", "c.py", "tests/test_a.py"]
    plan = sp.plan_parts(root, "Rename helper to compute in tests/test_a.py, a.py and b.py", files)
    assert plan == ["b.py", "a.py", "tests/test_a.py"]
    assert sp.plan_parts(root, "Change a.py and c.py without changing b.py", files) == ["a.py", "c.py"]
    assert sp.plan_parts(root, "Change a.py and b.py without changing b.py", files) == []     # one file left
    assert sp.plan_parts(root, "Rename helper in b.py", files) == []
    assert sp.plan_parts(root, "Change a.py and missing.py", files) == []                      # not in the project


def test_progress_notes(tmp_path):
    root = make_project(tmp_path / "proj").resolve()
    plan = sp.SequentialParts(root, ["b.py", "a.py", "c.py"])
    assert plan.plan_note().endswith("Now: part 1 of 3, b.py. Change only this file until its part is done.")
    assert plan.observe([root / "elsewhere.py"]) == ""
    assert plan.observe([root / "c.py"]) == ""                         # a later part early: counted, no note
    assert plan.observe([root / "b.py"]).startswith("[Harness plan] Part 1 (b.py) has been changed. Next: part 2 of 3, a.py")
    assert plan.observe([root / "b.py"]) == ""                         # already done
    assert plan.observe([root / "a.py"]).startswith("[Harness plan] Every planned file has been changed")
    assert plan.observe([root / "a.py"]) == ""


# --------------------------------------------------------------------------- #
# MULTI-TURN through the real ChatRunner
# --------------------------------------------------------------------------- #

FIRST = "Rename helper() to compute() in b.py and a.py, keeping the behaviour"
SECOND = "Add a docstring to compute() in b.py"


def script():
    from tests.unit.agents.chat.test_workflow_examples import call
    return [call("read_file", path="b.py"),
            call("write_file", path="b.py", content=B.replace("helper", "compute")),
            call("read_file", path="a.py"),
            call("write_file", path="a.py", content=A.replace("helper", "compute")),
            {"message": {"content": "Renamed helper() to compute() in a.py and b.py."}, "done": True}]


def second_script():
    from tests.unit.agents.chat.test_workflow_examples import call
    return [call("write_file", path="b.py", content='def compute():\n    """One."""\n    return 1\n'),
            {"message": {"content": "Added the docstring."}, "done": True}]


def play(services, tmp_path, name, setting):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, runner_with_small_model

    project = make_project(tmp_path / name)
    runner, fake, _ = runner_with_small_model(services, project, enabled=False)
    services.settings.agent.sequential_decomposition = setting
    services.settings.agent.agentless_mode = "off"

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        services.conversations.update_conversation(conversation["id"], code_folder=str(project))
        services.permissions.set_full_access(conversation["id"], True)
        turns = []
        for text, steps in ((FIRST, script()), (SECOND, second_script())):
            fake.scripts = steps
            before = len(fake.calls)
            await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message=text,
                                                           model=MODEL, language="en", verification="off")))
            await asyncio.gather(*runner._background, return_exceptions=True)
            turns.append([[dict(m) for m in messages] for messages in fake.calls[before:]])
        return conversation, turns

    conversation, turns = asyncio.run(scenario())
    return conversation, turns, project


def harness_notes(messages) -> list[str]:
    return [str(m.get("content")) for m in messages if "[Harness plan]" in str(m.get("content"))]


def test_auto_walks_the_files_one_at_a_time_and_a_one_file_turn_gets_nothing(services, tmp_path):
    _, (first, second), project = play(services, tmp_path, "auto", "auto")
    assert (project / "a.py").read_text() == A.replace("helper", "compute")
    notes = harness_notes(first[0])
    assert len(notes) == 1 and "1. b.py\n2. a.py" in notes[0] and "Now: part 1 of 2, b.py" in notes[0]
    last = harness_notes(first[-1])
    assert len(last) == 3 and last[0] == notes[0]                                  # plan, next part, verify
    assert last[1].startswith("[Harness plan] Part 1 (b.py) has been changed. Next: part 2 of 2, a.py")
    assert last[2].startswith("[Harness plan] Every planned file has been changed (b.py, a.py)")
    for earlier, later in zip(first, first[1:]):                                   # appended: earlier requests are a
        assert later[:len(earlier)] == earlier                                     # prefix of the later ones
    assert all(set(harness_notes(step)) <= set(last) for step in second)           # one-file turn: no new note


def normalized(turns, conversation_id, project) -> str:
    text = repr(turns).replace(conversation_id, "<chat>").replace(str(project), "<project>")
    return re.sub(r"\d{1,2}:\d{2}(:\d{2})?", "<time>", text)


def test_off_sends_byte_identical_requests(services, tmp_path, monkeypatch):
    monkeypatch.setattr(services.settings.agent, "auto_carlegid_md", False)   # no CarlEgid.md between the plays
    default_chat, default_turns, default_project = play(services, tmp_path, "default", "off")
    assert not any(harness_notes(step) for turn in default_turns for step in turn)
    # project folders of the same length: the window's room (and so its session index) depends on the path's tokens
    off_chat, off_turns, off_project = play(services, tmp_path, "off_set", "")
    assert normalized(off_turns, off_chat["id"], off_project) == normalized(default_turns, default_chat["id"],
                                                                            default_project)
