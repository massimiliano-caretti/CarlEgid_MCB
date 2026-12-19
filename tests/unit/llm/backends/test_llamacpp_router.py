"""
RT-9 on a fake llama-server (the real binary's --help recorded in tests/fixtures/llamacpp_help/b13043.txt; no model,
no GPU): llama.cpp's router mode as the backend's manager (engines.llamacpp_router), the adaptive slots of a real
start (engines.adaptive_parallel) and the option set of the bounded search (engines.param_autocalibration), each
against CarlEgid's own start.

  1. the router: a preset written from the catalogue (the weights, the catalogue context, the KV type, never
     CarlEgid's VRAM plan), the reserve as its memory margin, each request sent with its model's name; a swap keeps
     the first model loaded (llama.cpp's LRU) and the way back loads nothing; a stop ends the whole router;
  2. not the router: a build without router mode, a context larger than the preset's, an unmeasured GPU: CarlEgid's
     own start, as before;
  3. adaptive slots: a start measures its KV and headroom, the next start gets the slots that fit; a start with more
     slots that fails goes back to fewer;
  4. the golden line: with RT-9's objects attached and nothing measured, the command line is byte-identical; a stored
     option set changes only its own options.
"""

from __future__ import annotations

import asyncio
import json
import stat
import sys
import textwrap
from dataclasses import replace
from pathlib import Path

import pytest

from engine.core.settings import LlamaCppSettings
from engine.llm.backends import llamacpp as lb
from engine.llm.backends.llamacpp.router_host import RouterHost, RouterSlot
from engine.llm.engines.adaptive_slots import SlotPlanner
from engine.llm.residency.memory_planner import GpuMemory
from tests.unit.llm.backends.test_llamacpp_local_models import StubOllama, write_gguf

HELP_DIR = Path(__file__).resolve().parents[3] / "fixtures" / "llamacpp_help"

FAKE = textwrap.dedent(r'''
    import configparser, json, os, sys
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    if "--help" in sys.argv:
        print(open(os.environ["FAKE_LLAMA_HELP"]).read()); sys.exit(0)
    log = os.environ["FAKE_LLAMA_LOG"]
    with open(log + ".args", "a") as handle:
        handle.write(json.dumps(sys.argv[1:]) + "\n")
    port = int(sys.argv[sys.argv.index("--port") + 1])
    models, order, limit = {}, [], 1
    if "--models-preset" in sys.argv:
        ini = configparser.ConfigParser()
        ini.read(sys.argv[sys.argv.index("--models-preset") + 1])
        models = {name: "unloaded" for name in ini.sections()}
        limit = int(sys.argv[sys.argv.index("--models-max") + 1])
    else:
        slots = int(sys.argv[sys.argv.index("--parallel") + 1]) if "--parallel" in sys.argv else 1
        if slots > int(os.environ.get("FAKE_FAIL_SLOTS_ABOVE", "99")):
            print("error: the start failed", flush=True); sys.exit(1)
        ctx = int(sys.argv[sys.argv.index("-c") + 1])
        print(f"llama_kv_cache:      CUDA0 KV buffer size = {ctx / 16:.2f} MiB", flush=True)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_GET(self):
            if self.path == "/models":
                return self._send(200, {"data": [{"id": n, "status": {"value": s}} for n, s in models.items()]})
            self._send(200, {"status": "ok"})
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])) or b"{}")
            with open(log, "a") as handle:
                handle.write(json.dumps({"path": self.path, "body": body}) + "\n")
            if self.path == "/models/load":
                if body["model"] not in models:
                    return self._send(404, {"error": "unknown model"})
                models[body["model"]] = "loaded"
                order.append(body["model"])
                while sum(state == "loaded" for state in models.values()) > limit:
                    oldest = next(name for name in order if models[name] == "loaded")
                    models[oldest] = "unloaded"
                    order.remove(oldest)
                return self._send(200, {"success": True})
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
def fake(tmp_path, monkeypatch):
    script, binary, log = tmp_path / "fake.py", tmp_path / "llama-server", tmp_path / "requests.jsonl"
    script.write_text(FAKE, encoding="utf-8")
    binary.write_text(f"#!/bin/sh\nexec {sys.executable} {script} \"$@\"\n", encoding="utf-8")
    binary.chmod(binary.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("FAKE_LLAMA_LOG", str(log))
    monkeypatch.setenv("FAKE_LLAMA_HELP", str(HELP_DIR / "b13043.txt"))
    monkeypatch.setattr(lb.process, "CONVENTIONAL_BINARIES", ())
    for name in ("m", "n"):
        write_gguf(tmp_path / f"{name}.gguf")
    return binary, log


def backend_of(tmp_path, binary, total_mb: int = 8192, **settings):
    async def probe():
        return GpuMemory(total_mb, total_mb - 7000, 7000, total_mb > 0)
    local = {name: {"gguf": str(tmp_path / f"{name}.gguf"), "context": 4096} for name in ("m", "n")}
    config = replace(LlamaCppSettings(), binary=str(binary), local_models=local, **settings)
    return lb.LlamaCppBackend(config, StubOllama(), tmp_path / "data", default_context=4096, gpu_probe=probe,
                              which=lambda name: None)


def starts(log) -> list[list[str]]:
    path = log.parent / "requests.jsonl.args"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def posts(log) -> list[dict]:
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


def chat(backend, *models: str) -> None:
    async def scenario():
        for model in models:
            await backend.chat(model, [{"role": "user", "content": "hi"}])
        await backend.shutdown()
    asyncio.run(scenario())


# --------------------------------------------------------------------------- #
# 1. The router
# --------------------------------------------------------------------------- #

def test_the_router_serves_the_catalogue_from_a_preset_and_keeps_the_previous_model(tmp_path, fake):
    binary, log = fake
    backend = backend_of(tmp_path, binary)
    backend.router = RouterHost(backend, tmp_path / "data")
    seen = []

    async def scenario():
        for model in ("m", "n", "m"):
            await backend.chat(model, [{"role": "user", "content": "hi"}])
            seen.append((type(backend._server).__name__, sorted(backend.router.loaded)))
        process = backend.router.process
        await backend.shutdown()
        return process
    process = asyncio.run(scenario())
    launched = starts(log)
    assert len(launched) == 1 and "--models-preset" in launched[0]           # one router, no server of its own
    args = launched[0]
    assert args[args.index("--models-max") + 1] == "2" and "--no-models-autoload" in args
    assert int(args[args.index("--models-memory-margin") + 1]) == backend._reserve_mb(8192) > 0
    preset = (tmp_path / "data" / "engines" / "llamacpp_router" / "preset.ini").read_text()
    assert "[m]" in preset and "[n]" in preset and f"model = {tmp_path / 'm.gguf'}" in preset
    assert "ctx-size = 4096" in preset and "cache-type-k = q8_0" in preset and "jinja = true" in preset
    assert "n-gpu-layers" not in preset and "port" not in preset and "fit" not in preset.replace("; written", "")
    sent = posts(log)
    assert [p["body"]["model"] for p in sent if p["path"] == "/models/load"] == ["m", "n"]   # the way back: no load
    assert [p["body"]["model"] for p in sent if p["path"] == "/v1/chat/completions"] == ["m", "n", "m"]
    assert seen == [("RouterSlot", ["m"]), ("RouterSlot", ["m", "n"]), ("RouterSlot", ["m", "n"])]
    assert len(backend.router.loads) == 2 and not process.alive and backend._server is None


def test_an_idle_stop_ends_the_whole_router(tmp_path, fake):
    binary, _ = fake
    backend = backend_of(tmp_path, binary)
    backend.router = RouterHost(backend, tmp_path / "data")

    async def scenario():
        await backend.chat("m", [{"role": "user", "content": "hi"}])
        slot = backend._server
        assert isinstance(slot, RouterSlot) and slot.alive and slot.pid == backend.router.pid
        async with backend._lock:
            await backend._stop_server(keep=True)
        alive = backend.router.alive
        await backend.shutdown()
        return alive
    assert asyncio.run(scenario()) is False


# --------------------------------------------------------------------------- #
# 2. Not the router: CarlEgid's own start, as before
# --------------------------------------------------------------------------- #

def test_a_build_without_router_mode_starts_carlegid_s_own_server(tmp_path, fake, monkeypatch):
    binary, log = fake
    monkeypatch.setenv("FAKE_LLAMA_HELP", str(HELP_DIR / "b12359.txt"))
    backend = backend_of(tmp_path, binary)
    backend.router = RouterHost(backend, tmp_path / "data")
    chat(backend, "m")
    launched = starts(log)
    assert len(launched) == 1 and "--models-preset" not in launched[0] and "-m" in launched[0]


def test_an_unmeasured_gpu_or_a_larger_context_leaves_the_router(tmp_path, fake):
    binary, log = fake
    backend = backend_of(tmp_path, binary, total_mb=0)
    backend.router = RouterHost(backend, tmp_path / "data")

    async def unmeasured():
        return await backend.router.ensure("m", 100)
    assert asyncio.run(unmeasured()) is None and not starts(log)          # no margin measured: not the router

    backend = backend_of(tmp_path, binary)
    backend.router = RouterHost(backend, tmp_path / "data")

    async def larger():
        async with backend._lock:
            first = await backend.router.ensure("m", 100)
            running = backend.router.alive
            second = await backend.router.ensure("m", 10 ** 6)           # the preset's 4096 cannot hold it
        await backend.shutdown()
        return first, running, second, backend.router.alive
    first, running, second, after = asyncio.run(larger())
    assert first and running and second is None and after is False       # the router left the GPU to its own start


# --------------------------------------------------------------------------- #
# 3. Adaptive slots on a real start
# --------------------------------------------------------------------------- #

def test_slots_follow_the_measured_headroom_and_fall_back_after_a_failure(tmp_path, fake, monkeypatch):
    binary, log = fake
    monkeypatch.setenv("FAKE_LLAMA_HELP", str(HELP_DIR / "b12359.txt"))
    planner = SlotPlanner(tmp_path / "data")

    def run_once():
        backend = backend_of(tmp_path, binary)
        backend.slot_planner = planner
        try:
            chat(backend, "m")
        except Exception:
            return None
        return starts(log)[-1]

    def slots(args) -> str:
        return args[args.index("--parallel") + 1]
    assert slots(run_once()) == "1"                                      # nothing measured: llamacpp.parallel
    (record,) = planner._entries.values()
    assert record["kv_mb_per_token"] == pytest.approx(1 / 16) and record["slots"] == 1
    assert slots(run_once()) == "4"                                      # 7000 MB free, 256 MB a slot: the cap
    monkeypatch.setenv("FAKE_FAIL_SLOTS_ABOVE", "3")
    assert run_once() is None and slots(starts(log)[-1]) == "4"          # 4 slots failed to start
    assert next(iter(planner._entries.values()))["failed"] == [4]
    assert slots(run_once()) == "3"                                      # fewer, never 4 again
    assert SlotPlanner(tmp_path / "data")._entries == planner._entries   # stored


# --------------------------------------------------------------------------- #
# 4. The golden line
# --------------------------------------------------------------------------- #

def test_rt9_attached_with_nothing_measured_keeps_the_golden_line(tmp_path, monkeypatch):
    from engine.llm.engines.param_space import Params
    from engine.llm.engines.param_tuner import ParamTuner, identity_of, key_of
    from engine.llm.speeds import drafter_net
    from tests.unit.llm.backends import test_llamacpp_command_golden as golden

    script, binary, log = tmp_path / "fake.py", tmp_path / "llama-server", tmp_path / "requests.jsonl"
    script.write_text(golden.FAKE_WITH_HELP, encoding="utf-8")
    binary.write_text(f"#!/bin/sh\nexec {sys.executable} {script} \"$@\"\n", encoding="utf-8")
    binary.chmod(binary.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("FAKE_LLAMA_LOG", str(log))
    monkeypatch.setenv("FAKE_LLAMA_HELP", str(HELP_DIR / "b12359.txt"))
    monkeypatch.setattr(lb.process, "CONVENTIONAL_BINARIES", ())
    write_gguf(tmp_path / "model.gguf")
    (tmp_path / "mtp.gguf").write_bytes(b"GGUF" + b"\0" * 64)
    for key in ("super", "pi"):
        (tmp_path / f"{key}.gguf").write_bytes(b"GGUF")
    tuner = ParamTuner(tmp_path / "data")
    original = lb.LlamaCppBackend.__init__

    def attached(self, *args, **kwargs):
        original(self, *args, **kwargs)
        self.router = RouterHost(self, tmp_path / "data")              # b12359 lists no router mode
        self.slot_planner = SlotPlanner(tmp_path / "data")             # nothing measured
        self.drafter_net = drafter_net                                  # nothing measured
        self.param_tuner = tuner                                        # no set stored
    monkeypatch.setattr(lb.LlamaCppBackend, "__init__", attached)
    assert golden.started_args(tmp_path, binary, log) == golden.GOLDEN
    (log.parent / "requests.jsonl.args").unlink()
    found = identity_of(str(binary), str(tmp_path / "model.gguf"), 8192)
    tuner.put(key_of("m:27b", found), {"good": Params(ubatch=1024).to_dict()}, found)
    tuned = golden.started_args(tmp_path, binary, log)
    at = golden.GOLDEN.index("--spec-type")                              # P3-17's place, before the speculation
    assert tuned == golden.GOLDEN[:at] + ["--ubatch-size", "1024"] + golden.GOLDEN[at:]
