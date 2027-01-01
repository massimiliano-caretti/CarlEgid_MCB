"""
Launch report point 4 (T54): engine/security/permissions/denial_memory.py. A target the user denied in this turn (a
file written or deleted, a command, a host, the call itself) is refused without a dialog when another tool tries it;
a new turn forgets it; reads of the same file, other files and /dev/null never match; the setting off checks nothing.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

from engine.security.permissions import denial_memory as dm


def _impact(writes=(), deletes=(), hosts=(), packages=None):
    return SimpleNamespace(writes=list(writes), deletes=list(deletes), hosts=list(hosts), packages=packages)


def _targets(name, arguments, impact=None, scope=""):
    return dm.call_targets(SimpleNamespace(name=name), arguments, None, impact or _impact(), scope)


class Grants:
    def __init__(self):
        self.turn = 1

    def current_turn(self, conversation_id):
        return self.turn


class Permissions:                                   # weakly referable, like the real PermissionManager
    def __init__(self):
        self.grants = Grants()


def _context(on=True):
    permissions = Permissions()
    services = SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(denial_memory=on)), permissions=permissions)
    return SimpleNamespace(services=services, conversation_id="c1"), permissions


def test_commands_are_normalised_and_kept_apart_by_kind():
    assert dm.command_of("run_shell", {"command": "echo   x >  a.txt"}) == "shell:echo x > a.txt"
    assert dm.command_of("shell_session", {"action": "run", "command": "ls"}) == "shell:ls"
    assert dm.command_of("shell_session", {"action": "close"}) == ""
    assert dm.command_of("run_python", {"code": "print(1)"}) == "python:print(1)"
    assert dm.command_of("read_file", {"path": "a.txt"}) == ""


def test_a_write_through_another_tool_shares_the_denied_file(tmp_path):
    target = tmp_path / "a.txt"
    denied = _targets("write_file", {"path": "a.txt"}, _impact(writes=[target]))
    shell = _targets("run_shell", {"command": "echo x > a.txt"}, _impact(writes=[target]))
    assert dm.shared_target(denied, shell) == str(target.resolve())
    folder_delete = _targets("run_shell", {"command": f"rm -r {tmp_path}"}, _impact(deletes=[tmp_path]))
    assert dm.shared_target(denied, folder_delete) == str(target.resolve())


def test_reads_other_files_and_dev_null_never_match(tmp_path):
    denied = _targets("write_file", {"path": "a.txt"}, _impact(writes=[tmp_path / "a.txt", "/dev/null"]))
    assert dm.shared_target(denied, _targets("run_shell", {"command": "cat a.txt"}, _impact())) == ""
    assert dm.shared_target(denied, _targets("write_file", {"path": "b.txt"}, _impact(writes=[tmp_path / "b.txt"]))) == ""
    assert dm.shared_target(denied, _targets("run_shell", {"command": "x 2>/dev/null"}, _impact(writes=["/dev/null"]))) == ""


def test_same_command_same_host_and_same_call_match():
    denied = _targets("run_shell", {"command": "git push"}, _impact(hosts=["GitHub.com"]))
    assert dm.shared_target(denied, _targets("shell_session", {"action": "run", "command": "git  push"})).startswith("'git push")
    assert dm.shared_target(denied, _targets("run_shell", {"command": "git fetch"}, _impact(hosts=["github.com"]))) == "github.com"
    other = _targets("send_email", {"to": "x"}, _impact())
    assert dm.shared_target(other, _targets("send_email", {"to": "x"}, _impact())) == dm.SAME_CALL
    browser = _targets("browser", {"url": "https://example.com"}, _impact(), scope="site:example.com")
    assert browser.hosts == ("example.com",)


def test_a_package_install_names_no_host():
    install = _targets("run_shell", {"command": "pip install x"}, _impact(hosts=["pypi.org"], packages=["x"]))
    assert install.hosts == ()


def test_the_memory_holds_one_turn_and_is_bounded():
    memory = dm.DenialMemory()
    denial = dm.Denial(_targets("write_file", {"path": "a"}))
    memory.record("c1", 1, denial)
    assert memory.denials("c1", 1) == [denial] and memory.denials("c1", 2) == []
    for index in range(dm.MAX_DENIALS + 5):
        memory.record("c2", 1, denial)
    assert len(memory.denials("c2", 1)) == dm.MAX_DENIALS
    for index in range(dm.MAX_CHATS + 3):
        memory.record(f"chat{index}", 1, denial)
    assert memory.denials("c1", 1) == []                       # the oldest chats went first


def test_a_denied_write_refuses_the_shell_write_until_the_next_turn(tmp_path):
    context, permissions = _context()
    target = tmp_path / "a.txt"
    write, shell = SimpleNamespace(name="write_file"), SimpleNamespace(name="run_shell")
    asyncio.run(dm.remember(write, {"path": "a.txt"}, context, _impact(writes=[target])))
    text = asyncio.run(dm.refusal_for(shell, {"command": "echo x > a.txt"}, context, _impact(writes=[target])))
    assert "denied write_file" in text and "earlier in this turn" in text and str(target.resolve()) in text
    permissions.grants.turn = 2                                  # a new user message
    assert asyncio.run(dm.refusal_for(shell, {"command": "echo x > a.txt"}, context, _impact(writes=[target]))) == ""


def test_an_unanswered_dialog_is_worded_as_such(tmp_path):
    context, _ = _context()
    write = SimpleNamespace(name="write_file")
    asyncio.run(dm.remember(write, {"path": "a.txt"}, context, _impact(writes=[tmp_path / "a.txt"]), expired=True))
    text = asyncio.run(dm.refusal_for(write, {"path": "a.txt"}, context, _impact(writes=[tmp_path / "a.txt"])))
    assert "was not answered" in text


def test_off_remembers_and_refuses_nothing(tmp_path):
    context, _ = _context(on=False)
    write = SimpleNamespace(name="write_file")
    asyncio.run(dm.remember(write, {"path": "a.txt"}, context, _impact(writes=[tmp_path / "a.txt"])))
    assert asyncio.run(dm.refusal_for(write, {"path": "a.txt"}, context, _impact(writes=[tmp_path / "a.txt"]))) == ""
    assert dm.memory_of(context.services.permissions).denials("c1", 1) == []


def test_a_double_without_a_turn_counter_keeps_today_s_behaviour(tmp_path):
    services = SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(denial_memory=True)),
                               permissions=SimpleNamespace())
    context = SimpleNamespace(services=services, conversation_id="c1")
    write = SimpleNamespace(name="write_file")
    asyncio.run(dm.remember(write, {"path": "a.txt"}, context, _impact(writes=[Path(tmp_path, "a.txt")])))
    assert asyncio.run(dm.refusal_for(write, {"path": "a.txt"}, context, _impact(writes=[tmp_path / "a.txt"]))) == ""
