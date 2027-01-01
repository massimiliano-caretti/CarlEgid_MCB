"""
Streaming and interface performance (audit items F1-F4, G1):
  - text events are coalesced without changing the text, the order or the event schema;
  - the stored turn stays merged and a reconnection replays it correctly;
  - the clients (CLI parser, OpenAI-style concatenation) still read coalesced events;
  - the "history" event at turn start is partial for a plain message, whole after edit/regenerate;
  - the interface server: HTTP/1.1 keep-alive, ETag/304, gzip, versioned long-cached vendors, modulepreload;
  - incremental Markdown boundaries (node), Ollama tuning check and script.
"""

from __future__ import annotations

import asyncio
import gzip
import http.client
import io
import json
import re
import shutil
import subprocess
import sys
import threading
from functools import partial
from pathlib import Path

import pytest

from engine.agents.runs.turn_broadcast import COALESCE_CHARS, TurnBroadcast
from engine.core import stream_events as ev

PROJECT_ROOT = Path(__file__).resolve().parents[4]


def drain(queue: asyncio.Queue) -> list:
    return [queue.get_nowait() for _ in range(queue.qsize())]


def joined(events, kind="token") -> str:
    return "".join(e.data["text"] for e in events if e is not None and e.type == kind)


# --------------------------------------------------------------------------- #
# F1: coalescing in TurnBroadcast
# --------------------------------------------------------------------------- #

def test_coalescing_preserves_text_and_order():
    pieces = [f"w{i} " for i in range(200)]

    async def scenario():
        broadcast = TurnBroadcast("c1", None)
        queue = broadcast.subscribe()
        await broadcast.emit(ev.thinking("let me "))
        await broadcast.emit(ev.thinking("think"))
        for piece in pieces[:100]:
            await broadcast.emit(ev.token(piece))
        await broadcast.emit(ev.tool_call("t1", "web_search", {"q": "x"}))
        for piece in pieces[100:]:
            await broadcast.emit(ev.token(piece))
        await broadcast.emit(ev.done())
        broadcast.finish()
        return drain(queue)

    events = asyncio.run(scenario())
    assert events[-1] is None
    events = events[:-1]
    kinds = [e.type for e in events]
    assert joined(events) == "".join(pieces)
    assert joined(events, "thinking") == "let me think"
    # order: thinking before tokens, tool_call between the two halves, done last
    first_token = kinds.index("token")
    assert all(k == "thinking" for k in kinds[:first_token])
    call = kinds.index("tool_call")
    assert joined(events[first_token:call]) == "".join(pieces[:100])
    assert joined(events[call:]) == "".join(pieces[100:])
    assert kinds[-1] == "done"
    assert len(events) < 20                      # 202 text fragments -> a handful of events
    for event in events:                         # the schema of the text events is unchanged
        if event.type in ("token", "thinking"):
            assert set(event.data) == {"text"}


def test_first_fragment_is_sent_at_once_and_the_rest_after_the_window():
    async def scenario():
        broadcast = TurnBroadcast("c1", None, coalesce_seconds=0.03)
        queue = broadcast.subscribe()
        await broadcast.emit(ev.token("Hel"))
        immediate = drain(queue)
        await broadcast.emit(ev.token("lo"))
        await broadcast.emit(ev.token(" world"))
        before_window = drain(queue)
        await asyncio.sleep(0.08)                # nothing else arrives: the timer flushes
        after_window = drain(queue)
        broadcast.finish()
        return immediate, before_window, after_window

    immediate, before_window, after_window = asyncio.run(scenario())
    assert [e.data["text"] for e in immediate] == ["Hel"]
    assert before_window == []
    assert [e.data["text"] for e in after_window] == ["lo world"]


def test_long_pending_text_is_flushed_without_waiting():
    async def scenario():
        broadcast = TurnBroadcast("c1", None, coalesce_seconds=10)
        queue = broadcast.subscribe()
        await broadcast.emit(ev.token("a"))
        await broadcast.emit(ev.token("b" * (COALESCE_CHARS + 1)))
        events = drain(queue)
        broadcast.finish()
        return events

    events = asyncio.run(scenario())
    assert joined(events) == "a" + "b" * (COALESCE_CHARS + 1)


def test_events_with_extra_fields_are_not_merged():
    async def scenario():
        broadcast = TurnBroadcast("c1", None)
        queue = broadcast.subscribe()
        await broadcast.emit(ev.StreamEvent("token", {"text": "a", "side": 1}))
        await broadcast.emit(ev.StreamEvent("token", {"text": "b", "side": 2}))
        broadcast.finish()
        return drain(queue)[:-1]

    events = asyncio.run(scenario())
    assert [(e.data["text"], e.data["side"]) for e in events] == [("a", 1), ("b", 2)]


def test_coalescing_can_be_disabled():
    async def scenario():
        broadcast = TurnBroadcast("c1", None, coalesce_seconds=0)
        queue = broadcast.subscribe()
        for piece in "abc":
            await broadcast.emit(ev.token(piece))
        broadcast.finish()
        return drain(queue)[:-1]

    assert [e.data["text"] for e in asyncio.run(scenario())] == ["a", "b", "c"]


def test_stored_turn_is_merged_and_replay_is_compact():
    async def scenario():
        broadcast = TurnBroadcast("c1", None, coalesce_seconds=0)     # every fragment dispatched on its own...
        broadcast.start_seq = 3
        await broadcast.emit(ev.StreamEvent("history", {"messages": [{"seq": 3}]}))
        for piece in ["The ", "answer ", "is "]:
            await broadcast.emit(ev.token(piece))
        await broadcast.emit(ev.tool_call("t1", "run_python", {}))
        await broadcast.emit(ev.token("42"))
        return broadcast

    broadcast = asyncio.run(scenario())
    stored = broadcast.events                                          # ...but stored merged
    assert [e.type for e in stored] == ["history", "token", "tool_call", "token"]
    assert stored[1].data["text"] == "The answer is "
    replay = broadcast.replay_events()
    assert [e.type for e in replay] == ["token", "tool_call", "token"]
    assert joined(replay) == "The answer is 42"


def test_reconnect_mid_burst_gets_every_fragment_once():
    async def scenario():
        broadcast = TurnBroadcast("c1", None, coalesce_seconds=0.05)
        first = broadcast.subscribe()
        await broadcast.emit(ev.token("one "))           # sent at once
        await broadcast.emit(ev.token("two "))           # pending
        second = broadcast.subscribe(replay=True)        # reconnection while text is pending
        await broadcast.emit(ev.token("three"))
        await asyncio.sleep(0.1)
        await broadcast.emit(ev.done())
        broadcast.finish()
        return drain(first), drain(second)

    first, second = asyncio.run(scenario())
    assert joined(first) == "one two three"
    assert second[0].type == "resume"
    assert joined(second) == "one two three"             # replay + live, no duplicate and no loss
    assert second[-2].type == "done" and second[-1] is None


def test_runner_stream_delivers_the_whole_text(services):
    from engine.agents.chat.runner import ChatRunner, ChatTurnRequest

    runner = ChatRunner(services)
    words = [f"{i} " for i in range(300)]

    async def scenario():
        async def fake_turn(request, conversation, emit):
            for word in words:
                await emit(ev.token(word))
            await emit(ev.done())

        runner._run_turn = fake_turn
        return [json.loads(sse[6:]) async for sse in runner.stream_turn(ChatTurnRequest(conversation_id=None, message="hi"))]

    events = asyncio.run(scenario())
    tokens = [e for e in events if e["type"] == "token"]
    assert "".join(e["text"] for e in tokens) == "".join(words)
    assert len(tokens) < len(words)
    assert events[-1]["type"] == "done"


def test_cli_parser_reads_coalesced_events():
    sys.path.insert(0, str(PROJECT_ROOT / "integrations" / "cli"))
    from carlegid_cli import client as client_module, turn

    text = "# Title\n\nSome **bold** text and `code`.\n\n```python\nprint('hi')\n```\n"

    async def produce():
        broadcast = TurnBroadcast("c1", None)
        queue = broadcast.subscribe()
        await broadcast.emit(ev.StreamEvent("conversation", {"conversation": {"id": "c1"}}))
        for char in text:
            await broadcast.emit(ev.token(char))
        await broadcast.emit(ev.done())
        broadcast.finish()
        return "".join(e.to_sse() for e in drain(queue) if e is not None)

    stream = asyncio.run(produce())

    class FakeResponse(io.BytesIO):
        def __iter__(self):
            return iter(self.getvalue().splitlines(keepends=True))

    engine = client_module.EngineClient("http://127.0.0.1:1")
    engine._open = lambda *args, **kwargs: FakeResponse(stream.encode("utf-8"))
    events = list(engine.stream_chat({"message": "x"}))
    out, err = io.StringIO(), io.StringIO()
    result = turn.TurnResult()
    printer = turn.TurnPrinter(engine, turn.TurnOptions(), out, err, result)
    for event in events:
        printer.handle(event)
    printer.markdown.finish()
    assert result.text == text and result.conversation_id == "c1"
    assert out.getvalue().rstrip("\n") == text.rstrip("\n")


# --------------------------------------------------------------------------- #
# F3: history event
# --------------------------------------------------------------------------- #

def test_history_event_is_partial_for_a_plain_message():
    messages = [{"id": "a", "seq": 1, "role": "user"}, {"id": "b", "seq": 2, "role": "assistant"},
                {"id": "c", "seq": 5, "role": "user"}]
    partial = ev.history(messages, full=False)
    assert partial.data == {"messages": [messages[-1]], "partial": True, "after_seq": 2}
    assert ev.history(messages[:1], full=False).data["after_seq"] is None
    assert ev.history(messages, full=True).data == {"messages": messages}
    assert ev.history([], full=False).data == {"messages": []}


def test_reconnection_never_replays_the_history_event():
    async def scenario():
        broadcast = TurnBroadcast("c1", None)
        await broadcast.emit(ev.history([{"id": "c", "seq": 5}], full=False))
        await broadcast.emit(ev.token("x"))
        return broadcast.replay_events()

    assert [e.type for e in asyncio.run(scenario())] == ["token"]


# --------------------------------------------------------------------------- #
# F4: interface server
# --------------------------------------------------------------------------- #

@pytest.fixture()
def interface_server():
    sys.path.insert(0, str(PROJECT_ROOT / "interface"))
    import serve_interface

    handler = partial(serve_interface.InterfaceRequestHandler, engine_port=8780, scheme="http")
    server = serve_interface.InterfaceServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server.server_address[1], serve_interface
    server.shutdown()
    server.server_close()


def fetch(connection, path, headers=None, method="GET"):
    connection.request(method, path, headers=headers or {})
    response = connection.getresponse()
    return response, response.read()


def test_interface_keep_alive_etag_and_gzip(interface_server):
    port, _ = interface_server
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    response, body = fetch(connection, "/js/main.js")
    assert response.status == 200 and response.version == 11
    assert response.getheader("Cache-Control") == "no-cache"
    assert response.getheader("Content-Type").startswith("text/javascript")
    etag, modified = response.getheader("ETag"), response.getheader("Last-Modified")
    assert etag and modified and body.startswith(b"/**")
    # same connection (keep-alive): conditional request -> 304 without body
    response, body = fetch(connection, "/js/main.js", {"If-None-Match": etag})
    assert response.status == 304 and body == b""
    response, body = fetch(connection, "/js/main.js", {"If-Modified-Since": modified})
    assert response.status == 304
    # gzip variant: own ETag, Vary, decompresses to the same content
    response, compressed = fetch(connection, "/js/main.js", {"Accept-Encoding": "gzip, br"})
    assert response.getheader("Content-Encoding") == "gzip" and response.getheader("Vary") == "Accept-Encoding"
    assert response.getheader("ETag") != etag
    assert gzip.decompress(compressed) == (PROJECT_ROOT / "interface" / "js" / "main.js").read_bytes()
    response, body = fetch(connection, "/js/main.js", method="HEAD")
    assert response.status == 200 and body == b"" and int(response.getheader("Content-Length")) > 0
    connection.close()


def test_index_versions_vendors_and_preloads_modules(interface_server):
    port, serve_interface = interface_server
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    response, body = fetch(connection, "/")
    html = body.decode()
    assert response.status == 200 and response.getheader("Cache-Control") == "no-cache"
    assert '<link rel="modulepreload" href="js/main.js">' in html
    assert '<link rel="modulepreload" href="js/chat_controller.js">' in html
    assert '<link rel="modulepreload" href="js/utils/vendor_loader.js">' in html
    versioned = re.findall(r'"(vendor/[^"]+\?v=([0-9a-f]{12}))"', html)
    paths = {url.split("?")[0] for url, _ in versioned}
    assert {"vendor/marked.min.js", "vendor/highlight.min.js", "vendor/katex/katex.min.js",
            "vendor/chart.umd.min.js"} <= paths
    # render-blocking big libraries are gone from the page
    assert '<script src="vendor/highlight.min.js' not in html and '<script src="vendor/chart' not in html
    url = next(url for url, _ in versioned if url.startswith("vendor/marked.min.js"))
    response, body = fetch(connection, "/" + url)
    assert response.status == 200 and "immutable" in response.getheader("Cache-Control")
    response, body = fetch(connection, "/vendor/marked.min.js?v=000000000000")        # stale version: revalidate
    assert response.getheader("Cache-Control") == "no-cache"
    response, body = fetch(connection, "/vendor/marked.min.js")
    assert response.getheader("Cache-Control") == "no-cache"
    connection.close()


def test_interface_runtime_config_errors_and_traversal(interface_server):
    port, _ = interface_server
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    response, body = fetch(connection, "/runtime-config.json", {"Host": "192.168.1.10:8781"})
    assert json.loads(body) == {"engine_url": "http://192.168.1.10:8780", "engine_direct_url": "http://192.168.1.10:8780",
                                 "artifacts_url": "",          # the handler made without artifacts_port: off
                                 "share_target": False}        # interface.share_target off (RG-11)
    assert response.getheader("Cache-Control") == "no-store"
    connection.close()
    for path in ("/missing.js", "/../config/settings.yaml", "/%2e%2e/config/settings.yaml"):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        response, body = fetch(connection, path)
        assert response.status == 404, path
        connection.close()


def test_interface_refuses_non_local_clients(interface_server, monkeypatch):
    port, serve_interface = interface_server
    monkeypatch.setattr(serve_interface, "is_local_network", lambda host: False)
    for method in ("GET", "HEAD"):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        response, _ = fetch(connection, "/index.html", method=method)
        assert response.status == 403
        connection.close()


def test_module_graph_follows_static_imports(tmp_path):
    sys.path.insert(0, str(PROJECT_ROOT / "interface"))
    import serve_interface

    (tmp_path / "js" / "lib").mkdir(parents=True)
    (tmp_path / "js" / "main.js").write_text('import { a } from "./lib/a.js";\nimport "./side.js";\n'
                                             '/* import { x } from "./commented.js"; */\nexport {\n  b,\n} from "./lib/b.js";\n')
    (tmp_path / "js" / "lib" / "a.js").write_text('import { c } from "../c.js";\nconst lazy = () => import("./lazy.js");\n')
    for name in ("side.js", "c.js", "lib/b.js", "lib/lazy.js", "commented.js"):
        (tmp_path / "js" / name).write_text("export const v = 1;\n")
    graph = serve_interface.module_graph(tmp_path, "js/main.js")
    assert graph[0] == "js/main.js"
    assert set(graph) == {"js/main.js", "js/lib/a.js", "js/side.js", "js/lib/b.js", "js/c.js"}


def test_service_worker_keeps_app_code_fresh():
    source = (PROJECT_ROOT / "interface" / "service-worker.js").read_text()
    assert "networkFirst" in source and "cacheFirst" in source and 'searchParams.has("v")' in source
    # the old cache is dropped on activation: no "-v2" name, whole word (v20 and later are fine)
    assert not re.search(r"carlegid-interface-v2\b", source)


# --------------------------------------------------------------------------- #
# F2: incremental Markdown boundaries (node)
# --------------------------------------------------------------------------- #

@pytest.mark.skipif(shutil.which("node") is None, reason="node not available")
def test_stable_markdown_boundaries():
    module = (PROJECT_ROOT / "interface" / "js" / "utils" / "stream_markdown.js").as_uri()
    script = f"""
import {{ stableBoundary }} from "{module}";
const cases = {{
  paragraphs: "One.\\n\\nTwo.\\n\\nThr",
  openFence: "Intro\\n\\n```py\\nx = 1\\n\\ny = 2\\n",
  closedFence: "Intro\\n\\n```py\\nx = 1\\n\\ny = 2\\n```\\n\\nAfter\\n",
  list: "Text\\n\\n- a\\n\\n- b\\n",
  indented: "Text\\n\\n    code\\n\\n    more\\n",
  math: "A\\n\\n$$\\nx\\n\\ny\\n$$\\n\\nB\\n",
  partialLine: "A\\n\\nB",
}};
const out = {{}};
for (const [name, text] of Object.entries(cases)) out[name] = stableBoundary(text, 0);
out.resumed = stableBoundary(cases.closedFence, 7);
console.log(JSON.stringify(out));
"""
    result = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    out = json.loads(result.stdout)
    assert out["paragraphs"] == len("One.\n\nTwo.\n\n") - len("Two.\n\n")      # "Thr" still open: last complete block
    assert out["openFence"] == len("Intro\n\n")                                 # never inside an open fence
    assert out["closedFence"] == len("Intro\n\n```py\nx = 1\n\ny = 2\n```\n\n")
    assert out["list"] == 0                                                     # list items are kept together
    assert out["indented"] == 0                                                 # indented code is kept together
    assert out["math"] == len("A\n\n$$\nx\n\ny\n$$\n\n")
    assert out["partialLine"] == 0                                              # the next line is not complete
    assert out["resumed"] == out["closedFence"]


# --------------------------------------------------------------------------- #
# G1: Ollama tuning
# --------------------------------------------------------------------------- #

def test_expected_cache_and_install_detection():
    from engine.llm.residency import ollama_tuning as tuning

    info = {"qwen3moe.block_count": 48, "qwen3moe.attention.head_count": 32, "qwen3moe.attention.head_count_kv": 4,
            "qwen3moe.attention.key_length": 128, "qwen3moe.attention.value_length": 128, "qwen3moe.embedding_length": 2048}
    assert tuning.expected_f16_cache_bytes(info, 16384) == 48 * 4 * 256 * 2 * 16384
    assert tuning.expected_f16_cache_bytes({**info, "gemma3.attention.sliding_window": 1024}, 16384) is None
    assert tuning.expected_f16_cache_bytes({}, 16384) is None
    assert tuning._install_from_cgroup("0::/system.slice/snap.ollama.listener.service") == ("snap", None)
    assert tuning._install_from_cgroup("0::/system.slice/ollama.service") == ("systemd", "ollama.service")
    assert tuning._install_from_cgroup("0::/user.slice/user-1000.slice/user@1000.service/app.slice/ollama.service")[0] == "systemd-user"
    assert tuning._install_from_cgroup("0::/system.slice/docker-abc.scope") == ("docker", None)
    assert tuning._install_from_cgroup("0::/user.slice/user-1000.slice/session-2.scope") == ("manual", None)
    assert tuning.is_local_server("http://127.0.0.1:11434") and not tuning.is_local_server("http://192.168.1.5:11434")


class FakeOllama:
    def __init__(self, overhead_ratio: float):
        self.info = {"llama.block_count": 32, "llama.attention.head_count": 32, "llama.attention.head_count_kv": 8,
                     "llama.embedding_length": 4096}
        expected = 32 * 8 * 256 * 2 * 8192
        self.weights = 4_000_000_000
        self.size = self.weights + int(expected * overhead_ratio)

    async def list_running(self):
        return [{"name": "m:1", "size": self.size, "context_length": 8192}]

    async def list_models(self):
        return [{"name": "m:1", "size": self.weights}]

    async def show_model(self, name):
        return {"model_info": self.info}


@pytest.mark.parametrize("ratio, env, status, source", [
    (1.2, None, "not_tuned", "observed"),                                   # 16-bit cache measured
    (0.6, None, "tuned", "observed"),                                       # compressed cache measured
    (0.88, None, "unknown", "none"),                                        # ambiguous: no guess
    (0.88, {"OLLAMA_KV_CACHE_TYPE": "q8_0", "OLLAMA_FLASH_ATTENTION": "1"}, "tuned", "process"),
    (0.88, {}, "not_tuned", "process"),
    (1.2, {"OLLAMA_KV_CACHE_TYPE": "q8_0"}, "not_tuned", "process"),        # configured but not effective
])
def test_tuning_check_status(monkeypatch, ratio, env, status, source):
    from engine.llm.residency import ollama_tuning as tuning

    async def environment(base_url):
        return ("manual", "process" if env is not None else "none", env)

    monkeypatch.setattr(tuning, "configured_environment", environment)
    result = asyncio.run(tuning.check(FakeOllama(ratio), "http://127.0.0.1:11434", force=True))
    assert result["status"] == status and result["source"] == source
    assert result["message_key"] and "ollama_tuning.sh" in result["command"]
    assert not result["command"].startswith("sudo")                          # hand-started server: no root


def test_tuning_route(isolated_settings, monkeypatch):
    from fastapi.testclient import TestClient

    from engine.api.routes.system import system as routes_system
    from engine.main import create_app

    calls = []

    async def fake_check(ollama, base_url, force=False):
        calls.append(force)
        return {"status": "unknown", "install": "manual", "command": "scripts/install/ollama_tuning.sh", "message": "x"}

    async def no_background_startup(services, app=None):
        return None

    monkeypatch.setattr(routes_system.ollama_tuning_check, "check", fake_check)
    # The engine's background start-up also runs the check (before the warm-up): only the route's calls are counted
    monkeypatch.setattr("engine.app.warm_up.background_startup", no_background_startup)
    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:     # the owner, from this computer
        assert client.get("/api/system/ollama-tuning").json()["status"] == "unknown"
        client.get("/api/system/ollama-tuning?refresh=true")
    assert calls == [False, True]


def test_tuning_script_syntax_and_dry_run():
    script = PROJECT_ROOT / "scripts" / "install" / "ollama_tuning.sh"
    assert subprocess.run(["bash", "-n", str(script)]).returncode == 0
    for method in ("systemd", "systemd-user", "snap", "docker", "macos", "windows", "manual"):
        for extra in ([], ["--revert"]):
            result = subprocess.run(["bash", str(script), "--dry-run", "--method", method, *extra],
                                    capture_output=True, text=True, timeout=30)
            assert result.returncode == 0, (method, extra, result.stdout, result.stderr)
            assert "dry run" in result.stdout
            assert "sudo " not in result.stdout.replace("sudo " + str(script), "")
    result = subprocess.run(["bash", str(script), "--dry-run", "--method", "systemd", "--keep-alive", "1h"],
                            capture_output=True, text=True, timeout=30)
    assert 'Environment="OLLAMA_KV_CACHE_TYPE=q8_0"' in result.stdout and "OLLAMA_KEEP_ALIVE=1h" in result.stdout


def test_memory_planner_uses_the_detected_cache_type(monkeypatch, tmp_path):
    """Snap/docker/macOS installs: the planner adopts the KV cache type found by the tuning check."""
    from engine.llm.residency import memory_planner, ollama_tuning
    monkeypatch.setattr(memory_planner.policy, "OLLAMA_OVERRIDE_FILE", tmp_path / "missing.conf")
    monkeypatch.delenv("OLLAMA_KV_CACHE_TYPE", raising=False)
    monkeypatch.setattr(ollama_tuning, "_cache", None)
    assert memory_planner.ollama_kv_cache_type() == "f16"
    monkeypatch.setattr(ollama_tuning, "_cache", (0.0, {"status": "tuned", "environment": {"OLLAMA_KV_CACHE_TYPE": "q4_0"}}))
    assert memory_planner.ollama_kv_cache_type() == "q4_0"
    monkeypatch.setattr(ollama_tuning, "_cache", (0.0, {"status": "tuned", "environment": {}}))
    assert memory_planner.ollama_kv_cache_type() == "q8_0"
    monkeypatch.setattr(ollama_tuning, "_cache", (0.0, {"status": "unknown", "environment": {}}))
    assert memory_planner.ollama_kv_cache_type() == "f16"


def test_flash_attention_unset_is_not_missing(monkeypatch):
    """P2-7: current Ollama turns flash attention on by itself; only an explicit "0" is reported as missing."""
    from engine.llm.residency import ollama_tuning as tuning

    for env, missing in (({"OLLAMA_KV_CACHE_TYPE": "q8_0"}, []),
                         ({"OLLAMA_KV_CACHE_TYPE": "q8_0", "OLLAMA_FLASH_ATTENTION": "0"}, ["OLLAMA_FLASH_ATTENTION"])):
        async def environment(base_url, env=env):
            return ("manual", "process", env)

        monkeypatch.setattr(tuning, "configured_environment", environment)
        result = asyncio.run(tuning.check(FakeOllama(0.6), "http://127.0.0.1:11434", force=True))
        assert result.get("missing", []) == missing, result
