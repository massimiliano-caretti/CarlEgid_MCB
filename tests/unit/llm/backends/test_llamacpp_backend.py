"""
Optional llama.cpp backend for big MoE models (engine/llm/backends/llamacpp.py).

No real llama-server is started: a fake one (a small Python HTTP server speaking the
OpenAI-compatible SSE protocol, launched as a child process exactly like the real binary)
and a fake Ollama (in-process HTTP server) are used.
"""

from __future__ import annotations

import asyncio
import json
import os
import stat
import sys
import textwrap
import threading
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from engine.core.settings import LlamaCppSettings
from engine.llm.backends import llamacpp as lb
from engine.llm.residency.gpu_coordinator import GpuCoordinator
from engine.llm.residency.memory_planner import GpuMemory
from engine.llm.backends.ollama_client import OllamaClient
from tests.support.ollama_owner_fakes import KEEP_ALIVE, Warm, as_carlegids

MB = 1024 * 1024
GB = 1024 * MB

# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------

FAKE_SERVER = textwrap.dedent(r'''
    import json, os, sys
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    HELP = """
    -m, --model FNAME
    -c, --ctx-size N
    -ngl, --gpu-layers, --n-gpu-layers N
    -cmoe, --cpu-moe   keep all Mixture of Experts weights in the CPU
    -ncmoe, --n-cpu-moe N   keep the MoE weights of the first N layers in the CPU
    -ot, --override-tensor <tensor name pattern>=<buffer type>,...
    -fa, --flash-attn [on|off|auto]   set Flash Attention use ('on', 'off', or 'auto', default: 'auto')
    -ctk, --cache-type-k TYPE
    -ctv, --cache-type-v TYPE
    --jinja
    --reasoning-format FORMAT
    -np, --parallel N
    --cache-reuse N
    --slot-save-path PATH
    --no-webui
    --host HOST
    --port PORT
    -a, --alias STRING
    """
    if "--help" in sys.argv:
        print(HELP)
        sys.exit(0)
    port = int(sys.argv[sys.argv.index("--port") + 1])
    slot_dir = sys.argv[sys.argv.index("--slot-save-path") + 1] if "--slot-save-path" in sys.argv else None
    log = os.environ.get("FAKE_LLAMA_LOG")
    if log:
        with open(log + ".args", "a") as handle:
            handle.write(json.dumps(sys.argv[1:]) + "\n")

    def sse(chunks):
        return "".join("data: " + json.dumps(c) + "\n\n" for c in chunks) + "data: [DONE]\n\n"

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path == "/health":
                self._send(200, "application/json", json.dumps({"status": "ok"}))
            else:
                self._send(404, "text/plain", "no")

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path.startswith("/slots/"):
                return self._slot(body)
            if log:
                with open(log, "a") as handle:
                    handle.write(json.dumps(body) + "\n")
            if any("FAIL" in (m.get("content") or "") for m in body["messages"]):
                return self._send(500, "text/plain", "boom")
            if log and any("CRASH" in (m.get("content") or "") for m in body["messages"]) \
                    and not os.path.exists(log + ".crashed"):
                open(log + ".crashed", "w").close()
                os._exit(1)                                      # dies with the request open, once
            if not body.get("stream"):
                message = {"role": "assistant", "content": "Plain answer", "reasoning_content": "hmm"}
                if body.get("tools"):
                    message["tool_calls"] = [{"id": "x", "type": "function",
                                              "function": {"name": "read_file", "arguments": "{\"path\": \"a.py\"}"}}]
                return self._send(200, "application/json", json.dumps({"choices": [{"message": message}]}))
            chunks = [{"choices": [{"index": 0, "delta": {"reasoning_content": "Let me think"}}]},
                      {"choices": [{"index": 0, "delta": {"content": "Hello"}}]},
                      {"choices": [{"index": 0, "delta": {"content": " world"}}]}]
            if body.get("tools"):
                chunks += [
                    {"choices": [{"index": 0, "delta": {"tool_calls": [{"index": 0, "id": "c1", "type": "function",
                                                                         "function": {"name": "read_file", "arguments": ""}}]}}]},
                    {"choices": [{"index": 0, "delta": {"tool_calls": [{"index": 0, "function": {"arguments": "{\"path\": "}}]}}]},
                    {"choices": [{"index": 0, "delta": {"tool_calls": [{"index": 0, "function": {"arguments": "\"a.py\"}"}}]}}]},
                    {"choices": [{"index": 0, "delta": {"tool_calls": [{"index": 1, "id": "c2", "type": "function",
                                                                         "function": {"name": "list_files", "arguments": "{}"}}]}}]},
                    {"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]},
                ]
            else:
                chunks.append({"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]})
            chunks.append({"choices": [], "usage": {"prompt_tokens": 123, "completion_tokens": 45, "total_tokens": 168}})
            self._send(200, "text/event-stream", sse(chunks))

        def _slot(self, body):
            """POST /slots/<id>?action=save|restore|erase as llama-server answers it (files under --slot-save-path)."""
            action = self.path.split("action=")[-1] if "action=" in self.path else ""
            filename = body.get("filename") or ""
            if log:
                with open(log, "a") as handle:
                    handle.write(json.dumps({"slot": action, "filename": filename, "port": port}) + "\n")
            if slot_dir is None or action not in ("save", "restore", "erase"):
                return self._send(400, "application/json", json.dumps({"error": "slots not supported"}))
            path = os.path.join(slot_dir, filename)
            if action == "save":
                with open(path, "wb") as handle:
                    handle.write(b"KV" * 512)
                return self._send(200, "application/json", json.dumps({"id_slot": 0, "filename": filename, "n_saved": 1745}))
            if action == "restore":
                if not os.path.isfile(path):
                    return self._send(400, "application/json", json.dumps({"error": "no such file"}))
                return self._send(200, "application/json", json.dumps({"id_slot": 0, "filename": filename, "n_restored": 1745}))
            self._send(200, "application/json", json.dumps({"id_slot": 0}))

        def _send(self, code, kind, text):
            data = text.encode()
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
''')


@pytest.fixture(autouse=True)
def no_conventional_binaries(monkeypatch, tmp_path):
    """Tests never pick up a real llama-server installed on the machine (its usual, package or managed places)."""
    monkeypatch.setattr(lb.process, "CONVENTIONAL_BINARIES", ())
    monkeypatch.setattr("engine.llm.backends.llamacpp.builds.PACKAGE_PLACES", {})
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))


@pytest.fixture()
def fake_binary(tmp_path, monkeypatch):
    script = tmp_path / "fake_llama_server.py"
    script.write_text(FAKE_SERVER, encoding="utf-8")
    binary = tmp_path / "llama-server"
    binary.write_text(f"#!/bin/sh\nexec {sys.executable} {script} \"$@\"\n", encoding="utf-8")
    binary.chmod(binary.stat().st_mode | stat.S_IEXEC)
    log = tmp_path / "requests.jsonl"
    monkeypatch.setenv("FAKE_LLAMA_LOG", str(log))
    return binary, log


class FakeOllama(BaseHTTPRequestHandler):
    """Fake Ollama: /api/chat answers 'from ollama', /api/ps and /api/generate (unload) are recorded."""
    calls: list = []

    def log_message(self, *args):
        pass

    def do_GET(self):
        FakeOllama.calls.append(("GET", self.path, None))
        self._json({"models": []} if self.path == "/api/ps" else {"version": "0"})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        FakeOllama.calls.append(("POST", self.path, body))
        if self.path == "/api/chat":
            if body.get("stream"):
                lines = [{"message": {"role": "assistant", "content": "from ollama"}, "done": False},
                         {"message": {"role": "assistant", "content": ""}, "done": True, "prompt_eval_count": 7, "eval_count": 2}]
                data = "".join(json.dumps(line) + "\n" for line in lines).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            else:
                self._json({"message": {"role": "assistant", "content": "from ollama"}})
        else:
            self._json({})

    def _json(self, payload):
        data = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture()
def fake_ollama_url():
    FakeOllama.calls = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeOllama)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def moe_show(path: str, layers: int = 4, expert_mb: int = 1000, dense_mb_per_layer: int = 50) -> dict:
    """/api/show of a synthetic MoE model: F16 tensors sized to exact MB."""
    tensors = [{"name": "token_embd.weight", "type": "F16", "shape": [MB // 2, 100]}]       # 100 MB
    for layer in range(layers):
        tensors.append({"name": f"blk.{layer}.attn_q.weight", "type": "F16", "shape": [MB // 2, dense_mb_per_layer]})
        tensors.append({"name": f"blk.{layer}.ffn_up_exps.weight", "type": "F16", "shape": [MB // 2, expert_mb // 2]})
        tensors.append({"name": f"blk.{layer}.ffn_down_exps.weight", "type": "F16", "shape": [MB // 2, expert_mb // 2]})
    return {
        "modelfile": f"# comment\nFROM {path}\nTEMPLATE x\n",
        "details": {"family": "qwen3moe"},
        "capabilities": ["completion", "tools"],
        "model_info": {"general.architecture": "qwen3moe", "qwen3moe.expert_count": 128, "qwen3moe.block_count": layers,
                       "qwen3moe.context_length": 262144, "qwen3moe.attention.head_count": 32,
                       "qwen3moe.attention.head_count_kv": 4, "qwen3moe.attention.key_length": 128,
                       "qwen3moe.attention.value_length": 128, "qwen3moe.embedding_length": 2048},
        "tensors": tensors,
    }


def dense_show(path: str) -> dict:
    return {"modelfile": f"FROM {path}\n", "capabilities": ["completion"],
            "model_info": {"general.architecture": "llama", "llama.block_count": 4, "llama.context_length": 8192},
            "tensors": [{"name": "blk.0.ffn_up.weight", "type": "Q4_K", "shape": [4096, 4096]}]}


class StubOllama:
    """The parts of OllamaClient the backend uses for detection."""

    def __init__(self, shows: dict, running: list | None = None):
        self.warm, self._keep_alive = Warm(), KEEP_ALIVE           # the running models are CarlEgid's own
        self.shows, self.running, self.unloaded = shows, as_carlegids(self.warm, running or []), []
        self.gpu = GpuCoordinator()
        self.dispatch = None

    async def show_model(self, model):
        return self.shows[model]

    async def list_running(self):
        return self.running

    async def unload_model(self, model):
        self.unloaded.append(model)
        self.running = [r for r in self.running if r.get("name") != model]


def gpu_probe(total_mb: int, free_mb: int):
    async def probe():
        return GpuMemory(total_mb, total_mb - free_mb, free_mb, True)
    return probe


def make_backend(tmp_path, ollama, binary=None, total_mb=8192, free_mb=7500, **overrides):
    settings = replace(LlamaCppSettings(), binary=str(binary) if binary else "", **overrides)
    return lb.LlamaCppBackend(settings, ollama, tmp_path / "data", default_context=4096,
                              gpu_probe=gpu_probe(total_mb, free_mb), which=lambda name: None)


@pytest.fixture()
def gguf(tmp_path):
    path = tmp_path / "blobs" / "sha256-abc"
    path.parent.mkdir()
    path.write_bytes(b"GGUF" + b"\0" * 100)
    return path


# ---------------------------------------------------------------------------
# Detection matrix
# ---------------------------------------------------------------------------

def test_detection_without_binary(tmp_path, gguf):
    backend = make_backend(tmp_path, StubOllama({"moe": moe_show(str(gguf))}))
    result = asyncio.run(backend.detect("moe"))
    assert result.status == "missing_binary"
    assert lb.DOCS_URL in result.reason


def test_detection_dense_model_not_applicable(tmp_path, gguf, fake_binary):
    backend = make_backend(tmp_path, StubOllama({"dense": dense_show(str(gguf))}), fake_binary[0])
    result = asyncio.run(backend.detect("dense"))
    assert result.status == "not_applicable" and not result.is_moe
    assert "Mixture-of-Experts" in result.reason


def test_detection_moe_that_fits_not_applicable(tmp_path, gguf, fake_binary):
    # 4 layers x 1000 MB experts + 300 MB dense: fits in a 24 GB card
    backend = make_backend(tmp_path, StubOllama({"moe": moe_show(str(gguf))}), fake_binary[0], total_mb=24576, free_mb=23000)
    result = asyncio.run(backend.detect("moe"))
    assert result.status == "not_applicable" and result.is_moe and result.cpu_moe_layers == 0
    assert "fits" in result.reason


def test_detection_moe_that_does_not_fit_is_available(tmp_path, gguf, fake_binary):
    backend = make_backend(tmp_path, StubOllama({"moe": moe_show(str(gguf))}), fake_binary[0], total_mb=4096, free_mb=3500)
    result = asyncio.run(backend.detect("moe"))
    assert result.status == "available"
    assert 0 < result.cpu_moe_layers <= 4


def test_detection_counts_vram_held_by_ollama_for_the_same_model(tmp_path, gguf, fake_binary):
    ollama = StubOllama({"moe": moe_show(str(gguf))}, running=[{"name": "moe", "size_vram": 3000 * MB}])
    backend = make_backend(tmp_path, ollama, fake_binary[0], total_mb=8192, free_mb=500)
    result = asyncio.run(backend.detect("moe"))
    assert result.available_vram_mb == 3500 and result.status == "available"


def test_detection_unreadable_gguf_not_applicable(tmp_path, fake_binary):
    backend = make_backend(tmp_path, StubOllama({"moe": moe_show("/nonexistent/blob")}), fake_binary[0], free_mb=1000)
    result = asyncio.run(backend.detect("moe"))
    assert result.status == "not_applicable" and "not readable" in result.reason


def test_detection_without_gpu_not_applicable(tmp_path, gguf, fake_binary):
    backend = make_backend(tmp_path, StubOllama({"moe": moe_show(str(gguf))}), fake_binary[0])

    async def no_gpu():
        return GpuMemory()
    backend._gpu_probe = no_gpu
    assert asyncio.run(backend.detect("moe")).status == "not_applicable"


def test_find_binary_never_guesses_when_absent(tmp_path, monkeypatch):
    monkeypatch.setattr(lb.process, "CONVENTIONAL_BINARIES", ())
    assert lb.find_binary("", which=lambda name: None) is None
    assert lb.find_binary(str(tmp_path / "missing"), which=lambda name: None) is None


# ---------------------------------------------------------------------------
# Profile and arguments
# ---------------------------------------------------------------------------

def test_profile_from_show_splits_expert_and_dense_bytes(gguf):
    profile = lb.profile_from_show("moe", moe_show(str(gguf)), 4400 * MB)
    assert profile.is_moe and profile.block_count == 4 and profile.gguf_path == str(gguf)
    assert profile.expert_bytes == [1000 * MB] * 4
    assert profile.dense_bytes == 100 * MB + 4 * 50 * MB


def test_tensor_bytes_quantized_types():
    assert lb.tensor_bytes("Q4_K", [2048, 512], 1) == 2048 * 512 // 256 * 144
    assert lb.tensor_bytes("Q8_0", [64], 1) == 2 * 34
    assert lb.tensor_bytes("UNKNOWN", [10], 0.5) == 5


def test_plan_cpu_moe_is_adaptive(gguf):
    profile = lb.profile_from_show("moe", moe_show(str(gguf)), 4400 * MB)
    kv = lb.kv_cache_bytes(profile, 4096, "q8_0") // MB
    work = lb.compute_buffer_bytes(4096) // MB
    base = 1024 + 300 + kv + work + 2                      # reserve + dense + KV + buffers
    assert lb.plan_cpu_moe(profile, base + 4000, 4096, "q8_0", 1024) == 0       # everything fits
    assert lb.plan_cpu_moe(profile, base + 2500, 4096, "q8_0", 1024) == 2       # 2 layers of experts on the GPU
    assert lb.plan_cpu_moe(profile, base + 10, 4096, "q8_0", 1024) == 4         # only attention on the GPU
    assert lb.plan_cpu_moe(profile, 1000, 4096, "q8_0", 1024) is None           # not even attention fits
    # More VRAM never means more experts in RAM
    plans = [lb.plan_cpu_moe(profile, base + extra, 4096, "q8_0", 1024) for extra in range(0, 5000, 250)]
    assert plans == sorted(plans, reverse=True)
    # A larger context needs more VRAM for the KV cache
    assert lb.kv_cache_bytes(profile, 32768, "q8_0") > lb.kv_cache_bytes(profile, 4096, "q8_0")
    assert lb.kv_cache_bytes(profile, 4096, "q8_0") < lb.kv_cache_bytes(profile, 4096, "f16")


def test_build_server_args_new_build():
    profile = lb.ModelProfile(name="qwen3-coder:30b", gguf_path="/blobs/x", block_count=48, expert_count=128)
    features = lb.parse_help(FAKE_SERVER)
    assert features.flash_attn_takes_value
    args = lb.build_server_args("llama-server", profile, host="127.0.0.1", port=9000, context=16384, cpu_moe_layers=30,
                                features=features, slot_dir="/tmp/slots")
    joined = " ".join(args)
    assert "-m /blobs/x" in joined and "-c 16384" in joined and "-ngl 999" in joined
    assert "--n-cpu-moe 30" in joined and "--flash-attn on" in joined and "--jinja" in joined
    assert "--cache-type-k q8_0" in joined and "--cache-type-v q8_0" in joined
    assert "--parallel 1" in joined and "--cache-reuse 256" in joined and "--slot-save-path /tmp/slots" in joined
    all_layers = lb.build_server_args("llama-server", profile, host="h", port=1, context=1, cpu_moe_layers=48, features=features)
    assert "--cpu-moe" in all_layers and "--n-cpu-moe" not in all_layers


def test_build_server_args_old_build_uses_override_tensor():
    profile = lb.ModelProfile(name="m", gguf_path="/x", block_count=8, expert_count=8)
    features = lb.parse_help("-fa, --flash-attn  enable Flash Attention\n-ot, --override-tensor P=B\n--cache-type-k T\n")
    assert not features.flash_attn_takes_value
    args = lb.build_server_args("bin", profile, host="h", port=1, context=2048, cpu_moe_layers=3, features=features)
    assert args[args.index("--override-tensor") + 1] == r"blk\.(0|1|2)\.ffn_.*_exps\.=CPU"
    assert "--flash-attn" in args and "on" not in args
    assert "--cache-type-v" not in args                       # not advertised by this build
    assert "--jinja" not in args


# ---------------------------------------------------------------------------
# Message / option mapping
# ---------------------------------------------------------------------------

def test_openai_payload_maps_messages_and_options():
    messages = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "", "tool_calls": [
            {"function": {"name": "read_file", "arguments": {"path": "a"}}},
            {"function": {"name": "list_files", "arguments": {}}}]},
        {"role": "tool", "content": "A", "tool_name": "read_file"},
        {"role": "tool", "content": "B", "tool_name": "list_files"},
    ]
    payload = lb.openai_payload("m", messages, [{"type": "function"}], False,
                                {"temperature": 0.5, "top_p": 0.8, "top_k": 20, "repeat_penalty": 1.05,
                                 "num_predict": 400, "num_ctx": 16384, "num_gpu": 10}, stream=True)
    converted = payload["messages"]
    calls = converted[2]["tool_calls"]
    assert calls[0]["function"] == {"name": "read_file", "arguments": json.dumps({"path": "a"})}
    assert [converted[3]["tool_call_id"], converted[4]["tool_call_id"]] == [calls[0]["id"], calls[1]["id"]]
    assert converted[3]["name"] == "read_file"
    assert payload["temperature"] == 0.5 and payload["top_p"] == 0.8 and payload["top_k"] == 20
    assert payload["repeat_penalty"] == 1.05 and payload["max_tokens"] == 400
    assert "num_ctx" not in payload and "num_gpu" not in payload
    assert payload["chat_template_kwargs"] == {"enable_thinking": False}
    assert payload["stream_options"] == {"include_usage": True} and payload["cache_prompt"] is True


def test_handles_skips_images_and_models_not_opted_in(tmp_path):
    backend = make_backend(tmp_path, StubOllama({}), models=["moe"])
    assert backend.handles("moe", [{"role": "user", "content": "x"}])
    assert not backend.handles("moe", [{"role": "user", "content": "x", "images": ["abc"]}])
    assert not backend.handles("other", [])


# ---------------------------------------------------------------------------
# Fake llama-server end to end
# ---------------------------------------------------------------------------

def run_with_fake_server(tmp_path, gguf, fake_binary, ollama_url, scenario, **overrides):
    async def main():
        client = OllamaClient(ollama_url)
        stub = StubOllama({"moe": moe_show(str(gguf))})
        client.show_model = stub.show_model                    # synthetic MoE model
        backend = make_backend(tmp_path, client, fake_binary[0], total_mb=4096, free_mb=3500, **overrides)
        await backend.set_enabled("moe", True)
        try:
            return await scenario(client, backend)
        finally:
            await backend.shutdown()
    return asyncio.run(main())


async def collect(stream):
    return [chunk async for chunk in stream]


def test_stream_with_tool_calls_and_usage(tmp_path, gguf, fake_binary, fake_ollama_url):
    async def scenario(client, backend):
        tools = [{"type": "function", "function": {"name": "read_file", "parameters": {}}}]
        chunks = await collect(client.chat_stream("moe", [{"role": "user", "content": "hi"}], tools=tools, think=True,
                                                  options={"num_ctx": 4096, "temperature": 0.3}))
        return chunks, backend

    chunks, backend = run_with_fake_server(tmp_path, gguf, fake_binary, fake_ollama_url, scenario)
    text = "".join((c["message"].get("content") or "") for c in chunks)
    thinking = "".join((c["message"].get("thinking") or "") for c in chunks)
    final = chunks[-1]
    assert text == "Hello world" and thinking == "Let me think"
    assert final["done"] and final["prompt_eval_count"] == 123 and final["eval_count"] == 45
    assert final["message"]["tool_calls"] == [
        {"function": {"name": "read_file", "arguments": {"path": "a.py"}}},
        {"function": {"name": "list_files", "arguments": {}}}]
    request = json.loads(fake_binary[1].read_text().splitlines()[-1])
    assert request["temperature"] == 0.3 and request["chat_template_kwargs"] == {"enable_thinking": True}
    args = json.loads(Path(str(fake_binary[1]) + ".args").read_text().splitlines()[-1])
    assert "--n-cpu-moe" in args or "--cpu-moe" in args
    assert not any(call[1] == "/api/chat" for call in FakeOllama.calls)      # Ollama not used for the chat


def test_non_streaming_chat(tmp_path, gguf, fake_binary, fake_ollama_url):
    async def scenario(client, backend):
        return await client.chat("moe", [{"role": "user", "content": "hi"}], tools=[{"type": "function"}])

    message = run_with_fake_server(tmp_path, gguf, fake_binary, fake_ollama_url, scenario)
    assert message["content"] == "Plain answer" and message["thinking"] == "hmm"
    assert message["tool_calls"] == [{"function": {"name": "read_file", "arguments": {"path": "a.py"}}}]


def test_server_error_falls_back_to_ollama(tmp_path, gguf, fake_binary, fake_ollama_url):
    async def scenario(client, backend):
        chunks = await collect(client.chat_stream("moe", [{"role": "user", "content": "FAIL please"}]))
        reply = await client.chat("moe", [{"role": "user", "content": "FAIL again"}])
        return chunks, reply, backend.last_fallback

    chunks, reply, fallback = run_with_fake_server(tmp_path, gguf, fake_binary, fake_ollama_url, scenario)
    assert chunks[0]["message"]["content"] == "from ollama" and chunks[-1]["eval_count"] == 2
    assert reply["content"] == "from ollama"
    assert "500" in fallback["moe"]


def test_a_server_dying_before_its_first_chunk_is_started_again_and_answers_once(tmp_path, gguf, fake_binary,
                                                                                  fake_ollama_url):
    async def scenario(client, backend):
        return await collect(client.chat_stream("moe", [{"role": "user", "content": "CRASH once"}]))

    chunks = run_with_fake_server(tmp_path, gguf, fake_binary, fake_ollama_url, scenario)
    assert "".join((c["message"].get("content") or "") for c in chunks) == "Hello world"   # one answer, its own
    assert len(Path(str(fake_binary[1]) + ".args").read_text().splitlines()) == 2           # a second server
    assert not any(call[1] == "/api/chat" for call in FakeOllama.calls)


def test_missing_binary_falls_back_to_ollama(tmp_path, gguf, fake_ollama_url, monkeypatch):
    monkeypatch.setattr(lb.process, "CONVENTIONAL_BINARIES", ())

    async def main():
        client = OllamaClient(fake_ollama_url)
        backend = make_backend(tmp_path, client)
        await backend.set_enabled("moe", True)
        return await collect(client.chat_stream("moe", [{"role": "user", "content": "hi"}]))

    chunks = asyncio.run(main())
    assert chunks[0]["message"]["content"] == "from ollama"


def test_model_that_fits_falls_back_to_ollama(tmp_path, gguf, fake_binary, fake_ollama_url):
    async def main():
        client = OllamaClient(fake_ollama_url)
        client.show_model = StubOllama({"moe": moe_show(str(gguf))}).show_model
        backend = make_backend(tmp_path, client, fake_binary[0], total_mb=24576, free_mb=23000)
        await backend.set_enabled("moe", True)
        chunks = await collect(client.chat_stream("moe", [{"role": "user", "content": "hi"}]))
        return chunks, backend._server

    chunks, server = asyncio.run(main())
    assert chunks[0]["message"]["content"] == "from ollama" and server is None


def test_crash_restart_and_gpu_release(tmp_path, gguf, fake_binary, fake_ollama_url):
    async def scenario(client, backend):
        messages = [{"role": "user", "content": "hi"}]
        await collect(client.chat_stream("moe", messages))
        first = backend._server
        assert client.gpu._release_hooks == [backend.release_gpu]
        first._process.kill()                                   # crash
        first._process.wait()
        await collect(client.chat_stream("moe", messages))      # restarted transparently
        second = backend._server
        assert second is not first and second.alive
        async with client.gpu.exclusive():                      # a ComfyUI generation takes the GPU
            assert backend._server is None and not second.alive
        assert client.gpu._release_hooks == []
        chunks = await collect(client.chat_stream("moe", messages))   # started again afterwards
        return chunks, backend

    chunks, backend = run_with_fake_server(tmp_path, gguf, fake_binary, fake_ollama_url, scenario)
    assert chunks[-1]["done"] and backend._server is None              # shutdown stopped it
    assert not any(call[1] == "/api/chat" for call in FakeOllama.calls)


def test_larger_context_restarts_the_server(tmp_path, gguf, fake_binary, fake_ollama_url):
    async def scenario(client, backend):
        await collect(client.chat_stream("moe", [{"role": "user", "content": "hi"}], options={"num_ctx": 2048}))
        small = backend._server.context
        await collect(client.chat_stream("moe", [{"role": "user", "content": "hi"}], options={"num_ctx": 8192}))
        return small, backend._server.context

    # The planner's context decides here (llamacpp.context_for_speed off: the behaviour before it; see
    # tests/unit/llm/backends/test_perf_llamacpp_speed_context.py for the context that follows the request)
    small, large = run_with_fake_server(tmp_path, gguf, fake_binary, fake_ollama_url, scenario, context_for_speed=False)
    assert small == 4096 and large == 8192                  # default context first, raised only when needed


def test_start_unloads_the_ollama_copy_of_the_model(tmp_path, gguf, fake_binary):
    async def main():
        ollama = StubOllama({"moe": moe_show(str(gguf))},
                            running=[{"name": "moe", "size_vram": 2000 * MB}, {"name": "small", "size_vram": 500 * MB}])
        backend = make_backend(tmp_path, ollama, fake_binary[0], total_mb=4096, free_mb=3500)
        try:
            await backend._ensure_server("moe", 0)
            return ollama.unloaded, backend._server.cpu_moe_layers
        finally:
            await backend.shutdown()

    unloaded, layers = asyncio.run(main())
    assert unloaded == ["moe"] and layers > 0            # only the same model, never the others


def test_opt_in_is_persisted_and_toggles_dispatch(tmp_path):
    ollama = StubOllama({})
    backend = make_backend(tmp_path, ollama)
    asyncio.run(backend.set_enabled("moe", True))
    assert ollama.dispatch is backend
    again = make_backend(tmp_path, StubOllama({}))
    assert again.enabled_models == {"moe"}
    asyncio.run(backend.set_enabled("moe", False))
    assert ollama.dispatch is None


# ---------------------------------------------------------------------------
# Disabled by default: nothing changes
# ---------------------------------------------------------------------------

def test_disabled_by_default_no_code_path_change(services):
    assert services.settings.llamacpp.models == []
    assert services.llamacpp is not None and services.llamacpp.enabled_models == set()
    assert services.ollama.dispatch is None
    assert services.ollama.gpu._release_hooks == []


def test_ollama_path_unchanged_without_dispatch(fake_ollama_url):
    async def main():
        client = OllamaClient(fake_ollama_url)
        assert client.dispatch is None
        chunks = await collect(client.chat_stream("any", [{"role": "user", "content": "hi"}]))
        reply = await client.chat("any", [{"role": "user", "content": "hi"}])
        return chunks, reply

    chunks, reply = asyncio.run(main())
    assert chunks[0]["message"]["content"] == "from ollama" and reply["content"] == "from ollama"


def test_gpu_coordinator_without_hooks_unchanged():
    async def main():
        gpu = GpuCoordinator()
        order = []

        async def hook():
            order.append("released")
        async with gpu.exclusive():
            order.append("generation")
        gpu.add_release_hook(hook)
        async with gpu.exclusive():
            order.append("generation")
        return order

    assert asyncio.run(main()) == ["generation", "released", "generation"]


def test_status_route_owner_only(isolated_settings):
    from fastapi.testclient import TestClient
    from engine.main import create_app
    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as client:     # the owner, from this computer
        services = app.state.services

        async def models():
            return []
        services.models.list_models = models
        response = client.get("/api/llamacpp")
        assert response.status_code == 200
        assert response.json()["docs_url"] == lb.DOCS_URL and response.json()["models"] == []
        assert client.put("/api/llamacpp/models", json={"model": "nope", "enabled": True}).status_code == 404
    with TestClient(create_app()) as remote:                          # not the owner
        assert remote.get("/api/llamacpp").status_code in (401, 403)


def test_hybrid_model_kv_counts_only_its_attention_layers(gguf):
    """Qwen3.5/3.6-style hybrids cache one layer in four: counting every layer made attention 'not fit' on 8 GB."""
    shown = moe_show(str(gguf), layers=8)
    full = lb.profile_from_show("moe", shown, 8800 * MB)
    info = dict(shown["model_info"], **{"qwen3moe.full_attention_interval": 4})
    hybrid = lb.profile_from_show("moe", dict(shown, model_info=info), 8800 * MB)
    assert lb.kv_cache_bytes(hybrid, 131072, "q8_0") * 4 == lb.kv_cache_bytes(full, 131072, "q8_0")
    # Per-layer KV heads (0 = recurrent layer) are read the same way
    info = dict(shown["model_info"], **{"qwen3moe.attention.head_count_kv": [0, 0, 0, 4, 0, 0, 0, 4]})
    per_layer = lb.profile_from_show("moe", dict(shown, model_info=info), 8800 * MB)
    assert lb.kv_cache_bytes(per_layer, 131072, "q8_0") == lb.kv_cache_bytes(hybrid, 131072, "q8_0")
    # An unreadable layout keeps the old safe-side count (every layer)
    bare = lb.ModelProfile("x", block_count=8, kv_heads=4, key_length=128, value_length=128)
    assert lb.kv_cache_bytes(bare, 4096, "f16") == 8 * 4 * 256 * 4096 * 2


def test_start_frees_other_ollama_models_only_when_attention_does_not_fit(tmp_path, gguf, fake_binary):
    async def main():
        ollama = StubOllama({"moe": moe_show(str(gguf))}, running=[{"name": "small", "size_vram": 3000 * MB}])
        backend = make_backend(tmp_path, ollama, fake_binary[0], total_mb=4096, free_mb=1000)
        frees = iter([1000, 4000])                          # before and after the small model is unloaded

        async def probe():
            free = next(frees, 4000)
            return GpuMemory(4096, 4096 - free, free, True)
        backend._gpu_probe = probe
        try:
            await backend._ensure_server("moe", 0)
            return ollama.unloaded, backend._server.cpu_moe_layers
        finally:
            await backend.shutdown()

    unloaded, layers = asyncio.run(main())
    assert unloaded == ["small"] and layers > 0


def test_model_this_server_cannot_read_is_not_retried(tmp_path, gguf):
    """An Ollama-converted GGUF llama.cpp rejects (e.g. rope.dimension_sections): back to Ollama for good, no retries."""
    binary = tmp_path / "llama-server"
    binary.write_text("#!/bin/sh\ncase \"$*\" in *--help*) echo '--n-cpu-moe N'; exit 0;; esac\n"
                      "echo 'E llama_model_load: error loading model: error loading model hyperparameters: key "
                      "qwen35moe.rope.dimension_sections has wrong array length; expected 4, got 3'\nexit 1\n",
                      encoding="utf-8")
    binary.chmod(binary.stat().st_mode | stat.S_IEXEC)

    async def main():
        ollama = StubOllama({"moe": moe_show(str(gguf))})
        backend = make_backend(tmp_path, ollama, binary, total_mb=4096, free_mb=3500)
        await backend.set_enabled("moe", True)
        assert backend.handles("moe")
        with pytest.raises(lb.ModelIncompatible, match="dimension_sections"):
            await backend._ensure_server("moe", 0)
        return backend.handles("moe")

    assert asyncio.run(main()) is False


def test_flash_attention_auto_with_a_16_bit_cache():
    """P2-7: "auto" where the device decides; a quantized V cache keeps "on" (it needs flash attention)."""
    profile = lb.ModelProfile(name="m", gguf_path="/blobs/x", block_count=8, expert_count=0)
    features = lb.parse_help(FAKE_SERVER)
    f16 = " ".join(lb.build_server_args("bin", profile, host="h", port=1, context=1, cpu_moe_layers=0, features=features,
                                        cache_type="f16"))
    assert "--flash-attn auto" in f16 and "--cache-type-v" not in f16


def test_parallel_slots_get_the_whole_context_each():
    """P3-13: with N slots llama-server splits -c among them; the context asked is per request, so -c is N times it."""
    profile = lb.ModelProfile(name="m", gguf_path="/blobs/x", block_count=8, expert_count=0)
    features = lb.parse_help(FAKE_SERVER)
    one = lb.build_server_args("bin", profile, host="h", port=1, context=8192, cpu_moe_layers=0, features=features)
    two = lb.build_server_args("bin", profile, host="h", port=1, context=8192, cpu_moe_layers=0, features=features,
                               parallel=2)
    assert one[one.index("-c") + 1] == "8192" and two[two.index("-c") + 1] == "16384"
    assert two[two.index("--parallel") + 1] == "2"


def test_2026_10_29_a_model_that_fits_never_unloads_ollama_s_copy_and_is_not_retried(tmp_path, gguf, fake_binary):
    async def main():
        ollama = StubOllama({"moe": moe_show(str(gguf))}, running=[{"name": "moe", "size_vram": 4500 * MB}])
        backend = make_backend(tmp_path, ollama, fake_binary[0], total_mb=24576, free_mb=23000)
        for _ in range(3):
            with pytest.raises(lb.BackendUnavailable):
                await backend._ensure_server("moe", 0)
        return ollama.unloaded, backend.handles("moe")

    unloaded, handled = asyncio.run(main())
    assert unloaded == [] and not handled          # Ollama keeps its copy; the verdict holds for the crash window


def test_an_opted_in_dense_model_is_served_and_falls_back_without_a_gpu(tmp_path, gguf, fake_binary, fake_ollama_url):
    """A dense Ollama model the owner opted in runs on llama-server from Ollama's GGUF, planned as a local model is
    (measured faster than Ollama, docs/research/2026-11-30-serving-speed-measured.md); with no GPU it goes back to
    Ollama, never to the CPU. Before, the opt-in of a dense model did nothing."""
    async def main(available: bool):
        client = OllamaClient(fake_ollama_url)
        client.show_model = StubOllama({"dense": dense_show(str(gguf))}).show_model
        backend = make_backend(tmp_path / str(available), client, fake_binary[0], total_mb=4096, free_mb=3500)
        if not available:
            async def no_gpu():
                return GpuMemory(0, 0, 0, False)
            backend._gpu_probe = no_gpu
        await backend.set_enabled("dense", True)
        try:
            chunks = await collect(client.chat_stream("dense", [{"role": "user", "content": "hi"}]))
            return "".join((c["message"].get("content") or "") for c in chunks), backend.last_fallback
        finally:
            await backend.shutdown()

    FakeOllama.calls.clear()
    text, fallback = asyncio.run(main(True))
    assert text == "Hello world" and "dense" not in fallback
    assert not any(call[1] == "/api/chat" for call in FakeOllama.calls)
    args = Path(str(fake_binary[1]) + ".args").read_text().splitlines()[-1]
    assert str(gguf) in args and "-ngl" in args
    text, fallback = asyncio.run(main(False))
    assert text == "from ollama" and "no GPU" in fallback["dense"]


def test_an_empty_request_only_starts_the_server(tmp_path, gguf, fake_binary, fake_ollama_url):
    """The warm-up's empty request (engine/app/warm_up.py) starts llama-server at its context and sends it nothing:
    found live, Qwen3.5's template refused the empty conversation and the fallback loaded a second copy on Ollama."""
    async def scenario(client, backend):
        chunks = await collect(client.chat_stream("moe", [], options={"num_ctx": 4096}))
        message = await client.chat("moe", [], options={"num_ctx": 4096})
        return chunks, message, backend.last_fallback, backend._server is not None

    FakeOllama.calls.clear()
    chunks, message, fallback, started = run_with_fake_server(tmp_path, gguf, fake_binary, fake_ollama_url, scenario)
    assert started and chunks[-1]["done"] and chunks[-1]["done_reason"] == "load" and message["content"] == ""
    assert "moe" not in fallback and not any(call[1] == "/api/chat" for call in FakeOllama.calls)
    sent = [json.loads(line) for line in Path(fake_binary[1]).read_text().splitlines()] \
        if Path(fake_binary[1]).exists() else []
    assert not [body for body in sent if "messages" in body]                # no chat reached llama-server
