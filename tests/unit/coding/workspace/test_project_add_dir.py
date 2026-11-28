"""
/add-dir: extra working folders of a chat (engine/coding/workspace/added_folders.py). Adding one goes through the same checks
as opening a project plus the user's folder rules; inside a turn every permission check treats it exactly like the
open project; a path outside the working folder, the project and every added folder is still asked / refused.
"""

from __future__ import annotations

import asyncio
import os

import pytest
from fastapi import HTTPException

from tests.unit.coding.workspace.test_agent_web_hooks import make_context, make_loop
from tests.unit.coding.workspace.test_project_hooks_events import two_turns
from tests.unit.agents.loop.test_tools_turns import tool_call

from engine.security.permissions import permission_manager


def folders(tmp_path):
    main, data, outside = tmp_path / "mainproj", tmp_path / "extdata", tmp_path / "elsewhere"
    for folder in (main, data, outside):
        folder.mkdir()
    return main, data, outside


# --------------------------------------------------------------------------- #
# Adding a folder: the same rules as opening a project
# --------------------------------------------------------------------------- #

def test_adding_checks_like_open_project_and_the_folder_rules(services, tmp_path):
    from engine.coding.workspace.added_folders import MAX_ADDED_FOLDERS, add_folder, extra_roots_for, remove_folder

    main, data, _ = folders(tmp_path)
    conversation = services.conversations.create_conversation()
    services.conversations.update_conversation(conversation["id"], code_folder=str(main))
    get = lambda: services.conversations.get_conversation(conversation["id"])      # noqa: E731
    assert get()["extra_folders"] == []
    assert add_folder(services, get(), str(data), None) == [str(data.resolve())]
    assert add_folder(services, get(), str(data), None) == [str(data.resolve())]      # no duplicate
    for refused in ("/", "/etc", str(tmp_path / "missing"), os.path.expanduser("~"), str(main)):
        with pytest.raises(ValueError):
            add_folder(services, get(), refused, None)
    # A deny rule of the user on the folder refuses it, as it refuses open_project
    secret = tmp_path / "secret"
    secret.mkdir()
    services.path_rules.add(None, "deny", str(secret), "file_read")
    with pytest.raises(ValueError, match="rule"):
        add_folder(services, get(), str(secret), None)
    # Cap
    for index in range(MAX_ADDED_FOLDERS - 1):
        extra = tmp_path / f"extra{index}"
        extra.mkdir()
        add_folder(services, get(), str(extra), None)
    one_more = tmp_path / "one_more"
    one_more.mkdir()
    with pytest.raises(ValueError):
        add_folder(services, get(), str(one_more), None)
    # Removing only edits the list; the folder stays
    remove_folder(services, get(), str(data))
    assert str(data.resolve()) not in get()["extra_folders"] and data.is_dir()
    # Network users never get the added folders in a turn
    assert extra_roots_for(get(), restricted=True) == ()
    assert len(extra_roots_for(get(), restricted=False, main=main)) == MAX_ADDED_FOLDERS - 1


def test_routes_are_owner_only_and_per_user(services, tmp_path):
    from engine.api.routes.chat import workspace as routes
    from engine.api.dependencies import require_owner

    assert any(dep.dependency is require_owner for dep in routes.router.dependencies)
    _, data, _ = folders(tmp_path)
    owner_chat = services.conversations.create_conversation(user_id="owner")
    with pytest.raises(HTTPException) as refused:                 # another user's chat: not found
        asyncio.run(routes.add_folder(owner_chat["id"], routes.FolderBody(path=str(data)), user_id="someone", services=services))
    assert refused.value.status_code == 404
    with pytest.raises(HTTPException) as bad:
        asyncio.run(routes.add_folder(owner_chat["id"], routes.FolderBody(path="/etc"), user_id="owner", services=services))
    assert bad.value.status_code == 400
    state = asyncio.run(routes.add_folder(owner_chat["id"], routes.FolderBody(path=str(data)), user_id="owner", services=services))
    assert state["folders"] == [str(data.resolve())]
    state = asyncio.run(routes.remove_folder(owner_chat["id"], str(data.resolve()), user_id="owner", services=services))
    assert state["folders"] == []


# --------------------------------------------------------------------------- #
# Permission checks: exactly like the open project
# --------------------------------------------------------------------------- #

def test_permission_checks_treat_added_folders_like_the_project(services, tmp_path):
    from engine.coding.workspace.paths import is_freely_writable, working_roots
    from engine.coding.workspace.protected_paths import write_problem
    from engine.security.permissions.impact import zone_for
    from engine.sandbox.core import plan_for

    main, data, outside = folders(tmp_path)
    context, _ = make_context(services, project_root=main, extra_roots=(data,))
    plain, _ = make_context(services, project_root=main)
    assert working_roots(context) == [main, data]
    write = services.tools.get("write_file")
    for target, free in ((main / "a.py", True), (data / "b.csv", True), (outside / "c.txt", False)):
        assert is_freely_writable(target, context) is free
        assert write.requires_confirmation({"path": str(target), "content": "x"}, context) is (not free)
        # the impact zone of the shell (/tmp is writable for everyone, so the roots themselves are compared)
        assert (target.parent.resolve() in zone_for(context).writable_roots) is free
    assert not is_freely_writable(data / "b.csv", plain)                  # without /add-dir: asked as before
    assert data.resolve() not in zone_for(plain).writable_roots
    assert write_problem(data / "b.csv", context) is None
    services.settings.agent.sandbox = "task"
    plan = plan_for(context, purpose="shell")
    if plan.isolated:
        assert str(data) in plan.writable and str(outside) not in plan.writable
    assert str(data) not in plan_for(context, purpose="shell", include_project=False).writable
    # A deny rule inside an added folder still applies
    services.path_rules.add(None, "deny", str(data / "private"), "all")
    check = services.path_rules.check(write, {"path": str(data / "private" / "k.txt"), "content": "x"}, context)
    assert check.refusal and "DENIES" in check.refusal


def test_write_outside_every_folder_is_still_refused_in_the_loop(services, tmp_path, monkeypatch):
    monkeypatch.setattr(permission_manager, "PERMISSION_TIMEOUT_S", 0.3)       # nobody answers the dialog
    main, data, outside = folders(tmp_path)
    context, events = make_context(services, project_root=main, extra_roots=(data,))
    services.permissions.set_policy("write_file", "auto")
    loop = make_loop(services, context, [services.tools.get("write_file")], coding=True)
    calls = [{"id": f"w{i}", "name": "write_file", "arguments": {"path": str(folder / "f.txt"), "content": "x\n"}}
             for i, folder in enumerate((main, data, outside))]
    asyncio.run(loop._execute_tool_calls(calls))
    assert (main / "f.txt").exists() and (data / "f.txt").exists()
    assert not (outside / "f.txt").exists()
    results = [m["content"] for m in loop._transcript._messages if m["role"] == "tool"]
    # nobody answers the dialog of the write outside: told as unanswered, never done (permission-expiry fix)
    assert "NOT answered" in results[2] and "DENIED" not in results[0] + results[1]
    asked = [e for e in events if e.type == "permission_request"]
    assert len(asked) == 1 and str(outside) in str(asked[0].data)


# --------------------------------------------------------------------------- #
# Through the real ChatRunner
# --------------------------------------------------------------------------- #

def test_chat_runner_two_turns_with_an_added_folder(services, tmp_path):
    from engine.coding.workspace.added_folders import add_folder

    main, data, _ = folders(tmp_path)
    (main / "a.txt").write_text("hello\n", encoding="utf-8")
    (data / "rows.csv").write_text("x\n1\n", encoding="utf-8")

    async def setup(conversation_id):
        add_folder(services, services.conversations.get_conversation(conversation_id), str(data), None)

    steps_1 = [tool_call("read_file", path=str(data / "rows.csv")),
               tool_call("write_file", path=str(data / "summary.txt"), content="1 row\n"),
               {"message": {"content": "Done."}, "done": True}]
    first, second, turn_1, turn_2, _ = two_turns(services, main, steps_1, [tool_call("read_file", path="a.txt")],
                                                 setup=setup)
    assert first[-1]["type"] == "done" and second[-1]["type"] == "done"
    assert (data / "summary.txt").read_text() == "1 row\n"
    system = turn_1[0]["messages"][0]["content"]
    assert "Added working folders" in system and str(data.resolve()) in system
    assert "Added working folders" in turn_2[0]["messages"][0]["content"]
