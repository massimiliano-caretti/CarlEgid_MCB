"""
The accelerators of this computer that a llama.cpp build can drive, and which build backends suit each one:

  NVIDIA   cuda, then vulkan               driver: nvidia-smi or /proc/driver/nvidia
  AMD      rocm (HIP), then vulkan         ROCm: /dev/kfd (Linux), the HIP runtime of the driver or HIP_PATH (Windows)
  Intel    sycl (oneAPI), then vulkan      oneAPI: ONEAPI_ROOT, /opt/intel/oneapi, sycl-ls, Level Zero (Windows)
  Apple    metal                           every Mac (Apple Silicon: unified memory)

Vulkan counts as ready when the vendor's Vulkan driver (ICD) is installed. Linux reads /sys/class/drm (PCI vendor of
each card), Windows the display adapters of the registry, macOS the CPU architecture. Only reads (host_probe.py).
The memory of a GPU that nvidia-smi does not see (accelerator_memory): AMD's VRAM from amdgpu's sysfs counters, an
Apple GPU's share of the unified memory (the working-set limit Metal applies: about 2/3 of the RAM, 3/4 above 36 GB).
Intel's VRAM is not readable without a vendor tool: unknown (the backend then plans only with llamacpp.n_cpu_moe).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from engine.llm.backends.llamacpp.host_probe import HostProbe
from engine.llm.residency.gpu_memory import GpuMemory

PCI_VENDORS = {"0x10de": "nvidia", "0x1002": "amd", "0x8086": "intel"}
VENDOR_LABELS = {"nvidia": "NVIDIA", "amd": "AMD", "intel": "Intel", "apple": "Apple"}
# Build backends in the order they are preferred for each vendor (the vendor's own API first, then Vulkan)
VENDOR_BACKENDS = {"nvidia": ("cuda", "vulkan"), "amd": ("rocm", "vulkan"), "intel": ("sycl", "vulkan"),
                   "apple": ("metal",)}
VENDOR_ORDER = ("nvidia", "amd", "apple", "intel")    # a discrete GPU before an integrated Intel one
VULKAN_ICD_DIRS = ("/usr/share/vulkan/icd.d", "/etc/vulkan/icd.d", "/usr/local/share/vulkan/icd.d")
VULKAN_ICD_NAMES = {"nvidia": ("nvidia",), "amd": ("radeon", "amd"), "intel": ("intel",)}
DRM = "/sys/class/drm"
CARD = re.compile(r"^card\d+$")
SYSTEM32 = "%SystemRoot%\\System32"
MB = 1024 * 1024
APPLE_LARGE_RAM_MB = 36 * 1024


@dataclass(frozen=True)
class Accelerator:
    vendor: str                                   # nvidia | amd | intel | apple
    name: str
    count: int = 1                                # cards of this vendor
    ready: dict[str, bool] = field(default_factory=dict)   # backend -> its runtime is installed

    def backends(self) -> tuple[str, ...]:
        """The vendor's backends, those whose runtime is installed first (each group in the preferred order)."""
        order = VENDOR_BACKENDS.get(self.vendor, ())
        return tuple([b for b in order if self.ready.get(b)] + [b for b in order if not self.ready.get(b)])

    def to_dict(self) -> dict:
        return {"vendor": self.vendor, "label": VENDOR_LABELS.get(self.vendor, self.vendor), "name": self.name,
                "count": self.count, "backends": list(self.backends()), "ready": dict(self.ready)}


# --------------------------------------------------------------------------- #
# Detection
# --------------------------------------------------------------------------- #

def detect_accelerators(probe: HostProbe | None = None) -> list[Accelerator]:
    """One entry per vendor found, in VENDOR_ORDER; [] = CPU only."""
    probe = probe or HostProbe()
    if probe.system == "Darwin":
        return [_apple(probe)]
    cards = _windows_cards(probe) if probe.system == "Windows" else _linux_cards(probe)
    if probe.system == "Linux" and "nvidia" in cards:
        named = _nvidia_models(probe)             # the driver's own names, in place of the PCI device ids
        cards["nvidia"] = named[:len(cards["nvidia"])] + cards["nvidia"][len(named):]
    if "nvidia" not in cards and _nvidia_driver(probe):
        cards["nvidia"] = _nvidia_models(probe) or ["NVIDIA GPU"]
    found = [Accelerator(vendor, names[0], len(names), _ready(vendor, probe)) for vendor, names in cards.items()]
    return sorted(found, key=lambda a: VENDOR_ORDER.index(a.vendor))


def _apple(probe: HostProbe) -> Accelerator:
    silicon = probe.machine in ("arm64", "aarch64")
    return Accelerator("apple", "Apple Silicon" if silicon else "Intel Mac", 1, {"metal": True})


def _linux_cards(probe: HostProbe) -> dict[str, list[str]]:
    cards: dict[str, list[str]] = {}
    for card in probe.listdir(DRM):
        if not CARD.match(card):
            continue                              # card0-DP-1 and the like are connectors
        device = f"{DRM}/{card}/device"
        vendor = PCI_VENDORS.get((probe.read(f"{device}/vendor") or "").strip().lower())
        if vendor is None:
            continue
        product = (probe.read(f"{device}/product_name") or "").strip()
        device_id = (probe.read(f"{device}/device") or "").strip().lower()
        cards.setdefault(vendor, []).append(product or f"{VENDOR_LABELS[vendor]} GPU {device_id}".strip())
    return cards


def _windows_cards(probe: HostProbe) -> dict[str, list[str]]:
    cards: dict[str, list[str]] = {}
    for provider, description in probe.windows_adapters():
        text = f"{provider} {description}".lower()
        vendor = ("nvidia" if "nvidia" in text else "amd" if ("amd" in text or "advanced micro" in text
                                                              or "radeon" in text) else
                  "intel" if "intel" in text else None)
        if vendor:
            cards.setdefault(vendor, []).append(description or VENDOR_LABELS[vendor])
    return cards


def _nvidia_models(probe: HostProbe) -> list[str]:
    """The "Model:" line of each GPU in /proc/driver/nvidia/gpus/*/information (Linux, the proprietary driver)."""
    names = []
    for path in probe.glob("/proc/driver/nvidia/gpus/*/information"):
        for line in (probe.read(path) or "").splitlines():
            if line.lower().startswith("model:"):
                names.append(line.split(":", 1)[1].strip())
    return [name for name in names if name]


def _nvidia_driver(probe: HostProbe) -> bool:
    return bool(probe.which("nvidia-smi")) or probe.exists("/proc/driver/nvidia/version") or (
        probe.system == "Windows" and probe.exists("%ProgramFiles%\\NVIDIA Corporation\\NVSMI\\nvidia-smi.exe"))


def _ready(vendor: str, probe: HostProbe) -> dict[str, bool]:
    """backend -> its runtime is installed, for every backend of the vendor."""
    windows = probe.system == "Windows"
    checks = {
        "cuda": lambda: _nvidia_driver(probe),
        "rocm": lambda: (bool(probe.env.get("HIP_PATH")) or bool(probe.glob(f"{SYSTEM32}\\amdhip64*.dll")))
        if windows else probe.exists("/dev/kfd"),
        "sycl": lambda: bool(probe.env.get("ONEAPI_ROOT")) or (
            probe.exists(f"{SYSTEM32}\\ze_loader.dll") if windows
            else probe.exists("/opt/intel/oneapi") or bool(probe.which("sycl-ls"))),
        "vulkan": lambda: probe.exists(f"{SYSTEM32}\\vulkan-1.dll") if windows else _vulkan_icd(vendor, probe),
    }
    return {backend: bool(checks[backend]()) for backend in VENDOR_BACKENDS[vendor] if backend in checks}


def _vulkan_icd(vendor: str, probe: HostProbe) -> bool:
    names = VULKAN_ICD_NAMES.get(vendor, ())
    return any(any(name in entry.lower() for name in names) and entry.endswith(".json")
               for folder in VULKAN_ICD_DIRS for entry in probe.listdir(folder))


# --------------------------------------------------------------------------- #
# Memory of a GPU nvidia-smi does not see
# --------------------------------------------------------------------------- #

def accelerator_memory(accelerators: list[Accelerator], probe: HostProbe | None = None) -> GpuMemory:
    """The memory llama.cpp can use on an AMD or Apple GPU; GpuMemory() (not available) when it is not readable."""
    probe = probe or HostProbe()
    vendors = {a.vendor for a in accelerators}
    if "amd" in vendors and probe.system == "Linux":
        total = used = 0
        for card in probe.listdir(DRM):
            device = f"{DRM}/{card}/device"
            if not CARD.match(card) or (probe.read(f"{device}/vendor") or "").strip().lower() != "0x1002":
                continue
            total += _int(probe.read(f"{device}/mem_info_vram_total")) // MB
            used += _int(probe.read(f"{device}/mem_info_vram_used")) // MB
        if total:
            return GpuMemory(total, used, max(0, total - used), True)
    if "apple" in vendors:
        ram = probe.ram_mb()
        if ram:
            total_ram, available = ram
            share = int(total_ram * (0.75 if total_ram > APPLE_LARGE_RAM_MB else 2 / 3))
            free = min(share, available)
            return GpuMemory(share, share - free, free, True)
    return GpuMemory()


def _int(text: str | None) -> int:
    try:
        return int((text or "0").strip())
    except ValueError:
        return 0
