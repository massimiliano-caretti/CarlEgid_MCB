"""
IDE parity of the VS Code extension, engine side:

  - inline tab completion (engine/integrations/editor_completion.py, POST /api/editor/complete) with a fake Ollama:
    FIM support detected from the "insert" capability (family hints only without capabilities), the smallest FIM
    model that fits, never a model that would evict the loaded one (the loaded model completes only when it supports
    FIM and no turn runs on it), single-line / block stops and clean-up, cache, cancellation when the client goes
    away, owner only, disabled setting; the Ollama /api/generate payload (suffix, options, context bookkeeping);
  - "context" cards of @ mentions (engine/integrations/channels/cards.py): validated and capped, shown to the model
    as part of the stored user message, a second turn through the real ChatRunner still sees them;
  - the extension's own test suite covering the new modules runs in tests/unit/integrations/test_vscode_extension.py.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from engine.core.settings import EditorCompletionSettings
from engine.integrations import editor_completion as ec
from engine.integrations.channels.cards import MAX_CONTEXT_CARDS, MAX_CONTEXT_CHARS, sanitize_user_cards
from engine.llm.context.context_builder import describe_attachment_reference
from engine.llm.residency.memory_planner import GpuMemory
from engine.llm.catalogue.model_registry import ModelInfo
from engine.llm.backends.ollama_client import OllamaClient
from engine.llm.residency.residency import ResidencyPolicy

GB = 1024 ** 3
LOCAL = ("127.0.0.1", 50000)
MAIN_FIM, MAIN_CHAT = "qwen2.5-coder:14b", "qwen3:30b"


class FakeOllama:
    """/api/ps from a list, /api/generate recorded and answered from a script."""

    def __init__(self, running, answer="a + b\n    print('x')"):
        self.running = running
        self.answer = answer
        self.generated: list[dict] = []
        self.gpu = SimpleNamespace(generation_busy=False)
        self.delay = 0.0
        self.cancelled = False

    async def loaded_models(self, max_age: float = 2.0):
        return [dict(m) for m in self.running]

    async def list_running(self):
        return await self.loaded_models()

    async def aclose(self):
        return None

    async def generate(self, model, prompt, *, suffix=None, options=None, timeout_s=None):
        self.generated.append({"model": model, "prompt": prompt, "suffix": suffix, "options": dict(options or {}),
                               "timeout_s": timeout_s})
        try:
            if self.delay:
                await asyncio.sleep(self.delay)
        except asyncio.CancelledError:
            self.cancelled = True
            raise
        return {"response": self.answer, "done": True}


class FakeRegistry:
    def __init__(self, models):
        self.models = {m.name: m for m in models}

    async def list_models(self):
        return list(self.models.values())

    async def get(self, name):
        return self.models.get(name)


def installed():
    return [
        ModelInfo(name=MAIN_FIM, capabilities=["completion", "tools", "insert"], size_bytes=9 * GB),
        ModelInfo(name="qwen2.5-coder:1.5b", capabilities=["completion", "insert"], size_bytes=1 * GB),
        ModelInfo(name="qwen3-coder:30b", capabilities=["completion", "tools"], size_bytes=18 * GB),   # template without suffix
        ModelInfo(name=MAIN_CHAT, capabilities=["completion", "tools"], size_bytes=18 * GB),
        ModelInfo(name="nomic-embed-text", capabilities=["embedding"], size_bytes=GB // 4),
    ]


def policy(client, registry, free_mb):
    async def gpu():
        return GpuMemory(24 * 1024, 24 * 1024 - free_mb, free_mb, True)
    return ResidencyPolicy(client, registry, gpu_probe=gpu, idle_seconds=0.05)


def service(running, free_mb, settings=None, models=None):
    client = FakeOllama(running)
    registry = FakeRegistry(models or installed())
    residency = policy(client, registry, free_mb)
    return ec.EditorCompletion(settings or EditorCompletionSettings(), client, registry, residency), client, residency


# --------------------------------------------------------------------------- #
# Pure helpers
# --------------------------------------------------------------------------- #

def test_fim_support_is_detected_not_assumed():
    assert ec.supports_fim(ModelInfo(name="x", capabilities=["completion", "insert"]))
    assert not ec.supports_fim(ModelInfo(name="qwen3-coder:30b", capabilities=["completion", "tools"]))
    assert ec.supports_fim(ModelInfo(name="codellama:7b-code"))                    # old Ollama: no capabilities
    assert not ec.supports_fim(ModelInfo(name="llama3:8b"))
    assert not ec.supports_fim(ModelInfo(name="nomic-embed-text", capabilities=["insert"]))


def test_windows_positions_and_clean_up():
    assert ec.trim_prefix("aaa\nbbb\nccc", 6) == "ccc"
    assert ec.trim_suffix("aaa\nbbb\nccc", 6) == "aaa\n"
    assert ec.is_block_position("def f():\n    ", "\n")
    assert not ec.is_block_position("x = f(", ")\n")
    # single line: up to the line end, the closing bracket already after the cursor is not repeated
    assert ec.clean_completion("a, b)\nmore", "x = f(", ")\n", block=False, max_lines=8) == "a, b"
    # block: ends at a blank line or at a dedent below the cursor's block, at most max_lines
    body = "x = 1\n    y = 2\nz = 3"
    assert ec.clean_completion(body, "def f():\n    ", "\n", block=True, max_lines=8) == "x = 1\n    y = 2"
    assert ec.clean_completion("a\n    b\n\n    c", "def f():\n    ", "\n", block=True, max_lines=8) == "a\n    b"
    assert ec.clean_completion("1\n2\n3\n4", "", "", block=True, max_lines=2) == "1\n2"
    header = ec.related_header([{"path": "util.py", "text": "def helper():\n    return 1"}], "python", 1200)
    assert header.startswith("# Related file: util.py\n# def helper():") and header.endswith("\n")
    assert ec.related_header([{"path": "a", "text": "x"}], "markdown", 1200) == ""          # no line comment


# --------------------------------------------------------------------------- #
# Model choice (residency) and completion
# --------------------------------------------------------------------------- #

@pytest.mark.asyncio
async def test_smallest_fim_model_that_fits_and_its_request():
    running = [{"name": MAIN_CHAT, "size": 19 * GB, "size_vram": 19 * GB, "context_length": 16384}]
    completion, client, _ = service(running, free_mb=4096)
    result = await completion.complete("def add(a, b):\n    return ", "\n\nprint(add(1, 2))\n", language="python",
                                       related=[{"path": "util.py", "text": "def helper(): pass"}])
    assert result["model"] == "qwen2.5-coder:1.5b" and result["reason"] == "ok"
    assert result["completion"] == "a + b"                             # single line at the end of a line
    [sent] = client.generated
    assert sent["suffix"] == "\n\nprint(add(1, 2))\n" and sent["prompt"].endswith("def add(a, b):\n    return ")
    assert sent["prompt"].startswith("# Related file: util.py")
    options = sent["options"]
    assert options["stop"] == ["\n"] and options["num_predict"] == 64 and options["num_ctx"] == 4096
    assert sent["timeout_s"] == 60.0                                    # not loaded yet: load timeout
    # Same request again: from the cache
    again = await completion.complete("def add(a, b):\n    return ", "\n\nprint(add(1, 2))\n", language="python",
                                      related=[{"path": "util.py", "text": "def helper(): pass"}])
    assert again["cached"] and len(client.generated) == 1


@pytest.mark.asyncio
async def test_never_evicts_the_loaded_model():
    # 8 GB card full with a chat model (split): no FIM model may be loaded -> paused
    split = [{"name": MAIN_CHAT, "size": 19 * GB, "size_vram": 7 * GB, "context_length": 16384}]
    completion, client, _ = service(split, free_mb=200)
    result = await completion.complete("x = ", "\n")
    assert result == {"completion": "", "model": None, "reason": "would_evict", "cached": False, "elapsed_ms": 0}
    assert client.generated == []
    # The loaded model supports FIM: it completes itself, with the context it is loaded with (no reload)
    loaded_fim = [{"name": MAIN_FIM, "size": 11 * GB, "size_vram": 7 * GB, "context_length": 16384}]
    completion, client, residency = service(loaded_fim, free_mb=200)
    result = await completion.complete("x = ", "\n")
    assert result["model"] == MAIN_FIM and result["reason"] == "resident"
    assert client.generated[0]["options"]["num_ctx"] == 16384 and client.generated[0]["timeout_s"] == 4.0
    # ... but not while a turn is generating on it
    residency.turn_started()
    completion._choice = None
    assert (await completion.complete("y = ", "\n"))["reason"] == "busy"
    residency.turn_finished()


@pytest.mark.asyncio
async def test_configured_model_disabled_and_missing_fim_models():
    completion, _, _ = service([], free_mb=20000, settings=EditorCompletionSettings(model="qwen3-coder:30b"))
    assert (await completion.status())["reason"] == "model_not_fim"
    completion, _, _ = service([], free_mb=20000, settings=EditorCompletionSettings(model=MAIN_FIM))
    status = await completion.status()
    assert status["model"] == MAIN_FIM and status["available"]
    completion, _, _ = service([], free_mb=20000, settings=EditorCompletionSettings(enabled=False))
    assert (await completion.complete("x", ""))["reason"] == "disabled"
    completion, _, _ = service([], free_mb=20000, models=[ModelInfo(name="llama3:8b", capabilities=["completion"])])
    assert (await completion.status())["reason"] == "no_fim_model"
    # A ComfyUI generation holds the GPU: paused
    completion, client, _ = service([], free_mb=20000)
    client.gpu.generation_busy = True
    assert (await completion.complete("x = ", "\n"))["reason"] == "busy"


@pytest.mark.asyncio
async def test_block_completion_at_an_empty_line():
    completion, client, _ = service([], free_mb=20000)
    client.answer = "total = 0\n    for x in xs:\n        total += x\n\n    return total"
    result = await completion.complete("def s(xs):\n    ", "\n")
    assert result["completion"] == "total = 0\n    for x in xs:\n        total += x"
    assert client.generated[0]["options"]["stop"] == ec.BLOCK_STOPS and client.generated[0]["options"]["num_predict"] == 128


@pytest.mark.asyncio
async def test_ollama_generate_payload():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"response": "x", "done": True})

    client = OllamaClient("http://127.0.0.1:11434")
    client._http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client._http_loop = asyncio.get_running_loop()
    await client.generate("m", "pre", suffix="post", options={"num_ctx": 4096, "stop": ["\n"]}, timeout_s=2)
    await client.generate("m", "pre2", suffix="")
    assert seen[0] == {"model": "m", "prompt": "pre", "stream": False, "keep_alive": "10m", "suffix": "post",
                       "options": {"num_ctx": 4096, "stop": ["\n"]}}
    assert seen[1]["options"] == {"num_ctx": 4096} and seen[1]["suffix"] == ""          # same context: no reload
    await client.aclose()


# --------------------------------------------------------------------------- #
# Endpoint
# --------------------------------------------------------------------------- #

@pytest.fixture()
def api(isolated_settings):
    from engine.main import create_app

    application = create_app()
    with TestClient(application, client=LOCAL) as client:
        client.services = application.state.services
        yield client


def test_complete_endpoint_is_owner_only_and_uses_the_fake_ollama(api):
    services = api.services
    fake = FakeOllama([])
    registry = FakeRegistry(installed())
    services.ollama, services.models = fake, registry
    services.residency = policy(fake, registry, 20000)
    services.editor_completion = None

    assert "complete" in api.get("/api/editor/capabilities").json()["features"]
    status = api.get("/api/editor/complete/status").json()
    assert status["model"] == "qwen2.5-coder:1.5b" and status["candidates"][0] == "qwen2.5-coder:1.5b"
    assert MAIN_FIM in status["candidates"] and "qwen3-coder:30b" not in status["candidates"]
    response = api.post("/api/editor/complete", json={"prefix": "x = f(", "suffix": ")\n", "language": "python"})
    assert response.status_code == 200
    assert response.json()["completion"] == "a + b" and fake.generated[0]["suffix"] == ")\n"

    remote = TestClient(api.app, client=("192.168.1.50", 40000))
    assert remote.post("/api/editor/complete", json={"prefix": "x", "suffix": ""}).status_code in (401, 403)
    assert remote.get("/api/editor/complete/status").status_code in (401, 403)

    # Ollama failing: an empty completion with the reason, never a 500 on every keystroke
    async def broken(*args, **kwargs):
        raise RuntimeError("Ollama down")
    fake.generate = broken
    failed = api.post("/api/editor/complete", json={"prefix": "y = g(", "suffix": ")\n"}).json()
    assert failed["completion"] == "" and failed["reason"] == "error" and "Ollama down" in failed["error"]


@pytest.mark.asyncio
async def test_a_request_whose_client_went_away_is_cancelled(isolated_settings):
    from engine.api.routes.files import editor as routes_editor

    completion, client, _ = service([], free_mb=20000)
    client.delay = 5
    services = SimpleNamespace(editor_completion=completion)
    checks = []

    class GoneRequest:
        async def is_disconnected(self):
            checks.append(1)
            return len(checks) > 2

    body = routes_editor.CompleteBody(prefix="x = ", suffix="\n")
    response = await asyncio.wait_for(routes_editor.complete(body, GoneRequest(), access=None, services=services), 2)
    assert response.status_code == 204 and client.cancelled


# --------------------------------------------------------------------------- #
# @ mention context cards
# --------------------------------------------------------------------------- #

def test_context_cards_are_validated_and_capped():
    cards = sanitize_user_cards(
        [{"kind": "context", "mention": "file", "label": "a.py", "text": "x" * (MAX_CONTEXT_CHARS + 50)},
         {"kind": "context", "mention": "shell", "label": "rm", "text": "nope"},           # unknown mention
         {"kind": "context", "mention": "problems", "text": "   "},                        # empty
         {"kind": "location", "lat": 45.1, "lon": 9.2}]
        + [{"kind": "context", "mention": "terminal", "text": f"out {i}"} for i in range(20)])
    contexts = [c for c in cards if c["kind"] == "context"]
    assert cards[0]["kind"] == "location" and len(contexts) == MAX_CONTEXT_CARDS
    assert contexts[0]["truncated"] and len(contexts[0]["text"]) == MAX_CONTEXT_CHARS and contexts[0]["name"] == "@file"
    assert all(c.get("id") and "path" not in c for c in contexts)
    reference = describe_attachment_reference(contexts[0])
    assert reference.startswith("[Context attached by the user with @file: a.py (truncated)]\nxxx")
    assert reference.endswith("[End of the attached context]")


def test_mentions_reach_the_model_in_two_turns(api, tmp_path):
    from tests.unit.integrations.test_vscode_extension import MODEL, final, offline, sse_events

    services = api.services
    chat = services.conversations.create_conversation(model=MODEL)["id"]
    scripted = offline(services, [final("The bug is on line 2."), final("Yes, still line 2.")], [])

    def turn(text, cards=None):
        response = api.post("/api/chat", json={"conversation_id": chat, "message": text, "model": MODEL,
                                               "effort": "fast", "language": "en", "cards": cards or []})
        assert response.status_code == 200
        events = sse_events(response.text)
        assert not [e for e in events if e["type"] == "error"], events
        return events

    turn("where is the bug in @file:calc.py?", [
        {"kind": "context", "mention": "file", "label": "calc.py", "text": "def div(a, b):\n    return a / b\n"},
        {"kind": "context", "mention": "problems", "label": "", "text": "calc.py:2 [error] ZeroDivisionError"}])
    first_user = [m for m in scripted.calls[0] if m["role"] == "user"][-1]["content"]
    assert "[Context attached by the user with @file: calc.py]\ndef div(a, b):\n    return a / b" in first_user
    assert "calc.py:2 [error] ZeroDivisionError" in first_user

    turn("are you sure?")
    second_prompt = scripted.calls[1]
    earlier_user = [m for m in second_prompt if m["role"] == "user"][0]["content"]
    assert "return a / b" in earlier_user                                  # the attached context is part of the history
    stored = services.conversations.list_messages(chat)
    assert [a["kind"] for a in stored[0]["attachments"]] == ["context", "context"]
    history = api.get(f"/api/conversations/{chat}").json()["messages"]
    assert history[-1]["content"] == "Yes, still line 2."
