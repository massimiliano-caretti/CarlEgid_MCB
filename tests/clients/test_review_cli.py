"""Review r12: the terminal client keeps its stream and its prompts well formed."""

from __future__ import annotations

import io
import re
import sys
from pathlib import Path

CLI_DIR = Path(__file__).resolve().parents[2] / "integrations" / "cli"
sys.path.insert(0, str(CLI_DIR))

from carlegid_cli import app, client as client_module  # noqa: E402


class _Response:
    def __init__(self, lines: list[bytes]):
        self.lines = lines

    def __iter__(self):
        return iter(self.lines)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _events(lines: list[bytes]) -> list:
    engine = client_module.EngineClient("http://127.0.0.1:1")
    engine._open = lambda *args, **kwargs: _Response(lines)
    return list(engine.stream_chat({"message": "x"}))


def test_last_event_without_blank_line_is_yielded_only_when_it_is_an_object():
    assert _events([b'data: {"type": "token", "text": "a"}\n', b"\n", b'data: {"type": "done"}\n']) == [
        {"type": "token", "text": "a"}, {"type": "done"}]
    # a final payload that is JSON but not an event object is dropped like the ones in the middle of the stream
    assert _events([b'data: {"type": "token", "text": "a"}\n', b"\n", b"data: [1, 2]\n"]) == [{"type": "token", "text": "a"}]
    assert _events([b"data: 42\n"]) == []


def test_stdin_with_a_code_fence_stays_inside_its_block():
    data = "notes\n```py\nx = 1\n```\nend"
    prompt = app.compose_prompt(["-", "explain"], io.StringIO(data))
    opening = re.search(r"Input \(from stdin\):\n(`{3,})\n", prompt).group(1)
    assert len(opening) >= 4, prompt
    assert prompt.endswith(f"\n{opening}")
    plain = app.compose_prompt(["-"], io.StringIO("a log line"))
    assert plain == "Input (from stdin):\n```\na log line\n```"
