"""
`carlegid monitor` (integrations/cli/carlegid_cli/monitor.py, monitor_view.py) with a fake engine and a fake terminal:

- the screen: every width from 1 to 200 columns and many heights render without an error, no line wider than the
  terminal minus one cell, never more lines than the height (the requests table gives way first); the sections say
  what the snapshot says and "unknown" where it says nothing (never a made-up number); an engine's text cannot carry
  a terminal escape; ascii glyphs give pure ASCII; colours only when asked; the request columns follow the width;
- reading the engine: the snapshot route, an older engine without it (the same shape from its four routes, marked
  legacy), a refusal (401 / 403: the owner-only message) and an engine that does not answer (exit 1 with --once);
- the command: usage errors exit 2; --once prints text or JSON; output that is not a terminal is one snapshot;
- the live screen: the alternate screen entered and left, q and Ctrl-C quit with 0, a failed refresh keeps the last
  snapshot with the reason, a resize redraws, the SIGTERM handler restored;
- the parser and `carlegid main` with an engine that is not there.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import signal
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "integrations" / "cli"))
from carlegid_cli import monitor  # noqa: E402
from carlegid_cli.client import EngineError  # noqa: E402
from carlegid_cli.monitor_view import ASCII, UNICODE, History, ViewOptions, _cells, render  # noqa: E402

ANSI = re.compile(r"\033\[[0-9;?]*[A-Za-z]")
NOW = time.time()


def full_snapshot(**changes) -> dict:
    data = {
        "version": "G:001.0640", "time": NOW, "uptime_s": 3725.0, "ollama": "ok",
        "ready": {"status": "degraded", "problems": {"sandbox": "no bubblewrap"}},
        "gpu": {"devices": [{"index": "0", "name": "NVIDIA GeForce RTX 3070 Laptop GPU", "memory_used_mb": 6100,
                             "memory_total_mb": 8192, "utilization_pct": 87, "temperature_c": 71, "power_w": 95.2}],
                "holders": {"requests": 1, "generation_running": False, "generations_waiting": 0,
                            "background": [{"holder": "training", "holding": False, "asked_to_pause": True,
                                            "reason": "a turn"}]},
                "resident": [{"engine": "llama-server", "model": "Qwen3-4B-Q4.gguf", "owner": "carlegid",
                              "vram_mb": 3100, "pid": 4242, "context": 16384},
                             {"engine": "ollama", "model": "llama3:8b", "owner": "other", "vram_mb": 2900,
                              "size_mb": 4600, "context": 8192}]},
        "machine": {"cpu_pct": 23.4, "cpus": 20, "load_1m": 2.5, "ram_total_mb": 63000, "ram_used_mb": 16200},
        "processes": {"count": 3, "rss_mb": 4100, "cpu_pct": 41.0,
                      "top": [{"pid": 2, "name": "llama-server", "rss_mb": 3000, "cpu_pct": 30.0}]},
        "turns": {"running": [{"conversation": "abcd1234", "model": "Qwen3-4B-Q4.gguf", "engine": "llama-server",
                               "phase": "writing", "step_tokens_per_s": 42.3, "prompt_tokens_per_s": 910.0,
                               "tokens_per_s": 40.1, "output_tokens": 512, "elapsed_s": 14.0, "num_ctx": 16384,
                               "context_used": 5000, "waiting_slot": False}],
                  "waiting": 1, "max_parallel": 2,
                  "recent": [{"model": "qwen3:4b", "tokens_per_s": 38.5, "elapsed_s": 21.0}]},
        "requests": {"enabled": True, "total": 57, "records": [
            {"started": NOW - index, "endpoint": "POST /v1/chat/completions", "client": "OpenAI/Python 1.40",
             "caller": "local", "model": "qwen3:4b", "status": 200 if index % 3 else 500, "total_ms": 820.0 + index,
             "prompt_tokens": 120, "completion_tokens": 80} for index in range(12)]},
        "jobs": [{"kind": "indexing", "title": "docs", "detail": "12 of 40 files", "tokens": None, "elapsed_s": 75}],
        "calibration": {"running": True, "model": "qwen3:4b", "engine": "ollama", "stopped_because": ""}}
    data.update(changes)
    return data


def empty_snapshot() -> dict:
    """An engine that could read nothing: every part None."""
    return {"version": "G:001.0640", "time": NOW, "uptime_s": None, "ollama": "unknown", "ready": None,
            "gpu": {"devices": None, "holders": None, "resident": []}, "machine": None, "processes": None,
            "turns": None, "requests": None, "jobs": None, "calibration": None}


def options(**changes) -> ViewOptions:
    values = {"color": False, "glyphs": UNICODE, "requests": 10, "address": "http://127.0.0.1:8780", "live": False,
              "interval": 2.0}
    values.update(changes)
    return ViewOptions(**values)


def cells(line: str) -> int:
    return sum(_cells(char) for char in ANSI.sub("", line))


def text(snapshot, width=140, height=None, error="", **changes) -> str:
    return "\n".join(render(snapshot, width, height, options(**changes), error=error))


def test_a_turn_held_by_another_chat_says_what_it_waits_for():
    turn = {"conversation": "abcd1234", "model": "qwen3:4b", "engine": "ollama", "waiting_slot": False,
            "waiting_model_s": 75.0}
    shown = text(full_snapshot(turns={"running": [turn], "waiting": 0, "waiting_model": 1, "recent": []}))
    assert "waiting for the model, busy with another chat (1m15s)" in shown and "starting" not in shown


# --------------------------------------------------------------------------- #
# The screen
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("snapshot", [full_snapshot(), empty_snapshot(), None], ids=["full", "empty", "none"])
def test_every_terminal_size_renders_within_the_screen(snapshot):
    history = History()
    for share in (10.0, None, 60.0):
        history.vram.append(share)
        history.tokens.append(share)
    for glyphs in (UNICODE, ASCII):
        for color in (False, True):
            view = options(glyphs=glyphs, color=color, live=True)
            for width in (*range(1, 30), 40, 59, 60, 72, 88, 100, 140, 200):
                for height in (None, 1, 2, 5, 12, 24, 60):
                    lines = render(snapshot, width, height, view, history, error="")
                    assert all(cells(line) <= max(1, width - 1) for line in lines), (width, height)
                    if height is not None:
                        assert len(lines) <= height, (width, height)


def test_the_sections_say_what_the_engine_says():
    screen = text(full_snapshot())
    assert "G:001.0640" in screen and "degraded" in screen and "up 1h02m" in screen
    assert "sandbox: no bubblewrap" in screen
    assert "NVIDIA GeForce RTX 3070 Laptop GPU" in screen and "util 87%" in screen and "71°C" in screen
    assert "1 model request(s)" in screen and "training (paused, asked to pause)" in screen
    assert "Qwen3-4B-Q4.gguf" in screen and "CarlEgid's" in screen and "another program's" in screen
    assert "23% of 20 CPUs" in screen and "3 processes" in screen and "llama-server" in screen
    assert "generating · 42.3 tok/s" in screen and "512 tokens" in screen
    assert "1 waiting for a turn slot (at most 2 together)" in screen
    assert "last turns: 38.5 tok/s (qwen3:4b, 21s)" in screen
    assert "/v1 requests: 57 since the start" in screen and "120→80" in screen
    assert "indexing docs" in screen and "engine calibration: qwen3:4b on ollama" in screen


def test_what_the_engine_does_not_know_is_unknown_never_a_number():
    screen = text(empty_snapshot())
    for title in ("GPU  unknown", "CPU  unknown", "TURN unknown", "API  unknown", "JOBS unknown"):
        assert title in screen
    assert "processes unknown" in screen and "holds: unknown" in screen and "up unknown" in screen
    assert "Ollama: unknown" in screen
    assert not re.search(r"\d+%", screen)                                       # no share made up
    first = full_snapshot()
    first["machine"]["cpu_pct"], first["processes"]["cpu_pct"] = None, None    # the first CPU reading
    first["gpu"]["devices"][0].update(utilization_pct=None, temperature_c=None, power_w=None)
    screen = text(first)
    assert "CPU  unknown of 20 CPUs" in screen and "CPU unknown" in screen and "util unknown" in screen
    assert "°C" not in screen


def test_without_a_snapshot_the_screen_waits_or_says_why():
    assert "waiting for the engine" in text(None)
    assert "the engine does not answer" in text(None, error="the engine does not answer")


def test_an_engine_text_cannot_drive_the_terminal():
    evil = full_snapshot()
    evil["gpu"]["resident"][1]["model"] = "bad\033[2J\033]0;title\007model"
    evil["jobs"][0]["title"] = "job\r\nline"
    evil["requests"]["records"][0]["client"] = "agent\033[31m"
    screen = text(evil)
    assert "\033" not in screen and "\007" not in screen and "\r" not in screen
    assert "bad[2J]0;titlemodel" in screen and "job line" in screen     # the printable rest stays, inert


def test_ascii_glyphs_are_plain_ascii_and_colours_only_when_asked():
    history = History()
    for share in (10.0, 50.0):
        history.vram.append(share)
        history.tokens.append(share)
    plain = render(full_snapshot(), 140, None, options(glyphs=ASCII, live=True), history)
    assert all(line.isascii() for line in plain) and "\033" not in "".join(plain)
    assert any("VRAM" in line and "tok/s" in line for line in plain)             # the sparklines, live only
    coloured = render(full_snapshot(), 140, None, options(color=True))
    assert any("\033[" in line for line in coloured)


def test_the_request_columns_follow_the_width_and_give_way_to_the_height():
    narrow, wide = text(full_snapshot(), width=59), text(full_snapshot(), width=140)
    assert "VRAM 6.0 GB / 8.0 GB 74%" in text(full_snapshot(), width=89)              # no bar below 90 columns
    assert "VRAM 6.0 GB / 8.0 GB ███████░░░ 74%" in wide
    assert "LATENCY" not in narrow and "TOKENS" not in narrow and "STATUS" in narrow
    assert all(title in wide for title in ("LATENCY", "TOKENS", "MODEL", "CLIENT"))
    assert text(full_snapshot(), requests=3).count("/v1/chat/completions") == 3
    squeezed = render(full_snapshot(), 140, 22, options())
    assert len(squeezed) <= 22 and any(line.startswith("JOBS") for line in squeezed)
    assert sum("/v1/chat/completions" in line for line in squeezed) < 10
    off = full_snapshot(requests={"enabled": False, "total": 0, "records": []})
    assert "request log off" in text(off)


def test_the_live_footer_names_the_refresh():
    screen = text(full_snapshot(), live=True, interval=2.0)
    assert screen.splitlines()[-1].startswith("q or Ctrl-C quits") and "refresh every 2 s" in screen


# --------------------------------------------------------------------------- #
# Reading the engine
# --------------------------------------------------------------------------- #

class FakeClient:
    """EngineClient.request on canned answers: a dict, or an EngineError to raise (per path, without the query)."""

    def __init__(self, answers: dict, base_url: str = "http://127.0.0.1:8780"):
        self.answers, self.base_url, self.calls = answers, base_url, []

    def request(self, method, path, body=None, timeout=None):
        assert method == "GET"                                                      # read only
        self.calls.append(path)
        answer = self.answers.get(path.split("?")[0], EngineError(404, "Not Found"))
        if isinstance(answer, list):                                                # one answer per call
            answer = answer.pop(0) if len(answer) > 1 else answer[0]
        if isinstance(answer, Exception):
            raise answer
        return answer


LEGACY = {
    "/api/version": {"version": "G:001.0637"},
    "/api/ready": {"status": "ready", "components": {}},
    "/api/api-monitor": {"enabled": True, "total": 2, "records": [{"endpoint": "POST /v1/embeddings"}],
                         "window": [], "lifetime": []},
    "/api/system/operations": {"gpu": {"available": True, "used_mb": 615, "total_mb": 8192},
                               "ram": {"total_mb": 63000, "available_mb": 47000},
                               "turns": {"running": 1, "queued": 0, "max_parallel": 2},
                               "models": [{"name": "qwen3:4b", "vram_mb": 3000, "size_mb": 3000}], "jobs": []},
}


def test_fetch_is_one_request_to_the_snapshot_route():
    client = FakeClient({"/api/system/monitor": full_snapshot()})
    assert monitor.fetch(client, 7, 5.0)["version"] == "G:001.0640"
    assert client.calls == ["/api/system/monitor?requests=7"]


def test_an_older_engine_gives_the_same_shape_marked_legacy():
    client = FakeClient(dict(LEGACY))
    data = monitor.fetch(client, 5, 5.0)
    assert data["legacy"] is True and data["version"] == "G:001.0637" and data["ready"]["status"] == "ready"
    assert data["gpu"]["devices"][0]["memory_used_mb"] == 615 and data["gpu"]["devices"][0]["name"] == ""
    assert data["gpu"]["resident"][0]["owner"] is None                           # it does not say whose: unknown
    assert data["machine"] == {"cpu_pct": None, "cpus": None, "load_1m": None, "ram_total_mb": 63000,
                               "ram_used_mb": 16000}
    assert data["turns"]["running"] is None and data["turns"]["running_count"] == 1
    assert data["requests"] == {"enabled": True, "total": 2, "records": [{"endpoint": "POST /v1/embeddings"}]}
    assert "/api/api-monitor?limit=5" in client.calls
    screen = text(data)
    assert "an older engine" in screen and "1 running (the details need a newer engine)" in screen
    assert "owner unknown" in screen and "util unknown" in screen
    partial = FakeClient({"/api/version": LEGACY["/api/version"]})                # the other routes missing
    data = monitor.fetch(partial, 5, 5.0)
    assert data["gpu"]["devices"] is None and data["requests"] is None and data["turns"] is None
    text(data)


def test_a_refusal_is_the_owner_only_message_and_exit_1():
    for status in (401, 403):
        client = FakeClient({"/api/system/monitor": EngineError(status, "This feature is reserved for the owner")})
        code, out, err = run_command(client, once=True)
        assert code == monitor.EXIT_ERROR and out == "" and "the monitor is for the owner" in err
    old = FakeClient({"/api/version": EngineError(403, "no")})                    # an older engine refusing too
    assert run_command(old, once=True)[0] == monitor.EXIT_ERROR


def test_an_engine_that_does_not_answer_is_exit_1():
    client = FakeClient({"/api/system/monitor": EngineError(0, "CarlEgid's engine is not reachable")})
    code, _, err = run_command(client, once=True)
    assert code == monitor.EXIT_ERROR and "not reachable" in err


# --------------------------------------------------------------------------- #
# The command
# --------------------------------------------------------------------------- #

class FakeTerminal(io.StringIO):
    def __init__(self, tty=True):
        super().__init__()
        self.tty = tty

    @property
    def encoding(self):
        return "utf-8"

    def isatty(self):
        return self.tty


def args(**changes) -> argparse.Namespace:
    values = {"once": False, "json": False, "interval": 2.0, "requests": 10, "color": "never", "glyphs": None}
    values.update(changes)
    return argparse.Namespace(**values)


def run_command(client, out=None, size=(100, 40), **changes):
    out, err = out if out is not None else FakeTerminal(), io.StringIO()
    code = monitor.cmd_monitor(client, args(**changes), out, err,
                               terminal_size=lambda: os.terminal_size(size))
    return code, out.getvalue(), err.getvalue()


def test_usage_errors_exit_2():
    client = FakeClient({})
    for changes, words in (({"json": True}, "--json needs --once"), ({"interval": 0.1}, "--interval"),
                           ({"requests": 101}, "--requests"), ({"requests": -1}, "--requests")):
        code, _, err = run_command(client, **changes)
        assert code == monitor.EXIT_USAGE and words in err
    assert client.calls == []                                                        # nothing asked


def test_once_prints_the_text_screen_at_the_terminal_width():
    client = FakeClient({"/api/system/monitor": full_snapshot()})
    code, out, _ = run_command(client, once=True, size=(60, 10))
    assert code == monitor.EXIT_OK and "CarlEgid monitor" in out and "JOBS" in out
    assert all(cells(line) <= 59 for line in out.splitlines()) and "\033" not in out
    assert "q or Ctrl-C" not in out                                                  # no live footer


def test_once_json_is_the_engine_snapshot():
    client = FakeClient({"/api/system/monitor": full_snapshot()})
    code, out, _ = run_command(client, once=True, json=True)
    assert code == monitor.EXIT_OK and json.loads(out) == json.loads(json.dumps(full_snapshot()))


def test_output_that_is_not_a_terminal_is_one_snapshot():
    client = FakeClient({"/api/system/monitor": full_snapshot()})
    code, out, err = run_command(client, out=FakeTerminal(tty=False), color="auto")
    assert code == monitor.EXIT_OK and "not a terminal" in err and "\033" not in out and "JOBS" in out


# --------------------------------------------------------------------------- #
# The live screen
# --------------------------------------------------------------------------- #

class Script:
    """The keys a user presses, one per read (then q); KeyboardInterrupt raises."""

    def __init__(self, keys):
        self.keys = list(keys)

    def read(self, timeout):
        key = self.keys.pop(0) if self.keys else "q"
        if key is KeyboardInterrupt:
            raise KeyboardInterrupt
        return key


class FakeTime:
    """monitor's clock: every reading one second later (each loop refreshes), the wall clock real."""

    def __init__(self, step=1.0):
        self.now, self.step = 0.0, step

    def monotonic(self):
        self.now += self.step
        return self.now

    @staticmethod
    def time():
        return time.time()


def run_live(client, keys, monkeypatch, sizes=((100, 40),), step=1.0, view=None):
    monkeypatch.setattr(monitor, "time", FakeTime(step))
    queue = list(sizes)
    out = FakeTerminal()

    def size():
        return os.terminal_size(queue.pop(0) if len(queue) > 1 else queue[0])

    before = signal.getsignal(signal.SIGTERM)
    code = monitor.live(client, view or options(live=True, interval=0.5), out, None, size, 5.0, keys=Script(keys))
    assert signal.getsignal(signal.SIGTERM) is before                               # the handler restored
    return code, out.getvalue()


def frames(output: str) -> list[str]:
    return [ANSI.sub("", frame) for frame in output.split("\033[H")[1:]]


def test_the_live_screen_enters_and_leaves_the_alternate_screen(monkeypatch):
    client = FakeClient({"/api/system/monitor": full_snapshot()})
    code, out = run_live(client, ["", "q"], monkeypatch)
    assert code == monitor.EXIT_OK
    assert out.startswith("\033[?1049h\033[?25l") and out.endswith("\033[0m\033[?25h\033[?1049l")
    assert "refresh every 0.5 s" in frames(out)[-1]


def test_ctrl_c_quits_and_restores_the_terminal(monkeypatch):
    client = FakeClient({"/api/system/monitor": full_snapshot()})
    code, out = run_live(client, [KeyboardInterrupt], monkeypatch)
    assert code == monitor.EXIT_OK and out.endswith("\033[?1049l")


def test_a_failed_refresh_keeps_the_last_snapshot_with_the_reason(monkeypatch):
    client = FakeClient({"/api/system/monitor": [full_snapshot(), EngineError(0, "refused")]})
    code, out = run_live(client, ["", "", "q"], monkeypatch)
    last = frames(out)[-1]
    assert code == monitor.EXIT_OK and "the engine does not answer (retrying)" in last
    assert "showing the last snapshot" in last and "RTX 3070" in last
    refused = FakeClient({"/api/system/monitor": EngineError(403, "no")})
    assert "the monitor is for the owner" in frames(run_live(refused, ["q"], monkeypatch)[1])[-1]


def test_a_resize_redraws_and_a_tiny_terminal_never_crashes(monkeypatch):
    client = FakeClient({"/api/system/monitor": full_snapshot()})
    code, out = run_live(client, ["", "", "q"], monkeypatch, sizes=((120, 40), (20, 5), (1, 1)), step=0.0)
    assert code == monitor.EXIT_OK and len(client.calls) == 1                       # one refresh, three sizes
    assert len(frames(out)) == 4                                                     # the clear, then three frames
    assert all(cells(line) <= 19 for line in frames(out)[2].split("\r\n"))


def test_an_older_engine_is_read_at_most_every_5_seconds(monkeypatch):
    client = FakeClient(dict(LEGACY))
    _, out = run_live(client, ["q"], monkeypatch)
    assert "refresh every 5 s" in frames(out)[-1]


# --------------------------------------------------------------------------- #
# Parser and entry point
# --------------------------------------------------------------------------- #

def test_the_parser_knows_the_options():
    from carlegid_cli.arguments import build_parser

    parsed = build_parser().parse_args(["monitor", "--once", "--json", "--interval", "1", "--requests", "3",
                                        "--color", "always", "--glyphs", "ascii", "--engine", "http://h:8780"])
    assert (parsed.command, parsed.once, parsed.json, parsed.interval, parsed.requests, parsed.color,
            parsed.glyphs, parsed.engine) == ("monitor", True, True, 1.0, 3, "always", "ascii", "http://h:8780")
    defaults = build_parser().parse_args(["monitor"])
    assert (defaults.interval, defaults.requests, defaults.color, defaults.glyphs) == (2.0, 10, "auto", None)
    with pytest.raises(SystemExit):
        build_parser().parse_args(["monitor", "--color", "sometimes"])


def test_main_with_no_engine_there_exits_1(monkeypatch):
    from carlegid_cli import app
    from carlegid_cli.client import EngineClient

    def refused(self, method, path, body=None, timeout=None):
        assert (method, self.base_url) == ("GET", "http://127.0.0.1:9")
        raise EngineError(0, f"CarlEgid's engine is not reachable at {self.base_url}")

    monkeypatch.setattr(EngineClient, "request", refused)                          # the suite is offline
    out, err = FakeTerminal(tty=False), io.StringIO()
    code = app.main(["monitor", "--once", "--engine", "http://127.0.0.1:9"], stdout=out, stderr=err)
    assert code == monitor.EXIT_ERROR and err.getvalue().startswith("error: ")
