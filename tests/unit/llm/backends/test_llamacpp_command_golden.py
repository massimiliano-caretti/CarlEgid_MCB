"""
UNS-17: the llama-server command line CarlEgid builds with the default switches is byte-identical to the one it built
before the switches existed (recorded on G:001.0493 with the same fake server and the help text of the installed
b12359 build, tests/fixtures/llamacpp_help). The owner's hand-written llamacpp.extra_args stay honoured, last.
Since the GPU fit repair (gpu_fit.py) the layers of an auto local model on a build with --fit are chosen by llama.cpp
(--fit on --fit-target, the log at verbosity 4) instead of -ngl; with llamacpp.fit off the recorded line is unchanged.
"""

from __future__ import annotations

import asyncio
import json
import stat
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from engine.core.settings import LlamaCppSettings
from engine.llm.backends import llamacpp as lb
from tests.unit.llm.backends.test_llamacpp_local_models import FAKE_SERVER, StubOllama, write_gguf
from engine.llm.residency.memory_planner import GpuMemory

HELP_DIR = Path(__file__).resolve().parents[3] / "fixtures" / "llamacpp_help"
FAKE_WITH_HELP = FAKE_SERVER.replace("print(HELP)", 'print(open(os.environ["FAKE_LLAMA_HELP"]).read())')

# The arguments after the binary, {T} = the test folder, {PORT} = the chosen port (recorded on G:001.0493)
RECORDED = ["-m", "{T}/model.gguf", "--host", "127.0.0.1", "--port", "{PORT}", "-c", "4096", "-ngl", "9", "-a", "m:27b",
          "--flash-attn", "on", "--cache-type-k", "q8_0", "--cache-type-v", "q8_0", "--jinja", "--reasoning-format",
          "deepseek", "--parallel", "1", "--cache-reuse", "256", "--slot-save-path", "{T}/data/llamacpp_slots",
          "--no-webui", "--spec-type", "draft-mtp", "--model-draft", "{T}/mtp.gguf", "--lora",
          "{T}/super.gguf,{T}/pi.gguf", "--lora-init-without-apply"]
FIT_ARGS = ["--fit", "on", "--fit-target", "1024", "--log-verbosity", "4"]   # the reserve: the adapters weigh nothing
GOLDEN = RECORDED[:8] + FIT_ARGS + RECORDED[10:]


@pytest.fixture()
def server(tmp_path, monkeypatch):
    script, binary, log = tmp_path / "fake.py", tmp_path / "llama-server", tmp_path / "requests.jsonl"
    script.write_text(FAKE_WITH_HELP, encoding="utf-8")
    binary.write_text(f"#!/bin/sh\nexec {sys.executable} {script} \"$@\"\n", encoding="utf-8")
    binary.chmod(binary.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("FAKE_LLAMA_LOG", str(log))
    monkeypatch.setenv("FAKE_LLAMA_HELP", str(HELP_DIR / "b12359.txt"))
    monkeypatch.setattr(lb.process, "CONVENTIONAL_BINARIES", ())
    write_gguf(tmp_path / "model.gguf")
    (tmp_path / "mtp.gguf").write_bytes(b"GGUF" + b"\0" * 64)
    for key in ("super", "pi"):
        (tmp_path / f"{key}.gguf").write_bytes(b"GGUF")
    return binary, log


def local_entry(tmp_path) -> dict:
    return {"gguf": str(tmp_path / "model.gguf"), "default_adapter": "super",
            "adapters": {"super": str(tmp_path / "super.gguf"), "pi": str(tmp_path / "pi.gguf")},
            "draft": {"type": "draft-mtp", "path": str(tmp_path / "mtp.gguf")}, "n_gpu_layers": "auto"}


def started_args(tmp_path, binary, log, sleeper=None, **settings) -> list[str]:
    async def probe():
        return GpuMemory(8192, 1192, 7000, True)
    config = replace(LlamaCppSettings(), binary=str(binary), local_models={"m:27b": local_entry(tmp_path)}, **settings)
    backend = lb.LlamaCppBackend(config, StubOllama(), tmp_path / "data", default_context=4096, gpu_probe=probe,
                                 which=lambda name: None)
    backend.native_sleep = sleeper                     # RT-8 (engines.native_suspend): None = off

    async def scenario():
        await backend.chat("m:27b", [{"role": "user", "content": "hi"}])
        await backend.shutdown()
    asyncio.run(scenario())
    args = json.loads((log.parent / "requests.jsonl.args").read_text().splitlines()[0])
    port = args[args.index("--port") + 1]
    return [arg.replace(str(tmp_path), "{T}").replace(port, "{PORT}") if arg == port or str(tmp_path) in arg else arg
            for arg in args]


def test_the_default_switches_build_the_same_command_line(tmp_path, server):
    binary, log = server
    assert started_args(tmp_path, binary, log) == GOLDEN


def test_with_fit_off_the_recorded_command_line_is_unchanged(tmp_path, server):
    binary, log = server
    assert started_args(tmp_path, binary, log, fit="off")[:8] + ["-ngl", "9"] == RECORDED[:10]
    (log.parent / "requests.jsonl.args").unlink()
    off = started_args(tmp_path, binary, log, fit="off")
    assert off[:off.index("--log-verbosity")] + off[off.index("--log-verbosity") + 2:] == RECORDED


def test_hand_written_extra_args_stay_last_and_honoured(tmp_path, server):
    binary, log = server
    extra = ["--cache-ram", "2048", "--mlock"]
    assert started_args(tmp_path, binary, log, extra_args=extra) == GOLDEN + extra


def test_rt8_off_the_line_is_the_same_on_a_build_that_can_sleep_and_on_it_sleeps_at_the_idle_limit(tmp_path, server,
                                                                                                    monkeypatch):
    from engine.llm.engines.native_suspend import LlamaSleep
    from engine.llm.engines.suspend_costs import Costs

    binary, log = server
    sleeping = tmp_path / "b13043-like.txt"           # the recorded build's help plus b13043's option
    sleeping.write_text((HELP_DIR / "b12359.txt").read_text() + "--sleep-idle-seconds SECONDS            number of "
                        "seconds of idleness after which the server will sleep\n", encoding="utf-8")
    monkeypatch.setenv("FAKE_LLAMA_HELP", str(sleeping))
    assert started_args(tmp_path, binary, log) == GOLDEN
    (log.parent / "requests.jsonl.args").unlink()
    sleeper = LlamaSleep(Costs(tmp_path / "data" / "engines", cold=lambda engine, model: None))
    assert started_args(tmp_path, binary, log, sleeper) == GOLDEN + ["--sleep-idle-seconds", "600"]
    (log.parent / "requests.jsonl.args").unlink()
    extra = ["--mlock"]
    assert started_args(tmp_path, binary, log, sleeper, extra_args=extra, idle_timeout_s=90) == \
        GOLDEN + ["--sleep-idle-seconds", "90"] + extra
