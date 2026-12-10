"""
I11: `carlegid acp` (integrations/cli/carlegid_cli/acp.py), the Agent Client Protocol server, against a fake engine:
a small HTTP server answering /api/projects, /api/conversations, /api/chat (SSE), /api/permissions and the stop route.
The real engine is never contacted. The editor side is simulated: it reads the JSON-RPC lines the server writes and
answers the session/request_permission requests.
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CLI_DIR = PROJECT_ROOT / "integrations" / "cli"
sys.path.insert(0, str(CLI_DIR))

from carlegid_cli import acp  # noqa: E402
from carlegid_cli.client import EngineClient  # noqa: E402
from tests.support.network_guard import refused_url

PYTHON = sys.executable


# --------------------------------------------------------------------------- #
# Fake engine
# --------------------------------------------------------------------------- #

class FakeEngine(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, project_folder: str = ""):
        super().__init__(("127.0.0.1", 0), FakeHandler)
        self.requests: list[tuple[str, str, dict | None]] = []
        self.decisions: dict[str, str] = {}
        self.decided = threading.Event()
        self.stopped = threading.Event()
        self.project_folder = project_folder
        self.counter = 0
        self.script = "edit"

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}"

    def bodies(self, method: str, prefix: str) -> list[dict]:
        return [body for m, p, body in self.requests if m == method and p.startswith(prefix)]


class FakeHandler(BaseHTTPRequestHandler):
    server: FakeEngine

    def log_message(self, *args):
        pass

    def _json(self, data, status: int = 200) -> None:
        raw = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _body(self) -> dict | None:
        length = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(length)) if length else None

    def do_GET(self):
        self.server.requests.append(("GET", self.path, None))
        if self.path == "/api/projects":
            projects = [{"id": "p-other", "name": "Other", "folder": "/nowhere/else"}]
            if self.server.project_folder:
                projects.append({"id": "p-1", "name": "Proj", "folder": self.server.project_folder})
            return self._json(projects)
        self._json({"detail": "not found"}, 404)

    def do_PATCH(self):
        self.server.requests.append(("PATCH", self.path, self._body()))
        self._json({"ok": True})

    def do_POST(self):
        body = self._body()
        self.server.requests.append(("POST", self.path, body))
        if self.path == "/api/conversations":
            self.server.counter += 1
            return self._json({"id": f"conv-{self.server.counter}", "title": ""})
        if self.path.startswith("/api/permissions/"):
            self.server.decisions[self.path.rsplit("/", 1)[1]] = (body or {}).get("decision")
            self.server.decided.set()
            return self._json({"ok": True})
        if self.path.endswith("/stop"):
            self.server.stopped.set()
            return self._json({"stopped": True})
        if self.path == "/api/chat":
            return self._chat(body or {})
        self._json({"detail": "not found"}, 404)

    def _send(self, event: dict) -> None:
        self.wfile.write(f"data: {json.dumps(event)}\n\n".encode())
        self.wfile.flush()

    def _chat(self, body: dict) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        send, server = self._send, self.server
        send({"type": "conversation", "conversation": {"id": body.get("conversation_id")}})
        if server.script == "slow":
            send({"type": "token", "text": "Working"})
            server.stopped.wait(10)
            send({"type": "status", "text": "stopped"})
            send({"type": "done"})
            return
        if server.script == "error":
            send({"type": "error", "text": "the model is not available"})
            send({"type": "done"})
            return
        send({"type": "thinking", "text": "Let me plan."})
        send({"type": "tool_call", "call_id": "t1", "name": "update_todos", "arguments": {"items": [
            {"id": "1", "text": "Write the file", "status": "in_progress"},
            {"id": "2", "text": "Old idea", "status": "cancelled"},
            {"id": "3", "text": "Run the tests", "status": "pending"}]}})
        send({"type": "tool_result", "call_id": "t1", "name": "update_todos", "output": "Todo list updated", "ok": True})
        arguments = {"path": "src/app.py", "content": "print(1)\n"}
        send({"type": "tool_call", "call_id": "t2", "name": "write_file", "arguments": arguments})
        permission = {"type": "permission_request", "request_id": "r1", "tool": "write_file", "arguments": arguments,
                      "summary": "Write src/app.py", "warning": "", "folder": ""}
        if server.script == "destructive":
            permission["destructive"] = {"items": [{"title": "Delete 3 files", "lines": ["a.py", "b.py", "c.py"]}]}
        send(permission)
        server.decided.wait(10)
        decision = server.decisions.get("r1")
        allowed = decision in ("allow_once", "allow_always", "confirm_destructive")
        send({"type": "permission_resolved", "request_id": "r1", "decision": decision})
        send({"type": "tool_result", "call_id": "t2", "name": "write_file",
              "output": "written" if allowed else "the user DENIED the permission", "ok": allowed})
        send({"type": "token", "text": "Done: "})
        send({"type": "token", "text": "file written." if allowed else "not written."})
        send({"type": "message_end", "message": {"content": "Done"}})
        send({"type": "done"})


@pytest.fixture()
def engine(tmp_path):
    server = FakeEngine(project_folder=str(tmp_path))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()


# --------------------------------------------------------------------------- #
# Simulated editor
# --------------------------------------------------------------------------- #

class Editor:
    """Collects what the server writes and answers its permission requests with `answer(params) -> result | None`."""

    def __init__(self, engine_url: str, answer=None, permission_timeout: float = 5.0):
        self.lines: queue.Queue = queue.Queue()
        self.messages: list[dict] = []
        self.answer = answer
        self.server = acp.AcpServer(lambda: EngineClient(engine_url), write=self._written,
                                    permission_timeout=permission_timeout, err=open(os.devnull, "w"))
        self._ids = iter(range(1, 10_000))

    def _written(self, line: str) -> None:
        message = json.loads(line)
        assert "\n" not in line
        self.messages.append(message)
        if message.get("method") == "session/request_permission" and self.answer is not None:
            result = self.answer(message["params"])
            if result is not None:
                threading.Thread(target=self.server.handle_line,
                                 args=(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}),)).start()
        self.lines.put(message)

    def call(self, method: str, params: dict, timeout: float = 10.0) -> dict:
        request_id = next(self._ids) + 1000
        self.server.handle_line(json.dumps({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}))
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            for message in list(self.messages):
                if message.get("id") == request_id and "method" not in message:
                    return message
            time.sleep(0.01)
        raise AssertionError(f"no response to {method}")

    def updates(self, kind: str | None = None) -> list[dict]:
        found = [m["params"]["update"] for m in self.messages if m.get("method") == "session/update"]
        return [u for u in found if kind is None or u["sessionUpdate"] == kind]

    def permission_requests(self) -> list[dict]:
        return [m for m in self.messages if m.get("method") == "session/request_permission"]


def selected(option_id: str):
    return lambda params: {"outcome": {"outcome": "selected", "optionId": option_id}}


# --------------------------------------------------------------------------- #
# Protocol
# --------------------------------------------------------------------------- #

def test_initialize_announces_protocol_and_capabilities(engine):
    editor = Editor(engine.url)
    response = editor.call("initialize", {"protocolVersion": 1, "clientCapabilities": {"fs": {"readTextFile": True}}})
    result = response["result"]
    assert response["jsonrpc"] == "2.0"
    assert result["protocolVersion"] == 1
    assert result["agentCapabilities"]["loadSession"] is True              # PC-2.2: session/load (acp_sessions.py)
    assert result["agentCapabilities"]["promptCapabilities"] == {"image": False, "audio": False, "embeddedContext": True}
    assert result["authMethods"] == [] and result["agentInfo"]["name"] == "carlegid"
    assert editor.call("authenticate", {"methodId": "x"})["result"] == {}


def test_errors_unknown_method_parse_error_and_unknown_session(engine):
    editor = Editor(engine.url)
    assert editor.call("session/list", {})["error"]["code"] == acp.METHOD_NOT_FOUND
    editor.server.handle_line("{not json")
    assert editor.messages[-1]["error"]["code"] == acp.PARSE_ERROR
    response = editor.call("session/prompt", {"sessionId": "nope", "prompt": [{"type": "text", "text": "hi"}]})
    assert response["error"]["code"] == acp.INVALID_PARAMS


def test_new_session_maps_cwd_to_project_and_code_folder(engine, tmp_path):
    editor = Editor(engine.url)
    folder = tmp_path / "pkg" / "sub"
    folder.mkdir(parents=True)
    result = editor.call("session/new", {"cwd": str(folder), "mcpServers": []})["result"]
    assert result["sessionId"] == "conv-1"
    assert {m["id"] for m in result["modes"]["availableModes"]} == {"agent", "plan"}
    assert engine.bodies("POST", "/api/conversations")[-1]["project_id"] == "p-1"     # cwd lies in the project folder
    assert engine.bodies("PATCH", "/api/conversations/conv-1")[-1] == {"code_folder": str(folder.resolve())}
    # a folder outside every project: a plain chat with that code folder
    other = Editor(engine.url)
    engine.project_folder = ""
    other.call("session/new", {"cwd": str(folder), "mcpServers": []})
    assert engine.bodies("POST", "/api/conversations")[-1]["project_id"] is None
    # relative cwd: invalid params
    assert editor.call("session/new", {"cwd": "relative/dir", "mcpServers": []})["error"]["code"] == acp.INVALID_PARAMS


def test_a_new_session_asks_the_engine_to_prewarm_after_its_answer(engine, tmp_path):
    """PC-2.4: POST /api/editor/prewarm once the response is out; an engine without the route (this fake: 404)."""
    editor = Editor(engine.url)
    assert editor.call("session/new", {"cwd": str(tmp_path), "mcpServers": []})["result"]["sessionId"] == "conv-1"
    deadline = time.monotonic() + 5
    while not engine.bodies("POST", "/api/editor/prewarm") and time.monotonic() < deadline:
        time.sleep(0.01)
    assert engine.bodies("POST", "/api/editor/prewarm") == [{"conversation_id": "conv-1"}]
    assert editor.call("session/set_mode", {"sessionId": "conv-1", "modeId": "plan"})["result"] == {}   # unharmed


def test_prompt_streams_updates_and_permission_decided_in_the_editor(engine, tmp_path):
    editor = Editor(engine.url, answer=selected("allow_once"))
    session = editor.call("session/new", {"cwd": str(tmp_path), "mcpServers": []})["result"]["sessionId"]
    prompt = [{"type": "text", "text": "Create the app"},
              {"type": "resource", "resource": {"uri": f"file://{tmp_path}/notes.md", "text": "use ```fences```"}},
              {"type": "resource_link", "uri": f"file://{tmp_path}/README.md", "name": "README.md"}]
    response = editor.call("session/prompt", {"sessionId": session, "prompt": prompt})
    assert response["result"] == {"stopReason": "end_turn"}
    message = engine.bodies("POST", "/api/chat")[-1]["message"]
    assert message.startswith("Create the app") and "````\nuse ```fences```\n````" in message
    assert f"@{tmp_path}/README.md" in message
    assert engine.bodies("POST", "/api/chat")[-1].get("plan_mode") is None
    # updates: thought, plan from update_todos (cancelled item left out), tool calls with kinds and locations
    assert editor.updates("agent_thought_chunk")[0]["content"]["text"] == "Let me plan."
    plan = editor.updates("plan")[0]["entries"]
    assert plan == [{"content": "Write the file", "priority": "medium", "status": "in_progress"},
                    {"content": "Run the tests", "priority": "medium", "status": "pending"}]
    calls = {u["toolCallId"]: u for u in editor.updates("tool_call")}
    assert calls["t1"]["kind"] == "think" and calls["t2"]["kind"] == "edit"
    assert calls["t2"]["locations"] == [{"path": f"{tmp_path}/src/app.py"}]
    assert calls["t2"]["status"] == "in_progress"
    # the permission request belongs to tool call t2 and offers the engine's decisions
    request = editor.permission_requests()[0]["params"]
    assert request["sessionId"] == session and request["toolCall"]["toolCallId"] == "t2"
    assert [o["optionId"] for o in request["options"]] == ["allow_once", "allow_always", "deny"]
    assert [o["kind"] for o in request["options"]] == ["allow_once", "allow_always", "reject_once"]
    assert engine.decisions["r1"] == "allow_once"
    finished = {u["toolCallId"]: u for u in editor.updates("tool_call_update")}
    assert finished["t2"]["status"] == "completed"
    assert finished["t2"]["content"][0]["content"]["text"] == "written"
    text = "".join(u["content"]["text"] for u in editor.updates("agent_message_chunk"))
    assert text == "Done: file written."                      # message_end does not repeat a streamed answer


@pytest.mark.parametrize("answer", [
    None,                                                                        # the editor never answers
    lambda params: {"outcome": {"outcome": "cancelled"}},
    selected("allow_everything"),                                                # not an offered option
    lambda params: "garbage",
])
def test_permission_without_an_explicit_choice_is_denied(engine, tmp_path, answer):
    editor = Editor(engine.url, answer=answer, permission_timeout=0.5)
    session = editor.call("session/new", {"cwd": str(tmp_path), "mcpServers": []})["result"]["sessionId"]
    response = editor.call("session/prompt", {"sessionId": session, "prompt": [{"type": "text", "text": "go"}]})
    assert response["result"]["stopReason"] == "end_turn"
    assert engine.decisions["r1"] == "deny"
    finished = {u["toolCallId"]: u for u in editor.updates("tool_call_update")}
    assert finished["t2"]["status"] == "failed"


def test_permission_error_response_is_denied(engine, tmp_path):
    editor = Editor(engine.url, permission_timeout=5)

    def reply_with_error(line):
        message = json.loads(line)
        editor.messages.append(message)
        if message.get("method") == "session/request_permission":
            threading.Thread(target=editor.server.handle_line, args=(json.dumps(
                {"jsonrpc": "2.0", "id": message["id"], "error": {"code": -32603, "message": "dialog failed"}}),)).start()

    editor.server._write_raw = reply_with_error
    session = editor.call("session/new", {"cwd": str(tmp_path), "mcpServers": []})["result"]["sessionId"]
    editor.call("session/prompt", {"sessionId": session, "prompt": [{"type": "text", "text": "go"}]})
    assert engine.decisions["r1"] == "deny"


def test_destructive_action_offers_only_an_explicit_confirmation(engine, tmp_path):
    engine.script = "destructive"
    seen = []

    def confirm(params):
        seen.append(params)
        return {"outcome": {"outcome": "selected", "optionId": "confirm_destructive"}}

    editor = Editor(engine.url, answer=confirm)
    session = editor.call("session/new", {"cwd": str(tmp_path), "mcpServers": []})["result"]["sessionId"]
    editor.call("session/prompt", {"sessionId": session, "prompt": [{"type": "text", "text": "clean up"}]})
    options = seen[0]["options"]
    assert [o["optionId"] for o in options] == ["confirm_destructive", "deny"]
    assert not any(o["kind"] == "allow_always" for o in options)              # never "always" for a destructive action
    assert "Delete 3 files" in seen[0]["toolCall"]["content"][0]["content"]["text"]
    assert engine.decisions["r1"] == "confirm_destructive"
    # "allow_always" is not an option of a destructive request: it is refused
    engine.decisions.clear()
    engine.decided.clear()
    editor.answer = selected("allow_always")
    editor.call("session/prompt", {"sessionId": session, "prompt": [{"type": "text", "text": "again"}]})
    assert engine.decisions["r1"] == "deny"


def test_cancel_stops_the_engine_turn(engine, tmp_path):
    engine.script = "slow"
    editor = Editor(engine.url)
    session = editor.call("session/new", {"cwd": str(tmp_path), "mcpServers": []})["result"]["sessionId"]
    request = json.dumps({"jsonrpc": "2.0", "id": 77, "method": "session/prompt",
                          "params": {"sessionId": session, "prompt": [{"type": "text", "text": "long task"}]}})
    editor.server.handle_line(request)
    deadline = time.monotonic() + 5
    while not editor.updates("agent_message_chunk") and time.monotonic() < deadline:
        time.sleep(0.01)
    editor.server.handle_line(json.dumps({"jsonrpc": "2.0", "method": "session/cancel", "params": {"sessionId": session}}))
    assert engine.stopped.wait(5)
    editor.server.join()
    response = next(m for m in editor.messages if m.get("id") == 77)
    assert response["result"] == {"stopReason": "cancelled"}
    assert any(p.endswith(f"/api/chat/{session}/stop") for _, p, _ in engine.requests)


def test_plan_mode_and_engine_error(engine, tmp_path):
    engine.script = "error"
    editor = Editor(engine.url)
    session = editor.call("session/new", {"cwd": str(tmp_path), "mcpServers": []})["result"]["sessionId"]
    assert editor.call("session/set_mode", {"sessionId": session, "modeId": "plan"})["result"] == {}
    assert editor.call("session/set_mode", {"sessionId": session, "modeId": "yolo"})["error"]["code"] == acp.INVALID_PARAMS
    response = editor.call("session/prompt", {"sessionId": session, "prompt": [{"type": "text", "text": "plan it"}]})
    assert response["result"]["stopReason"] == "end_turn"
    assert engine.bodies("POST", "/api/chat")[-1]["plan_mode"] is True
    assert "the model is not available" in editor.updates("agent_message_chunk")[-1]["content"]["text"]


def test_engine_unreachable_is_a_json_rpc_error(tmp_path):
    editor = Editor(refused_url())                     # nothing listens there
    response = editor.call("session/new", {"cwd": str(tmp_path), "mcpServers": []})
    assert response["error"]["code"] == acp.INTERNAL_ERROR
    assert "not reachable" in response["error"]["message"]


def test_tool_kinds_and_prompt_text():
    assert acp.tool_kind("run_shell") == "execute" and acp.tool_kind("git_commit") == "execute"
    assert acp.tool_kind("read_file") == "read" and acp.tool_kind("web_search") == "search"
    assert acp.tool_kind("something_new") == "other"
    assert acp.prompt_text([{"type": "image", "data": "x", "mimeType": "image/png"}, {"type": "text", "text": " hi "}]) == "hi"


# --------------------------------------------------------------------------- #
# End to end: the real `carlegid acp` process on stdio
# --------------------------------------------------------------------------- #

def test_carlegid_acp_process_speaks_json_lines_on_stdio(engine, tmp_path):
    env = {**os.environ, "PYTHONPATH": str(CLI_DIR), "CARLEGID_TOKEN": "", "HOME": str(tmp_path)}
    process = subprocess.Popen([PYTHON, "-m", "carlegid_cli", "acp", "--engine", engine.url], stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, text=True, bufsize=1)
    try:
        def send(message):
            process.stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
            process.stdin.flush()

        def read_until(predicate, limit=200):
            for _ in range(limit):
                line = process.stdout.readline()
                assert line, process.stderr.read()
                message = json.loads(line)                    # every stdout line is one JSON-RPC message
                if predicate(message):
                    return message
            raise AssertionError("message not found")

        send({"id": 1, "method": "initialize", "params": {"protocolVersion": 1, "clientCapabilities": {}}})
        assert read_until(lambda m: m.get("id") == 1)["result"]["protocolVersion"] == 1
        send({"id": 2, "method": "session/new", "params": {"cwd": str(tmp_path), "mcpServers": []}})
        session = read_until(lambda m: m.get("id") == 2)["result"]["sessionId"]
        send({"id": 3, "method": "session/prompt", "params": {"sessionId": session, "prompt": [{"type": "text", "text": "go"}]}})
        permission = read_until(lambda m: m.get("method") == "session/request_permission")
        send({"id": permission["id"], "result": {"outcome": {"outcome": "selected", "optionId": "deny"}}})
        assert read_until(lambda m: m.get("id") == 3)["result"] == {"stopReason": "end_turn"}
        assert engine.decisions["r1"] == "deny"
    finally:
        process.stdin.close()
        process.wait(timeout=10)
        process.stdout.close()
        process.stderr.close()
    assert process.returncode == 0
