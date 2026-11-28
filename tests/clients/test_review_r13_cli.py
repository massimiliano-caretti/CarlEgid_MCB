"""Review r13: terminal client (escape codes of the model, Ctrl+C on a new chat, translations), ACP and doctor."""

from __future__ import annotations

import io
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

CLI_DIR = Path(__file__).resolve().parents[2] / "integrations" / "cli"
sys.path.insert(0, str(CLI_DIR))

from carlegid_cli import acp, doctor, render, review, turn  # noqa: E402
from carlegid_cli.client import EngineError  # noqa: E402

ESC = "\x1b"
OSC_CLIPBOARD = f"{ESC}]52;c;ZWNobyBwd25lZA==\x07"


class _Tty(io.StringIO):
    def isatty(self) -> bool:
        return True


# --------------------------------------------------------------------------- #
# Terminal escape codes written by the model never reach a terminal
# --------------------------------------------------------------------------- #

def test_terminal_safe_removes_control_characters_but_keeps_text_tabs_and_newlines():
    assert render.terminal_safe(f"a{OSC_CLIPBOARD}b\tc\nd\re\x9bf") == "a]52;c;ZWNobyBwd25lZA==b\tc\ndef"


def test_answer_on_a_terminal_has_no_escape_from_the_model_even_without_colour():
    for color in (True, False):
        out = _Tty()
        stream = render.MarkdownStream(out, color, sanitize=True)
        stream.feed(f"Hello {OSC_CLIPBOARD}world\n")
        stream.finish()
        assert "]52;" in out.getvalue() and "\x07" not in out.getvalue()
        assert f"{ESC}]" not in out.getvalue()


def test_answer_in_a_pipe_is_unchanged():
    out = io.StringIO()
    stream = render.MarkdownStream(out, False)
    stream.feed(f"raw {ESC}[31mred{ESC}[0m\n")
    stream.finish()
    assert out.getvalue() == f"raw {ESC}[31mred{ESC}[0m\n"


def test_tool_activity_on_a_terminal_carries_no_escape_codes():
    result = turn.TurnResult()
    err = _Tty()
    printer = turn.TurnPrinter(SimpleNamespace(), turn.TurnOptions(), _Tty(), err, result)
    printer.handle({"type": "tool_call", "name": "run_shell", "arguments": {"command": f"ls {OSC_CLIPBOARD}"}})
    assert f"{ESC}]" not in err.getvalue() and "$ ls" in err.getvalue()


def test_review_findings_carry_no_escape_codes():
    line = review.finding_line({"severity": "high", "message": f"bad {ESC}[2Jthing", "reviewers": ["security"]}, "")
    assert ESC not in line and "bad [2Jthing" in line


# --------------------------------------------------------------------------- #
# Ctrl+C before the engine named the chat still stops the turn
# --------------------------------------------------------------------------- #

class _StopClient:
    def __init__(self, events: list[dict]):
        self.events = events
        self.stopped: list[str] = []

    def stream_chat(self, body, path="/api/chat"):
        yield from self.events

    def stop(self, conversation_id: str) -> bool:
        self.stopped.append(conversation_id)
        return True


def test_ctrl_c_before_the_chat_id_is_known_stops_the_turn_once_it_arrives(monkeypatch):
    client = _StopClient([{"type": "conversation", "conversation": {"id": "c9"}}, {"type": "token", "text": "x"}])
    calls = {"n": 0}
    real_next = turn.BackgroundStream.next

    def next_event(self, timeout=0.2):
        calls["n"] += 1
        if calls["n"] == 1:
            raise KeyboardInterrupt                     # Ctrl+C at once: no chat id yet (a recipe run, a new chat)
        return real_next(self, timeout)

    monkeypatch.setattr(turn.BackgroundStream, "next", next_event)
    result = turn.run_turn(client, {"recipe": "x"}, turn.TurnOptions(), io.StringIO(), io.StringIO(),
                           path="/api/recipes/run")
    assert client.stopped == ["c9"]
    assert result.interrupted


# --------------------------------------------------------------------------- #
# Translations of engine texts never crash on odd events
# --------------------------------------------------------------------------- #

def test_localized_falls_back_to_the_english_text_on_malformed_params(monkeypatch):
    monkeypatch.setitem(turn._catalogs, "xx", {"Hello {name}": "Ciao {name}"})
    assert turn.localized({"text": "Hello Bob", "key": "Hello {name}", "params": {"name": "Bob"}}, "text", "xx") == "Ciao Bob"
    assert turn.localized({"text": "Hello", "key": "Hello {name}", "params": ["Bob"]}, "text", "xx") == "Hello"
    assert turn.localized({"text": "Hello", "key": ["unhashable"]}, "text", "xx") == "Hello"
    monkeypatch.setitem(turn._catalogs, "yy", {"Hello {name}": 3})
    assert turn.localized({"text": "Hello", "key": "Hello {name}", "params": {}}, "text", "yy") == "Hello"


# --------------------------------------------------------------------------- #
# ACP
# --------------------------------------------------------------------------- #

def test_resource_uris_are_decoded_to_real_paths():
    assert acp._uri_path("file:///home/me/my%20project/caf%C3%A9.py") == "/home/me/my project/café.py"
    assert acp._uri_path("file:///C:/Users/me/a%20b.txt") == "C:/Users/me/a b.txt"
    assert acp._uri_path("file://server/share/x.py") == "//server/share/x.py"
    assert acp._uri_path("file://localhost/tmp/x") == "/tmp/x"
    assert acp._uri_path("untitled:Untitled-1") == "untitled:Untitled-1"
    text = acp.prompt_text([{"type": "resource_link", "uri": "file:///a%20b/c.py"}])
    assert text == "@/a b/c.py"


class _SlowEngine:
    """stream_chat waits until released, so two prompts of one session overlap."""

    def __init__(self):
        self.release = threading.Event()
        self.started = 0
        self.lock = threading.Lock()

    def stream_chat(self, body):
        with self.lock:
            self.started += 1
        self.release.wait(5)
        yield {"type": "done"}


def test_two_prompts_sent_together_in_one_session_run_only_once():
    engine = _SlowEngine()
    lines: list[str] = []
    server = acp.AcpServer(lambda: engine, write=lines.append, err=io.StringIO())
    server.sessions["s1"] = acp.Session("s1", "/tmp")
    params = {"sessionId": "s1", "prompt": [{"type": "text", "text": "hi"}]}
    results, errors = [], []

    def run():
        try:
            results.append(server.prompt(params))
        except acp.RpcError as exc:
            errors.append(exc.code)

    workers = [threading.Thread(target=run) for _ in range(4)]
    for worker in workers:
        worker.start()
    for _ in range(100):
        if engine.started and len(errors) == 3:
            break
        threading.Event().wait(0.01)
    engine.release.set()
    for worker in workers:
        worker.join(5)
    assert engine.started == 1
    assert len(results) == 1 and errors == [acp.INVALID_REQUEST] * 3


class _CutEngine:
    def stream_chat(self, body):
        yield {"type": "token", "text": "partial"}
        raise EngineError(0, "connection to the engine lost")


def test_a_cancelled_prompt_whose_stream_is_cut_ends_as_cancelled():
    server = acp.AcpServer(lambda: _CutEngine(), write=lambda line: None, err=io.StringIO())
    session = acp.Session("s1", "/tmp")
    server.sessions["s1"] = session
    original = server._on_event

    def on_event(target, event):
        original(target, event)
        target.cancelled = True                         # session/cancel arrived during the stream

    server._on_event = on_event
    assert server.prompt({"sessionId": "s1", "prompt": [{"type": "text", "text": "hi"}]}) == {"stopReason": "cancelled"}
    assert not session.running


def test_finished_worker_threads_are_not_kept():
    server = acp.AcpServer(lambda: None, write=lambda line: None, err=io.StringIO())
    for index in range(30):
        server.handle_line(f'{{"jsonrpc": "2.0", "id": {index}, "method": "authenticate", "params": {{}}}}')
        server.join()
    assert len(server._threads) <= 2


# --------------------------------------------------------------------------- #
# doctor --bundle never overwrites a file
# --------------------------------------------------------------------------- #

class _BundleClient:
    def get(self, path: str):
        return {"secrets_masked": 2, "checks": []}


def test_bundle_is_never_written_over_an_existing_file(tmp_path):
    target = tmp_path / "notes.json"
    target.write_text("my own notes", encoding="utf-8")
    err = io.StringIO()
    assert doctor.save_bundle(_BundleClient(), target, None, err) is False
    assert target.read_text(encoding="utf-8") == "my own notes"
    assert "already exists" in err.getvalue()


def test_bundle_is_saved_to_a_new_file(tmp_path):
    target = tmp_path / "bundle.json"
    err = io.StringIO()
    assert doctor.save_bundle(_BundleClient(), target, "/p", err) is True
    assert '"secrets_masked": 2' in target.read_text(encoding="utf-8")
    assert "2 secrets masked" in err.getvalue()
