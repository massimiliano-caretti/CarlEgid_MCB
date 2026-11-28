"""
"Record a workflow into a skill" (engine/memory/workflow_recording.py, /api/workflow-recording):

  - the steps come from the requests, the tool calls and the terminal commands recorded between start and stop;
    the project folder and the files become placeholders ({project}, {file_1}...), consistently;
  - the stop PROPOSES a SKILL.md on the proposal card: nothing is written before the confirmation; confirmed, a
    valid SKILL.md folder is written (project .agents/skills/ or ~/.agents/skills/), never over an existing one; an
    edited name is used; a second confirmation is refused;
  - through the real ChatRunner: a recorded coding turn becomes the proposal, and the next turn still works.
"""

from __future__ import annotations

import asyncio

import pytest

from engine.memory import workflow_recording as wr
from engine.memory.agent_skills import parse_skill_file

STARTED = "2026-11-07T10:00:00+00:00"


def _messages(root):
    return [
        {"role": "user", "content": "old request", "created_at": "2026-11-07T09:00:00+00:00", "tool_calls": []},
        {"role": "user", "content": "Fix the date parser in parsing.py", "created_at": "2026-11-07T10:00:01+00:00",
         "tool_calls": []},
        {"role": "assistant", "content": "", "created_at": "2026-11-07T10:00:02+00:00", "tool_calls": [
            {"name": "search_code", "arguments": {"pattern": "def parse_date"}},
            {"name": "read_file", "arguments": {"path": f"{root}/parsing.py"}},
            {"name": "edit_file", "arguments": {"path": f"{root}/parsing.py", "old": "a", "new": "b"}},
            {"name": "edit_file", "arguments": {"path": f"{root}/parsing.py", "old": "c", "new": "d"}},
            {"name": "run_shell", "arguments": {"command": f"pytest -q {root}/tests/test_parsing.py"}},
            {"name": "write_file", "arguments": {"path": "tests/test_parsing.py", "content": "x"}},
            {"name": "git_commit", "arguments": {"message": "fix"}},
        ]},
    ]


def test_steps_with_placeholders(tmp_path):
    root = str(tmp_path)
    requests, steps, holders = wr.collect_steps(_messages(root), STARTED, root, ["make lint", "", "make lint"])
    assert requests == ["Fix the date parser in {file_1}"]                 # the old request is not recorded
    assert steps == [
        "Ask: Fix the date parser in {file_1}",
        "Look at `def parse_date` (search_code)",
        "Look at {file_1} (read_file)",
        "Edit {file_1}",                                                   # the repeated edit is one step
        "Run `pytest -q {file_2}`",
        "Edit {file_2}",
        "Git: commit",
        "In the terminal: `make lint`",
    ]
    assert holders.files == {"parsing.py": "{file_1}", "tests/test_parsing.py": "{file_2}"}
    text = wr.skill_markdown(wr.skill_name_of(requests), "Recorded workflow: x", steps, holders)
    skill = parse_skill_file(text)
    assert skill.name == "fix-date-parser" and "{project}" in text and "1. Ask:" in skill.body


def test_nothing_recorded_gives_no_steps():
    assert wr.collect_steps(_messages("/p"), "2026-11-08T00:00:00+00:00", "/p")[1] == []


def test_the_recorder_keeps_one_recording_per_chat_and_user():
    recorder = wr.WorkflowRecorder()
    first = recorder.start("c1", "u1", "/p")
    assert recorder.get("c1", "u1") is first and recorder.get("c1", "u2") is None
    assert recorder.stop("c1", "u1") is first and recorder.stop("c1", "u1") is None


class FakeConversations:
    def __init__(self, messages):
        self.messages, self.attached = messages, []

    def list_messages(self, conversation_id):
        return self.messages

    def append_attachment(self, message_id, card):
        self.attached.append((message_id, card))


def _services(tmp_path, messages):
    from types import SimpleNamespace

    settings = SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path / "data"),
                               memory=SimpleNamespace(proposal_expiry_days=7))
    return SimpleNamespace(settings=settings, conversations=FakeConversations(messages))


def test_proposed_then_written_only_on_confirmation(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    messages = [*_messages(str(project)), {"id": "m9", "role": "assistant", "content": "done",
                                           "created_at": "2026-11-07T10:00:03+00:00", "tool_calls": []}]
    services = _services(tmp_path, messages)
    recording = wr.Recording("c1", "u1", STARTED, str(project))
    proposal = asyncio.run(wr.propose_recorded_skill(services, recording, ["make lint"]))
    assert proposal["kind"] == wr.KIND_RECORDED_SKILL and proposal["status"] == "pending"
    assert proposal["target_label"] == ".agents/skills/fix-date-parser/SKILL.md"
    message_id, card = services.conversations.attached[0]
    assert message_id == "m9" and card["proposal_kind"] == wr.KIND_RECORDED_SKILL and card["steps"]
    assert not (project / ".agents").exists()                              # nothing written before the OK
    with pytest.raises(wr.WorkflowRecordingError):
        wr.confirm_recorded_skill(services, proposal["id"], "u2")          # another user's proposal
    with pytest.raises(wr.WorkflowRecordingError):
        wr.confirm_recorded_skill(services, proposal["id"], "u1", text="!!!")       # no usable name
    done = wr.confirm_recorded_skill(services, proposal["id"], "u1", text="Date Fix")
    written = project / ".agents" / "skills" / "date-fix" / "SKILL.md"
    assert done["status"] == "confirmed" and done["written"] == str(written)
    skill = parse_skill_file(written.read_text(encoding="utf-8"))
    assert skill.name == "date-fix" and "# date-fix" in skill.body
    with pytest.raises(wr.WorkflowRecordingError):                         # confirmed once only
        wr.confirm_recorded_skill(services, proposal["id"], "u1")
    # Without a project: the home skills folder; an existing folder is never overwritten
    other = asyncio.run(wr.propose_recorded_skill(services, wr.Recording("c1", "u1", STARTED, None), []))
    assert other["target_label"].startswith("~/.agents/skills/")
    (tmp_path / "home" / ".agents" / "skills" / other["text"]).mkdir(parents=True)
    with pytest.raises(wr.WorkflowRecordingError):
        wr.confirm_recorded_skill(services, other["id"], "u1", home=tmp_path / "home")
    assert asyncio.run(wr.propose_recorded_skill(services, wr.Recording("c1", "u1", "2027-01-01", None), [])) is None


def test_a_recorded_coding_turn_through_the_runner(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest
    from engine.memory.proposals import proposal_store
    from tests.unit.agents.chat.test_workflow_examples import FIRST, MODEL, fix_script, make_project, runner_with_small_model
    from tests.unit.agents.strategy.test_requirements_attempts import drain

    project = make_project(tmp_path)
    runner, fake, _ = runner_with_small_model(services, project, enabled=False)

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        services.conversations.update_conversation(conversation["id"], code_folder=str(project))
        services.permissions.set_full_access(conversation["id"], True)
        recording = wr.recorder_of(services).start(conversation["id"], None, str(project))
        fake.scripts = fix_script()
        first = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message=FIRST,
                                                               model=MODEL, language="en", verification="light")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        stopped = wr.recorder_of(services).stop(conversation["id"], None)
        proposal = await wr.propose_recorded_skill(services, stopped, ["git diff"])
        fake.scripts = [{"message": {"content": "All good."}, "done": True}]
        second = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message="Thanks!",
                                                                model=MODEL, language="en")))
        return conversation, recording, proposal, first, second

    conversation, recording, proposal, first, second = asyncio.run(scenario())
    for events in (first, second):
        assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "error"]
    steps = proposal["steps"]
    assert steps[0].startswith("Ask: Fix the bug in {file_") and "Edit {file_" in " ".join(steps)
    assert any(step.startswith("Run the tests") for step in steps) and steps[-1] == "In the terminal: `git diff`"
    cards = [a for m in services.conversations.list_messages(conversation["id"]) for a in (m.get("attachments") or [])
             if a.get("proposal_kind") == wr.KIND_RECORDED_SKILL]
    assert len(cards) == 1
    assert proposal_store(services).get(proposal["id"])["status"] == "pending"
    assert not (project / ".agents").exists()
