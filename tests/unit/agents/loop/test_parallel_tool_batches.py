"""
Mixed batches of tool calls (engine/agents/loop/parallel_calls.py, agent.parallel_tools / agent.parallel_writes):
reads together, edits of DIFFERENT files together, the same file and anything with a dialog or side effects outside
files one at a time, results and events always in the model's order; parallel_writes false and project tool hooks
keep the behaviour before; a real ChatRunner turn runs a mixed batch and the next turn works.
"""

from __future__ import annotations

import asyncio

from engine.agents.loop import parallel_calls
from engine.tools.framework.base import PATH_SCOPE_READ, PATH_SCOPE_WRITE, Tool, ToolResult
from tests.unit.coding.workspace.test_agent_web_hooks import make_context, make_loop


# --------------------------------------------------------------------------- #
# Tools that record when they run
# --------------------------------------------------------------------------- #

class Tracked(Tool):
    group = "files"
    input_schema = {"type": "object", "properties": {"path": {"type": "string"}, "n": {"type": "integer"}}}

    def __init__(self, name: str, tracker: dict, read_only: bool, path_scope: str | None):
        self.name, self.tracker, self.read_only, self.path_scope = name, tracker, read_only, path_scope

    async def run(self, arguments, context):
        tracker = self.tracker
        tracker["active"] += 1
        tracker["peak"] = max(tracker["peak"], tracker["active"])
        tracker["started"].append(arguments.get("n"))
        tracker["alone"][arguments.get("n")] = tracker["active"] == 1
        await asyncio.sleep(0.02 * (6 - int(arguments.get("n", 0))))      # later calls finish first
        tracker["active"] -= 1
        tracker["alone"][arguments.get("n")] = tracker["alone"][arguments.get("n")] and tracker["active"] == 0
        return ToolResult(f"done {arguments.get('n')}")


def setup(services, tmp_path):
    tracker = {"active": 0, "peak": 0, "started": [], "alone": {}}
    tools = [Tracked("read_file", tracker, True, PATH_SCOPE_READ),
             Tracked("edit_file", tracker, False, PATH_SCOPE_WRITE), Tracked("run_shell", tracker, False, None)]
    for tool in tools:
        services.permissions.set_policy(tool.name, "auto")
    context, events = make_context(services, project_root=tmp_path)
    return make_loop(services, context, tools), tracker, events


def call(n: int, name: str, path: str = "") -> dict:
    return {"id": f"c{n}", "name": name, "arguments": {"n": n, **({"path": path} if path else {})}}


def run(loop, calls):
    asyncio.run(loop._execute_tool_calls(calls))


def names(groups):
    return [[c["id"] for c in group] for group in groups]


# --------------------------------------------------------------------------- #
# Groups and order
# --------------------------------------------------------------------------- #

def test_reads_and_edits_of_different_files_run_together_in_the_models_order(services, tmp_path):
    loop, tracker, events = setup(services, tmp_path)
    calls = [call(0, "read_file", "a.py"), call(1, "edit_file", "b.py"), call(2, "edit_file", "c.py"),
             call(3, "read_file", "d.py")]
    assert names(parallel_calls.plan_groups(loop, calls, 4)) == [["c0", "c1", "c2", "c3"]]
    run(loop, calls)
    assert tracker["peak"] == 4
    tool_messages = [m["content"] for m in loop._transcript._messages if m["role"] == "tool"]
    assert tool_messages == ["done 0", "done 1", "done 2", "done 3"]                 # the model's order
    ends = [e.data["call_id"] for e in events if e.type == "tool_result"]
    starts = [e.data["call_id"] for e in events if e.type == "tool_call"]
    assert starts == ends == ["c0", "c1", "c2", "c3"]


def test_edits_of_the_same_file_run_one_after_the_other_in_order(services, tmp_path):
    loop, tracker, _ = setup(services, tmp_path)
    calls = [call(0, "edit_file", "a.py"), call(1, "edit_file", "b.py"), call(2, "edit_file", "a.py")]
    assert names(parallel_calls.plan_groups(loop, calls, 4)) == [["c0", "c1"], ["c2"]]
    run(loop, calls)
    assert tracker["started"] == [0, 1, 2] and tracker["alone"][2]
    # The same file reached by another spelling is the same file
    same = [call(0, "edit_file", "a.py"), call(1, "edit_file", str(tmp_path / "a.py"))]
    assert names(parallel_calls.plan_groups(loop, same, 4)) == [["c0"], ["c1"]]


def test_a_read_of_a_file_being_written_waits(services, tmp_path):
    loop, _, _ = setup(services, tmp_path)
    calls = [call(0, "edit_file", "a.py"), call(1, "read_file", "a.py"), call(2, "read_file", "b.py")]
    assert names(parallel_calls.plan_groups(loop, calls, 4)) == [["c0"], ["c1", "c2"]]
    folder = [call(0, "read_file", "."), call(1, "edit_file", "a.py")]               # the folder holds the file
    assert names(parallel_calls.plan_groups(loop, folder, 4)) == [["c0"], ["c1"]]


def test_commands_and_dialogs_split_the_batch(services, tmp_path):
    loop, tracker, _ = setup(services, tmp_path)
    calls = [call(0, "read_file", "a.py"), call(1, "read_file", "b.py"), call(2, "run_shell"),
             call(3, "edit_file", "c.py"), call(4, "read_file", "d.py")]
    assert names(parallel_calls.plan_groups(loop, calls, 4)) == [["c0", "c1"], ["c2"], ["c3", "c4"]]
    run(loop, calls)
    assert tracker["alone"][2] and tracker["peak"] == 2
    # A call that needs a dialog (policy ask) is a group of its own, the others around it still run together
    services.permissions.set_policy("edit_file", "ask")
    assert names(parallel_calls.plan_groups(loop, calls, 4)) == [["c0", "c1"], ["c2"], ["c3"], ["c4"]]
    services.permissions.set_policy("edit_file", "auto")
    services.permissions.set_policy("read_file", "ask")
    edits = [call(0, "edit_file", "a.py"), call(1, "read_file", "b.py"), call(2, "edit_file", "c.py")]
    assert names(parallel_calls.plan_groups(loop, edits, 4)) == [["c0"], ["c1"], ["c2"]]


def test_an_edit_with_an_unknown_target_runs_alone(services, tmp_path):
    loop, _, _ = setup(services, tmp_path)
    calls = [call(0, "edit_file", "a.py"), call(1, "edit_file"), call(2, "edit_file", "b.py")]
    assert names(parallel_calls.plan_groups(loop, calls, 4)) == [["c0"], ["c1"], ["c2"]]


# --------------------------------------------------------------------------- #
# Settings and hooks
# --------------------------------------------------------------------------- #

def test_parallel_writes_off_is_the_behaviour_before(services, tmp_path):
    loop, tracker, _ = setup(services, tmp_path)
    services.settings.agent.parallel_writes = False
    mixed = [call(0, "read_file", "a.py"), call(1, "read_file", "b.py"), call(2, "edit_file", "c.py")]
    assert names(parallel_calls.plan_groups(loop, mixed, 4)) == [["c0"], ["c1"], ["c2"]]
    run(loop, mixed)
    assert tracker["peak"] == 1
    reads = [call(n, "read_file", f"{n}.py") for n in range(3)]
    assert names(parallel_calls.plan_groups(loop, reads, 4)) == [["c0", "c1", "c2"]]


def test_the_limit_and_its_old_name(services, tmp_path):
    loop, tracker, _ = setup(services, tmp_path)
    calls = [call(n, "edit_file", f"{n}.py") for n in range(4)]
    services.settings.agent.parallel_tools = 2
    run(loop, calls)
    assert tracker["peak"] == 2
    services.settings.agent.parallel_tools = 4
    services.settings.agent.parallel_read_only_tools = 1                # the old name, when set, still decides
    tracker["peak"] = 0
    run(loop, calls)
    assert tracker["peak"] == 1


def test_tool_hooks_keep_every_call_alone(services, tmp_path):
    loop, tracker, _ = setup(services, tmp_path)
    loop._tool_hooks_present = lambda: True
    run(loop, [call(0, "read_file", "a.py"), call(1, "read_file", "b.py"), call(2, "edit_file", "c.py")])
    assert tracker["peak"] == 1 and tracker["started"] == [0, 1, 2]


# --------------------------------------------------------------------------- #
# Through the real ChatRunner: a mixed batch, then a second turn
# --------------------------------------------------------------------------- #

def test_chat_turn_with_a_mixed_batch_then_a_second_turn(services, tmp_path, monkeypatch):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.chat.test_workflow_examples import MODEL, make_project, runner_with_small_model
    from tests.unit.agents.strategy.test_requirements_attempts import drain

    project = make_project(tmp_path)
    runner, fake, _ = runner_with_small_model(services, project, enabled=False)
    services.settings.agent.harness_delegation = "off"
    planned = []
    original = parallel_calls.plan_groups

    def spy(loop, calls, limit):
        groups = original(loop, calls, limit)
        planned.append(names(groups))
        return groups

    monkeypatch.setattr(parallel_calls, "plan_groups", spy)
    conversation = services.conversations.create_conversation(model=MODEL)
    services.conversations.update_conversation(conversation["id"], code_folder=str(project))
    batch = [("read_file", {"path": "calc.py"}), ("write_file", {"path": "one.py", "content": "ONE = 1\n"}),
             ("write_file", {"path": "two.py", "content": "TWO = 2\n"})]
    fake.scripts = [{"message": {"content": "", "tool_calls": [{"function": {"name": n, "arguments": a}}
                                                               for n, a in batch]}, "done": True},
                    {"message": {"content": "Wrote one.py and two.py."}, "done": True}]
    events = asyncio.run(drain(runner.stream_turn(ChatTurnRequest(
        conversation_id=conversation["id"], message="Create one.py and two.py with a constant each",
        model=MODEL, language="en", verification="off"))))
    assert (project / "one.py").read_text() == "ONE = 1\n" and (project / "two.py").read_text() == "TWO = 2\n"
    assert any(len(groups) == 1 and len(groups[0]) == 3 for groups in planned)        # one concurrent group
    calls = next(m["tool_calls"] for m in services.conversations.list_messages(conversation["id"]) if m["tool_calls"])
    results = [e["call_id"] for e in events if e.get("type") == "tool_result"]
    assert results == [c["id"] for c in calls]                                      # the model's order
    messages = services.conversations.list_messages(conversation["id"])
    stored = [m["tool_call_id"] for m in messages if m["role"] == "tool"]
    assert stored == [c["id"] for c in calls]
    fake.scripts = [{"message": {"content": "The files are one.py and two.py."}, "done": True}]
    second = asyncio.run(drain(runner.stream_turn(ChatTurnRequest(
        conversation_id=conversation["id"], message="Which files did you create?", model=MODEL, language="en",
        verification="off"))))
    assert any(e.get("type") == "done" for e in second)
    assert services.conversations.list_messages(conversation["id"])[-1]["content"].startswith("The files are")
