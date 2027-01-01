"""
Package installs always ask (agent.confirm_installs, on by default): apt / pip / npm... through run_shell,
shell_session, run_python and install_package show the dialog EVERY time, naming the packages and the manager, even
with full access, "always allow", grants or an "auto" policy; reads of the package managers (apt list, pip show) do
not; unattended runs (scheduled tasks) refuse them even when the task granted the tool; off = the previous behaviour.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from engine.security.permissions.permission_manager import INSTALL_FIELD, PermissionManager
from tests.unit.security.permissions.test_sandbox_and_impact import tool_context


def run(coro):
    return asyncio.run(coro)


class Dialogs:
    """An emit that records the permission requests and answers them with the queued decisions (default deny)."""

    def __init__(self, manager, *decisions):
        self.manager, self.decisions, self.requests = manager, list(decisions), []

    async def __call__(self, event):
        if event.type == "permission_request":
            self.requests.append(event)
            self.manager.resolve(event.data["request_id"], self.decisions.pop(0) if self.decisions else "deny")


def ask(services, context, emit, tool, arguments):
    """The loop's permission path for one call: path rules (impact note), then the manager's request."""
    check = services.path_rules.check(tool, arguments, context)
    assert check.refusal is None, check.refusal
    return run(services.permissions.request(context.conversation_id, tool.name, arguments,
                                            tool.permission_summary(arguments), emit, rule_action=check.rule_action))


@pytest.fixture()
def shell(services, tmp_path):
    from engine.tools.code.execution import RunShellTool

    project = tmp_path / "proj"
    project.mkdir()
    services.permissions.set_policy("run_shell", "auto")
    return RunShellTool(), project


def test_apt_get_install_asks_even_with_full_access(services, shell):
    tool, project = shell
    dialogs = Dialogs(services.permissions, "allow_always", "allow_once")
    context = tool_context(services, project, emit=dialogs)
    services.permissions.set_full_access(context.conversation_id, True)
    arguments = {"command": "apt-get update && apt-get install -y lm-sensors"}
    assert ask(services, context, dialogs, tool, arguments)
    request = dialogs.requests[0].data
    assert "lm-sensors" in request["warning"] and "apt-get" in request["warning"]
    assert request[INSTALL_FIELD] == {"managers": ["apt-get"], "packages": ["lm-sensors"]}
    assert request["impact"]["grants"] == [] and not request.get("folder")      # nothing to remember
    # "Always allow" was answered: it is not remembered for installs, the next install asks again
    assert ask(services, context, dialogs, tool, {"command": "sudo apt install lm-sensors"})
    assert len(dialogs.requests) == 2
    # The approval reaches the sandbox as usual (the network of the install is opened)
    approval = services.permissions.take_approval(context.conversation_id, tool.name,
                                                  {"command": "sudo apt install lm-sensors"})
    assert approval is not None and approval.approved


def test_pip_install_inside_run_shell_asks_and_grants_do_not_cover_it(services, shell):
    tool, project = shell
    dialogs = Dialogs(services.permissions, "allow_hour", "deny")
    context = tool_context(services, project, emit=dialogs)
    services.permissions.begin_turn(context.conversation_id)
    services.permissions._chat_grants.setdefault(context.conversation_id, set()).add("run_shell")
    assert ask(services, context, dialogs, tool, {"command": "pip install requests"})
    assert not ask(services, context, dialogs, tool, {"command": "python -m pip install requests"})
    assert len(dialogs.requests) == 2 and "requests" in dialogs.requests[1].data["warning"]
    assert not services.permissions.grants.active(None)                          # allow_hour not saved


@pytest.mark.parametrize("command", ["apt list --installed", "pip show requests", "dpkg -l | grep sensors",
                                     "npm ls", "echo pip install x"])
def test_package_manager_reads_do_not_ask(services, shell, command):
    tool, project = shell
    dialogs = Dialogs(services.permissions)
    context = tool_context(services, project, emit=dialogs)
    services.permissions.set_full_access(context.conversation_id, True)
    assert ask(services, context, dialogs, tool, {"command": command})
    assert not dialogs.requests


def test_install_package_tool_always_asks(services):
    from engine.tools.code.execution import InstallPackageTool

    tool = InstallPackageTool()
    manager = services.permissions
    dialogs = Dialogs(manager, "allow_always", "deny")
    context = tool_context(services, None, emit=dialogs)
    manager.set_full_access(context.conversation_id, True)
    manager.set_policy("install_package", "auto")
    assert ask(services, context, dialogs, tool, {"packages": ["rembg"]})
    assert not ask(services, context, dialogs, tool, {"packages": ["rembg"]})
    assert [r.data[INSTALL_FIELD]["packages"] for r in dialogs.requests] == [["rembg"], ["rembg"]]


def test_setting_off_is_the_previous_behaviour(services, shell):
    tool, project = shell
    manager = PermissionManager({"run_shell": "auto", "install_package": "ask"}, confirm_installs=False)
    services.permissions = manager
    dialogs = Dialogs(manager)
    context = tool_context(services, project, emit=dialogs)
    manager.set_full_access(context.conversation_id, True)
    assert ask(services, context, dialogs, tool, {"command": "apt-get install -y lm-sensors"})
    assert ask(services, context, dialogs, tool, {"command": "pip install requests"})
    run(manager.request(context.conversation_id, "install_package", {"packages": ["x"]}, "s", dialogs))
    assert not dialogs.requests                                                  # full access approves, as before


def test_services_read_the_setting(services):
    assert services.settings.agent.confirm_installs is True
    assert services.permissions.confirm_installs is True


def test_scheduled_task_refuses_installs_even_with_the_tool_granted(services):
    """An unattended run: the task's allowed_tools answer its dialogs, never an install's."""
    from engine.assistant.scheduler.scheduler_service import RunningJob, SchedulerService

    outcome = {}

    class Runner:
        async def stream_turn(self, request):
            queue: asyncio.Queue = asyncio.Queue()

            async def emit(event):
                if event.type == "permission_request":
                    await queue.put(event)
            for name, arguments in (("install_package", {"packages": ["lm-sensors"]}), ("run_shell", {"command": "ls"})):
                task = asyncio.ensure_future(services.permissions.request(
                    request.conversation_id, name, arguments, "summary", emit))
                event = await queue.get()
                yield event.to_sse()
                outcome[name] = await task
            yield "data: " + json.dumps({"type": "token", "text": "done"}) + "\n\n"
            yield "data: " + json.dumps({"type": "done"}) + "\n\n"           # the end every real stream has

    services.permissions.set_policy("run_shell", "ask")
    scheduler = SchedulerService(services, None)
    scheduler._runner = Runner()
    run(scheduler.run_agent_task({"conversation_id": None, "title": "Sensors", "user_id": None,
                                  "prompt": "Check the CPU temperature", "allowed_tools": ["install_package", "run_shell"]},
                                 RunningJob("t1", "Sensors", "agent", None)))
    assert outcome == {"install_package": False, "run_shell": True}


# --------------------------------------------------------------------------- #
# Through the real ChatRunner (multi-turn, scripted model, full access)
# --------------------------------------------------------------------------- #

def test_chat_turns_install_asks_under_full_access_and_the_model_is_told(services, tmp_path, monkeypatch):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.chat.test_workflow_examples import MODEL, call, make_project, runner_with_small_model

    project = make_project(tmp_path)
    runner, fake, _ = runner_with_small_model(services, project)

    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("run_shell", "read_file")]
    services.tool_selector.select = select
    services.permissions.set_policy("run_shell", "auto")
    conversation = services.conversations.create_conversation(model=MODEL)
    services.conversations.update_conversation(conversation["id"], code_folder=str(project))
    requests: list[dict] = []

    async def drain(stream):
        events = []
        async for sse in stream:
            event = json.loads(sse[6:])
            events.append(event)
            if event["type"] == "permission_request":
                requests.append(event)
                services.permissions.resolve(event["request_id"], "deny")
        return events

    def turn(message, script):
        fake.scripts = list(script)
        return asyncio.run(drain(runner.stream_turn(ChatTurnRequest(
            conversation_id=conversation["id"], message=message, model=MODEL, language="en", verification="light",
            full_access=True))))

    turn("What is the CPU temperature?", [call("run_shell", command="apt-get install -y lm-sensors"),
                                          {"message": {"content": "I could not install it."}, "done": True}])
    assert len(requests) == 1 and requests[0]["tool"] == "run_shell" and requests[0][INSTALL_FIELD]["packages"] == ["lm-sensors"]
    tool_results = [m for m in fake.calls[-1] if m.get("role") == "tool"]
    assert tool_results and "was NOT approved" in str(tool_results[-1]["content"])
    # Next turn of the same chat: an ordinary command under full access runs without a dialog, as before
    turn("now list the folder", [call("run_shell", command="echo ok"),
                                 {"message": {"content": "Listed."}, "done": True}])
    assert len(requests) == 1
