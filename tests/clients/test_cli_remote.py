"""
A remote folder for the terminal chat and the ACP editors (integrations/cli/carlegid_cli/remote_folder.py, PC-3.3),
against a fake engine client that records the routes called (the engine is never contacted):

  terminal  --remote binds the new chat before the first turn (host:/path passed as typed: the engine expands it), an
            unknown host is asked and bound with exactly that fingerprint, refused without an answer or with
            --yes alone (the flag to accept it is named); /remote shows, moves and comes back to this computer
  ACP       --remote (or the request's _meta) binds each new session instead of setting the editor's folder; an
            unknown host is an error naming --accept-host-key; a reopened chat keeps its binding; tool calls of a
            remote session carry no editor locations
"""

from __future__ import annotations

import io
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

CLI_DIR = Path(__file__).resolve().parents[2] / "integrations" / "cli"
sys.path.insert(0, str(CLI_DIR))

from carlegid_cli import acp, remote_folder  # noqa: E402
from carlegid_cli.arguments import build_parser  # noqa: E402
from carlegid_cli.client import EngineError  # noqa: E402

KEY = "SHA256:abcdefghijklmnopqrstuvwxyz0123456789ABCDEFG"


class FakeClient:
    """The engine routes the remote folder uses; an unknown host until its fingerprint is accepted."""

    def __init__(self, known: bool = True):
        self.known = known
        self.calls: list[tuple[str, str, dict | None]] = []
        self.bound: dict[str, str] = {}
        self.code_folders: dict[str, str] = {}
        self.counter = 0

    def get(self, path: str):
        self.calls.append(("GET", path, None))
        conversation = path.split("/")[3]
        return {"url": self.bound.get(conversation, "")}

    def post(self, path: str, body=None):
        self.calls.append(("POST", path, body))
        conversation = path.split("/")[3]
        if not self.known and body.get("accept_host_key") != KEY:
            return {"url": "", "host_key": {"fingerprint": KEY, "message": "The host build is not known yet."}}
        self.bound[conversation] = "ssh://build" + body["url"].split(":", 1)[1]
        return {"url": self.bound[conversation], "isolation": {"kind": "bubblewrap"}}

    def request(self, method: str, path: str, body=None):
        self.calls.append((method, path, body))
        self.bound.pop(path.split("/")[3], None)
        return {"url": ""}

    def create_conversation(self, model=None, project_id=None):
        self.counter += 1
        self.calls.append(("POST", "/api/conversations", {"project_id": project_id}))
        return {"id": f"conv-{self.counter}"}

    def set_code_folder(self, conversation_id: str, folder: str):
        self.code_folders[conversation_id] = folder

    def get_conversation(self, conversation_id: str):
        url = self.bound.get(conversation_id, "")
        return {"id": conversation_id, "messages": [], "remote_workspace": {"url": url} if url else ""}

    def list_projects(self):
        return []


class FakeSession:
    def __init__(self, client, interactive: bool = True):
        self.client = client
        self.conversation_id = None
        self.code_folder = "/here"
        self.lines: list[str] = []
        self.options = SimpleNamespace(prompter=object() if interactive else None)

    def ensure_conversation(self):
        self.conversation_id = self.conversation_id or "conv-9"
        return self.conversation_id

    def info(self, text, style=""):
        self.lines.append(text)


# --------------------------------------------------------------------------- #
# The terminal
# --------------------------------------------------------------------------- #

def test_the_flags_parse_for_ask_run_chat_and_acp():
    parser = build_parser()
    for command in ("ask", "run", "chat"):
        args = parser.parse_args([command, "--remote", "build:/srv/app", "--accept-host-key", KEY])
        assert (args.remote, args.accept_host_key) == ("build:/srv/app", KEY)
    assert parser.parse_args(["acp", "--remote", "build"]).remote == "build"
    assert parser.parse_args(["acp"]).remote is None


def test_remote_binds_the_new_chat_before_the_first_turn():
    client = FakeClient()
    session = FakeSession(client)
    remote_folder.prepare(session, SimpleNamespace(remote="build:/srv/app", accept_host_key=""), None)
    assert client.calls[-1] == ("POST", "/api/conversations/conv-9/remote", {"url": "build:/srv/app",
                                                                            "accept_host_key": ""})
    assert session.code_folder is None and "ssh://build/srv/app" in session.lines[-1]
    assert "bubblewrap" in session.lines[-1]
    remote_folder.prepare(session, SimpleNamespace(remote=None), None)                # no flag: nothing called
    assert len(client.calls) == 2


def test_an_unknown_host_is_asked_and_bound_only_with_that_fingerprint():
    client = FakeClient(known=False)
    asked: list[str] = []
    state = remote_folder.bind_asking(client, "conv-1", "build:/srv", "", lambda q: asked.append(q) or "yes")
    assert KEY in asked[0] and state["url"] == "ssh://build/srv"
    assert client.calls[-1][2]["accept_host_key"] == KEY
    with pytest.raises(EngineError) as no:
        remote_folder.bind_asking(FakeClient(known=False), "conv-1", "build:/srv", "", lambda q: "no")
    assert "not accepted" in no.value.detail
    with pytest.raises(EngineError) as headless:                          # ask / run without a terminal, or --yes
        remote_folder.bind_asking(FakeClient(known=False), "conv-1", "build:/srv", "", None)
    assert f"--accept-host-key {KEY}" in headless.value.detail
    assert remote_folder.bind_asking(FakeClient(known=False), "conv-1", "build:/srv", KEY, None)["url"]


def test_the_remote_command_shows_moves_and_comes_back():
    client = FakeClient()
    session = FakeSession(client)
    remote_folder.command(session, "", None)
    assert "this computer" in session.lines[-1] and not client.calls
    remote_folder.command(session, "build:/srv/a", None)
    remote_folder.command(session, "build:/srv/b", None)
    assert client.calls[-1][1].endswith("/remote/move") and "srv/b" in session.lines[-1]
    remote_folder.command(session, "", None)
    assert "ssh://build/srv/b" in session.lines[-1]
    remote_folder.command(session, "off", None)
    assert client.calls[-1][0] == "DELETE" and "again" in session.lines[-1] and not client.bound


# --------------------------------------------------------------------------- #
# ACP
# --------------------------------------------------------------------------- #

def _server(client, remote: str = "", accept: str = ""):
    server = acp.AcpServer(lambda: client, write=lambda line: None, err=io.StringIO())
    server.remote, server.accept_host_key = remote, accept
    return server


def test_acp_binds_each_new_session_to_the_remote_folder(tmp_path):
    client = FakeClient()
    server = _server(client, remote="build:/srv/app")
    result = server.new_session({"cwd": str(tmp_path), "mcpServers": []})
    session = server.sessions[result.result["sessionId"]]
    assert session.remote == "ssh://build/srv/app" and not client.code_folders       # not the editor's folder
    assert ("POST", "/api/conversations", {"project_id": None}) in client.calls
    server._tool_call(session, {"call_id": "c1", "name": "read_file", "arguments": {"path": "src/a.py"}})
    meta = _server(FakeClient()).new_session({"cwd": str(tmp_path), "_meta": {"carlegid": {"remote": "build:/x"}}})
    assert meta.result["sessionId"]
    local = _server(FakeClient())
    plain = local.new_session({"cwd": str(tmp_path)})
    assert local.client.code_folders[plain.result["sessionId"]] == str(tmp_path.resolve())


def test_acp_names_the_flag_for_an_unknown_host_and_a_reopened_chat_keeps_its_binding(tmp_path):
    with pytest.raises(acp.RpcError) as unknown:
        _server(FakeClient(known=False), remote="build:/srv").new_session({"cwd": str(tmp_path)})
    assert f"--accept-host-key {KEY}" in unknown.value.message
    client = FakeClient(known=False)
    server = _server(client, remote="build:/srv", accept=KEY)
    session_id = server.new_session({"cwd": str(tmp_path)}).result["sessionId"]
    reopened = _server(client)                                        # a later `carlegid acp` without --remote
    from carlegid_cli import acp_sessions

    acp_sessions.load_session(reopened, {"sessionId": session_id, "cwd": str(tmp_path)})
    assert reopened.sessions[session_id].remote == "ssh://build/srv" and session_id not in client.code_folders


def test_a_remote_session_sends_no_editor_locations(tmp_path):
    sent: list[dict] = []
    server = acp.AcpServer(lambda: FakeClient(), write=lambda line: sent.append(__import__("json").loads(line)),
                           err=io.StringIO())
    server.remote = "build:/srv"
    session = server.sessions[server.new_session({"cwd": str(tmp_path)}).result["sessionId"]]
    server._tool_call(session, {"call_id": "c1", "name": "read_file", "arguments": {"path": "src/a.py"}})
    update = sent[-1]["params"]["update"]
    assert update["sessionUpdate"] == "tool_call" and update["locations"] == []
