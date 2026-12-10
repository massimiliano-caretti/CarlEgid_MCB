"""
A chat bound to a remote workspace through the real ChatRunner (fake model, FAKE ssh transport: the remote scripts
run in a local sh, tests/support/remote_ssh.py), over two turns:

  turn 1  read_file + edit_file of a remote file: the remote file changes, nothing local is written, the turn note
          says the workspace is remote, the tools offered are the same definitions as in a local chat;
  turn 2  run_tests runs remotely and ASKS even with full access on (the dialog is answered), then a run_shell the
          user denies does not run; the restore point of turn 1 is listed.
Plus the HTTP routes: owner only, the unknown host answered with its fingerprint, then bound.
"""

from __future__ import annotations

import asyncio
import json

from tests.support.remote_ssh import SERVER_KEY, install, trust
from tests.unit.agents.loop.test_tools_turns import MODEL, offline_runner, tool_call

REMOTE_TOOLS = ("read_file", "edit_file", "run_tests", "run_shell")


def _remote_project(tmp_path):
    root = tmp_path / "remote" / "calc"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    (root / "Makefile").write_text("test:\n\t@grep -q 'a + b' pkg/calc.py && echo '1 passed' || "
                                   "{ echo '1 failed'; exit 1; }\n", encoding="utf-8")
    return root


async def _answered(stream, services, answers: list[str], asked: list[dict]):
    """The turn's events; each permission dialog is answered with the next of `answers`."""
    events = []
    async for sse in stream:
        event = json.loads(sse[6:])
        events.append(event)
        if event["type"] == "permission_request":
            asked.append(event)
            services.permissions.resolve(event["request_id"], answers.pop(0))
    return events


def test_two_turns_edit_a_remote_file_and_run_the_remote_tests(services, isolated_settings, tmp_path, monkeypatch):
    from engine.agents.chat.runner import ChatTurnRequest
    from engine.coding.remote import binding
    from engine.security.permissions import permission_manager

    monkeypatch.setattr(permission_manager, "PERMISSION_TIMEOUT_S", 5)
    made = install(monkeypatch, isolated_settings, tmp_path)
    trust(isolated_settings)
    root = _remote_project(tmp_path)
    runner, fake = offline_runner(services)

    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in REMOTE_TOOLS]

    services.tool_selector.select = select
    asked: list[dict] = []

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL, user_id=None)
        await binding.bind(services, conversation, f"ssh://max@build{root}")
        services.permissions.set_full_access(conversation["id"], True)       # PC-3.3: same rules as local
        fake.scripts = [tool_call("read_file", path="pkg/calc.py"),
                        tool_call("edit_file", path="pkg/calc.py", old_text="a - b", new_text="a + b"),
                        {"message": {"content": "Fixed add."}, "done": True}]
        first = await _answered(runner.stream_turn(ChatTurnRequest(
            conversation_id=conversation["id"], message="Fix add in pkg/calc.py on the server.", model=MODEL,
            language="en", verification="off")), services, [], asked)
        turn_1 = list(fake.requests)
        fake.scripts = [tool_call("run_tests"), tool_call("run_shell", command="rm -rf pkg"),
                        {"message": {"content": "Tests pass."}, "done": True}]
        second = await _answered(runner.stream_turn(ChatTurnRequest(
            conversation_id=conversation["id"], message="Run the tests there.", model=MODEL, language="en",
            verification="off")), services, ["deny"], asked)
        await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation["id"], first, second, turn_1, fake.requests[len(turn_1):]

    conversation_id, first, second, turn_1, turn_2 = asyncio.run(scenario())
    assert first[-1]["type"] == "done" and second[-1]["type"] == "done"
    assert (root / "pkg" / "calc.py").read_text() == "def add(a, b):\n    return a + b\n"     # edited remotely
    assert (root / "pkg").is_dir()                                       # the denied delete never ran
    assert made["build"].scripts and not any("rm -rf pkg" in script for script in made["build"].scripts)
    note = next(str(m["content"]) for m in turn_1[0]["messages"] if "## Remote workspace" in str(m["content"]))
    assert f"ssh://max@build{root}" in note and "follow the chat's permission rules" in note
    local = {tool.name: tool.schema() for tool in (services.tools.get(n) for n in REMOTE_TOOLS)}
    offered = [tool for tool in turn_1[0]["tools"] if tool["function"]["name"] in local]
    assert len(offered) == len(REMOTE_TOOLS) and all(local[t["function"]["name"]] == t for t in offered)
    results = [m for m in turn_2[-1]["messages"] if m.get("role") == "tool"]
    assert any("Remote tests (make: make test): passed" in str(m["content"]) for m in results)
    assert any("DENIED" in str(m["content"]) for m in results)
    # full access: the remote tests ran without a dialog, as a local command would; the delete still asked
    assert [event["tool"] for event in asked] == ["run_shell"]
    assert "remote workspace" in str(asked[0].get("summary", "")).lower()
    from engine.coding.remote.snapshots import for_chat

    points = for_chat(services, conversation_id).list()
    assert points and points[0]["files"] == [str(root / "pkg" / "calc.py")]


def test_routes_are_owner_only_and_ask_for_an_unknown_host(services, isolated_settings, tmp_path, monkeypatch):
    from types import SimpleNamespace

    from engine.api.dependencies import require_owner
    from engine.api.routes.chat import remote_workspace as routes

    install(monkeypatch, isolated_settings, tmp_path)
    root = _remote_project(tmp_path)
    assert any(dep.dependency is require_owner for dep in routes.router.dependencies)
    idle = SimpleNamespace(is_busy=lambda _: False)
    conversation = services.conversations.create_conversation(user_id="owner")
    hosts = asyncio.run(routes.list_hosts(services=services))["hosts"]
    assert [row["name"] for row in hosts if row["allowed"]] == ["max@build", "max@other"]
    body = routes.RemoteBody(url=f"ssh://max@build{root}")
    asked = asyncio.run(routes.bind_remote(conversation["id"], body, user_id="owner", services=services, runner=idle))
    assert asked["url"] == "" and asked["host_key"]["fingerprint"] == SERVER_KEY.fingerprint
    body.accept_host_key = SERVER_KEY.fingerprint
    bound = asyncio.run(routes.bind_remote(conversation["id"], body, user_id="owner", services=services, runner=idle))
    assert bound["url"] == f"ssh://max@build{root}" and bound["root"] == str(root)
    state = asyncio.run(routes.remote_state(conversation["id"], user_id="owner", services=services))
    assert state["host"] == "max@build"
    gone = asyncio.run(routes.unbind_remote(conversation["id"], user_id="owner", services=services, runner=idle))
    assert gone["url"] == ""
