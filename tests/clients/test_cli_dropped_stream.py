"""
17 December: `carlegid ask` printed one line and exited 0. A turn's stream that ends before its "done" event (the
connection dropped) must never look like a success: the CLI follows the turn again while the engine runs it
(GET /api/chat/{id}/stream, without showing anything twice), reads the answer the engine saved when the turn ended
meanwhile, and otherwise prints a clear error and exits 1. Fake clients and a fake HTTP engine on an ephemeral
loopback port: no real engine.
"""

from __future__ import annotations

import http.server
import io
import json
import sys
import threading
from pathlib import Path

CLI_DIR = Path(__file__).resolve().parents[2] / "integrations" / "cli"
sys.path.insert(0, str(CLI_DIR))

from carlegid_cli import turn  # noqa: E402
from carlegid_cli.client import EngineClient, EngineError  # noqa: E402

CONVERSATION = {"type": "conversation", "conversation": {"id": "c1"}}
HISTORY = {"type": "history", "messages": [{"id": "u1", "role": "user", "seq": 7, "content": "ciao"}],
           "partial": True, "after_seq": 6}
TOOL = {"type": "tool_call", "name": "read_file", "arguments": {"path": "notes.md"}}


class FakeClient:
    def __init__(self, first, resumed=None, busy=(True,), saved=None):
        self.first, self.resumed, self.busy_answers = first, list(resumed or []), list(busy)
        self.saved = saved or []
        self.calls: list[str] = []

    def stream_chat(self, body, path="/api/chat"):
        self.calls.append("chat")
        yield from self.first

    def busy(self, conversation_id):
        self.calls.append("busy")
        answer = self.busy_answers.pop(0) if self.busy_answers else False
        if isinstance(answer, Exception):
            raise answer
        return answer

    def resume_stream(self, conversation_id):
        self.calls.append("resume")
        yield from (self.resumed.pop(0) if self.resumed else [{"type": "done"}])

    def get_conversation(self, conversation_id):
        self.calls.append("conversation")
        return {"id": conversation_id, "messages": self.saved}


def _run(client, body=None):
    out, err = io.StringIO(), io.StringIO()
    result = turn.run_turn(client, body or {"message": "ciao"}, turn.TurnOptions(), out, err)
    return result, out.getvalue(), err.getvalue()


def test_a_turn_that_ends_with_done_is_a_success_as_before():
    client = FakeClient([CONVERSATION, HISTORY, {"type": "token", "text": "Ciao!"}, {"type": "done"}])
    result, out, err = _run(client)
    assert result.exit_code == turn.EXIT_OK and out.strip() == "Ciao!" and "error" not in err
    assert client.calls == ["chat"]


def test_a_dropped_stream_is_followed_again_and_nothing_is_shown_twice():
    first = [CONVERSATION, HISTORY, {"type": "token", "text": "Leggo "}, TOOL, {"type": "token", "text": "il fi"}]
    replay = [{"type": "resume", "conversation_id": "c1", "after_seq": 7},
              {"type": "token", "text": "Leggo "}, TOOL, {"type": "token", "text": "il file: fatto."},   # merged
              {"type": "activity", "phase": "writing"},
              {"type": "message_end", "message": {"id": "a1", "content": "il file: fatto."}}, {"type": "done"}]
    client = FakeClient(first, resumed=[replay])
    result, out, err = _run(client)
    assert result.exit_code == turn.EXIT_OK, err
    assert out.strip() == "Leggo il file: fatto."
    assert err.count("reading notes.md") == 1 and "following the turn again" in err
    assert result.final == "il file: fatto." and client.calls == ["chat", "busy", "resume"]


def test_a_turn_that_ended_meanwhile_shows_the_answer_the_engine_saved():
    first = [CONVERSATION, HISTORY, {"type": "token", "text": "Sto per"}]
    saved = [{"id": "a0", "role": "assistant", "seq": 5, "content": "an older answer"},
             {"id": "u1", "role": "user", "seq": 7, "content": "ciao"},
             {"id": "a1", "role": "assistant", "seq": 8, "content": "Sto per rispondere: ciao!"}]
    client = FakeClient(first, busy=(False,), saved=saved)
    result, out, err = _run(client)
    assert result.exit_code == turn.EXIT_OK, err
    assert out.strip() == "Sto per rispondere: ciao!" and "the answer it saved follows" in err


def test_a_stream_reopened_after_the_turn_ended_reads_the_saved_answer():
    client = FakeClient([CONVERSATION, HISTORY], resumed=[[{"type": "done"}]], busy=(True, False),
                        saved=[{"id": "a1", "role": "assistant", "seq": 8, "content": "Fatto."}])
    result, out, _ = _run(client)
    assert result.exit_code == turn.EXIT_OK and out.strip() == "Fatto."
    assert client.calls == ["chat", "busy", "resume", "busy", "conversation"]


def test_no_answer_anywhere_is_an_error_with_exit_code_1():
    client = FakeClient([CONVERSATION, HISTORY, {"type": "token", "text": "User: [Thu] ciao"}], busy=(False,),
                        saved=[{"id": "u1", "role": "user", "seq": 7, "content": "ciao"}])
    result, _, err = _run(client)
    assert result.exit_code == turn.EXIT_ERROR
    assert "closed before the end of the turn" in result.error and "chat c1" in result.error
    assert "error:" in err


def test_a_stream_dropped_before_the_chat_was_named_is_an_error():
    result, _, err = _run(FakeClient([]))
    assert result.exit_code == turn.EXIT_ERROR and "closed before the end of the turn" in err


def test_an_unreachable_engine_after_the_drop_is_an_error():
    client = FakeClient([CONVERSATION, HISTORY], busy=(EngineError(0, "not reachable"),))
    result, _, _ = _run(client)
    assert result.exit_code == turn.EXIT_ERROR


def test_following_again_stops_after_a_few_attempts():
    replay = [{"type": "resume", "conversation_id": "c1"}]
    client = FakeClient([CONVERSATION, HISTORY], resumed=[replay] * 10, busy=(True,) * 10)
    result, _, _ = _run(client)
    assert result.exit_code == turn.EXIT_ERROR
    assert client.calls.count("resume") == turn.MAX_REATTACH


def test_a_recipe_ends_with_its_result():
    class Recipe(FakeClient):
        def stream_chat(self, body, path="/api/chat"):
            yield from [CONVERSATION, {"type": "done"}, {"type": "recipe_result", "ok": True}]

    out, err = io.StringIO(), io.StringIO()
    result = turn.run_turn(Recipe([]), {}, turn.TurnOptions(), out, err, path="/api/recipes/run")
    assert result.exit_code == turn.EXIT_OK


# --------------------------------------------------------------------------- #
# The real client against a fake engine that closes the stream early
# --------------------------------------------------------------------------- #

class _Engine:
    def __init__(self, busy: bool):
        owner = self
        self.paths: list[str] = []

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"                  # the body ends when the connection closes

            def _json(self, body):
                data = json.dumps(body).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _sse(self, events):
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for event in events:
                    self.wfile.write(f"data: {json.dumps(event)}\n\n".encode())
                self.wfile.flush()                         # and the connection closes: no "done"

            def do_POST(self):                             # noqa: N802
                owner.paths.append(self.path)
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                self._sse([CONVERSATION, HISTORY, {"type": "token", "text": "Mezza "}])

            def do_GET(self):                              # noqa: N802
                owner.paths.append(self.path)
                if self.path.endswith("/busy"):
                    return self._json({"busy": busy})
                if self.path.endswith("/stream"):
                    return self._sse([{"type": "resume", "conversation_id": "c1"},
                                      {"type": "token", "text": "Mezza risposta."}, {"type": "done"}])
                return self._json({"id": "c1", "messages": [HISTORY["messages"][0]]})

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def _client(url: str) -> EngineClient:
    client = EngineClient(url)
    client._local_key = type("NoKey", (), {"current": lambda self: None})()
    return client


def test_the_real_client_follows_a_running_turn_again():
    engine = _Engine(busy=True)
    try:
        result, out, err = _run(_client(engine.url))
    finally:
        engine.close()
    assert result.exit_code == turn.EXIT_OK, err
    assert out.strip() == "Mezza risposta."
    assert engine.paths == ["/api/chat", "/api/chat/c1/busy", "/api/chat/c1/stream"]


def test_the_real_client_reports_a_turn_whose_end_never_came():
    engine = _Engine(busy=False)
    try:
        result, out, err = _run(_client(engine.url))
    finally:
        engine.close()
    assert result.exit_code == turn.EXIT_ERROR
    assert out.strip() == "Mezza" and "closed before the end of the turn" in err
    assert engine.paths == ["/api/chat", "/api/chat/c1/busy", "/api/conversations/c1"]
