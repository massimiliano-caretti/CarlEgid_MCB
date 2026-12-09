"""
Every GPU card with its memory (STR-2, engine/llm/backends/llamacpp/gpu_cards.py), on fake computers: AMD discrete
cards and APUs (Strix Halo: VRAM carve-out + GTT), Intel Arc (xe, the i915 backport, xpu-smi), NVIDIA (dedicated, and
DGX Spark's unified memory where nvidia-smi says [N/A]) and Apple; then the pool the planner sees
(accelerators.accelerator_memory, residency/gpu_memory.py). Nothing of this computer is read: none of these paths but
the NVIDIA dedicated card has run on real hardware.
"""

from __future__ import annotations

import asyncio
import json

from engine.llm.backends.llamacpp import gpu_cards as gc
from engine.llm.backends.llamacpp.accelerators import Accelerator, accelerator_memory
from engine.llm.residency import gpu_memory
from engine.llm.residency.gpu_memory import GpuDevice, GpuMemory, memory_rows, unified_devices, unified_memory
from tests.unit.llm.backends.test_llamacpp_hardware import FakeProbe, card

MB = 1024 * 1024
GB = 1024 * MB


def amd(index, device="0x744c", **extra):
    return card(index, "0x1002", device, **extra)


def intel(index, device="0xe20b", **extra):
    return card(index, "0x8086", device, **extra)


def kfd_node(node, render_minor, **properties):
    lines = [f"drm_render_minor {render_minor}", *(f"{key} {value}" for key, value in properties.items())]
    return {f"{gc.KFD_NODES}/{node}/properties": "\n".join(lines) + "\n"}


class RunProbe(FakeProbe):
    """A FakeProbe that also answers read-only query tools (xpu-smi), by their arguments."""

    def __init__(self, answers=None, **kwargs):
        super().__init__(**kwargs)
        self.answers = dict(answers or {})
        self.ran = []

    def run(self, args, timeout=10.0):
        self.ran.append(tuple(args))
        return self.answers.get(tuple(args))


# --------------------------------------------------------------------------- #
# AMD
# --------------------------------------------------------------------------- #

def test_an_amd_discrete_card_reads_its_vram():
    probe = FakeProbe(files=amd(0, mem_info_vram_total=f"{16 * GB}\n", mem_info_vram_used=f"{2 * GB}\n",
                                product_name="Radeon RX 7900 GRE\n"))
    [found] = gc.amd_cards(probe)
    assert (found.name, found.total_mb, found.used_mb, found.free_mb) == ("Radeon RX 7900 GRE", 16384, 2048, 14336)
    assert found.known and not found.unified and found.source == "amdgpu VRAM"


def test_strix_halo_counts_the_carve_out_and_the_gtt_within_the_free_ram():
    files = {**amd(1, device="0x1586", mem_info_vram_total=f"{512 * MB}\n", mem_info_vram_used=f"{100 * MB}\n",
                   mem_info_gtt_total=f"{96 * GB}\n", mem_info_gtt_used=f"{6 * GB}\n"),
             "/sys/class/drm/card1/device/drm/renderD128/dev": "226:128\n",
             **kfd_node(1, 128, gfx_target_version=110501, cpu_cores_count=0, simd_count=80)}
    probe = FakeProbe(files=files, ram=(131072, 60000))
    [found] = gc.amd_cards(probe)
    assert found.unified and found.known and found.arch == "gfx1151" and found.source == "amdgpu VRAM + GTT"
    assert found.total_mb == 512 + 96 * 1024
    assert found.free_mb == (512 - 100) + 60000          # the GTT's free part, capped at the RAM available
    assert found.used_mb == found.total_mb - found.free_mb


def test_an_unlisted_apu_is_recognised_by_its_kfd_node_with_cpu_cores_and_simds():
    files = {**amd(0, device="0x9999", mem_info_vram_total=f"{2 * GB}\n", mem_info_vram_used="0\n",
                   mem_info_gtt_total=f"{8 * GB}\n", mem_info_gtt_used="0\n"),
             "/sys/class/drm/card0/device/drm/renderD129/dev": "226:129\n",
             **kfd_node(0, 0, cpu_cores_count=16, simd_count=0),          # the CPU node: not this card
             **kfd_node(1, 129, cpu_cores_count=8, simd_count=24, gfx_target_version=120001)}
    [found] = gc.amd_cards(FakeProbe(files=files))
    assert found.unified and found.total_mb == 10240 and found.free_mb == 10240 and found.arch == "gfx1201"


def test_an_amd_card_with_no_memory_files_is_listed_unknown():
    [found] = gc.amd_cards(FakeProbe(files=amd(0)))
    assert not found.known and found.total_mb == 0 and found.name == "AMD GPU 0x744c"


# --------------------------------------------------------------------------- #
# Intel
# --------------------------------------------------------------------------- #

def test_intel_xe_reads_the_tiles_total_and_takes_it_as_free():
    files = intel(0, product_name="Intel Arc B580\n", **{"tile0/physical_vram_size_bytes": f"{12 * GB}\n"})
    [found] = gc.intel_cards(FakeProbe(files=files))
    assert (found.total_mb, found.free_mb, found.source) == (12288, 12288, "xe (total only)") and found.known


def test_intel_i915_backport_reads_lmem_with_or_without_the_prelim_prefix():
    for prefix in ("", "prelim_"):
        files = {**intel(2), f"/sys/class/drm/card2/{prefix}lmem_total_bytes": f"{16 * GB}\n",
                 f"/sys/class/drm/card2/{prefix}lmem_avail_bytes": f"{10 * GB}\n"}
        [found] = gc.intel_cards(FakeProbe(files=files))
        assert (found.total_mb, found.used_mb, found.free_mb, found.source) == (16384, 6144, 10240, "i915 lmem")


def test_intel_falls_back_to_xpu_smi_matched_by_pci_address_else_unknown():
    files = {**intel(0), "/sys/class/drm/card0/device/uevent": "DRIVER=i915\nPCI_SLOT_NAME=0000:03:00.0\n",
             **intel(1), "/sys/class/drm/card1/device/uevent": "PCI_SLOT_NAME=0000:04:00.0\n"}
    answers = {("xpu-smi", "discovery", "-j"): json.dumps({"device_list": [
                   {"device_id": 0, "pci_bdf_address": "0000:03:00.0"}]}),
               ("xpu-smi", "discovery", "-d", "0", "-j"): json.dumps({
                   "memory_physical_size_byte": str(16 * GB), "memory_free_size_byte": str(15 * GB)})}
    probe = RunProbe(answers, files=files, path={"xpu-smi": "/usr/bin/xpu-smi"})
    first, second = gc.intel_cards(probe)
    assert (first.total_mb, first.free_mb, first.source) == (16384, 15360, "xpu-smi")
    assert not second.known                                 # xpu-smi does not list it: unknown, as before
    assert probe.ran.count(("xpu-smi", "discovery", "-j")) == 1  # asked once for every card
    assert not gc.intel_cards(FakeProbe(files=files))[0].known     # no xpu-smi: unknown


# --------------------------------------------------------------------------- #
# NVIDIA, Apple
# --------------------------------------------------------------------------- #

def test_nvidia_rows_dedicated_and_dgx_spark_unified():
    text = "0, NVIDIA GeForce RTX 4090, 24564, 1000, 23564\n1, NVIDIA GeForce RTX 3090, 24576, 76, 24500\n"
    cards = gc.nvidia_cards(text, FakeProbe())
    assert [(c.index, c.total_mb, c.free_mb, c.unified) for c in cards] == [(0, 24564, 23564, False),
                                                                        (1, 24576, 24500, False)]
    spark = FakeProbe(machine="aarch64", ram=(122880, 100000))
    [found] = gc.nvidia_cards("0, NVIDIA GB10, [N/A], [N/A], [N/A]\n", spark)
    assert found.unified and found.known and found.total_mb == gc.unified_share_mb(122880) == 92160
    assert found.free_mb == 92160 and found.source == "unified memory (RAM share)"
    [unknown] = gc.nvidia_cards("0, Some GPU, [N/A], [N/A], [N/A]\n", FakeProbe(machine="x86_64"))
    assert not unknown.known and not unknown.unified       # x86 with no memory reported: unknown, not guessed


def test_unified_nvidia_by_name_or_by_an_unreported_memory_on_arm64():
    assert gc.unified_nvidia("NVIDIA GB10")
    assert gc.unified_nvidia("", "aarch64", "[N/A]") and gc.unified_nvidia("", "arm64", "Not Supported")
    assert not gc.unified_nvidia("", "aarch64", "122880") and not gc.unified_nvidia("", "x86_64", "[N/A]")


def test_apple_plans_with_its_working_set_share():
    found = gc.apple_card(FakeProbe(system="Darwin", machine="arm64", ram=(16384, 4000)), "Apple M2")
    assert found.unified and found.total_mb == 10922 and found.free_mb == 4000
    assert gc.unified_share_mb(65536) == 49152 and gc.unified_share_mb(16384) == 10922
    assert not gc.apple_card(FakeProbe(system="Darwin"), "Apple M2").known   # RAM unreadable: unknown


def test_other_cards_reads_each_vendor_once_and_summary_counts_the_known():
    probe = FakeProbe(files={**amd(0, mem_info_vram_total=f"{8 * GB}\n", mem_info_vram_used="0\n"), **intel(1)})
    accelerators = [Accelerator("nvidia", "RTX", ("cuda",)), Accelerator("amd", "RX", ("rocm",)),
                    Accelerator("intel", "Arc", ("sycl",))]
    cards = gc.read_cards(accelerators, probe, "0, RTX, 8192, 0, 8192\n")
    assert [c.vendor for c in cards] == ["nvidia", "amd", "intel"]
    assert gc.summary(cards) == {"count": 3, "known": 2, "total_mb": 16384, "free_mb": 16384, "unified": False}
    assert gc.other_cards(accelerators, FakeProbe(system="Windows")) == []    # sysfs only on Linux


def test_the_integrated_intel_gpu_is_left_out_beside_a_dedicated_card_and_kept_alone():
    """This laptop (2026-12-09): an RTX 3070 Laptop and the Alder Lake iGPU at 0000:00:02.0, whose memory (the RAM)
    no sysfs file gives: listed as "unknown" it was only noise, the engines run on the NVIDIA card."""
    files = {**intel(1, device="0x46a6"),
             "/sys/class/drm/card1/device/uevent": "DRIVER=i915\nPCI_SLOT_NAME=0000:00:02.0\n"}
    beside = [Accelerator("nvidia", "RTX 3070 Laptop", ("cuda",)), Accelerator("intel", "UHD", ("sycl",))]
    assert gc.other_cards(beside, FakeProbe(files=files)) == []
    cards = gc.read_cards(beside, FakeProbe(files=files), "0, RTX 3070 Laptop, 8192, 600, 7592\n")
    assert [c.vendor for c in cards] == ["nvidia"]
    [alone] = gc.other_cards([Accelerator("intel", "UHD", ("sycl",))], FakeProbe(files=files))
    assert alone.vendor == "intel" and not alone.known         # the only GPU: still shown, its memory unknown
def test_the_pool_prefers_dedicated_cards_then_unified_ones():
    probe = FakeProbe(files={**amd(0, mem_info_vram_total=f"{16 * GB}\n", mem_info_vram_used=f"{4 * GB}\n"),
                             **amd(1, device="0x1586", mem_info_vram_total=f"{512 * MB}\n", mem_info_vram_used="0\n",
                                   mem_info_gtt_total=f"{32 * GB}\n", mem_info_gtt_used="0\n")},
                      ram=(65536, 50000))
    found = accelerator_memory([Accelerator("amd", "RX", ("rocm",), 2)], probe)
    assert found == GpuMemory(16384, 4096, 12288, True)     # the discrete card only: the APU shares the RAM
    apu_only = FakeProbe(files=amd(1, device="0x1586", mem_info_vram_total=f"{512 * MB}\n", mem_info_vram_used="0\n",
                                   mem_info_gtt_total=f"{32 * GB}\n", mem_info_gtt_used="0\n"), ram=(65536, 50000))
    assert accelerator_memory([Accelerator("amd", "Radeon 8060S", ("rocm",))], apu_only).total_mb == 512 + 32768


# --------------------------------------------------------------------------- #
# The residency's view: nvidia-smi summed, DGX Spark's RAM share
# --------------------------------------------------------------------------- #

def test_memory_rows_and_the_unified_share(monkeypatch):
    assert memory_rows("8192, 1000, 7192\n\n[N/A], [N/A], [N/A]\n") == ([[8192, 1000, 7192]], ["[N/A]"])
    monkeypatch.setattr(gpu_memory, "query_ram_memory", lambda: {"total_mb": 122880, "available_mb": 50000})
    assert unified_memory("[N/A]", "aarch64") == GpuMemory(92160, 42160, 50000, True)
    assert unified_memory("[N/A]", "x86_64") is None
    assert unified_devices("0, [N/A], [N/A], [N/A]\n", "aarch64") == [GpuDevice(0, 92160, 42160, 50000)]
    assert unified_devices("0, [N/A], [N/A], [N/A]\n", "x86_64") == []


def test_query_gpu_memory_sums_every_card_and_counts_dgx_spark(monkeypatch):
    from engine.core.platform import probes

    answers = iter(["8192, 1000, 7192\n8192, 192, 8000\n", "[N/A], [N/A], [N/A]\n", "[N/A], [N/A], [N/A]\n"])

    async def run_quick(args, timeout=10):
        return 0, next(answers)
    monkeypatch.setattr(probes, "run_quick", run_quick)
    assert asyncio.run(gpu_memory.query_gpu_memory()) == GpuMemory(16384, 1192, 15192, True)
    monkeypatch.setattr(gpu_memory, "query_ram_memory", lambda: {"total_mb": 122880, "available_mb": 100000})
    monkeypatch.setattr("platform.machine", lambda: "aarch64")
    assert asyncio.run(gpu_memory.query_gpu_memory()) == GpuMemory(92160, 0, 92160, True)
    monkeypatch.setattr("platform.machine", lambda: "x86_64")
    assert asyncio.run(gpu_memory.query_gpu_memory()) == GpuMemory()        # unknown, as before
