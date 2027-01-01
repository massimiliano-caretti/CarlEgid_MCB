"""
Live activity indicator (engine/agents/runs/activity.py, interface/js/components/activity_line.js, CLI status line).
"""

from __future__ import annotations

import asyncio
import io
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(PROJECT_ROOT))

from engine.agents.runs import activity  # noqa: E402
from engine.agents.runs.turn_broadcast import TurnBroadcast  # noqa: E402
from engine.core import stream_events as ev  # noqa: E402


def drain(queue: asyncio.Queue) -> list:
    items = []
    while not queue.empty():
        items.append(queue.get_nowait())
    return items


def activities(events) -> list[dict]:
    return [e.data for e in events if e is not None and e.type == "activity"]


def make_broadcast(coalesce_seconds: float = 0, min_gap_s: float = 0.0, heartbeat_s: float = 1.0) -> TurnBroadcast:
    """A broadcast whose tracker sends every phase change (no merging) unless asked otherwise."""
    broadcast = TurnBroadcast("c1", None, coalesce_seconds=coalesce_seconds)
    broadcast.activity = activity.ActivityTracker(broadcast._send_activity, heartbeat_s=heartbeat_s, min_gap_s=min_gap_s)
    activity.install(broadcast.activity)
    return broadcast


class FakeStore:
    def __init__(self):
        self.saved: dict[str, dict] = {}

    def set_message_stats(self, message_id, stats):
        self.saved[message_id] = json.loads(json.dumps(stats))


# --------------------------------------------------------------------------- #
# Event sequence of a fake turn
# --------------------------------------------------------------------------- #

def test_event_sequence_of_a_fake_turn():
    store = FakeStore()

    async def scenario():
        broadcast = make_broadcast()
        queue = broadcast.subscribe()
        activity.begin(store)                                           # the agent loop starts
        await broadcast.emit(ev.status(activity_msg("In the queue: CarlEgid is answering other people")))
        activity.step_start("m", 16384, 9000, main=True, loaded=False)
        await broadcast.emit(ev.StreamEvent("context_usage", {"used": 9800, "window": 16384}))
        await broadcast.emit(ev.message_start("a1", "m"))
        for _ in range(10):
            await broadcast.emit(ev.thinking("hm "))
        for _ in range(5):
            await broadcast.emit(ev.token("ok "))
        mid = broadcast.activity.snapshot()
        activity.step_end(eval_count=30, prompt_eval_count=9900, eval_seconds=2.0, num_ctx=16384, main=True)
        message = {"id": "a1", "role": "assistant", "content": "ok ok ok ok ok", "tool_calls": []}
        await broadcast.emit(ev.message_end(message))
        await broadcast.emit(ev.StreamEvent("tool_call", {"call_id": "t1", "name": "run_tests",
                                                          "arguments": {"path": "tests/"}, "agent": None}))
        await broadcast.emit(ev.permission_request("r1", "run_tests", {}, "run the tests"))
        await broadcast.emit(ev.permission_resolved("r1", "allow_once"))
        activity.report("verifying", "tests", progress=(3, 7))
        await broadcast.emit(ev.StreamEvent("tool_result", {"call_id": "t1", "name": "run_tests", "output": "",
                                                            "ok": True}))
        await broadcast.emit(ev.done())
        broadcast.finish()
        return drain(queue), mid, message

    events, mid, message = asyncio.run(scenario())
    acts = activities(events)
    phases = [a["phase"] for a in acts]
    expected = ["queued", "loading_model", "thinking", "writing", "tool:run_tests", "waiting_permission",
                "tool:run_tests", "verifying", "working", "done"]
    position = 0
    for phase in phases:                                                # the expected phases, in order
        if position < len(expected) and phase == expected[position]:
            position += 1
    assert position == len(expected), phases
    # tokens: 15 streamed fragments while the step runs, corrected to eval_count at its end
    assert mid["output_tokens"] == 15 and mid["prompt_tokens"] == 9800 and mid["num_ctx"] == 16384
    assert mid["thinking_tokens"] == 10                                 # the thinking part of them, live
    assert "thinking_tokens" not in acts[0]                             # absent before any thinking
    final = acts[-1]
    assert final["phase"] == "done" and final["output_tokens"] == 30
    assert final["turn"]["output_tokens"] == 30 and final["turn"]["tokens_per_s"] == 15.0
    assert final["prompt_tokens"] == 9900 and final["num_ctx"] == 16384 and final["tokens_per_s"] == 15.0
    tool = next(a for a in acts if a["phase"] == "tool:run_tests")
    assert tool["tool"] == "run_tests" and tool["label"] == "tests/"
    verifying = next(a for a in acts if a["phase"] == "verifying")
    assert verifying["detail"] == "tests" and verifying["progress"] == {"done": 3, "total": 7}
    for data in acts:                                                   # every event carries the gauge fields
        assert {"elapsed_s", "phase_elapsed_s", "output_tokens", "prompt_tokens", "num_ctx", "context_used",
                "tokens_per_s"} <= set(data)
    # thinking statistics: in the live message_end and stored with the message; answer statistics stored at "done"
    thinking = message["stats"]["thinking"]
    assert thinking["tokens"] == 20                                     # 30 * 10 / (10 + 5) thinking fragments
    assert store.saved["a1"]["thinking"] == thinking
    assert store.saved["a1"]["turn"]["output_tokens"] == 30
    # the activity event comes before "done", "done" stays last
    kinds = [e.type for e in events if e is not None]
    assert kinds[-1] == "done" and kinds[-2] == "activity"


def activity_msg(text: str, **params):
    from engine.core.i18n import msg
    return msg(text, **params)


def test_heartbeat_is_rate_limited():
    async def scenario():
        broadcast = make_broadcast(coalesce_seconds=0.04, min_gap_s=0.05, heartbeat_s=0.1)
        queue = broadcast.subscribe()
        activity.begin()
        activity.step_start("m", 8192, 100, main=True)
        started = time.monotonic()
        while time.monotonic() - started < 0.6:                         # ~120 fragments in 0.6 s
            await broadcast.emit(ev.token("x"))
            await asyncio.sleep(0.005)
        await asyncio.sleep(0.25)                                       # a long phase: heartbeats only
        await broadcast.emit(ev.done())
        broadcast.finish()
        return drain(queue)

    events = asyncio.run(scenario())
    acts = activities(events)
    tokens = [e for e in events if e is not None and e.type == "token"]
    assert "".join(e.data["text"] for e in tokens).count("x") >= 50     # text coalescing still works...
    assert len(tokens) < 40
    assert 4 <= len(acts) <= 16, len(acts)                              # ...and ~1 activity per heartbeat
    assert any(a["heartbeat"] for a in acts)
    assert acts[-1]["phase"] == "done"


def test_plain_broadcast_sends_no_activity_and_nothing_is_stored():
    async def scenario():
        broadcast = TurnBroadcast("c1", None, coalesce_seconds=0)
        queue = broadcast.subscribe()
        await broadcast.emit(ev.status("hello"))
        await broadcast.emit(ev.token("a"))
        await broadcast.emit(ev.done())
        broadcast.finish()
        return drain(queue), broadcast

    events, broadcast = asyncio.run(scenario())
    assert [e.type for e in events if e is not None] == ["status", "token", "done"]
    assert all(e.type != "activity" for e in broadcast.events)


def test_reconnection_gets_the_latest_activity_only():
    async def scenario():
        broadcast = make_broadcast()
        activity.begin()
        activity.step_start("m", 8192, 100, main=True)
        await broadcast.emit(ev.thinking("a"))
        await broadcast.emit(ev.token("b"))
        assert all(e.type != "activity" for e in broadcast.events)      # never stored with the turn
        queue = broadcast.subscribe(replay=True)
        replayed = drain(queue)
        broadcast.finish()
        return replayed

    replayed = asyncio.run(scenario())
    kinds = [e.type for e in replayed]
    assert kinds[0] == "resume" and kinds.count("activity") == 1 and kinds[-1] == "activity"
    assert replayed[-1].data["phase"] == "writing"


def test_reports_through_emit_and_from_a_thread():
    async def scenario():
        broadcast = TurnBroadcast("c1", None, coalesce_seconds=0)
        queue = broadcast.subscribe()
        activity.begin()
        await broadcast.emit(activity.report_event("verifying", "lint", progress={"done": 1, "total": 2}))
        await asyncio.sleep(0.2)                                        # past the minimum gap
        await asyncio.to_thread(activity.report, "reviewing", "diff")   # a worker thread (context copied)
        await asyncio.sleep(0.2)
        with activity.phase("compacting"):
            await asyncio.sleep(0.2)
        await asyncio.sleep(0.2)
        broadcast.finish()
        return drain(queue)

    events = asyncio.run(scenario())
    assert all(not e.data.get("report") for e in events if e is not None and e.type == "activity")   # consumed
    phases = [a["phase"] for a in activities(events)]
    assert "verifying" in phases and "reviewing" in phases and "compacting" in phases
    assert phases[-1] == "reviewing"                                    # restored after the block


def test_reports_without_a_turn_are_ignored():
    def other_context():
        activity.install(None)
        activity.report("verifying", "tests", (1, 2))
        activity.step_start("m", 1, 1)
        activity.chunk({"content": "x"})
        activity.step_end(1, 1, 1.0, 1)
        with activity.phase("reviewing"):
            pass
        return activity.current()

    import contextvars
    assert contextvars.copy_context().run(other_context) is None


SLOW = ("{model} has not answered for {seconds} s. GPU memory used by other programs: {programs}. "
        "Free GPU memory: {gpu_free}; free RAM: {ram_free}. Still waiting (nothing is stopped).")


def test_a_slow_first_token_waits_for_the_gpu_only_when_something_else_holds_it():
    """2026-12-10: a long prompt read with nothing else on the GPU showed "waiting_gpu" in the metrics."""
    async def scenario(contended):
        broadcast = TurnBroadcast("c1", None, coalesce_seconds=0)
        queue = broadcast.subscribe()
        activity.begin()
        await broadcast.emit(ev.status(activity_msg(SLOW, model="m", seconds=20, programs="none", gpu_free="?",
                                                    ram_free="?", contended=contended)))
        await asyncio.sleep(0.2)
        broadcast.finish()
        return [a["phase"] for a in activities(drain(queue))]

    assert asyncio.run(scenario(False))[-1] == "reading_prompt"
    assert asyncio.run(scenario(True))[-1] == "waiting_gpu"
    assert activity.contention_phase(True, False) == "loading_model"
    from engine.llm.residency.contention import Diagnosis, describe
    quiet, busy = Diagnosis(model="m", seconds=20), Diagnosis(model="m", seconds=20, other_models=["bge-m3"])
    assert (quiet.contended, busy.contended) == (False, True)
    assert describe(quiet).params["contended"] is False and "contended" not in str(describe(quiet))


def test_contention_status_and_model_loaded():
    async def scenario():
        broadcast = TurnBroadcast("c1", None, coalesce_seconds=0)
        queue = broadcast.subscribe()
        activity.begin()
        await broadcast.emit(ev.status(activity_msg(
            "{model} has not answered for {seconds} s: the model is still loading or is not loaded. "
            "GPU memory used by other programs: {programs}. Free GPU memory: {gpu_free}; free RAM: {ram_free}. "
            "Still waiting (nothing is stopped).", model="m", seconds=20, programs="none", gpu_free="?", ram_free="?")))
        await asyncio.sleep(0.2)
        await broadcast.emit(ev.status(activity_msg("Waiting for the GPU: an image or video generation is in progress")))
        await asyncio.sleep(0.2)
        broadcast.finish()
        return drain(queue)

    phases = [a["phase"] for a in activities(asyncio.run(scenario()))]
    assert "loading_model" in phases and phases[-1] == "waiting_gpu"
    ollama = SimpleNamespace(_ps_cache=(0.0, [{"name": "qwen3:8b"}]), _backends_for=lambda model, messages: [])
    assert activity.model_loaded(ollama, "qwen3:8b") is True
    assert activity.model_loaded(ollama, "other") is False
    assert activity.model_loaded(SimpleNamespace(), "qwen3:8b") is None


def test_agent_loop_model_call_reports_steps():
    """The anchored edits of agent_loop._call_model: step start, eval_count correction, gauge."""
    from engine.agents.loop.agent_loop import AgentConfig, AgentLoop
    from engine.llm.catalogue.model_registry import ModelInfo
    from engine.tools.framework.base import ToolContext

    class FakeOllama:
        gpu = SimpleNamespace(generation_busy=False)
        _ps_cache = (0.0, [])                                           # nothing loaded: "loading_model"

        def _backends_for(self, model, messages):
            return []

        async def chat_stream(self, model, messages, tools=None, think=None, options=None):
            for piece in ["Hel", "lo", " there", "."]:
                yield {"message": {"content": piece}}
            yield {"message": {"content": ""}, "done": True, "done_reason": "stop", "eval_count": 9,
                   "prompt_eval_count": 1200, "eval_duration": 3e9}

    services = SimpleNamespace(ollama=FakeOllama(), settings=SimpleNamespace(agent=SimpleNamespace(
        first_token_warning_s=0, trace="off", trace_keep_days=1)), conversations=FakeStore())

    async def scenario():
        broadcast = make_broadcast()
        queue = broadcast.subscribe()
        context = ToolContext(conversation_id="c1", model_name="m", services=services, emit=broadcast.emit)
        loop = AgentLoop(services, AgentConfig(model=ModelInfo(name="m"), tools=[]), SimpleNamespace(), context,
                         build_system_prompt=None)
        activity.begin(services.conversations)
        turn = await loop._call_model([{"role": "user", "content": "hi"}], "a1", {"num_ctx": 4096})
        snapshot = broadcast.activity.snapshot()
        broadcast.finish()
        return turn, snapshot, drain(queue)

    turn, snapshot, events = asyncio.run(scenario())
    assert turn.content == "Hello there."
    phases = [a["phase"] for a in activities(events)]
    assert "loading_model" in phases and "writing" in phases
    assert snapshot["output_tokens"] == 9 and snapshot["prompt_tokens"] == 1200 and snapshot["num_ctx"] == 4096
    assert snapshot["tokens_per_s"] == 3.0 and snapshot["step"] == 1


# --------------------------------------------------------------------------- #
# Old clients: compat routes and CLI
# --------------------------------------------------------------------------- #

def sse(event_type: str, **data) -> str:
    return ev.StreamEvent(event_type, data).to_sse()


def test_compat_routes_ignore_activity_events():
    from engine.api.compat.common import agent_text_events

    class FakeRunner:
        async def stream_turn(self, turn, detach_on_disconnect=True):
            yield sse("activity", phase="thinking", elapsed_s=1.0, output_tokens=3)
            yield sse("token", text="Hello")
            yield sse("activity", phase="done", turn={"elapsed_s": 2.0})
            yield sse("done")

    async def collect():
        return [piece async for piece in agent_text_events(SimpleNamespace(), FakeRunner(), None)]

    assert asyncio.run(collect()) == ["Hello"]


def cli_modules():
    sys.path.insert(0, str(PROJECT_ROOT / "integrations" / "cli"))
    from carlegid_cli import turn
    return turn


class TtyStream(io.StringIO):
    def isatty(self):
        return True


def test_cli_ignores_activity_when_piped_and_passes_it_with_json():
    turn = cli_modules()
    events = [{"type": "activity", "phase": "thinking", "elapsed_s": 1, "output_tokens": 5},
              {"type": "token", "text": "Answer."},
              {"type": "activity", "phase": "done", "turn": {"elapsed_s": 3, "output_tokens": 9}},
              {"type": "done"}]
    out, err = io.StringIO(), io.StringIO()
    result = turn.TurnResult()
    printer = turn.TurnPrinter(None, turn.TurnOptions(), out, err, result)
    for event in events:
        printer.handle(event)
    printer.markdown.finish()
    assert out.getvalue() == "Answer.\n" and err.getvalue() == ""       # nothing printed for activity when piped
    assert result.stats == {"elapsed_s": 3, "output_tokens": 9}

    out = io.StringIO()
    printer = turn.TurnPrinter(None, turn.TurnOptions(json_mode=True), out, TtyStream(), turn.TurnResult())
    for event in events:
        printer.handle(event)
    lines = [json.loads(line) for line in out.getvalue().splitlines()]
    assert [line["type"] for line in lines] == ["activity", "token", "activity", "done"]


def test_cli_status_line_on_a_terminal_is_cleared_before_the_answer():
    turn = cli_modules()
    out, err = io.StringIO(), TtyStream()                               # answer piped, stderr on a terminal
    printer = turn.TurnPrinter(None, turn.TurnOptions(), out, err, turn.TurnResult())
    printer.handle({"type": "activity", "phase": "thinking", "elapsed_s": 34, "output_tokens": 1234,
                    "context_used": 9800, "num_ctx": 16384})
    assert "Thinking… (34 s · ↓ 1.2k tokens · 9.8k/16k)" in err.getvalue() and err.getvalue().startswith("\r")
    printer.handle({"type": "tool_call", "name": "read_file", "arguments": {"path": "a.py"}})
    tail = err.getvalue().split("reading a.py…\n")
    assert tail[0].endswith(turn.CLEAR_LINE)                            # cleared before the note
    printer.handle({"type": "activity", "phase": "done", "turn": {"elapsed_s": 40}})
    assert err.getvalue().endswith(turn.CLEAR_LINE)
    assert "\r" not in out.getvalue()

    # stdout and stderr on the same terminal: never drawn while the answer is mid-line
    out, err = TtyStream(), TtyStream()
    printer = turn.TurnPrinter(None, turn.TurnOptions(), out, err, turn.TurnResult())
    printer.handle({"type": "activity", "phase": "reading_prompt", "elapsed_s": 1})
    printer.handle({"type": "token", "text": "Half a line"})
    assert err.getvalue().endswith(turn.CLEAR_LINE)
    before = err.getvalue()
    printer.handle({"type": "activity", "phase": "tool:run_tests", "tool": "run_tests", "elapsed_s": 2})
    assert err.getvalue() == before


def test_cli_formatting_helpers():
    turn = cli_modules()
    assert [turn.format_tokens(n) for n in (0, 830, 1000, 1234, 9999, 16384, 2_500_000)] == \
        ["0", "830", "1k", "1.2k", "10k", "16k", "2.5M"]
    assert [turn.format_duration(s) for s in (7.4, 60, 125, 3720)] == ["7 s", "1 min 00 s", "2 min 05 s", "1 h 02 min"]
    assert turn.activity_text({"phase": "verifying", "detail": "tests", "progress": {"done": 3, "total": 7},
                               "elapsed_s": 5}) == "Verifying: tests 3/7… (5 s)"
    assert turn.turn_summary({"elapsed_s": 34, "output_tokens": 2100, "tokens_per_s": 12.3}) == "34 s · 2.1k tokens · 12 t/s"


# --------------------------------------------------------------------------- #
# Stored statistics
# --------------------------------------------------------------------------- #

def test_message_stats_are_stored_and_survive_reload(tmp_path):
    from engine.storage.conversation_store import ConversationStore
    from engine.storage.database import Database

    database = Database(tmp_path / "db.sqlite")
    try:
        store = ConversationStore(database)
        chat = store.create_conversation()
        store.add_message(chat["id"], "user", "hi")
        answer = store.add_message(chat["id"], "assistant", "hello", thinking="hm")
        assert "stats" not in answer                                     # unchanged shape without statistics
        assert store.list_messages(chat["id"])[-1].get("stats") is None   # warms the cache
        stats = {"thinking": {"seconds": 12.0, "tokens": 830},
                 "turn": {"elapsed_s": 34.0, "output_tokens": 2100, "tokens_per_s": 12.0, "steps": 2}}
        store.set_message_stats(answer["id"], stats)
        assert store.list_messages(chat["id"])[-1]["stats"] == stats     # the cache was invalidated
        assert ConversationStore(database).get_message(answer["id"])["stats"] == stats
        store.set_message_stats("missing", stats)                        # unknown message: nothing happens
    finally:
        database.close()


# --------------------------------------------------------------------------- #
# Interface (node)
# --------------------------------------------------------------------------- #

JS_FILES = ["components/activity_line.js", "components/turn_views.js", "chat_controller.js"]


@pytest.mark.skipif(shutil.which("node") is None, reason="node not available")
@pytest.mark.parametrize("name", JS_FILES)
def test_javascript_syntax(name):
    result = subprocess.run(["node", "--check", str(PROJECT_ROOT / "interface" / "js" / name)],
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr


@pytest.mark.skipif(shutil.which("node") is None, reason="node not available")
def test_javascript_formatting_helpers():
    module = (PROJECT_ROOT / "interface" / "js" / "components" / "activity_line.js").as_uri()
    script = f"""
import {{ formatTokens, formatDuration, formatRate, formatContext, contextLevel, phaseText, thoughtSummary, turnFooter,
  shownPhase, PLAYFUL_WORDS }} from "{module}";
console.log(JSON.stringify({{
  tokens: [0, 830, 1000, 1234, 9999, 16384, 2500000].map(formatTokens),
  durations: [7.4, 60, 125, 3720].map(formatDuration),
  rates: [12.34, 3.27, 0].map(formatRate),
  context: [formatContext(9800, 16384), formatContext(15800, 16384), formatContext(0, 16384)],
  levels: [contextLevel(9800, 16384), contextLevel(13500, 16384), contextLevel(16000, 16384), contextLevel(0, 0)],
  tool: phaseText({{ phase: "tool:run_tests", tool: "run_tests" }}),
  verifying: phaseText({{ phase: "verifying", detail: "tests", progress: {{ done: 3, total: 7 }} }}),
  thinking: phaseText({{ phase: "thinking" }}),
  thought: thoughtSummary({{ seconds: 12.2, tokens: 830 }}),
  footer: turnFooter({{ elapsed_s: 34, output_tokens: 2100, tokens_per_s: 12.3 }}),
  shown: [shownPhase("Thinking…", PLAYFUL_WORDS[0], true), shownPhase("Thinking…", PLAYFUL_WORDS[0], false),
    shownPhase("Writing…", PLAYFUL_WORDS[0], true), shownPhase("Working…", PLAYFUL_WORDS[1], true)],
}}));
"""
    result = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    out = json.loads(result.stdout)
    assert out["tokens"] == ["0", "830", "1k", "1.2k", "10k", "16k", "2.5M"]
    assert out["durations"] == ["7 s", "1 min 00 s", "2 min 05 s", "1 h 02 min"]
    assert out["rates"] == ["12", "3.3", ""]
    assert out["context"] == ["9.8k/16k", "15.8k/16k", ""]
    assert out["levels"] == ["", "warning", "danger", ""]
    assert out["tool"] == {"template": "Running {name}…", "params": {"name": "run_tests"}}
    assert out["verifying"]["params"] == {"detail": "tests 3/7"}
    assert out["thinking"]["template"] == "Thinking…"
    assert out["thought"] == "Thought for 12 s · 830 tokens"
    assert out["footer"] == "34 s · 2.1k tokens · 12 t/s"
    # the playful word replaces only the plain thinking / working text, and only when chosen
    assert out["shown"] == ["Pondering…", "Thinking…", "Writing…", "Mulling it over…"]


def test_heartbeats_never_pass_through_the_turn_journal():
    """The emit of the turn is wrapped by the journal (DB writes): activity events bypass it."""
    journaled: list[str] = []

    async def scenario():
        broadcast = make_broadcast(heartbeat_s=0.05)
        queue = broadcast.subscribe()

        async def journaled_emit(event):
            journaled.append(event.type)
            await broadcast.emit(event)

        activity.begin()
        await journaled_emit(ev.thinking("a"))
        await asyncio.sleep(0.3)
        await journaled_emit(ev.done())
        broadcast.finish()
        return drain(queue)

    events = asyncio.run(scenario())
    assert len(activities(events)) >= 3
    assert journaled == ["thinking", "done"]


@pytest.mark.parametrize("path", ["integrations/browser-carlegid/panel.js"])
def test_extensions_ignore_unknown_events(path):
    source = (PROJECT_ROOT / path).read_text(encoding="utf-8")
    assert "default:" in source and '"activity"' not in source        # unknown types fall through silently


def test_vscode_panel_shows_activity_and_ignores_unknown_events():
    # The VS Code chat panel shows the activity line; event types it does not know fall through silently
    source = (PROJECT_ROOT / "integrations/vscode-carlegid/media/chat.js").read_text(encoding="utf-8")
    start = source.index("function onEvent(event)")
    handler = source[start:source.index("\n}\n", start)]                   # the body of onEvent, whatever follows it
    assert 'case "activity":' in handler and "default:" in handler
