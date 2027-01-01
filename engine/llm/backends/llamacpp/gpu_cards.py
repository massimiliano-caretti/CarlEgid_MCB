"""
Every GPU card of this computer with its memory (STR-2, 2026-12-09), for the llama.cpp plan (gpu_split.py, the
backend's memory), Settings > Models and the live metrics page's machine group (engine/maintenance/machine_sample.py).
Only reads: files, folder listings, and nvidia-smi / xpu-smi when installed.

  NVIDIA   nvidia-smi rows (index, name, memory): a dedicated card as the driver reports it. A card whose memory the
           driver does not report ("[N/A]", "Not Supported") on Linux ARM64, or named GB10 / DGX Spark, has unified
           memory (DGX Spark): its memory is a share of the RAM (unified_share_mb, the rule of Apple's working set)
  AMD      amdgpu sysfs: mem_info_vram_total / _used (a discrete card). An APU (Strix Halo / Ryzen AI Max gfx1151,
           Strix Point, Phoenix...: a known device id or graphics target, or a KFD topology node with CPU cores and
           SIMDs for this card) also uses the GTT pool (mem_info_gtt_total / _used): its memory is the carve-out plus
           the GTT, whose free part is never more than the RAM available
  Intel    xe: tile*/physical_vram_size_bytes (the total only: the free part is taken as the total); Intel's i915
           backport driver: lmem_total_bytes / lmem_avail_bytes; else xpu-smi (the Level Zero sysman tool) when
           installed; else unknown
  Apple    the working set Metal allows: about 2/3 of the RAM, 3/4 above 36 GB

Untested on real hardware (this computer has one RTX 3070 Laptop): every path but the NVIDIA dedicated card. The
tests use fake sysfs trees, nvidia-smi answers and xpu-smi JSON (tests/unit/llm/backends/test_gpu_cards.py).
Standard library only (the installer loads accelerators.py, which imports this module).
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from typing import Any

DRM = "/sys/class/drm"
KFD_NODES = "/sys/class/kfd/kfd/topology/nodes"
CARD = re.compile(r"^card\d+$")
MB = 1024 * 1024
LARGE_RAM_MB = 36 * 1024
PCI_VENDOR = {"amd": "0x1002", "intel": "0x8086"}
NVIDIA_FIELDS = "index,name,memory.total,memory.used,memory.free"
NVIDIA_UNIFIED_NAMES = ("gb10", "dgx spark")
ARM64 = ("arm64", "aarch64")
# AMD integrated GPUs by PCI device id (a hint beside the KFD topology): Strix Halo (Ryzen AI Max, Radeon 8060S /
# 8050S), Strix Point, Krackan Point, Phoenix 1 / 2, Rembrandt, Raphael, Cezanne, Renoir, Van Gogh, Raven / Picasso
AMD_APU_IDS = {"0x1586", "0x150e", "0x1114", "0x15bf", "0x15c8", "0x1681", "0x164e", "0x1638", "0x1636", "0x163f",
               "0x15dd", "0x15d8"}
# KFD graphics targets of AMD APUs (gfx_target_version: major * 10000 + minor * 100 + stepping)
AMD_APU_TARGETS = {110501: "gfx1151", 110500: "gfx1150", 110502: "gfx1152", 110003: "gfx1103", 100305: "gfx1035",
                   100306: "gfx1036", 90012: "gfx90c"}


@dataclass(frozen=True)
class Card:
    vendor: str                                   # nvidia | amd | intel | apple
    name: str
    index: int                                    # nvidia-smi's index (PCI bus order); the DRM card number otherwise
    total_mb: int = 0
    used_mb: int = 0
    free_mb: int = 0
    known: bool = False                           # the memory was read
    unified: bool = False                         # the memory is the computer's RAM (or a share of it)
    source: str = ""                              # where the memory figures come from
    arch: str = ""                                # gfx1151 and the like, when read

    def to_dict(self) -> dict:
        return asdict(self)


def unified_share_mb(total_ram_mb: int) -> int:
    """The share of the RAM a unified-memory GPU plans with (Apple's working-set rule; DGX Spark uses it too)."""
    return int(total_ram_mb * (0.75 if total_ram_mb > LARGE_RAM_MB else 2 / 3))


def _int(text: str | None) -> int:
    try:
        return int((text or "0").strip())
    except ValueError:
        return 0


def _ram(probe) -> tuple[int, int] | None:
    reader = getattr(probe, "ram_mb", None)
    return reader() if callable(reader) else None


def _shared(probe, vendor: str, name: str, index: int, source: str) -> Card:
    """A unified-memory card: the RAM share, its free part never more than the RAM available."""
    ram = _ram(probe)
    if not ram:
        return Card(vendor, name, index, unified=True, source=source)
    share = unified_share_mb(ram[0])
    free = min(share, ram[1])
    return Card(vendor, name, index, share, share - free, free, True, True, source)


def _drm_cards(probe, vendor: str) -> list[tuple[int, str]]:
    """(card number, its device folder) of the vendor's DRM cards, by card number."""
    found = []
    for card in probe.listdir(DRM):
        device = f"{DRM}/{card}/device"
        if CARD.match(card) and (probe.read(f"{device}/vendor") or "").strip().lower() == PCI_VENDOR[vendor]:
            found.append((int(card[4:]), device))
    return sorted(found)


def _label(probe, device: str, vendor: str) -> str:
    product = (probe.read(f"{device}/product_name") or "").strip()
    device_id = (probe.read(f"{device}/device") or "").strip().lower()
    return product or f"{'AMD' if vendor == 'amd' else 'Intel'} GPU {device_id}".strip()


# --------------------------------------------------------------------------- #
# AMD
# --------------------------------------------------------------------------- #

def _kfd_node(probe, device: str) -> dict[str, int]:
    """The KFD topology properties of this card (matched by its render node), {} when not found."""
    minors = [int(name[7:]) for name in probe.listdir(f"{device}/drm") if re.fullmatch(r"renderD\d+", name)]
    if not minors:
        return {}
    for node in probe.listdir(KFD_NODES):
        properties = {}
        for line in (probe.read(f"{KFD_NODES}/{node}/properties") or "").splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[1].lstrip("-").isdigit():
                properties[parts[0]] = int(parts[1])
        if properties.get("drm_render_minor") in minors:
            return properties
    return {}


def amd_cards(probe) -> list[Card]:
    cards = []
    for number, device in _drm_cards(probe, "amd"):
        vram_total = _int(probe.read(f"{device}/mem_info_vram_total")) // MB
        vram_used = _int(probe.read(f"{device}/mem_info_vram_used")) // MB
        node = _kfd_node(probe, device)
        target = node.get("gfx_target_version", 0)
        arch = AMD_APU_TARGETS.get(target) or (f"gfx{target // 10000}{target // 100 % 100:x}{target % 100:x}"
                                               if target else "")
        device_id = (probe.read(f"{device}/device") or "").strip().lower()
        apu = device_id in AMD_APU_IDS or target in AMD_APU_TARGETS or (
            node.get("cpu_cores_count", 0) > 0 and node.get("simd_count", 0) > 0)
        name = _label(probe, device, "amd")
        gtt_total = _int(probe.read(f"{device}/mem_info_gtt_total")) // MB if apu else 0
        if apu and gtt_total:
            gtt_used = _int(probe.read(f"{device}/mem_info_gtt_used")) // MB
            ram = _ram(probe)
            gtt_free = max(0, gtt_total - gtt_used)
            if ram:
                gtt_free = min(gtt_free, ram[1])
            total = vram_total + gtt_total
            free = max(0, vram_total - vram_used) + gtt_free
            cards.append(Card("amd", name, number, total, total - free, free, True, True,
                              "amdgpu VRAM + GTT", arch))
        elif vram_total:
            cards.append(Card("amd", name, number, vram_total, vram_used, max(0, vram_total - vram_used), True,
                              False, "amdgpu VRAM", arch))
        else:
            cards.append(Card("amd", name, number, unified=apu, arch=arch))
    return cards


# --------------------------------------------------------------------------- #
# Intel
# --------------------------------------------------------------------------- #

def _xpu_smi(probe) -> dict[str, dict[str, int]]:
    """PCI address -> {total_mb, free_mb} from xpu-smi (Level Zero sysman), {} when not installed or unreadable."""
    run = getattr(probe, "run", None)
    if not callable(run) or not probe.which("xpu-smi"):
        return {}
    try:
        listed = json.loads(run(["xpu-smi", "discovery", "-j"]) or "{}")
    except ValueError:
        return {}
    found: dict[str, dict[str, int]] = {}
    for entry in listed.get("device_list") or []:
        if not isinstance(entry, dict) or "device_id" not in entry:
            continue
        try:
            detail = json.loads(run(["xpu-smi", "discovery", "-d", str(entry["device_id"]), "-j"]) or "{}")
        except ValueError:
            continue
        total = _int(str(detail.get("memory_physical_size_byte") or "0")) // MB
        free = _int(str(detail.get("memory_free_size_byte") or "0")) // MB
        address = str(entry.get("pci_bdf_address") or detail.get("pci_bdf_address") or "").lower()
        if total and address:
            found[address] = {"total_mb": total, "free_mb": min(free, total) if free else total}
    return found


def _lmem(probe, card_dir: str, name: str) -> int:
    """An i915 local-memory figure in MB (Intel's backport driver names it with or without "prelim_"), 0 = absent."""
    for prefix in ("", "prelim_"):
        text = probe.read(f"{card_dir}/{prefix}{name}")
        if text:
            return _int(text) // MB
    return 0


# Intel's integrated graphics always sit at this PCI address; its memory is the RAM and no engine plans with it
INTEL_INTEGRATED_SLOT = "0000:00:02.0"


def intel_cards(probe, skip_integrated: bool = False) -> list[Card]:
    """skip_integrated: leave out the integrated GPU whose memory cannot be read (a dedicated card is present: the
    integrated one is not where the engines run, and an "unknown" row for it is only noise)."""
    cards = []
    sysman: dict[str, dict[str, int]] | None = None
    for number, device in _drm_cards(probe, "intel"):
        name = _label(probe, device, "intel")
        card_dir = device.rsplit("/", 1)[0]
        tiles = sum(_int(probe.read(path)) for path in probe.glob(f"{device}/tile*/physical_vram_size_bytes")) // MB
        backport = _lmem(probe, card_dir, "lmem_total_bytes")
        if backport:
            free = min(_lmem(probe, card_dir, "lmem_avail_bytes") or backport, backport)
            cards.append(Card("intel", name, number, backport, backport - free, free, True, False, "i915 lmem"))
            continue
        if tiles:
            cards.append(Card("intel", name, number, tiles, 0, tiles, True, False, "xe (total only)"))
            continue
        if sysman is None:
            sysman = _xpu_smi(probe)
        slot = next((line.split("=", 1)[1].strip().lower() for line in (probe.read(f"{device}/uevent") or "")
                     .splitlines() if line.startswith("PCI_SLOT_NAME=")), "")
        reading = sysman.get(slot)
        if reading:
            total, free = reading["total_mb"], reading["free_mb"]
            cards.append(Card("intel", name, number, total, total - free, free, True, False, "xpu-smi"))
        elif not (skip_integrated and slot == INTEL_INTEGRATED_SLOT):
            cards.append(Card("intel", name, number))
    return cards


# --------------------------------------------------------------------------- #
# NVIDIA, Apple
# --------------------------------------------------------------------------- #

def unified_nvidia(name: str = "", machine: str = "", memory_answer: str = "") -> bool:
    """A unified-memory NVIDIA GPU (DGX Spark, GB10): by its name, or no memory reported on an ARM64 computer."""
    lowered = (name or "").lower()
    if any(hint in lowered for hint in NVIDIA_UNIFIED_NAMES):
        return True
    unreported = not re.fullmatch(r"\s*\d+(?:\.\d+)?\s*", memory_answer or "")
    return bool(memory_answer) and unreported and (machine or "").lower() in ARM64


def nvidia_cards(text: str, probe) -> list[Card]:
    """Cards from `nvidia-smi --query-gpu=index,name,memory.total,memory.used,memory.free --format=csv,noheader,
    nounits`; a row whose memory is not reported is a unified card (unified_nvidia) or one of unknown memory."""
    cards = []
    for line in (text or "").splitlines():
        cells = [cell.strip() for cell in line.split(",")]
        if len(cells) < 5 or not cells[0].isdigit():
            continue
        index, name, total, used, free = int(cells[0]), cells[1], cells[2], cells[3], cells[4]
        try:
            cards.append(Card("nvidia", name, index, int(float(total)), int(float(used)), int(float(free)), True,
                              False, "nvidia-smi"))
        except ValueError:
            if unified_nvidia(name, getattr(probe, "machine", ""), total):
                cards.append(_shared(probe, "nvidia", name, index, "unified memory (RAM share)"))
            else:
                cards.append(Card("nvidia", name, index, source="nvidia-smi"))
    return cards


def apple_card(probe, name: str) -> Card:
    return _shared(probe, "apple", name, 0, "Metal working set")


# --------------------------------------------------------------------------- #
# Together
# --------------------------------------------------------------------------- #

def other_cards(accelerators: list, probe) -> list[Card]:
    """The cards nvidia-smi does not list: AMD, Intel (Linux sysfs, xpu-smi) and Apple."""
    vendors = {a.vendor: a for a in accelerators}
    cards: list[Card] = []
    if "apple" in vendors:
        cards.append(apple_card(probe, vendors["apple"].name))
    if probe.system == "Linux":
        if "amd" in vendors:
            cards += amd_cards(probe)
        if "intel" in vendors:
            dedicated = "nvidia" in vendors or any(card.known and not card.unified for card in cards)
            cards += intel_cards(probe, skip_integrated=dedicated)
    return cards


def read_cards(accelerators: list, probe, nvidia_text: str | None = None) -> list[Card]:
    """Every card: NVIDIA's from nvidia-smi's answer (None = not asked), then the others."""
    cards = nvidia_cards(nvidia_text, probe) if nvidia_text else []
    return cards + other_cards(accelerators, probe)


async def nvidia_text() -> str | None:
    """nvidia-smi's answer for nvidia_cards, None without nvidia-smi or a working driver."""
    from engine.core.platform.os_support import nvidia_smi
    from engine.core.platform.probes import run_quick
    code, output = await run_quick([nvidia_smi(), f"--query-gpu={NVIDIA_FIELDS}", "--format=csv,noheader,nounits"],
                                   timeout=10)
    return output if code == 0 else None


def summary(cards: list[Card]) -> dict[str, Any]:
    """{count, known, total_mb, free_mb, unified} of the cards whose memory is known."""
    known = [card for card in cards if card.known]
    return {"count": len(cards), "known": len(known), "total_mb": sum(c.total_mb for c in known),
            "free_mb": sum(c.free_mb for c in known), "unified": any(c.unified for c in cards)}


__all__ = ["Card", "amd_cards", "apple_card", "intel_cards", "nvidia_cards", "nvidia_text", "other_cards",
           "read_cards", "summary", "unified_nvidia", "unified_share_mb"]
