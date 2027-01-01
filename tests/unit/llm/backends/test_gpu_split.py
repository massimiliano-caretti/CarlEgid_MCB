"""
One llama-server over several NVIDIA cards (STR-2, engine/llm/backends/llamacpp/gpu_split.py): the plan by free VRAM,
the flags only when the build lists them, CUDA_DEVICE_ORDER for that server, the reserve per extra card; one card
keeps the command line of before byte for byte. Then every card in Settings > Models (hardware_view) and in the live
metrics' machine group (engine/maintenance/machine_sample.py, the terminal monitor's view). Fake cards and a fake
llama-server only: no computer with several GPUs has run this.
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
from engine.llm.backends.llamacpp.gpu_cards import Card
from engine.llm.backends.llamacpp.gpu_split import SPLIT_ENV, split_args, split_plan, split_reserve_mb
from engine.llm.backends.llamacpp.server_args import ServerFeatures
from engine.llm.residency.memory_planner import GpuMemory
from engine.maintenance.machine_sample import MachineSampler
from tests.unit.llm.backends.test_llamacpp_command_golden import FAKE_WITH_HELP, HELP_DIR, RECORDED, local_entry
from tests.unit.llm.backends.test_llamacpp_local_models import StubOllama, write_gguf

SPLIT_HELP = """-sm,   --split-mode {none,layer,row}       how to split the model across multiple GPUs
-ts,   --tensor-split N0,N1,N2,...       fraction of the model to offload to each GPU, comma-separated list
-mg,   --main-gpu INDEX                  the GPU to use for the model (with split-mode = none)
"""
ALL_FLAGS = ServerFeatures({"--split-mode", "--tensor-split", "--main-gpu"})


def nvidia(index, free, total=24576, name="RTX"):
    return Card("nvidia", f"{name} {index}", index, total, total - free, free, True, False, "nvidia-smi")


# --------------------------------------------------------------------------- #
# The plan and its flags
# --------------------------------------------------------------------------- #

def test_the_plan_splits_by_free_memory_with_the_freest_card_as_main():
    plan = split_plan([nvidia(1, 20000), nvidia(0, 8000)])
    assert plan == {"cards": [{"index": 0, "name": "RTX 0", "free_mb": 8000, "share": 0.286},
                              {"index": 1, "name": "RTX 1", "free_mb": 20000, "share": 0.714}], "main": 1}
    assert split_args(plan, ALL_FLAGS) == ["--split-mode", "layer", "--tensor-split", "8000,20000", "--main-gpu", "1"]


def test_no_plan_with_one_usable_card_and_only_listed_flags():
    unified = Card("nvidia", "GB10", 1, 90000, 0, 90000, True, True)
    amd = Card("amd", "RX", 0, 16384, 0, 16384, True)
    assert split_plan([nvidia(0, 8000)]) is None
    assert split_plan([nvidia(0, 8000), unified, amd, Card("nvidia", "?", 2)]) is None   # only dedicated NVIDIA
    assert split_plan([nvidia(0, 8000), nvidia(1, 0)]) is None                           # a full card: not split
    plan = split_plan([nvidia(0, 8000), nvidia(1, 8000)])
    assert plan["main"] == 0                                    # a tie: the first card
    assert split_args(plan, ServerFeatures({"--tensor-split"})) == ["--tensor-split", "8000,8000"]
    assert split_args(None, ALL_FLAGS) == [] and split_args(plan, ServerFeatures()) == []


def test_the_reserve_grows_by_card():
    assert [split_reserve_mb(n) for n in (0, 1, 2, 4)] == [0, 0, 768, 2304]


# --------------------------------------------------------------------------- #
# The backend: no probe with one card, the arguments and the environment with two
# --------------------------------------------------------------------------- #

def backend_with(tmp_path, count, cards, asked, **settings):
    async def probe():
        return GpuMemory(16384, 1384, 15000, True)
    config = replace(LlamaCppSettings(), **settings)
    backend = lb.LlamaCppBackend(config, StubOllama(), tmp_path / "data", default_context=4096, gpu_probe=probe,
                                 which=lambda name: None)
    backend._nvidia_count = lambda: count

    async def gpu_cards(accelerators=None):
        asked.append(1)
        return cards
    backend.gpu_cards = gpu_cards
    return backend


def test_one_card_asks_nothing_and_adds_nothing(tmp_path):
    asked = []
    backend = backend_with(tmp_path, 1, [nvidia(0, 8000), nvidia(1, 8000)], asked)
    assert asyncio.run(backend._split(ALL_FLAGS, False)) == ([], None) and asked == []
    assert backend._reserve_mb(16384) == backend_with(tmp_path, 0, [], [])._reserve_mb(16384)


def test_two_cards_split_unless_llama_cpp_fits_them_itself(tmp_path):
    asked = []
    backend = backend_with(tmp_path, 2, [nvidia(0, 6000), nvidia(1, 12000)], asked)
    args, env = asyncio.run(backend._split(ALL_FLAGS, False))
    assert args == ["--split-mode", "layer", "--tensor-split", "6000,12000", "--main-gpu", "1"]
    assert env == SPLIT_ENV == {"CUDA_DEVICE_ORDER": "PCI_BUS_ID"}
    assert asyncio.run(backend._split(ALL_FLAGS, True)) == ([], None)          # --fit places the layers
    assert asyncio.run(backend._split(ServerFeatures(), False)) == ([], None)  # a build without the flags
    one = backend_with(tmp_path, 1, [], [])
    assert backend._reserve_mb(16384) == one._reserve_mb(16384) + 768
    assert backend_with(tmp_path, 2, [], [], vram_reserve_mb=900)._reserve_mb(16384) == 900   # set: as written


@pytest.fixture()
def split_server(tmp_path, monkeypatch):
    """The golden test's fake llama-server, its --help with the split flags, its environment recorded."""
    script, binary, log = tmp_path / "fake.py", tmp_path / "llama-server", tmp_path / "requests.jsonl"
    record_env = 'open(log + ".env", "a").write(os.environ.get("CUDA_DEVICE_ORDER", "-") + "\\n")\n'
    marker = 'with open(log + ".args", "a") as handle:'
    assert marker in FAKE_WITH_HELP
    script.write_text(FAKE_WITH_HELP.replace(marker, record_env + marker, 1))
    binary.write_text(f"#!/bin/sh\nexec {sys.executable} {script} \"$@\"\n", encoding="utf-8")
    binary.chmod(binary.stat().st_mode | stat.S_IEXEC)
    help_file = tmp_path / "help.txt"
    help_file.write_text((HELP_DIR / "b12359.txt").read_text(encoding="utf-8") + SPLIT_HELP, encoding="utf-8")
    monkeypatch.setenv("FAKE_LLAMA_LOG", str(log))
    monkeypatch.setenv("FAKE_LLAMA_HELP", str(help_file))
    monkeypatch.delenv("CUDA_DEVICE_ORDER", raising=False)
    monkeypatch.setattr(lb.process, "CONVENTIONAL_BINARIES", ())
    write_gguf(tmp_path / "model.gguf")
    (tmp_path / "mtp.gguf").write_bytes(b"GGUF" + b"\0" * 64)
    for key in ("super", "pi"):
        (tmp_path / f"{key}.gguf").write_bytes(b"GGUF")
    return binary, log


def started(tmp_path, binary, log, count, cards, **settings):
    asked = []
    backend = backend_with(tmp_path, count, cards, asked, binary=str(binary),
                           local_models={"m:27b": local_entry(tmp_path)}, **settings)

    async def scenario():
        await backend.chat("m:27b", [{"role": "user", "content": "hi"}])
        await backend.shutdown()
    asyncio.run(scenario())
    args = json.loads((log.parent / "requests.jsonl.args").read_text().splitlines()[-1])
    port = args[args.index("--port") + 1]
    args = [arg.replace(str(tmp_path), "{T}").replace(port, "{PORT}") if arg == port or str(tmp_path) in arg else arg
            for arg in args]
    return args, (log.parent / "requests.jsonl.env").read_text().splitlines()[-1], asked


def test_one_card_keeps_the_recorded_command_line_even_when_the_build_can_split(tmp_path, split_server):
    binary, log = split_server
    args, env, asked = started(tmp_path, binary, log, 1, [nvidia(0, 7000)], fit="off")
    assert args[:args.index("--log-verbosity")] + args[args.index("--log-verbosity") + 2:] == RECORDED
    assert env == "-" and asked == []                          # no split, no environment of its own, no probe


def test_two_cards_get_the_split_before_the_hand_written_arguments(tmp_path, split_server):
    binary, log = split_server
    args, env, asked = started(tmp_path, binary, log, 2, [nvidia(0, 6000), nvidia(1, 9000)], fit="off",
                               extra_args=["--mlock"])
    split = ["--split-mode", "layer", "--tensor-split", "6000,9000", "--main-gpu", "1"]
    assert args[-len(split) - 1:] == split + ["--mlock"]       # hand-written arguments stay last
    assert env == "PCI_BUS_ID" and asked == [1]
    plain = args[:-len(split) - 1]
    plain = plain[:plain.index("--log-verbosity")] + plain[plain.index("--log-verbosity") + 2:]
    ngl = plain.index("-ngl")
    assert plain[:ngl] + plain[ngl + 2:] == RECORDED[:8] + RECORDED[10:]   # the rest as recorded (-ngl: the plan's)


# --------------------------------------------------------------------------- #
# Every card shown: Settings > Models and the live metrics' machine group
# --------------------------------------------------------------------------- #

def test_the_hardware_view_lists_every_card_and_the_split(tmp_path):
    backend = backend_with(tmp_path, 2, [nvidia(0, 6000), nvidia(1, 9000)], [])
    view = asyncio.run(backend.hardware_view())
    assert [card["name"] for card in view["cards"]] == ["RTX 0", "RTX 1"]
    assert view["split"]["main"] == 1 and "needs_build" in view and "accelerators" in view


def test_the_machine_group_shows_the_other_cards_and_dgx_sparks_share(monkeypatch):
    from engine.core.platform import sensors

    async def readings():
        return [{"index": 0, "name": "NVIDIA GB10", "memory_used": None, "memory_total": None, "load": 7}]
    monkeypatch.setattr(sensors, "nvidia_readings", readings)
    monkeypatch.setattr("engine.llm.residency.gpu_memory.query_ram_memory",
                        lambda: {"total_mb": 122880, "available_mb": 100000})
    monkeypatch.setattr("platform.machine", lambda: "aarch64")
    apu = Card("amd", "Radeon 8060S", 1, 98816, 8816, 90000, True, True, "amdgpu VRAM + GTT", "gfx1151")
    rows = asyncio.run(MachineSampler(other_cards=lambda: [apu, Card("intel", "Arc", 2)]).gpus())
    assert rows[0]["memory_total_mb"] == 92160 and rows[0]["unified"] is True and rows[0]["utilization_pct"] == 7
    assert rows[1] == {**rows[1], "index": "amd1", "vendor": "amd", "unified": True, "memory_used_mb": 8816,
                       "memory_total_mb": 98816, "utilization_pct": None}
    assert rows[2]["index"] == "intel2" and rows[2]["memory_total_mb"] is None

    async def none():
        return None
    monkeypatch.setattr(sensors, "nvidia_readings", none)
    assert asyncio.run(MachineSampler(other_cards=lambda: [apu]).gpus())[0]["index"] == "amd1"   # no nvidia-smi

    def broken():
        raise OSError("sysfs")
    assert asyncio.run(MachineSampler(other_cards=broken).gpus()) is None   # never a reason to fail


def test_the_terminal_monitor_counts_only_known_memory_and_names_shared_memory(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[4] / "integrations" / "cli"))
    from carlegid_cli import monitor_view

    snapshot = {"gpu": {"devices": [{"name": "RTX", "memory_used_mb": 1024, "memory_total_mb": 8192},
                                    {"name": "Arc", "memory_used_mb": None, "memory_total_mb": None}]}}
    assert monitor_view.vram_share(snapshot) == 12.5
    assert monitor_view.vram_share({"gpu": {"devices": [{"memory_used_mb": None, "memory_total_mb": None}]}}) is None
    shared = {"gpu": {"devices": [{"name": "GB10", "memory_used_mb": 100, "memory_total_mb": 1000, "unified": True}]}}
    text = "".join(line.text() for line in monitor_view.gpu_section(shared, None, monitor_view.ViewOptions(), 100))
    assert "shared" in text and "VRAM" not in text
