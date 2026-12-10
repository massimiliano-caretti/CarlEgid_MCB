"""
The remote SSH workspace of a chat (engine/coding/remote), over a FAKE transport that runs the remote scripts in a
local sh (tests/support/remote_ssh.py): no network, no ssh.

  binding     allow-list, network users, the unknown host asked with its fingerprint, a changed key refused,
              the handoff to another host (history kept, a note added);
  paths       containment (.., absolute, a link out of the root), sensitive paths ask;
  tools       each file tool on the remote folder, run_shell under the chat's rules (command_approval rules) or
              always asked (always: no allow rule skips it), a delete asks
              the explicit confirmation, snapshots + undo, the local file tools refused in a remote chat.
"""

from __future__ import annotations

import asyncio
import os
from types import SimpleNamespace

import pytest

from tests.support.remote_ssh import OTHER_KEY, SERVER_KEY, install, trust


@pytest.fixture()
def remote(services, isolated_settings, tmp_path, monkeypatch):
    made = install(monkeypatch, isolated_settings, tmp_path)
    root = tmp_path / "remote_home" / "project"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    (root / ".env").write_text("TOKEN=x\n", encoding="utf-8")
    os.symlink("/etc", root / "escape")
    return SimpleNamespace(services=services, settings=isolated_settings, root=root, made=made)


def _bound(remote, url=None):
    from engine.coding.remote import binding

    trust(remote.settings)
    conversation = remote.services.conversations.create_conversation(user_id="owner")
    asyncio.run(binding.bind(remote.services, conversation, url or f"ssh://max@build{remote.root}"))
    conversation = remote.services.conversations.get_conversation(conversation["id"])
    return conversation, binding.workspace_for(remote.services, conversation)


def _context(remote, conversation, workspace, **extra):
    from engine.tools.framework.base import ToolContext

    events = []

    async def emit(event):
        events.append(event)

    context = ToolContext(conversation_id=conversation["id"], model_name="m", services=remote.services, emit=emit,
                          interactive=True, remote=workspace, **extra)
    context.events = events
    return context


def _tool(remote, name, context):
    from engine.coding.remote.tools import swap

    return swap(remote.services.tools.get(name), context)


def _call(remote, tool_name, context, **arguments):
    return asyncio.run(_tool(remote, tool_name, context).run(arguments, context))


# --------------------------------------------------------------------------- #
# Binding
# --------------------------------------------------------------------------- #

def test_bind_stores_the_resolved_folder_and_closes_the_local_project(remote, tmp_path):
    conversation = remote.services.conversations.create_conversation(user_id="owner")
    remote.services.conversations.update_conversation(conversation["id"], code_folder=str(tmp_path))
    bound, workspace = _bound(remote)
    from engine.coding.remote import binding

    conversation = remote.services.conversations.get_conversation(bound["id"])
    assert binding.state(conversation)["url"] == f"ssh://max@build{remote.root}"
    assert workspace.root == str(remote.root) and workspace.transport is remote.made["build"]
    assert binding.workspace_for(remote.services, conversation) is workspace            # kept between turns
    assert binding.workspace_for(remote.services, conversation, restricted=True) is None
    assert asyncio.run(binding.unbind(remote.services, conversation))["url"] == ""
    assert binding.workspace_for(remote.services, remote.services.conversations.get_conversation(bound["id"])) is None


def test_bind_refuses_hosts_outside_the_allow_list_network_users_and_bad_addresses(remote):
    from engine.coding.remote import binding

    trust(remote.settings, "stranger")
    conversation = remote.services.conversations.create_conversation(user_id="owner")
    for url, restricted in ((f"ssh://max@stranger{remote.root}", False), (f"ssh://root@build{remote.root}", False),
                            (f"ssh://max@build{remote.root}", True), ("ssh://max@build/", False),
                            ("http://build/x", False), ("ssh://max:secret@build/home", False)):
        with pytest.raises(binding.BindingError):
            asyncio.run(binding.bind(remote.services, conversation, url, restricted=restricted))
    assert binding.state(remote.services.conversations.get_conversation(conversation["id"]))["url"] == ""
    assert not remote.made.get("stranger")                       # a host not allowed is never contacted


def test_unknown_host_asks_with_its_fingerprint_and_only_that_fingerprint_binds(remote):
    from engine.coding.remote import binding

    conversation = remote.services.conversations.create_conversation(user_id="owner")
    url = f"ssh://max@build{remote.root}"
    with pytest.raises(binding.BindingError) as unknown:
        asyncio.run(binding.bind(remote.services, conversation, url))
    assert unknown.value.kind == "host_key_unknown" and unknown.value.fingerprint == SERVER_KEY.fingerprint
    own = binding.own_known_hosts(remote.services)
    assert not own.exists()                                     # nothing accepted automatically
    with pytest.raises(binding.BindingError):
        asyncio.run(binding.bind(remote.services, conversation, url, accept_host_key=OTHER_KEY.fingerprint))
    assert not own.exists()
    state = asyncio.run(binding.bind(remote.services, conversation, url, accept_host_key=SERVER_KEY.fingerprint))
    assert state["url"] == url and own.read_text().split() == ["build", SERVER_KEY.key_type, SERVER_KEY.blob]
    assert oct(own.stat().st_mode & 0o777) == "0o600"


def test_a_changed_host_key_is_refused_even_when_accepted(remote):
    from engine.coding.remote import binding

    trust(remote.settings, key=OTHER_KEY)                         # known_hosts holds ANOTHER key for the host
    conversation = remote.services.conversations.create_conversation(user_id="owner")
    for accept in ("", SERVER_KEY.fingerprint):
        with pytest.raises(binding.BindingError) as changed:
            asyncio.run(binding.bind(remote.services, conversation, f"ssh://max@build{remote.root}", accept))
        assert changed.value.kind == "host_key_mismatch"
    assert not binding.own_known_hosts(remote.services).exists()
    assert remote.made["build"].scripts == []                     # nothing was run on it


def test_known_hosts_reads_hashed_names_ports_and_revoked_keys(tmp_path):
    import base64
    import hashlib
    import hmac

    from engine.coding.remote import host_keys

    salt = b"0123456789abcdefghij"
    hashed = base64.b64encode(hmac.new(salt, b"[box]:2222", hashlib.sha1).digest()).decode()
    path = tmp_path / "known_hosts"
    path.write_text(f"|1|{base64.b64encode(salt).decode()}|{hashed} {SERVER_KEY.key_type} {SERVER_KEY.blob}\n"
                    f"@revoked * {OTHER_KEY.key_type} {OTHER_KEY.blob}\n", encoding="utf-8")
    assert host_keys.check([path], "box", 2222, [SERVER_KEY]).status == host_keys.KNOWN
    assert host_keys.check([path], "box", 22, [SERVER_KEY]).status == host_keys.UNKNOWN
    assert host_keys.check([path], "box", 2222, [OTHER_KEY]).status == host_keys.MISMATCH
    assert host_keys.check([tmp_path / "missing"], "box", 22, [SERVER_KEY]).status == host_keys.UNKNOWN


def test_move_keeps_the_history_changes_the_binding_and_adds_a_note(remote, tmp_path):
    from engine.coding.remote import binding

    other = tmp_path / "other_host" / "copy"
    other.mkdir(parents=True)
    conversation, _ = _bound(remote)
    remote.services.conversations.add_message(conversation["id"], "user", "Fix calc.py")
    trust(remote.settings, "other")
    state = asyncio.run(binding.move(remote.services, conversation, f"ssh://max@other{other}"))
    assert state["url"] == f"ssh://max@other{other}"
    messages = remote.services.conversations.list_messages(conversation["id"])
    assert messages[0]["content"] == "Fix calc.py"
    assert "moved from ssh://max@build" in messages[-1]["content"] and str(other) in messages[-1]["content"]
    workspace = binding.workspace_for(remote.services, remote.services.conversations.get_conversation(conversation["id"]))
    assert workspace.transport is remote.made["other"]


# --------------------------------------------------------------------------- #
# Paths
# --------------------------------------------------------------------------- #

def test_paths_stay_inside_the_remote_root():
    from engine.coding.remote.address import is_sensitive, resolve

    root = "/srv/app"
    assert resolve("pkg/a.py", root) == "/srv/app/pkg/a.py" and resolve(None, root) == root
    assert resolve("~/x", root) == "/srv/app/x" and resolve("/srv/app/../app/b", root) == "/srv/app/b"
    for outside in ("../etc/passwd", "/etc/passwd", "/srv/application", "pkg/../../x", "a\x00b"):
        assert resolve(outside, root) is None
    assert is_sensitive("/srv/app/.env", root) and is_sensitive("/srv/app/keys/id_rsa", root)
    assert not is_sensitive("/srv/app/pkg/a.py", "/srv/app") and not is_sensitive("/home/.me/app/a.py", "/home/.me/app")


def test_links_out_of_the_root_and_secret_paths(remote):
    conversation, workspace = _bound(remote)
    context = _context(remote, conversation, workspace)
    assert "outside the remote workspace" in _call(remote, "read_file", context, path="escape/hostname").output
    assert "outside the remote workspace" in _call(remote, "read_file", context, path="../../x").output
    assert "outside the remote workspace" in _call(remote, "write_file", context, path="escape/x", content="no").output
    read = _tool(remote, "read_file", context)
    assert read.requires_confirmation({"path": ".env"}, context) is True
    assert read.requires_confirmation({"path": "pkg/calc.py"}, context) is False


# --------------------------------------------------------------------------- #
# The file tools
# --------------------------------------------------------------------------- #

def test_each_file_tool_works_on_the_remote_folder(remote):
    conversation, workspace = _bound(remote)
    context = _context(remote, conversation, workspace)
    read = _call(remote, "read_file", context, path="pkg/calc.py")
    assert read.ok and "return a - b" in read.output and "[lines 1-2 of 2]" in read.output
    listed = _call(remote, "list_directory", context, path=".")
    assert listed.ok and "pkg/" in listed.output
    found = _call(remote, "find_files", context, pattern="**/*.py")
    assert found.ok and "pkg/calc.py" in found.output and ".env" not in found.output
    searched = _call(remote, "search_code", context, pattern=r"return a")
    assert searched.ok and "pkg/calc.py:2:" in searched.output
    edited = _call(remote, "edit_file", context, path="pkg/calc.py", old_text="a - b", new_text="a + b")
    assert edited.ok and "return a + b" in edited.output
    assert (remote.root / "pkg" / "calc.py").read_text() == "def add(a, b):\n    return a + b\n"
    multi = _call(remote, "multi_edit", context, path="pkg/calc.py",
                  edits=[{"old_text": "def add", "new_text": "def plus"}, {"old_text": "a + b", "new_text": "b + a"}])
    assert multi.ok and (remote.root / "pkg" / "calc.py").read_text() == "def plus(a, b):\n    return b + a\n"
    created = _call(remote, "write_file", context, path="docs/notes.txt", content="remote notes\n")
    assert created.ok and (remote.root / "docs" / "notes.txt").read_text() == "remote notes\n"
    assert not _call(remote, "edit_file", context, path="pkg/calc.py", old_text="missing", new_text="x").ok


def test_an_edit_needs_a_read_of_the_file_as_it_is_now(remote):
    conversation, workspace = _bound(remote)
    context = _context(remote, conversation, workspace)
    unread = _call(remote, "edit_file", context, path="pkg/calc.py", old_text="a - b", new_text="a + b")
    assert not unread.ok and "read it first" in unread.output
    assert _call(remote, "read_file", context, path="pkg/calc.py").ok
    (remote.root / "pkg" / "calc.py").write_text("changed by someone\n", encoding="utf-8")
    stale = _call(remote, "write_file", context, path="pkg/calc.py", content="mine\n")
    assert not stale.ok and "changed on the remote host" in stale.output
    assert (remote.root / "pkg" / "calc.py").read_text() == "changed by someone\n"
    broken = _call(remote, "write_file", context, path="pkg/new.py", content="def broken(:\n")
    assert not broken.ok and not (remote.root / "pkg" / "new.py").exists()          # the syntax guard


def test_snapshots_and_undo_restore_edits_and_delete_created_files_after_confirmation(remote, monkeypatch):
    conversation, workspace = _bound(remote)
    context = _context(remote, conversation, workspace)
    answers = []

    async def confirm_destructive(*args, **kwargs):
        answers.append(args[3])
        return "confirmed"

    monkeypatch.setattr(remote.services.permissions, "confirm_destructive", confirm_destructive)
    _call(remote, "read_file", context, path="pkg/calc.py")
    _call(remote, "edit_file", context, path="pkg/calc.py", old_text="a - b", new_text="a + b")
    _call(remote, "write_file", context, path="pkg/extra.py", content="X = 1\n")
    listed = _call(remote, "undo_changes", context, action="list")
    assert "on ssh://max@build" in listed.output and "2 files" in listed.output
    undo = _tool(remote, "undo_changes", context)
    assert undo.always_confirm({"action": "undo"}, context) and undo.permission_plan({"action": "undo"}, context).confirms_itself
    done = _call(remote, "undo_changes", context, action="undo")
    assert done.ok and len(answers) == 1
    assert (remote.root / "pkg" / "calc.py").read_text() == "def add(a, b):\n    return a - b\n"
    assert not (remote.root / "pkg" / "extra.py").exists()
    assert "No remote file changes" in _call(remote, "undo_changes", context, action="list").output


# --------------------------------------------------------------------------- #
# Commands and the policy
# --------------------------------------------------------------------------- #

def test_remote_commands_follow_the_rules_by_default_and_always_ask_with_always(remote):
    from engine.agents.loop import rule_check
    from engine.coding.remote import binding
    from engine.security.permissions.permission_rules import ALLOW, Rule, RuleSet, decide

    conversation, workspace = _bound(remote)
    context = _context(remote, conversation, workspace)
    shell = _tool(remote, "run_shell", context)
    ruleset = RuleSet([Rule("Bash(ls:*)", ALLOW, "Bash", "ls:*", "test"), Rule("Bash", ALLOW, "Bash", None, "test")])
    assert workspace.settings.command_approval == "rules"           # PC-3.3, owner 2026-12-10: the default
    assert not shell.always_confirm({"command": "ls"}, context)
    assert not _tool(remote, "run_tests", context).always_confirm({}, context)
    allowed = decide(ruleset, shell, {"command": "ls"}, context)
    always_ask, _, rule_action, _ = rule_check.request_options(allowed, False, "", None)
    assert always_ask is False and rule_action == rule_check.RULE_ALLOW  # an allow rule approves it like a local one
    assert "follow the chat's permission rules" in binding.turn_note(workspace)
    assert _tool(remote, "undo_changes", context).always_confirm({"action": "undo"}, context)
    workspace.settings.command_approval = "always"
    assert "every remote command asks" in binding.turn_note(workspace)
    assert shell.always_confirm({"command": "ls"}, context) is True
    assert _tool(remote, "run_tests", context).always_confirm({}, context) is True
    session = _tool(remote, "shell_session", context)
    assert session.always_confirm({"action": "run", "command": "ls"}, context) and not session.always_confirm(
        {"action": "list"}, context)
    allow = decide(ruleset, shell, {"command": "ls"}, context)
    assert allow is not None and allow.effect == ALLOW              # the rule matches...
    always_ask, _, rule_action, _ = rule_check.request_options(allow, shell.always_confirm({}, context), "", None)
    assert always_ask is True and rule_action is None              # ...but never becomes an approval
    assert shell.remote_destination({"command": "ls"}, context) == workspace.address.url
    assert shell.path_scope is None and shell.definition() == remote.services.tools.get("run_shell").definition()
    result = _call(remote, "run_shell", context, command="cd pkg && ls && pwd", cwd=".")
    assert result.ok and "calc.py" in result.output and "remote max@build:." in result.output
    first = _call(remote, "shell_session", context, action="run", command="cd pkg")
    assert first.ok and "folder: pkg" in first.output
    assert "calc.py" in _call(remote, "shell_session", context, action="run", command="ls").output
    started = _call(remote, "shell_session", context, action="start", command="sleep 9", name="x")
    assert started.ok and "'x'" in started.output                       # background processes work remotely too
    assert _call(remote, "shell_session", context, action="stop", name="x").ok


def test_a_remote_delete_always_asks_the_explicit_confirmation(remote, monkeypatch):
    conversation, workspace = _bound(remote)
    shown = []

    async def deny(*args, **kwargs):
        shown.append(args[4])
        return "denied"

    monkeypatch.setattr(remote.services.permissions, "confirm_destructive", deny)
    context = _context(remote, conversation, workspace)
    shell = _tool(remote, "run_shell", context)
    assert shell.permission_plan({"command": "rm -rf pkg"}, context).confirms_itself
    assert shell.permission_plan({"command": "ls"}, context) is None
    refused = _call(remote, "run_shell", context, command="rm -rf pkg")
    assert not refused.ok and "DENIED" in refused.output and shown
    assert (remote.root / "pkg" / "calc.py").exists()                 # nothing deleted
    unattended = _context(remote, conversation, workspace)
    unattended.services = SimpleNamespace(**{**vars(remote.services), "permissions": None})
    assert not _call(remote, "run_shell", unattended, command="rm pkg/calc.py").ok
    assert (remote.root / "pkg" / "calc.py").exists()


def test_the_remote_chat_refuses_local_tools_and_network_users(remote):
    from engine.coding.remote.tools import RemoteTool, remote_refusal, swapped
    from engine.tools.framework.access_guard import check_restricted_call, unavailable_reason

    conversation, workspace = _bound(remote)
    context = _context(remote, conversation, workspace)
    tools = remote.services.tools
    for name in ("apply_patch", "git_status", "run_python", "open_project", "delegate_task"):
        assert "this chat works on the remote folder" in (unavailable_reason(tools.get(name), context) or "")
    assert unavailable_reason(tools.get("web_search"), context) is None
    raw = tools.get("read_file")
    assert unavailable_reason(raw, context) is None                    # offered, swapped for the remote one
    assert "would act on this computer" in asyncio.run(check_restricted_call(raw, {"path": "a"}, context))
    offered = swapped([raw, tools.get("apply_patch"), tools.get("web_search")], context)
    assert [type(t) is RemoteTool for t in offered] == [True, False] and offered[1].name == "web_search"
    network = _context(remote, conversation, workspace, restricted=True)
    assert "connected from the network" in remote_refusal(offered[0], network)
    plain = _context(remote, conversation, None)
    assert swapped([raw], plain) == [raw] and remote_refusal(raw, plain) is None


# --------------------------------------------------------------------------- #
# The ssh client's command line and the kept connections
# --------------------------------------------------------------------------- #

def test_the_ssh_client_checks_host_keys_never_prompts_and_forwards_nothing(tmp_path):
    from pathlib import Path

    from engine.coding.remote.address import RemoteAddress
    from engine.coding.remote.transport import SystemSshTransport, _login_failure, secret_key_file

    key = tmp_path / "remote_ssh_build"
    key.write_text("key", encoding="utf-8")
    key.chmod(0o644)
    assert secret_key_file(tmp_path, "build") is None                  # readable by others: not used
    key.chmod(0o600)
    assert secret_key_file(tmp_path, "build") == key
    settings = SimpleNamespace(connect_timeout_s=7, control_persist_s=60)
    transport = SystemSshTransport(RemoteAddress("build", "/srv/app", "max", 2222), settings,
                                   [Path("/k/one"), Path("/k/two")], key, program="ssh")
    argv = transport.command("echo 'hi'")
    for option in ("BatchMode=yes", "StrictHostKeyChecking=yes", "ForwardAgent=no", "ClearAllForwardings=yes",
                   "PermitLocalCommand=no", 'UserKnownHostsFile="/k/one" "/k/two"', "IdentitiesOnly=yes",
                   "ConnectTimeout=7"):
        assert option in argv
    assert argv[argv.index("-p") + 1] == "2222" and argv[-3:] == ["--", "max@build", "sh -c 'echo '\"'\"'hi'\"'\"''"]
    if transport.control is not None:
        assert f"ControlPath={transport.control}/%C" in argv and "ControlMaster=auto" in argv
    assert _login_failure("@@@ WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED! @@@").kind == "host_key"
    assert _login_failure("Host key verification failed.").kind == "host_key"
    assert _login_failure("max@build: Permission denied (publickey).").kind == "connect"
    assert _login_failure("make: *** [test] Error 255") is None          # the remote command's own failure


def test_idle_connections_close_but_never_while_a_command_runs():
    from engine.coding.remote.address import RemoteAddress
    from engine.coding.remote.transport import TransportPool
    from tests.support.remote_ssh import LocalShellTransport

    pool = TransportPool()
    pool.factory = lambda address, *_: LocalShellTransport(address)
    busy = pool.get(RemoteAddress("a", "/x"), None, [], None)
    idle = pool.get(RemoteAddress("b", "/x"), None, [], None)
    busy.busy, busy.opened, idle.opened = 1, True, True
    assert pool.count() == 2
    asyncio.run(pool.close_idle(0))
    assert busy.closed == 0 and idle.closed == 1 and pool.count() == 1
