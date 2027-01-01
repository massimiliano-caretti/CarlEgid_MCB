"""
Tests of the path-based permission rules (engine/security/permissions/path_rules.py):
choice of the rule (specificity, deny beats allow, symbolic links), storage per user
and per project, network users, permission manager, agent loop and HTTP API.
"""

import asyncio
import os
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

LOCAL = ("127.0.0.1", 50000)
LAN = ("192.168.1.50", 50001)


def rule(action, path, scope="all", rule_id=None):
    from engine.security.permissions.path_rules import PathRule

    return PathRule(rule_id or f"{action}-{path}-{scope}", action, path, scope)


def context_for(services, project_root=None, restricted=False, user_id=None, project_id=None):
    from engine.tools.framework.base import ToolContext

    events = []

    async def emit(event):
        events.append(event)

    conversation = services.conversations.create_conversation(user_id=user_id, project_id=project_id)
    context = ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit,
                          computer_access=not restricted, user_id=user_id, restricted=restricted, project_root=project_root)
    context.events = events
    return context


# --------------------------------------------------------------------------- #
# Choice of the rule
# --------------------------------------------------------------------------- #

def test_most_specific_rule_wins_and_deny_beats_allow(tmp_path):
    from engine.security.permissions.path_rules import decide

    src = tmp_path / "project" / "src"
    src.mkdir(parents=True)
    rules = [rule("ask", str(tmp_path)), rule("allow", str(src), "file_write")]
    assert decide(rules, "file_write", [src / "main.py"], None).action == "allow"
    assert decide(rules, "file_read", [src / "main.py"], None).action == "ask"        # the allow covers only writes
    assert decide(rules, "file_write", [tmp_path / "other.txt"], None).action == "ask"
    # Same specificity: deny wins whatever the order
    tie = [rule("allow", str(src)), rule("deny", str(src))]
    assert decide(tie, "shell", [src], None).action == "deny"
    assert decide(list(reversed(tie)), "shell", [src], None).action == "deny"
    # A more specific allow inside a denied folder wins
    nested = [rule("deny", str(tmp_path)), rule("allow", str(src))]
    assert decide(nested, "file_read", [src / "a.py"], None).action == "allow"
    # Prefixes are path components, not strings: /x/src2 is not inside /x/src
    assert decide([rule("allow", str(src))], "file_read", [tmp_path / "project" / "src2" / "a.py"], None) is None


def test_relative_rules_and_home(tmp_path):
    from engine.security.permissions.path_rules import decide

    project = tmp_path / "project"
    (project / "src").mkdir(parents=True)
    rules = [rule("allow", "src", "file_write")]
    assert decide(rules, "file_write", [project / "src" / "x.py"], project).action == "allow"
    assert decide(rules, "file_write", [project / "src" / "x.py"], None) is None      # no open project: no relative rules
    ssh = [rule("deny", "~/.ssh")]
    assert decide(ssh, "file_read", [os.path.expanduser("~/.ssh/id_rsa")], None).action == "deny"


def test_symlink_cannot_escape_an_allowed_folder(tmp_path):
    from engine.security.permissions.path_rules import decide

    allowed, secret = tmp_path / "allowed", tmp_path / "secret"
    allowed.mkdir()
    secret.mkdir()
    (secret / "key.txt").write_text("x")
    (allowed / "link").symlink_to(secret)
    rules = [rule("allow", str(allowed)), rule("deny", str(secret))]
    # The path goes through the allowed folder but really points into the denied one
    assert decide(rules, "file_read", [allowed / "link" / "key.txt"], None).action == "deny"
    assert decide([rule("allow", str(allowed))], "file_read", [allowed / "link" / "key.txt"], None) is None
    # A rule written through a link is judged by where it really points
    assert decide([rule("deny", str(allowed / "link"))], "file_read", [secret / "key.txt"], None).action == "deny"


def test_several_paths_take_the_strictest_outcome(tmp_path):
    from engine.security.permissions.path_rules import decide

    a, b = tmp_path / "a", tmp_path / "b"
    rules = [rule("allow", str(a))]
    assert decide(rules, "file_read", [a / "1", a / "2"], None).action == "allow"
    assert decide(rules, "file_read", [a / "1", b / "2"], None) is None                # b has no rule: normal behaviour
    assert decide(rules + [rule("deny", str(b))], "file_read", [a / "1", b / "2"], None).action == "deny"
    assert decide(rules + [rule("ask", str(b))], "file_read", [a / "1", b / "2"], None).action == "ask"


def test_suggested_folder(tmp_path):
    from engine.security.permissions.path_rules import suggested_folder

    (tmp_path / "pkg").mkdir()
    assert suggested_folder("file_write", [tmp_path / "pkg" / "mod.py"]) == tmp_path / "pkg"
    assert suggested_folder("file_read", [tmp_path / "pkg"]) == tmp_path / "pkg"
    assert suggested_folder("shell", [tmp_path / "pkg"]) == tmp_path / "pkg"
    assert suggested_folder("file_write", [os.path.expanduser("~/notes.txt")]) is None   # never the whole home
    assert suggested_folder("file_read", ["/"]) is None                                  # never the root
    assert suggested_folder("file_read", []) is None


# --------------------------------------------------------------------------- #
# Paths declared by the tools
# --------------------------------------------------------------------------- #

def test_tools_declare_their_paths(services, tmp_path):
    from engine.tools.framework.registry import ToolRegistry

    tools = ToolRegistry()
    project = tmp_path / "project"
    project.mkdir()
    context = context_for(services, project_root=project)
    real = lambda p: os.path.realpath(p)                                               # noqa: E731

    assert tools.get("edit_file").path_scope == "file_write"
    assert [str(p) for p in tools.get("edit_file").target_paths({"path": "src/a.py"}, context)] == [real(project / "src/a.py")]
    assert [str(p) for p in tools.get("write_file").target_paths({"path": "/tmp/x.txt"}, context)] == [real("/tmp/x.txt")]
    assert tools.get("read_file").path_scope == "file_read"
    assert [str(p) for p in tools.get("search_code").target_paths({}, context)] == [real(project)]       # default: project
    assert [str(p) for p in tools.get("run_shell").target_paths({"command": "ls"}, context)] == [real(project)]
    assert [str(p) for p in tools.get("run_shell").target_paths({"command": "ls", "cwd": "/tmp"}, context)] == [real("/tmp")]
    assert [str(p) for p in tools.get("run_python").target_paths({"code": "1"}, context)] == [real(project)]
    assert [str(p) for p in tools.get("list_directory").target_paths({}, context)] == [real(os.path.expanduser("~"))]
    assert tools.get("send_email").target_paths({"attachments": ["/tmp/a.pdf", "/tmp/b.pdf"]}, context)[1].name == "b.pdf"
    assert tools.get("web_search").path_scope is None and tools.get("web_search").target_paths({"query": "x"}, context) == []


# --------------------------------------------------------------------------- #
# Storage, projects and network users
# --------------------------------------------------------------------------- #

def test_store_is_per_user_and_per_project(services, tmp_path):
    store = services.path_rules
    owner = services.users.register("padrone", "segreta123-test-passphrase")
    other = services.users.register("altro", "segreta123-test-passphrase")
    project = services.projects.create(owner["id"], "P")
    store.add(owner["id"], "allow", str(tmp_path), "file_write")
    store.add(owner["id"], "deny", "secrets", "all", project_id=project["id"])
    store.add(other["id"], "deny", str(tmp_path), "all")
    assert [r.action for r in store.list(owner["id"])] == ["allow"]
    assert [r.path for r in store.list(owner["id"], project["id"], include_global=False)] == ["secrets"]
    assert len(store.list(owner["id"], project["id"])) == 2
    # The same path and scope keep only the latest action
    store.add(owner["id"], "ask", str(tmp_path), "file_write")
    assert [r.action for r in store.list(owner["id"])] == ["ask"]
    # Another user cannot delete it
    rule_id = store.list(owner["id"])[0].id
    assert store.delete(rule_id, other["id"]) is False and store.delete(rule_id, owner["id"]) is True
    with pytest.raises(ValueError):
        store.add(owner["id"], "maybe", "/x", "all")
    with pytest.raises(ValueError):
        store.add(owner["id"], "allow", "/x", "everything")
    with pytest.raises(ValueError):
        store.add(owner["id"], "allow", "  ", "all")


def test_project_rules_apply_only_to_the_project_chats(services, tmp_path):
    from engine.tools.framework.registry import ToolRegistry

    read_file = ToolRegistry().get("read_file")
    project = services.projects.create(None, "P")
    services.path_rules.add(None, "deny", str(tmp_path), "file_read", project_id=project["id"])
    inside = context_for(services, project_id=project["id"])
    outside = context_for(services)
    assert services.path_rules.evaluate(read_file, {"path": str(tmp_path / "a.txt")}, inside).action == "deny"
    assert services.path_rules.evaluate(read_file, {"path": str(tmp_path / "a.txt")}, outside) is None


def test_rules_never_widen_network_users(services, tmp_path):
    from engine.tools.framework.registry import ToolRegistry

    read_file = ToolRegistry().get("read_file")
    services.path_rules.add(None, "allow", str(tmp_path / "ok"), "all")
    services.path_rules.add(None, "deny", str(tmp_path / "no"), "all")
    network = context_for(services, restricted=True)
    assert services.path_rules.evaluate(read_file, {"path": str(tmp_path / "ok" / "f")}, network) is None
    assert services.path_rules.evaluate(read_file, {"path": str(tmp_path / "no" / "f")}, network).action == "deny"
    check = services.path_rules.check(read_file, {"path": str(tmp_path / "ok" / "f")}, network)
    assert check.rule_action is None and check.folder == "" and check.grant is None    # no "always allow in this folder"


def test_a_read_tool_destination_folder_meets_a_file_write_deny_rule(services, tmp_path):
    """academic_paper reads `data` but WRITES into `folder` (its scope is a read): a file_write deny rule on the
    folder refuses the call, and the same rule leaves a call that only reads the data alone."""
    from engine.domains.science.academic.tools.paper import AcademicPaperTool

    paper = AcademicPaperTool()
    (tmp_path / "inputs").mkdir()
    (tmp_path / "locked").mkdir()
    services.path_rules.add(None, "deny", str(tmp_path / "locked"), "file_write")
    context = context_for(services)
    data = str(tmp_path / "inputs" / "t.csv")
    check = services.path_rules.check(paper, {"action": "table", "data": data, "folder": str(tmp_path / "locked")},
                                      context)
    assert check.refusal and "DENIES academic_paper" in check.refusal
    assert services.path_rules.evaluate(paper, {"action": "table", "data": data}, context) is None
    assert services.path_rules.evaluate(paper, {"action": "table", "data": str(tmp_path / "locked" / "t.csv")},
                                        context) is None           # reading from that folder is not a write


# --------------------------------------------------------------------------- #
# Permission manager
# --------------------------------------------------------------------------- #

def run_request(manager, decision=None, **kwargs):
    """Runs a permission request; when the dialog appears it is answered with `decision`."""
    events = []

    async def scenario():
        async def emit(event):
            events.append(event)
            if event.type == "permission_request":
                manager.resolve(event.data["request_id"], decision)

        return await manager.request("chat", kwargs.pop("tool", "run_shell"), {}, "summary", emit, **kwargs)

    return asyncio.run(scenario()), events


def test_permission_manager_follows_the_rules():
    from engine.security.permissions.permission_manager import PermissionManager

    manager = PermissionManager({"run_shell": "ask", "read_file": "auto"})
    allowed, events = run_request(manager, rule_action="allow")
    assert allowed and events == []                                       # allow rule: no dialog
    allowed, events = run_request(manager, "deny", rule_action="allow", force_ask=True)
    assert not allowed and events[0].type == "permission_request"         # sensitive file: the rule does not skip it
    allowed, events = run_request(manager, "deny", rule_action="allow", always_ask=True)
    assert not allowed and events                                         # suspicious content: always asks
    allowed, events = run_request(manager, "allow_once", tool="read_file", rule_action="ask")
    assert allowed and events[0].type == "permission_request"             # ask rule beats the "auto" policy
    allowed, events = run_request(manager, tool="read_file")
    assert allowed and events == []                                       # no rule: the auto policy as before


def test_always_allow_in_this_folder():
    from engine.security.permissions.permission_manager import PermissionManager

    granted = []
    manager = PermissionManager({"run_shell": "ask"})
    allowed, events = run_request(manager, "allow_folder", folder="/home/me/project", on_folder_grant=lambda: granted.append(1))
    assert allowed and granted == [1]
    assert events[0].data["folder"] == "/home/me/project"
    assert events[-1].type == "permission_resolved" and events[-1].data["decision"] == "allow_folder"
    # Without a grant function the folder is not offered and the choice counts as "allow once"
    allowed, events = run_request(manager, "allow_folder", folder="/x")
    assert allowed and events[0].data["folder"] == ""
    # Suspicious content: the folder option is never offered
    allowed, events = run_request(manager, "deny", folder="/x", on_folder_grant=lambda: granted.append(2), always_ask=True)
    assert events[0].data["folder"] == "" and granted == [1]


# --------------------------------------------------------------------------- #
# Agent loop
# --------------------------------------------------------------------------- #

def make_loop(services, context, tool_names):
    from engine.agents.loop.agent_loop import AgentConfig, AgentLoop
    from engine.agents.runs.transcripts import EphemeralTranscript

    tools = [services.tools.get(name) for name in tool_names]
    model = SimpleNamespace(name="m", has_tools=True, has_thinking=False, has_vision=False)

    async def prompt():
        return "system"

    return AgentLoop(services, AgentConfig(model=model, tools=tools), EphemeralTranscript("task", 4096), context, prompt)


def test_agent_loop_refuses_denied_paths_without_asking(services):
    context = context_for(services)
    target = context.workspace / "outputs" / "blocked.txt"
    services.path_rules.add(None, "deny", str(context.workspace / "outputs"), "file_write")
    loop = make_loop(services, context, ["write_file"])
    result, denied = asyncio.run(loop._run_tool_safely({"id": "1", "name": "write_file",
                                                        "arguments": {"path": str(target), "content": "x"}}))
    assert not result.ok and denied and "DENIES" in result.output
    assert not target.exists()
    assert not any(e.type == "permission_request" for e in context.events)


def test_agent_loop_passes_rule_and_folder_to_the_permission_request(services, monkeypatch):
    context = context_for(services)
    services.path_rules.add(None, "allow", str(context.workspace), "file_read")
    seen = {}

    async def fake_request(conversation_id, tool_name, arguments, summary, emit, **kwargs):
        seen.update(kwargs)
        return True

    monkeypatch.setattr(services.permissions, "request", fake_request)
    loop = make_loop(services, context, ["read_file"])
    (context.workspace / "notes.txt").write_text("hello", encoding="utf-8")
    result, _ = asyncio.run(loop._run_tool_safely({"id": "1", "name": "read_file", "arguments": {"path": "notes.txt"}}))
    assert result.ok and "hello" in result.output
    assert seen["rule_action"] == "allow"
    assert seen["folder"] == os.path.realpath(context.workspace) and callable(seen["on_folder_grant"])
    seen["on_folder_grant"]()                                  # "Always allow in this folder" saves a rule
    assert any(r.path == os.path.realpath(context.workspace) and r.action == "allow" for r in services.path_rules.list(None))


# --------------------------------------------------------------------------- #
# HTTP API
# --------------------------------------------------------------------------- #

@pytest.fixture()
def app(isolated_settings):
    from engine.main import create_app

    application = create_app()
    with TestClient(application, client=LOCAL):
        yield application


def test_rules_api_owner_only(app, tmp_path):
    local, lan = TestClient(app, client=LOCAL), TestClient(app, client=LAN)
    created = local.post("/api/permission-rules", json={"action": "deny", "path": "~/.ssh", "scope": "all"})
    assert created.status_code == 200, created.text
    listed = local.get("/api/permission-rules").json()
    assert [r["path"] for r in listed["rules"]] == ["~/.ssh"] and "file_write" in listed["scopes"]
    assert local.post("/api/permission-rules", json={"action": "nope", "path": "/x"}).status_code == 400

    project = local.post("/api/projects", json={"name": "P"}).json()
    added = local.post("/api/permission-rules", json={"action": "allow", "path": "src", "scope": "file_write",
                                                      "project_id": project["id"]})
    assert added.status_code == 200
    project_rules = local.get(f"/api/permission-rules?project_id={project['id']}").json()["rules"]
    assert [r["path"] for r in project_rules] == ["src"]
    assert [r["path"] for r in local.get("/api/permission-rules").json()["rules"]] == ["~/.ssh"]
    assert local.post("/api/permission-rules", json={"action": "allow", "path": "x", "project_id": "missing"}).status_code == 404

    # Network users: no access to the rules (they never get computer access)
    response = lan.post("/api/auth/register", json={"username": "rete", "password": "segreta123-test-passphrase"})
    headers = {"Authorization": f"Bearer {response.json()['token']}"}
    assert lan.get("/api/permission-rules", headers=headers).status_code == 403
    assert lan.post("/api/permission-rules", json={"action": "allow", "path": "/"}, headers=headers).status_code == 403

    assert local.delete(f"/api/permission-rules/{created.json()['id']}").status_code == 200
    assert local.delete(f"/api/permission-rules/{created.json()['id']}").status_code == 404
