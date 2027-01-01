"""
Local GGUF models served without Ollama (llamacpp.local_models: engine/llm/backends/llamacpp/local_models.py,
local_serving.py, gguf_header.py). A fake llama-server (a child process, like the real binary) records its arguments
and requests; no real model, no GPU.
"""

from __future__ import annotations

import asyncio
import json
import stat
import struct
import sys
import textwrap
from dataclasses import replace

import pytest

from engine.core.settings import LlamaCppSettings
from engine.core.settings.integration_sections import config_problems
from engine.llm.backends import llamacpp as lb
from engine.llm.backends.llamacpp.local_models import (lora_selection, local_aliases, local_args, draft_args,
                                                       parse_local_models)
from engine.llm.backends.llamacpp.gguf_header import as_show
from engine.llm.backends.llamacpp.profile import plan_gpu_layers, profile_from_show
from engine.llm.residency.gpu_coordinator import GpuCoordinator
from engine.llm.residency.memory_planner import GpuMemory
from tests.support.ollama_owner_fakes import KEEP_ALIVE, Warm, as_carlegids

MB = 1024 * 1024

# --------------------------------------------------------------------------- #
# Fakes: a tiny GGUF, a llama-server, Ollama
# --------------------------------------------------------------------------- #

def _string(text: str) -> bytes:
    data = text.encode()
    return struct.pack("<Q", len(data)) + data


def write_gguf(path, layers: int = 8, interval: int = 4, extra_kv: tuple = ()) -> None:
    """A GGUF header (v3) of a dense hybrid model: metadata and one Q8_0 tensor per layer (no weights); extra_kv:
    more (key, type, packed value) entries."""
    kv = [("general.architecture", 8, _string("qwen35")), ("qwen35.block_count", 4, struct.pack("<I", layers)),
          ("qwen35.context_length", 4, struct.pack("<I", 262144)),
          ("qwen35.attention.head_count", 4, struct.pack("<I", 24)),
          ("qwen35.attention.head_count_kv", 4, struct.pack("<I", 4)),
          ("qwen35.attention.key_length", 4, struct.pack("<I", 256)),
          ("qwen35.attention.value_length", 4, struct.pack("<I", 256)),
          ("qwen35.embedding_length", 4, struct.pack("<I", 5120)),
          ("qwen35.full_attention_interval", 4, struct.pack("<I", interval)),
          *extra_kv, ("tokenizer.chat_template", 8, _string("{% if tools %}<tool_call>{% endif %}"))]
    tensors = [(f"blk.{i}.ffn_up.weight", [5120, 17408]) for i in range(layers)] + [("output.weight", [5120, 1000])]
    out = b"GGUF" + struct.pack("<IQQ", 3, len(tensors), len(kv))
    for key, kind, value in kv:
        out += _string(key) + struct.pack("<I", kind) + value
    for name, shape in tensors:
        out += _string(name) + struct.pack("<I", len(shape)) + b"".join(struct.pack("<Q", d) for d in shape)
        out += struct.pack("<IQ", 8, 0)                                   # Q8_0, offset
    path.write_bytes(out)


FAKE_SERVER = textwrap.dedent(r'''
    import json, os, sys
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    HELP = """
    -m, --model FNAME
    -ngl, --gpu-layers, --n-gpu-layers N
    --lora FNAME                            path to LoRA adapter
    --lora-init-without-apply               load LoRA adapters without applying them
    --spec-draft-model, -md, --model-draft FNAME
    --spec-type none,draft-simple,draft-mtp,draft-dflash,ngram-simple,ngram-mod
                                            comma-separated list of types
    --spec-draft-n-max N
    --chat-template-kwargs STRING
    --jinja
    --reasoning-format FORMAT
    --host HOST
    --port PORT
    -a, --alias STRING
    """
    FIT_HELP = """
    -fit,  --fit [on|off]                   whether to adjust unset arguments to fit in device memory
    -fitt, --fit-target MiB0,MiB1,MiB2,...  target margin per device for --fit
    -lv,   --verbosity, --log-verbosity N   Set the verbosity threshold.
    """
    if "--help" in sys.argv:
        HELP += FIT_HELP if os.environ.get("FAKE_FIT") else ""
        print(HELP); sys.exit(0)
    port, log = int(sys.argv[sys.argv.index("--port") + 1]), os.environ["FAKE_LLAMA_LOG"]
    with open(log + ".args", "a") as handle:
        handle.write(json.dumps(sys.argv[1:]) + "\n")
    refuse = bool(os.environ.get("FAKE_REFUSE_LORA"))
    # GPU memory: llama.cpp's --fit picks FAKE_FIT_LAYERS; more layers than FAKE_OOM_*_ABOVE run out of memory
    if "--fit" in sys.argv:
        layers = int(os.environ.get("FAKE_FIT_LAYERS", "9"))
    else:
        layers = int(sys.argv[sys.argv.index("-ngl") + 1]) if "-ngl" in sys.argv else 999
    print(f"load_tensors: offloaded {layers}/9 layers to GPU", flush=True)
    if layers > int(os.environ.get("FAKE_OOM_START_ABOVE", "999")):
        print("ggml_backend_cuda_buffer_type_alloc_buffer: allocating 300.00 MiB on device 0: cudaMalloc failed: "
              "out of memory", flush=True)
        print("llama_model_load: error loading model: unable to allocate CUDA0 buffer", flush=True)
        sys.exit(1)
    oom_request = layers > int(os.environ.get("FAKE_OOM_REQUEST_ABOVE", "999"))

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_GET(self):
            self._send(200, {"status": "ok"})
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            with open(log, "a") as handle:
                handle.write(json.dumps({"path": self.path, "body": body}) + "\n")
            if self.path == "/lora-adapters":
                return self._send(200, {"success": True})
            if oom_request:                       # the first prompt's CUDA pool: the process aborts
                print("CUDA error: out of memory", flush=True)
                os._exit(1)
            if refuse and "lora" in body:
                return self._send(400, {"error": "Error: 'lora' must be an array of objects"})
            self._send(200, {"choices": [{"message": {"role": "assistant", "content": "ok"}}]})
        def _send(self, code, payload):
            data = json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
''')


@pytest.fixture()
def files(tmp_path, monkeypatch):
    script, binary, log = tmp_path / "fake.py", tmp_path / "llama-server", tmp_path / "requests.jsonl"
    script.write_text(FAKE_SERVER, encoding="utf-8")
    binary.write_text(f"#!/bin/sh\nexec {sys.executable} {script} \"$@\"\n", encoding="utf-8")
    binary.chmod(binary.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("FAKE_LLAMA_LOG", str(log))
    monkeypatch.setattr(lb.process, "CONVENTIONAL_BINARIES", ())
    gguf, draft = tmp_path / "model.gguf", tmp_path / "mtp.gguf"
    write_gguf(gguf)
    draft.write_bytes(b"GGUF" + b"\0" * 64)
    for key in ("super", "pi"):
        (tmp_path / f"{key}.gguf").write_bytes(b"GGUF")
    return binary, log, gguf, draft


def entry(tmp_path, **extra) -> dict:
    return {"gguf": str(tmp_path / "model.gguf"), "default_adapter": "super",
            "adapters": {"super": str(tmp_path / "super.gguf"), "pi": str(tmp_path / "pi.gguf")},
            "draft": {"type": "draft-mtp", "path": str(tmp_path / "mtp.gguf")}, **extra}


class StubOllama:
    def __init__(self):
        self.gpu, self.dispatch, self.contexts = GpuCoordinator(), None, {}
        self.warm, self._keep_alive = Warm(), KEEP_ALIVE           # CarlEgid's own requests (ollama_owners.py)

    async def show_model(self, model):
        raise RuntimeError(f"Ollama does not have {model}")

    async def list_running(self):
        return []

    def note_model_context(self, name, tokens):
        self.contexts[name] = tokens


def make_backend(tmp_path, binary, local: dict, free_mb: int = 7000):
    async def probe():
        return GpuMemory(8192, 8192 - free_mb, free_mb, True)
    settings = replace(LlamaCppSettings(), binary=str(binary), local_models=local)
    return lb.LlamaCppBackend(settings, StubOllama(), tmp_path / "data", default_context=4096, gpu_probe=probe,
                              which=lambda name: None)


def requests(log) -> list[dict]:
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


# --------------------------------------------------------------------------- #
# Settings, aliases, header
# --------------------------------------------------------------------------- #

def test_settings_parsing_expands_paths_and_names_every_alias(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    models = parse_local_models({"m:1b": {"gguf": "~/m.gguf", "adapters": {"a": "~/a.gguf", "b": "~/b.gguf"},
                                          "default_adapter": "a", "n_gpu_layers": "auto", "thinking": False},
                                 "broken": {"adapters": {}}})
    model = models["m:1b"]
    assert list(models) == ["m:1b"] and model.gguf == str(tmp_path / "m.gguf")
    assert model.n_gpu_layers is None and model.thinking is False and model.adapter_ids() == {"a": 0, "b": 1}
    aliases = local_aliases(models)
    assert {name: alias.adapter for name, alias in aliases.items()} == {
        "m:1b": "a", "m:1b-a": "a", "m:1b-b": "b", "m:1b-base": ""}
    assert lora_selection(aliases["m:1b-b"]) == [{"id": 0, "scale": 0.0}, {"id": 1, "scale": 1.0}]
    assert lora_selection(aliases["m:1b-base"]) == [{"id": 0, "scale": 0.0}, {"id": 1, "scale": 0.0}]


def test_settings_typos_are_reported():
    settings = replace(LlamaCppSettings(), local_models={"m": {"gguf": "x", "adapter": {}}})
    problems = config_problems(type("S", (), {"llamacpp": settings})())
    assert any("llamacpp.local_models.m.adapter" in p and "adapters" in p for p in problems)


def test_header_profiles_a_dense_hybrid_model(tmp_path):
    write_gguf(tmp_path / "m.gguf")
    shown = as_show(str(tmp_path / "m.gguf"))
    assert shown["capabilities"] == ["completion", "tools", "thinking"]
    profile = profile_from_show("m", shown, (tmp_path / "m.gguf").stat().st_size)
    assert not profile.is_moe and profile.block_count == 8 and len(profile.layer_bytes) == 8
    assert profile.kv is not None and profile.output_bytes > 0


def test_dense_plan_fits_the_layers_the_vram_holds(tmp_path):
    write_gguf(tmp_path / "m.gguf")
    profile = profile_from_show("m", as_show(str(tmp_path / "m.gguf")), 0)
    layer_mb = profile.layer_bytes[0] / MB                                # ~92 MB per layer
    assert plan_gpu_layers(profile, 100_000, 4096, "q8_0", 1024) == 9      # all 8 + the output head
    assert plan_gpu_layers(profile, int(1024 + 300 + 3.5 * layer_mb), 4096, "q8_0", 1024) == 3
    assert plan_gpu_layers(profile, int(1024 + 300 + 3.5 * layer_mb), 4096, "q8_0", 1024, int(layer_mb * MB)) == 2
    assert plan_gpu_layers(profile, 1000, 4096, "q8_0", 1024) == 0         # CPU only


def test_server_args_of_a_local_model(tmp_path, files):
    binary, _, _, _ = files
    help_text = (tmp_path / "fake.py").read_text()
    features = lb.parse_help(help_text)
    assert "draft-mtp" in features.spec_types and "draft-dflash" in features.spec_types
    model = parse_local_models({"m": entry(tmp_path, thinking=False)})["m"]
    args = local_args(model, features)
    assert args[:2] == ["--lora", f"{tmp_path / 'super.gguf'},{tmp_path / 'pi.gguf'}"]
    assert "--lora-init-without-apply" in args
    assert args[-2:] == ["--chat-template-kwargs", '{"enable_thinking": false}']
    assert draft_args(model, features) == ["--spec-type", "draft-mtp", "--model-draft", str(tmp_path / "mtp.gguf")]
    assert local_args(replace(model, thinking=True), features)[-1] == "--lora-init-without-apply"


# --------------------------------------------------------------------------- #
# Routing, one server for every alias, adapter per request
# --------------------------------------------------------------------------- #

def test_aliases_route_to_one_server_with_the_adapter_per_request(tmp_path, files):
    binary, log, _, _ = files
    backend = make_backend(tmp_path, binary, {"m:27b": entry(tmp_path)})
    assert backend.handles("m:27b-pi") and backend.handles("m:27b-base") and not backend.handles("other:7b")
    backend._update_dispatch()                                             # (attach_llamacpp_backend does it)
    assert backend._ollama.dispatch is backend

    async def scenario():
        await backend.load_local_headers()
        names = [info.name for info in backend.local_model_infos()]
        answers = [await backend.chat(name, [{"role": "user", "content": "hi"}]) for name in
                   ("m:27b", "m:27b-pi", "m:27b-base")]
        await backend.shutdown()
        return names, answers
    names, answers = asyncio.run(scenario())
    assert names == ["m:27b", "m:27b-super", "m:27b-pi", "m:27b-base"]
    assert [a["content"] for a in answers] == ["ok"] * 3
    starts = [json.loads(line) for line in (log.parent / "requests.jsonl.args").read_text().splitlines()]
    assert len(starts) == 1                                                # one process for every alias
    args = starts[0]
    assert args[args.index("-ngl") + 1] == "9" and "--lora-init-without-apply" in args
    assert args[args.index("--spec-type") + 1] == "draft-mtp" and "--model-draft" in args
    sent = [r["body"]["lora"] for r in requests(log)]
    assert sent == [[{"id": 0, "scale": 1.0}, {"id": 1, "scale": 0.0}],
                    [{"id": 0, "scale": 0.0}, {"id": 1, "scale": 1.0}],
                    [{"id": 0, "scale": 0.0}, {"id": 1, "scale": 0.0}]]


def test_a_refused_adapter_field_selects_the_adapter_globally(tmp_path, files, monkeypatch):
    binary, log, _, _ = files
    monkeypatch.setenv("FAKE_REFUSE_LORA", "1")
    backend = make_backend(tmp_path, binary, {"m:27b": entry(tmp_path, n_gpu_layers=5)})

    async def scenario():
        first = await backend.chat("m:27b-pi", [{"role": "user", "content": "hi"}])
        second = await backend.chat("m:27b-pi", [{"role": "user", "content": "again"}])
        await backend.shutdown()
        return first, second
    first, second = asyncio.run(scenario())
    assert first["content"] == second["content"] == "ok"
    paths = [r["path"] for r in requests(log)]
    assert paths == ["/v1/chat/completions", "/lora-adapters", "/v1/chat/completions", "/v1/chat/completions"]
    assert requests(log)[1]["body"] == [{"id": 0, "scale": 0.0}, {"id": 1, "scale": 1.0}]
    start = json.loads((log.parent / "requests.jsonl.args").read_text().splitlines()[0])
    assert start[start.index("-ngl") + 1] == "5"                           # the configured layers


def test_a_missing_local_gguf_fails_clearly_and_never_reaches_ollama(tmp_path, files):
    binary, _, _, _ = files
    backend = make_backend(tmp_path, binary, {"m:27b": entry(tmp_path, gguf=str(tmp_path / "absent.gguf"))})
    assert asyncio.run(backend.load_local_headers()) is None and backend.local_model_infos() == []
    with pytest.raises(lb.common.LocalModelUnavailable):
        asyncio.run(backend.chat("m:27b", [{"role": "user", "content": "hi"}]))


# --------------------------------------------------------------------------- #
# A configured model that is not installed: today's fallback
# --------------------------------------------------------------------------- #

def test_missing_models_fall_back_and_local_ones_run_sub_agents():
    from types import SimpleNamespace
    from engine.agents.delegation.model_policy import _usable
    from engine.agents.specialists.specialist_runner import choose_specialist_model
    from engine.llm.catalogue.model_registry import ModelInfo

    installed = {"chat:9b": ModelInfo("chat:9b", capabilities=["tools"]),
                 "m:27b-pi": ModelInfo("m:27b-pi", source="llamacpp", capabilities=["tools"])}

    async def get(name):
        return installed.get(name)
    services = SimpleNamespace(models=SimpleNamespace(get=get), settings=SimpleNamespace(agent=SimpleNamespace(
        specialists={"coder": {"model": "qwen3-coder:30b"}, "pi": {"model": "m:27b-pi"}})))
    context = SimpleNamespace(services=services, model_name="chat:9b")
    assert asyncio.run(choose_specialist_model("coder", context)).name == "chat:9b"     # missing: the chat's model
    assert asyncio.run(choose_specialist_model("pi", context)).name == "m:27b-pi"
    assert asyncio.run(_usable(services, "m:27b-pi"))[1] == ""
    assert asyncio.run(_usable(services, "qwen3-coder:30b"))[0] is None


def test_the_client_shows_a_local_model_from_its_header(tmp_path, files):
    from engine.llm.backends.ollama_client import OllamaClient

    binary, _, _, _ = files
    backend = make_backend(tmp_path, binary, {"m:27b": entry(tmp_path)})
    asyncio.run(backend.load_local_headers())
    client = OllamaClient("http://127.0.0.1:9")                            # nothing listens: never asked
    client.local_show = backend.local_show
    shown = asyncio.run(client.show_model("m:27b-pi"))
    assert shown["model_info"]["general.architecture"] == "qwen35" and "tools" in shown["capabilities"]


# --------------------------------------------------------------------------- #
# GPU layers: llama.cpp's --fit, out of memory at the start or the first request
# --------------------------------------------------------------------------- #

def starts(log) -> list[list[str]]:
    return [json.loads(line) for line in (log.parent / "requests.jsonl.args").read_text().splitlines()]


def ask(backend, name: str = "m:27b", stream: bool = False) -> str:
    async def scenario():
        try:
            if not stream:
                return (await backend.chat(name, [{"role": "user", "content": "hi"}]))["content"]
            chunks = [chunk async for chunk in backend.chat_stream(name, [{"role": "user", "content": "hi"}])]
            return "".join((chunk.get("message") or {}).get("content") or "" for chunk in chunks)
        finally:
            await backend.shutdown()
    return asyncio.run(scenario())


def fit_state(backend) -> dict:
    entries = backend._gpu_fit_store._entries
    assert len(entries) == 1
    return next(iter(entries.values()))


def test_a_build_with_fit_lets_llama_cpp_choose_the_layers(tmp_path, files, monkeypatch):
    binary, log, _, _ = files
    monkeypatch.setenv("FAKE_FIT", "1")
    monkeypatch.setenv("FAKE_FIT_LAYERS", "6")
    backend = make_backend(tmp_path, binary, {"m:27b": entry(tmp_path)})
    assert ask(backend) == "ok"
    args = starts(log)[0]
    assert "-ngl" not in args and args[args.index("--fit") + 1] == "on" and int(args[args.index("--fit-target") + 1])
    assert args[args.index("--log-verbosity") + 1] == "4"
    state = fit_state(backend)                                             # the first request, measured
    assert state["worked_layers"] == 6 and state["spare_mb"] == 7000 and state["extra_mb"] == 0


def test_the_setting_off_keeps_carlegids_estimate(tmp_path, files, monkeypatch):
    binary, log, _, _ = files
    monkeypatch.setenv("FAKE_FIT", "1")
    backend = make_backend(tmp_path, binary, {"m:27b": entry(tmp_path)})
    backend._settings = replace(backend._settings, fit="off")
    assert ask(backend) == "ok"
    args = starts(log)[0]
    assert "--fit" not in args and args[args.index("-ngl") + 1] == "9"


def test_an_out_of_memory_start_is_retried_once_with_fewer_layers(tmp_path, files, monkeypatch):
    binary, log, _, _ = files
    monkeypatch.setenv("FAKE_OOM_START_ABOVE", "6")
    backend = make_backend(tmp_path, binary, {"m:27b": entry(tmp_path)})
    assert ask(backend) == "ok"
    layers = [int(args[args.index("-ngl") + 1]) for args in starts(log)]
    assert layers[0] == 9 and len(layers) == 2 and layers[1] <= 6          # one retry, fewer layers
    state = fit_state(backend)
    assert state["failed_layers"] == 9 and state["extra_mb"] > 0 and state["worked_layers"] == layers[1]
    assert "m:27b" not in backend._incompatible                            # memory, not an unreadable model


def test_an_out_of_memory_first_request_is_sent_again_to_a_smaller_server(tmp_path, files, monkeypatch):
    binary, log, _, _ = files
    monkeypatch.setenv("FAKE_FIT", "1")
    monkeypatch.setenv("FAKE_OOM_REQUEST_ABOVE", "7")
    for stream in (False, True):                                           # (the fake answers a stream in one body)
        (log.parent / "requests.jsonl.args").unlink(missing_ok=True)
        log.unlink(missing_ok=True)
        backend = make_backend(tmp_path, binary, {"m:27b": entry(tmp_path)})
        backend._gpu_fit_store._entries.clear()
        assert ask(backend, "m:27b-pi", stream=stream) == ("" if stream else "ok")   # one answer, no error
        assert len(requests(log)) == 2                                     # the same request, sent again
        first, second = starts(log)
        assert "--fit" in first and "--fit" not in second                  # --fit chose 9: the retry forces fewer
        assert int(second[second.index("-ngl") + 1]) <= 7
        assert fit_state(backend)["failed_layers"] == 9


def test_a_second_failure_is_not_retried_again(tmp_path, files, monkeypatch):
    binary, log, _, _ = files
    monkeypatch.setenv("FAKE_OOM_START_ABOVE", "0")
    backend = make_backend(tmp_path, binary, {"m:27b": entry(tmp_path)})
    with pytest.raises(lb.common.LocalModelUnavailable):
        ask(backend)
    assert len(starts(log)) == 2 and not backend.holds_gpu()


def test_a_start_unloads_only_embedding_models_while_another_request_runs(tmp_path, files):
    binary, _, _, _ = files
    backend = make_backend(tmp_path, binary, {"m:27b": entry(tmp_path)})
    running = as_carlegids(backend._ollama.warm, [{"name": "chat:9b", "size_vram": 5000 * MB},
                                                  {"name": "bge-m3:latest", "size_vram": 700 * MB},
                                                  {"name": "cpu:4b", "size_vram": 0}])

    async def list_running():
        return running
    backend._ollama.list_running = list_running

    async def scenario():
        idle = await backend._reclaimable_ollama()
        async with backend._ollama.gpu.shared(), backend._ollama.gpu.shared():      # ours + another chat's
            busy = await backend._reclaimable_ollama()
        return idle, busy
    idle, busy = asyncio.run(scenario())
    assert idle == (["chat:9b", "bge-m3:latest"], 5700) and busy == (["bge-m3:latest"], 700)


def test_ollamas_gpu_models_are_released_before_the_server_is_sized(tmp_path, files):
    """Found live: a 660 MB Ollama runner beside the 27B, its size counted as free, and the first prompt ran out of
    memory. The runner is unloaded first and the layers planned from the VRAM measured after."""
    binary, log, _, _ = files
    backend = make_backend(tmp_path, binary, {"m:27b": entry(tmp_path)})
    running, unloaded = as_carlegids(backend._ollama.warm, [{"name": "qwen3.5:9b", "size_vram": 660 * MB}]), []

    async def list_running():
        return running

    async def unload_model(name):
        unloaded.append(name)
        running.clear()

    async def probe():                                                     # 900 MB free until the runner goes
        free = 900 if running else 7000
        return GpuMemory(8192, 8192 - free, free, True)
    backend._ollama.list_running, backend._ollama.unload_model, backend._gpu_probe = list_running, unload_model, probe
    assert ask(backend) == "ok"
    args = starts(log)[0]
    assert unloaded == ["qwen3.5:9b"] and args[args.index("-ngl") + 1] == "9"   # sized on the 7000 MB measured after
