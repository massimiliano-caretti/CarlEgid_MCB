"""
PC-8 A5: each worker of a project inside its perimeter. Its tools are the intersection of the user's limits, the
project's ceiling and its task's list; an empty intersection is NO tool (never every tool); a call outside it is
refused naming the rule. The project's network rule refuses the web tools, a read-only role keeps no change, the
user's plan mode holds for the workers, and with permissions.remote_model off a task whose model is remote is
blocked before anything is sent (never replanned) while the remote gate refuses any later remote request.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.agents.loop.tool_hooks import ToolHooksMixin
from engine.agents.projects.concurrency import Gate
from engine.agents.projects import perimeter, workers
from engine.agents.projects.handoff import Budget, RoleResult
from engine.agents.projects.model import Permissions, Project, Task
from engine.agents.projects.roles import Assignment, TaskRun
from engine.security.privacy.never_leaves import flag_of_context
from tests.unit.agents.projects.test_workers import project_of  # noqa: F401


def _task(tools=(), role="implementer") -> Task:
    return Task(project_id="p", id="t", seq=1, title="t", role=role, tools=list(tools))


def _project(**permissions) -> Project:
    return Project(id="p", title="t", goal="g", permissions=Permissions.from_dict(permissions))


def test_an_empty_intersection_is_no_tool_never_every_tool():
    ceiling = Permissions(tools=["read_*"])
    assert ceiling.narrow(["write_file"]) == [] and Permissions().narrow([]) is None
    layers = perimeter.rules(None, _project(tools=["read_*"]), _task(["write_file"]))
    assert perimeter.listing(layers) == ()
    assert "the project's ceiling (permissions.tools) and the tools of task t" in perimeter.none_because(layers)
    assert "refused by the project's ceiling" in perimeter.refusal("write_file", layers)
    assert perimeter.listing(perimeter.rules(None, _project(), _task())) is None          # no limit at all


def test_the_tools_are_the_users_the_projects_and_the_tasks_at_once_and_the_refusal_names_the_rule():
    layers = perimeter.rules(("read_file", "grep"), _project(tools=["read_*", "write_*"]),
                             _task(["read_file", "write_file"]))
    assert perimeter.listing(layers) == ("read_file",)
    assert perimeter.refusal("read_file", layers) == ""
    assert "your chat's allowed tools" in perimeter.refusal("write_file", layers)
    assert "the project's ceiling" in perimeter.refusal("grep", layers)


def test_the_network_rule_refuses_the_web_tools_at_every_call():
    layers = perimeter.rules(None, _project(network="off"), _task())
    assert perimeter.listing(layers) is None and perimeter.refusal("read_file", layers) == ""
    assert "network rule (permissions.network: off)" in perimeter.refusal("web_search", layers)
    hooks = ToolHooksMixin.__new__(ToolHooksMixin)
    hooks._ctx = SimpleNamespace(tool_rules=layers, allowed_tools=None)
    assert "permissions.network: off" in hooks._invocation_refusal("fetch_webpage")
    assert hooks._invocation_refusal("read_file") == ""


def test_the_brief_says_no_tool_and_no_web_explicitly():
    lines = perimeter.brief_lines(_project(tools=["read_*"], network="off", remote_model="off"), _task(["write_file"]))
    assert lines[0].startswith("Tools allowed: none (no tool is in")
    assert "No web tools" in lines[1] and "never" not in lines[1] and "leaves this computer" in lines[2]


def test_a_reading_role_keeps_no_change_and_the_users_plan_mode_holds():
    assert perimeter.dropped_writes(_task(role="reviewer"), ["a.py"]).startswith(perimeter.BLOCKER)
    assert perimeter.dropped_writes(_task(role="implementer"), ["a.py"]) == ""
    assert perimeter.plan_mode(True, _project()) == "your chat is in plan mode"
    assert "read-only" in perimeter.plan_mode(False, _project(mode="read_only"))
    assert perimeter.plan_mode(False, _project()) == ""


def test_the_project_rule_keeps_everything_on_this_computer():
    remote = SimpleNamespace(is_remote=lambda name: name.endswith("@cloud"))
    services = SimpleNamespace(remote_models=remote)
    assert perimeter.remote_refusal(services, _project(remote_model="off"), "qwen3.5:9b") == ""
    assert "permissions.remote_model: off" in perimeter.remote_refusal(services, _project(remote_model="off"),
                                                                       "big@cloud")
    assert perimeter.remote_refusal(services, _project(), "big@cloud") == ""
    flag = flag_of_context(SimpleNamespace(local_only_rule="the project's rule permissions.remote_model: off"))
    assert flag.flagged and flag.where == "the project's rule permissions.remote_model: off"


def test_a_worker_runs_inside_the_intersection(services, project_of):  # noqa: F811
    project, _, seen = project_of([{"id": "a", "title": "Write a", "role": "implementer", "files": ["a.py"],
                                    "tools": ["write_file"]}], permissions={"tools": ["read_*"]})
    from engine.agents.projects.store import ProjectStore

    task = ProjectStore(services.database).task(project.id, "a")
    run = TaskRun(project, task, Assignment("implementer", "coder", "implementer"), Gate(), Budget())
    asyncio.run(workers.executor_for(services, project)(type("B", (), {"render": lambda self: "Write a"})(), run))
    assert seen[0]["tools"] == (), "an empty intersection gave the worker every tool"


def test_a_remote_model_blocks_the_task_before_anything_is_sent(services, project_of, monkeypatch):  # noqa: F811
    project, _, seen = project_of([{"id": "a", "title": "Write a", "role": "implementer", "files": ["a.py"]}],
                                  permissions={"remote_model": "off"})
    monkeypatch.setattr(services, "remote_models", SimpleNamespace(is_remote=lambda name: name == "big@cloud"),
                        raising=False)
    from engine.agents.projects.store import ProjectStore

    project.model = "big@cloud"
    task = ProjectStore(services.database).task(project.id, "a")
    run = TaskRun(project, task, Assignment("implementer", "coder", "implementer"), Gate(), Budget())
    execution = asyncio.run(workers.executor_for(services, project)(
        type("B", (), {"render": lambda self: "Write a"})(), run))
    result = RoleResult.from_text(execution.text)
    assert seen == [] and result.status == "blocked" and result.blockers[0].startswith(perimeter.BLOCKER)


def test_a_rules_refusal_is_never_replanned(services, project_of):  # noqa: F811
    from engine.agents.projects.coordinator import Coordinator
    from engine.agents.projects.roles import Execution
    from engine.agents.projects.store import ProjectStore

    project, _, _ = project_of([{"id": "a", "title": "Write a", "role": "implementer", "files": ["a.py"]}])
    store = ProjectStore(services.database)

    async def refused(brief, run):
        why = perimeter.BLOCKER + "big@cloud is a remote model"
        return Execution(text=workers.result_block("blocked", "Not run", [], [why]), ok=True)

    finished = asyncio.run(Coordinator(store, project.id, refused, known=lambda name: False).run())
    task = store.task(finished.id, "a")
    assert task.status == "blocked" and task.replans == 0 and task.note.startswith(perimeter.BLOCKER)
    assert not any(d.kind == "replan" for d in store.decisions(finished.id))
