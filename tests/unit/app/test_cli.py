"""
Tests of the `carlegid` terminal client (integrations/cli/carlegid_cli) against a fake engine:
a small HTTP server started on a free port that answers the same routes as the real one
(/api/conversations, /api/chat over SSE, /api/permissions, /api/chat/{id}/stop, ...).
The real engine is never contacted.
"""

from __future__ import annotations

import io
import json
import os
import signal
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[3]
CLI_DIR = PROJECT_ROOT / "integrations" / "cli"
sys.path.insert(0, str(CLI_DIR))

from carlegid_cli import app, client as client_module, render, turn  # noqa: E402
from tests.support.network_guard import refused_url


# --------------------------------------------------------------------------- #
# Fake engine
# --------------------------------------------------------------------------- #

class FakeEngine(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), FakeHandler)
        self.requests: list[tuple[str, str, dict | None]] = []
        self.decisions: dict[str, str] = {}
        self.decided = threading.Event()
        self.stopped = threading.Event()
        self.chat_body_fields = ["conversation_id", "message", "model", "effort"]
        self.conversations = {"c-old-1": {"id": "c-old-1", "title": "Old chat", "updated_at": "2026-10-01T10:00:00",
                                          "messages": [{"role": "user", "content": "hi"},
                                                       {"role": "assistant", "content": "Hello there"}]}}
        self.counter = 0
        self.script = "answer"        # behaviour of /api/chat

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}"

    def bodies(self, method: str, path: str) -> list[dict]:
        return [body for m, p, body in self.requests if m == method and p == path]


class FakeHandler(BaseHTTPRequestHandler):
    server: FakeEngine

    def log_message(self, *args):  # silence
        pass

    def _json(self, payload, status: int = 200) -> None:
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _body(self) -> dict | None:
        length = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(length)) if length else None

    def _record(self) -> dict | None:
        body = self._body()
        self.server.requests.append((self.command, self.path, body))
        return body

    def do_GET(self):
        self._record()
        engine = self.server
        if self.path == "/openapi.json":
            self._json({"components": {"schemas": {"ChatBody": {"properties": {f: {} for f in engine.chat_body_fields}}}}})
        elif self.path.startswith("/api/conversations/"):
            conversation = engine.conversations.get(self.path.rsplit("/", 1)[1])
            self._json(conversation or {"detail": "Conversation not found"}, 200 if conversation else 404)
        elif self.path.startswith("/api/conversations"):
            self._json([{k: v for k, v in c.items() if k != "messages"} for c in engine.conversations.values()])
        elif self.path == "/api/projects":
            self._json([{"id": "p-1", "name": "Website"}])
        elif self.path == "/api/models":
            self._json([{"name": "qwen3.5:4b"}, {"name": "qwen3-coder:30b"}])
        else:
            self._json({"detail": "Not Found"}, 404)

    def do_PATCH(self):
        body = self._record()
        self._json({"id": self.path.rsplit("/", 1)[1], **(body or {})})

    def do_POST(self):
        body = self._record() or {}
        engine = self.server
        if self.path == "/api/conversations":
            engine.counter += 1
            conversation = {"id": f"c-new-{engine.counter}", "title": "New chat", "project_id": body.get("project_id")}
            engine.conversations[conversation["id"]] = {**conversation, "messages": []}
            self._json(conversation)
        elif self.path.startswith("/api/permissions/"):
            engine.decisions[self.path.rsplit("/", 1)[1]] = body.get("decision")
            engine.decided.set()
            self._json({"ok": True})
        elif self.path.endswith("/stop"):
            engine.stopped.set()
            self._json({"stopped": True})
        elif self.path == "/api/chat":
            self._chat(body)
        else:
            self._json({"detail": "Not Found"}, 404)

    def _send_events(self, events) -> None:
        for event in events:
            self.wfile.write(f"data: {json.dumps(event)}\n\n".encode())
            self.wfile.flush()

    def _chat(self, body: dict) -> None:
        engine = self.server
        if engine.script == "busy":
            self._json({"detail": "CarlEgid is already answering in this chat"}, 409)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        conversation = {"id": body.get("conversation_id") or "c-auto", "title": "x"}
        self._send_events([{"type": "conversation", "conversation": conversation},
                           {"type": "message_start", "message_id": "m1", "model": "qwen3.5:4b"}])
        if engine.script == "permission":
            self._send_events([
                {"type": "tool_call", "call_id": "t1", "name": "run_shell", "arguments": {"command": "rm -rf build"}},
                {"type": "permission_request", "request_id": "r1", "tool": "run_shell",
                 "arguments": {"command": "rm -rf build"}, "summary": "Run: rm -rf build", "warning": ""},
            ])
            engine.decided.wait(5)
            decision = engine.decisions.get("r1", "deny")
            self._send_events([{"type": "permission_resolved", "request_id": "r1", "decision": decision},
                               {"type": "tool_result", "call_id": "t1", "name": "run_shell",
                                "output": "denied" if decision == "deny" else "ok", "ok": decision != "deny"},
                               {"type": "token", "text": "Done."}])
        elif engine.script == "error":
            self._send_events([{"type": "error", "text": "Ollama is not reachable"}])
        elif engine.script == "slow":
            self._send_events([{"type": "token", "text": "Working on it\n"}])
            engine.stopped.wait(10)
            self._send_events([{"type": "status", "text": "Answer interrupted"}])
        else:
            self._send_events([
                {"type": "status", "text": "Thinking about it"},
                {"type": "tool_call", "call_id": "t1", "name": "read_file", "arguments": {"path": "src/app.py"}},
                {"type": "tool_result", "call_id": "t1", "name": "read_file", "output": "...", "ok": True},
                {"type": "token", "text": "The **answer** "},
                {"type": "token", "text": "is `42`.\n"},
                {"type": "message_end", "message": {"id": "m1", "content": "The **answer** is `42`.\n"}},
            ])
        self._send_events([{"type": "done"}])


@pytest.fixture()
def engine(tmp_path, monkeypatch):
    monkeypatch.setattr(client_module, "CLI_CONFIG", tmp_path / "cli.json")
    monkeypatch.delenv("CARLEGID_TOKEN", raising=False)
    server = FakeEngine()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()


def run_cli(engine: FakeEngine, *argv: str, stdin: str = "", prompter=None, inputs: list[str] | None = None):
    out, err = io.StringIO(), io.StringIO()
    input_fn = None
    if inputs is not None:
        lines = iter(inputs)

        def input_fn(_prompt):
            try:
                return next(lines)
            except StopIteration:
                raise EOFError from None
    code = app.main([*argv, "--engine", engine.url], stdin=io.StringIO(stdin), stdout=out, stderr=err,
                    prompter=prompter, input_fn=input_fn)
    return code, out.getvalue(), err.getvalue()


# --------------------------------------------------------------------------- #
# ask / run
# --------------------------------------------------------------------------- #

def test_ask_streams_answer_and_tool_activity(engine):
    code, out, err = run_cli(engine, "ask", "what", "is", "the", "answer?", "--model", "qwen3.5:4b", "--effort", "fast")
    assert code == 0
    assert out == "The **answer** is `42`.\n"                # piped: Markdown unchanged
    assert "reading src/app.py…" in err and "Thinking about it" in err
    body = engine.bodies("POST", "/api/chat")[0]
    assert body["message"] == "what is the answer?"
    assert body["model"] == "qwen3.5:4b" and body["effort"] == "fast"
    assert body["conversation_id"] == "c-new-1"
    # the chat is remembered for --continue
    assert json.loads(client_module.CLI_CONFIG.read_text())["last_conversation"] == "c-new-1"


def test_ask_continue_and_chat_id(engine):
    run_cli(engine, "ask", "first")
    run_cli(engine, "ask", "-c", "second")
    run_cli(engine, "ask", "--chat", "c-old-1", "third")
    ids = [body["conversation_id"] for body in engine.bodies("POST", "/api/chat")]
    assert ids == ["c-new-1", "c-new-1", "c-old-1"]


def test_ask_json_prints_raw_events(engine):
    code, out, _ = run_cli(engine, "ask", "--json", "hi")
    events = [json.loads(line) for line in out.splitlines()]
    assert code == 0
    assert [e["type"] for e in events][-1] == "done"
    assert any(e["type"] == "token" and e["text"] == "The **answer** " for e in events)


def test_ask_stdin_context(engine):
    code, _, _ = run_cli(engine, "ask", "-", "explain this error", stdin="Traceback ...\nValueError: boom\n")
    assert code == 0
    message = engine.bodies("POST", "/api/chat")[0]["message"]
    assert message.startswith("explain this error\n\nInput (from stdin):\n```\nTraceback ...")
    assert "ValueError: boom" in message


def test_stdin_context_is_shortened():
    text = "a" * 50_000 + "THE END"
    shortened = app.stdin_context(text)
    assert len(shortened) < 31_000 and shortened.endswith("THE END") and "characters omitted" in shortened


def test_permission_denied_when_not_interactive(engine):
    engine.script = "permission"
    code, out, err = run_cli(engine, "ask", "clean the build")
    assert code == 2
    assert engine.decisions == {"r1": "deny"}
    assert "$ rm -rf build" in err and "permission denied (non-interactive)" in err and "--yes" in err


def test_permission_auto_approved_with_yes(engine):
    engine.script = "permission"
    code, out, err = run_cli(engine, "ask", "--yes", "clean the build")
    assert code == 0
    assert engine.decisions == {"r1": "allow_once"}
    assert "warning: --yes" in err and "auto-approved" in err
    assert out.strip() == "Done."


@pytest.mark.parametrize("answer,decision,exit_code", [("a\n", "allow_always", 0), ("y\n", "allow_once", 0),
                                                        ("n\n", "deny", 2), (None, "deny", 2)])
def test_permission_interactive_prompt(engine, answer, decision, exit_code):
    engine.script = "permission"
    questions = []

    def prompter(question):
        questions.append(question)
        return answer

    code, _, err = run_cli(engine, "ask", "clean", prompter=prompter)
    assert code == exit_code
    assert engine.decisions == {"r1": decision}
    assert "CarlEgid asks for permission: Run: rm -rf build" in err
    assert questions and "[a]lways" in questions[0]


def test_error_event_and_http_errors(engine):
    engine.script = "error"
    code, _, err = run_cli(engine, "ask", "hi")
    assert code == 1 and "Ollama is not reachable" in err
    engine.script = "busy"
    code, _, err = run_cli(engine, "ask", "hi")
    assert code == 1 and "already answering" in err


def test_engine_not_reachable(tmp_path, monkeypatch):
    monkeypatch.setattr(client_module, "CLI_CONFIG", tmp_path / "cli.json")
    err = io.StringIO()
    code = app.main(["ask", "hi", "--engine", refused_url()], stdout=io.StringIO(), stderr=err, prompter=None)
    assert code == 1 and "not reachable" in err.getvalue()


def test_run_with_folder_sets_code_folder(engine, tmp_path):
    code, _, err = run_cli(engine, "run", "--project", str(tmp_path), "add a test")
    assert code == 0
    patches = [(p, b) for m, p, b in engine.requests if m == "PATCH"]
    assert patches == [("/api/conversations/c-new-1", {"code_folder": str(tmp_path.resolve())})]
    assert engine.bodies("POST", "/api/chat")[0]["message"] == "add a test"


def test_run_with_project_name_and_missing_project(engine):
    code, _, _ = run_cli(engine, "run", "--project", "web", "fix the layout")
    assert code == 0
    assert engine.bodies("POST", "/api/conversations")[0]["project_id"] == "p-1"
    code, _, err = run_cli(engine, "run", "--project", "/no/such/folder-xyz", "task")
    assert code == 1 and "neither a folder nor a CarlEgid project" in err


def test_run_requires_project(engine):
    with pytest.raises(SystemExit):
        run_cli(engine, "run", "task")


# --------------------------------------------------------------------------- #
# chat REPL
# --------------------------------------------------------------------------- #

def test_chat_repl_commands(engine):
    inputs = ["/effort deep", "/model qwen3-coder:30b", "hello \\", "world", "/list", "/switch 1",
              "```", "code line", "```", "/plan", "/new", "/help", "/quit"]
    code, out, err = run_cli(engine, "chat", inputs=inputs)
    assert code == 0
    bodies = engine.bodies("POST", "/api/chat")
    assert bodies[0]["message"] == "hello \nworld"
    assert bodies[0]["effort"] == "deep" and bodies[0]["model"] == "qwen3-coder:30b"
    assert "Old chat" in out                                        # /list
    assert "chat: Old chat (2 messages)" in err                      # /switch 1
    assert bodies[1]["message"] == "```\ncode line\n```" and bodies[1]["conversation_id"] == "c-old-1"
    assert "unknown command /plan" in err                            # no plan flag in this engine
    assert "/plan" not in err.split("Commands:")[1]
    assert "new chat" in err


def test_chat_plan_mode_when_supported(engine):
    engine.chat_body_fields.append("plan_mode")
    code, _, err = run_cli(engine, "chat", inputs=["/plan", "do it"])     # EOF exits
    assert code == 0 and "plan mode: on" in err
    assert engine.bodies("POST", "/api/chat")[0]["plan_mode"] is True


def test_chat_project_and_models(engine, tmp_path):
    code, _, err = run_cli(engine, "chat", inputs=["/project " + str(tmp_path), "hi", "/model", "/project off"])
    assert code == 0
    assert "qwen3-coder:30b" in err
    patches = [b for m, p, b in engine.requests if m == "PATCH"]
    assert patches == [{"code_folder": str(tmp_path.resolve())}, {"code_folder": ""}]


# --------------------------------------------------------------------------- #
# Rendering, helpers, configuration
# --------------------------------------------------------------------------- #

def test_markdown_rendering_in_fragments():
    text = "# Title\nSome **bold** and `code` here, *italic* too.\n- item\n```python\ndef f(x):  # note\n    return 'a'\n```\n"
    whole, pieces = io.StringIO(), io.StringIO()
    stream = render.MarkdownStream(whole, color=True)
    stream.feed(text)
    stream.finish()
    stream = render.MarkdownStream(pieces, color=True)
    for char in text:
        stream.feed(char)
    stream.finish()
    for output in (whole.getvalue(), pieces.getvalue()):
        visible = output
        for code in ("\033[0m", "\033[1m", "\033[2m", "\033[3m", "\033[4m", "\033[32m", "\033[34m", "\033[35m",
                     "\033[36m", "\033[90m"):
            visible = visible.replace(code, "")
        assert "**" not in visible and "`code`" not in visible
        assert "Some bold and code here, italic too." in visible
        assert "• item" in visible and "def f(x):  # note" in visible
    assert "\033[1mbold" in pieces.getvalue()
    assert "\033[35mdef\033[0m" in pieces.getvalue() and "\033[90m# note" in pieces.getvalue()


def test_plain_output_is_unchanged():
    out = io.StringIO()
    stream = render.MarkdownStream(out, color=False)
    stream.feed("**x**")
    stream.finish()
    assert out.getvalue() == "**x**\n"


def test_highlight_languages():
    assert "\033[32m\"hi\"" in render.highlight('const s = "hi"; // c', "js")
    assert "\033[90m// c" in render.highlight('const s = "hi"; // c', "js")
    assert "\033[90m" not in render.highlight("x = a // b", "python")     # floor division, not a comment


def test_describe_tool_calls():
    assert turn.describe_tool_call("run_shell", {"command": "pytest -q"}) == "$ pytest -q"
    assert turn.describe_tool_call("edit_file", {"path": "a.py"}) == "editing a.py…"
    assert turn.describe_tool_call("web_search", {"query": "x"}) == "searching the web: x…"
    assert turn.describe_tool_call("generate_image", {"prompt": "a cat"}) == "⚙ generate_image a cat"


def test_localized_texts(monkeypatch):
    monkeypatch.setattr(turn, "_catalogs", {"it": {"Reading page: {url}": "Leggo la pagina: {url}"}})
    event = {"text": "Reading page: x", "key": "Reading page: {url}", "params": {"url": "x"}}
    assert turn.localized(event, "text", "it") == "Leggo la pagina: x"
    assert turn.localized(event, "text", None) == "Reading page: x"
    assert turn.localized({"summary": "S"}, "summary", "it") == "S"


def test_engine_url_from_settings(tmp_path):
    settings = tmp_path / "settings.yaml"
    settings.write_text("server:\n  engine_host: 0.0.0.0\n  engine_port: 9999\n  lan_access: true\n  https: true\n")
    assert client_module.engine_url_from_settings(settings) == "https://127.0.0.1:9999"
    settings.write_text("server:\n  engine_host: 127.0.0.1\n  engine_port: 8780\n  lan_access: false\n")
    assert client_module.engine_url_from_settings(settings) == "http://127.0.0.1:8780"
    assert client_module.engine_url_from_settings(tmp_path / "missing.yaml") == "http://127.0.0.1:8780"


def test_token_is_sent(engine, monkeypatch):
    monkeypatch.setenv("CARLEGID_TOKEN", "secret-token")
    seen = []
    original = FakeHandler.do_GET

    def spy(self):
        seen.append(self.headers.get("Authorization"))
        original(self)

    monkeypatch.setattr(FakeHandler, "do_GET", spy)
    run_cli(engine, "chat", inputs=["/list"])
    assert seen and set(seen) == {"Bearer secret-token"}


# --------------------------------------------------------------------------- #
# Real process: Ctrl+C and the launcher
# --------------------------------------------------------------------------- #

def _cli_env(tmp_path) -> dict:
    env = {**os.environ, "PYTHONPATH": str(CLI_DIR), "HOME": str(tmp_path), "NO_COLOR": "1",
           "CARLEGID_PYTHON": sys.executable}
    env.pop("CARLEGID_TOKEN", None)
    return env


def test_ctrl_c_stops_the_turn(engine, tmp_path):
    # Readiness: the first answer line is printed by the main thread inside run_turn's SIGINT latch,
    # so the signal sent right after it is always handled by the turn (no sleep needed).
    engine.script = "slow"
    started = time.monotonic()
    process = subprocess.Popen([sys.executable, "-m", "carlegid_cli", "ask", "long task", "--engine", engine.url],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                               env=_cli_env(tmp_path), text=True)
    assert process.stdout.readline() == "Working on it\n"
    ready = time.monotonic() - started
    process.send_signal(signal.SIGINT)
    try:
        _, err = process.communicate(timeout=15)
    except subprocess.TimeoutExpired:
        process.kill()
        _, err = process.communicate(timeout=5)
        raise AssertionError(f"the client hung after Ctrl+C; stderr={err!r} requests={engine.requests!r}") from None
    trace = (f"stderr={err!r} rc={process.returncode} ready_after={ready:.2f}s "
             f"total={time.monotonic() - started:.2f}s requests={engine.requests!r}")
    assert engine.stopped.is_set(), trace
    assert "interrupting" in err and "Answer interrupted" in err, trace
    assert process.returncode == 1, trace


def _waiting_for_events() -> bool:
    """The main thread is inside EventStream.next, the wait the signal must land in (read from its live stack)."""
    frame = sys._current_frames().get(threading.main_thread().ident)
    while frame is not None:
        if frame.f_code.co_name == "next" and frame.f_code.co_filename.endswith("client.py"):
            return True
        frame = frame.f_back
    return False


def test_ctrl_c_while_waiting_never_breaks_the_queue(engine, python_sigint):
    """Regression (audit 2026-10-14 #21): SIGINT during queue.get used to escape the loop or corrupt its lock."""
    engine.script = "slow"

    def press_ctrl_c():
        deadline = time.monotonic() + 30                     # only a bound: each wait ends as soon as it is met
        while not engine.bodies("POST", "/api/chat") and time.monotonic() < deadline:
            time.sleep(0.01)
        while not _waiting_for_events() and time.monotonic() < deadline:
            time.sleep(0.001)
        os.kill(os.getpid(), signal.SIGINT)

    presser = threading.Thread(target=press_ctrl_c, daemon=True)
    presser.start()
    code, _, err = run_cli(engine, "ask", "long task")
    presser.join(5)
    assert engine.stopped.is_set(), err
    assert code == 1 and "interrupting" in err and "Answer interrupted" in err
    assert signal.getsignal(signal.SIGINT) is signal.default_int_handler      # the latch restored it


def test_install_cli_creates_launcher(engine, tmp_path):
    env = _cli_env(tmp_path)
    subprocess.run(["bash", str(PROJECT_ROOT / "scripts" / "install" / "install_cli.sh")], env=env, check=True,
                   capture_output=True, text=True)
    launcher = tmp_path / ".local" / "bin" / "carlegid"
    assert launcher.exists() and os.access(launcher, os.X_OK)
    result = subprocess.run([str(launcher), "ask", "hi", "--engine", engine.url], env=env, capture_output=True,
                            text=True, timeout=30)
    assert result.returncode == 0 and result.stdout == "The **answer** is `42`.\n"
    subprocess.run(["bash", str(PROJECT_ROOT / "scripts" / "install" / "install_cli.sh"), "--remove"], env=env, check=True,
                   capture_output=True)
    assert not launcher.exists()


# --------------------------------------------------------------------------- #
# Contract with the real engine API (FastAPI TestClient, no model calls)
# --------------------------------------------------------------------------- #

def test_engine_api_contract(isolated_settings, tmp_path):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as api:
        fields = set(api.get("/openapi.json").json()["components"]["schemas"]["ChatBody"]["properties"])
        assert {"conversation_id", "message", "model", "effort", "computer_access", "language"} <= fields
        conversation = api.post("/api/conversations", json={"model": None, "project_id": None}).json()
        patched = api.patch(f"/api/conversations/{conversation['id']}", json={"code_folder": str(tmp_path)})
        assert patched.status_code == 200 and patched.json()["code_folder"] == str(tmp_path.resolve())
        assert api.post(f"/api/chat/{conversation['id']}/stop").json() == {"stopped": False}
        assert api.post("/api/permissions/unknown", json={"decision": "deny"}).status_code == 404
        assert isinstance(api.get("/api/projects").json(), list)
