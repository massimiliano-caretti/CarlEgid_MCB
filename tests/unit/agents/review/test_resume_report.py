"""
"What is missing and how to resume" (launch report point 6, engine/agents/review/resume_report.py): the section of a
coding turn that did not finish, built from what the turn recorded, in the delivery report and the Run view.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from engine.agents.modes.requirements import Requirement, RequirementSet
from engine.agents.review import resume_report
from engine.agents.runs import task_store as ts
from engine.agents.runs.turn_journal import is_continue_message
from engine.api.contracts.chat import RunView
from engine.api.routes.chat import runs as routes_runs
from engine.tools.framework.base import ToolResult

FAILED_RUN = ("Tests (pytest): THERE ARE FAILURES - 3 passed, 1 failed, 0 errors, 0 skipped\n"
              "[1] tests/test_calc.py::test_sub\n    assert 1 == 2\n")


def _requirements(*statuses):
    return {"items": [{"id": index + 1, "text": f"requirement {index + 1}", "status": status}
                      for index, status in enumerate(statuses)]}


def _tool(name, arguments, ok=True, denied=False, output=""):
    return {"kind": "tool", "name": name, "arguments": json.dumps(arguments), "ok": ok, "denied": denied,
            "output_head": output}


def test_a_completed_turn_has_no_resume_section():
    state = {"requirements": _requirements("met", "met"), "files_changed": ["calc.py"],
             "todos": [{"id": "1", "text": "write sub()", "status": "done"}]}
    timeline = [_tool("run_shell", {"command": "make"}, ok=False), _tool("run_shell", {"command": "make"}),
                {"kind": "test", "command": "pytest", "ok": True, "failing": []}]
    assert resume_report.build({"status": ts.FINISHED}, state, timeline) is None
    assert resume_report.build({"status": ts.FINISHED}, state, timeline, {"status": "passed"}) is None
    assert resume_report.build({"status": ts.RUNNING}, state, timeline) is None           # still working
    assert resume_report.build({"status": ts.QUESTION}, state, timeline) is None          # waiting for the answer
    # A finished turn that changed nothing: a failing test run is the answer, not missing work
    failing = [{"kind": "test", "command": "pytest", "ok": False, "failing": ["t::x"]}]
    assert resume_report.build({"status": ts.FINISHED}, {}, failing) is None


def test_step_limit_names_unmet_requirements_todos_and_the_failing_test():
    state = {"requirements": _requirements("met", "unmet", "unchecked"), "files_changed": ["calc.py"],
             "todos": [{"id": "1", "text": "add sub()", "status": "done"},
                       {"id": "2", "text": "test sub()", "status": "in_progress"}]}
    timeline = [_tool("write_file", {"path": "calc.py"}),
                {"kind": "test", "command": "python -m pytest -q", "ok": False,
                 "failing": ["tests/test_calc.py::test_sub"], "summary": "1 failed, 3 passed"},
                {"kind": "decision", "type": "step_limit", "text": "I reached the limit of 8 steps"}]
    section = resume_report.build({"status": ts.STEP_LIMIT, "stop_detail": ""}, state, timeline)
    assert section["reason"] == ts.STEP_LIMIT and section["detail"] == "I reached the limit of 8 steps"
    assert [(row["text"], row["status"]) for row in section["requirements"]] == [("requirement 2", "unmet"),
                                                                                  ("requirement 3", "unchecked")]
    assert [row["text"] for row in section["todos"]] == ["test sub()"]
    assert section["failing"] == {"kind": "test", "command": "python -m pytest -q",
                                  "failing": ["tests/test_calc.py::test_sub"], "output": "1 failed, 3 passed"}
    step = section["next_step"]
    assert step["action"] == "continue" and step["message"].startswith(resume_report.CONTINUE_MESSAGE)
    assert "tests/test_calc.py::test_sub" in step["message"] and "2. requirement 2" in step["message"]
    assert "requirement 3" not in step["message"]                     # unmet ones first: the unchecked wait
    json.dumps(section)
    assert section["latest"] is True


def test_finished_turn_with_failing_tests_or_unmet_requirements_is_not_complete():
    timeline = [{"kind": "test", "command": "pytest", "ok": False, "failing": ["t::a"]}]
    failing = resume_report.build({"status": ts.FINISHED}, {"files_changed": ["a.py"]}, timeline)
    assert failing["reason"] == "tests_failing" and failing["failing"]["failing"] == ["t::a"]
    # The evidence says the tests were not run after the last change: that is a limit, not "tests failing"
    assert resume_report.build({"status": ts.FINISHED}, {"files_changed": ["a.py"]}, timeline, {"status": "stale"}) is None
    unmet = resume_report.build({"status": ts.FINISHED}, {"requirements": _requirements("met", "unmet")}, [])
    assert unmet["reason"] == "requirements_unmet" and unmet["requirements"][0]["text"] == "requirement 2"


def test_denied_calls_are_listed_and_the_next_step_asks_to_allow_them():
    timeline = [_tool("run_shell", {"command": "rm -rf build"}, ok=False, denied=True),
                _tool("run_shell", {"command": "rm -rf build"}, ok=False, denied=True),        # listed once
                _tool("read_file", {"path": "a.py"})]
    section = resume_report.build({"status": ts.FINISHED}, {}, timeline)
    assert section["reason"] == "permission_denied"
    assert section["denied"] == [{"tool": "run_shell", "arguments": '{"command": "rm -rf build"}'}]
    assert section["failing"] is None                                   # a refused call is not a failing command
    assert section["next_step"]["action"] == "allow_and_continue" and "run_shell" in section["next_step"]["message"]
    stopped = resume_report.build({"status": ts.USER_STOP}, {}, timeline)
    assert stopped["reason"] == ts.USER_STOP and stopped["denied"]


def test_last_failing_command_not_fixed_later_and_the_error_detail():
    timeline = [_tool("run_shell", {"command": "make"}, ok=False, output="make: *** [all] Error 2"),
                _tool("run_shell", {"command": "npm run build"}, ok=False), _tool("run_shell", {"command": "npm run build"}),
                {"kind": "error", "text": "OllamaError: model crashed"}]
    section = resume_report.build({"status": ts.ERROR}, {}, timeline)
    assert section["failing"]["kind"] == "command" and "make" in section["failing"]["command"]
    assert section["failing"]["output"] == "make: *** [all] Error 2"
    assert section["detail"] == "OllamaError: model crashed"
    assert "The last command failed" in section["next_step"]["message"]


def test_an_interrupted_run_resumes_with_the_words_the_journal_recognises():
    state = {"pending_side_effects": [{"tool": "deploy", "arguments": '{"target": "staging"}', "signature": "x",
                                       "started_at": "2026-12-07T10:00:00Z"}]}
    section = resume_report.build({"status": ts.CRASH}, state, [], latest=False)
    assert section["pending"] == [{"tool": "deploy", "arguments": '{"target": "staging"}',
                                   "started_at": "2026-12-07T10:00:00Z"}]
    assert section["next_step"] == {"action": "resume", "message": resume_report.CONTINUE_MESSAGE}
    assert is_continue_message(section["next_step"]["message"]) and section["latest"] is False
    assert resume_report.build({"status": ts.CRASH}, {"requirements": "broken"}, None)["requirements"] == []


def test_run_view_serves_the_resume_section_of_a_stored_run(services):
    chat = services.conversations.create_conversation(model="m-test")
    user = services.conversations.add_message(chat["id"], "user", "add sub() and its test")
    store = ts.TaskStore(services.database)
    services.task_store = store
    run_id = store.begin_run(chat["id"], None, request_text="add sub() and its test", request_seq=user["seq"],
                             request_message_id=user["id"])
    recorder = ts.TaskRecorder(store, run_id, chat["id"])
    loop = SimpleNamespace(requirements=RequirementSet([Requirement(1, "add sub()"), Requirement(2, "test sub()")]),
                           attempts=None, debug=None, modified_files=[], _analysis="", verification=None,
                           last_test_ok=None, stop_reason="step_limit")
    loop.requirements.items[0].status, loop.requirements.items[1].status = "met", "unmet"
    recorder.tool_finished({"id": "c1", "name": "run_tests", "arguments": {}}, ToolResult(output=FAILED_RUN, ok=False))
    recorder.tool_finished({"id": "c2", "name": "run_shell", "arguments": {"command": "git push"}},
                           ToolResult(output="Permission denied by the user", ok=False), denied=True)

    at_end = resume_report.for_turn(loop, recorder)                      # what the delivery report attaches
    assert at_end["reason"] == ts.STEP_LIMIT and at_end["failing"]["failing"] == ["tests/test_calc.py::test_sub"]
    assert [row["text"] for row in at_end["requirements"]] == ["test sub()"] and at_end["denied"][0]["tool"] == "run_shell"
    assert resume_report.for_turn(loop, SimpleNamespace(store=None)) is None

    recorder.finish(ts.STEP_LIMIT, "", loop)
    view = routes_runs.run_view(services, chat["id"], run_id)
    resume = view["resume"]
    assert resume["status"] == ts.STEP_LIMIT and resume["latest"] is True
    assert resume["failing"]["kind"] == "test" and resume["denied"] == at_end["denied"]
    assert "test sub()" in resume["next_step"]["message"]
    assert RunView.model_validate(view).resume.next_step.action == "allow_and_continue"
    # A later turn: the run is no longer the chat's last one (Continue is not offered for it)
    services.conversations.add_message(chat["id"], "assistant", "I reached the limit of 8 steps.", model="m-test")
    services.conversations.add_message(chat["id"], "user", "something else")
    assert routes_runs.run_view(services, chat["id"], run_id)["resume"]["latest"] is False


def test_run_view_of_a_finished_turn_has_no_resume_section(services):
    chat = services.conversations.create_conversation(model="m-test")
    services.conversations.add_message(chat["id"], "user", "hello")
    answer = services.conversations.add_message(chat["id"], "assistant", "hi", model="m-test")
    run_id = routes_runs.run_id_for_message(services, chat["id"], answer["id"])
    assert routes_runs.run_view(services, chat["id"], run_id)["resume"] is None


def test_attach_delivery_report_for_a_blocked_turn_without_changed_files(services, monkeypatch):
    from engine.agents.review import coordinator, delivery

    chat = services.conversations.create_conversation(model="m-test")
    store = ts.TaskStore(services.database)
    run_id = store.begin_run(chat["id"], None, request_text="fix the build")
    recorder = ts.TaskRecorder(store, run_id, chat["id"])
    attached = []

    async def attach_card(_services, _conversation, card, _emit):
        attached.append(card)
    monkeypatch.setattr(coordinator, "attach_card", attach_card)
    loop = SimpleNamespace(requirements=None, attempts=None, debug=None, modified_files=[], _analysis="",
                           verification=None, last_test_ok=None, stop_reason="", tool_log=[], tool_outputs=[],
                           turn_review=None)
    context = SimpleNamespace(conversation_id=chat["id"], project_root=None, code_root=None, extra_roots=())
    services_view = SimpleNamespace(checkpoints=None, working_memory=SimpleNamespace(get=lambda cid: ""))

    async def attach():
        return await delivery.attach_delivery_report(services_view, loop, context, "fix the build", None, recorder)

    assert asyncio.run(attach()) is None and attached == []              # finished, nothing changed: no card
    loop.stop_reason = ts.STEP_LIMIT
    report = asyncio.run(attach())
    assert report["files"] == [] and report["resume"]["reason"] == ts.STEP_LIMIT and attached == [report]
