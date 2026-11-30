"""
The accelerator of a computer and the llama.cpp build chosen for it (engine/llm/backends/llamacpp/accelerators.py,
builds.py, hardware.py), on fake computers: one per vendor and operating system, nothing of this machine read.
"""

from __future__ import annotations

import asyncio
import os
import re
import stat
from dataclasses import replace

import pytest

import engine.llm.backends.llamacpp as lb
from engine.core.settings import LlamaCppSettings
from engine.llm.backends.llamacpp.accelerators import Accelerator, accelerator_memory, detect_accelerators
from engine.llm.backends.llamacpp.builds import Build, choose_build, classify, discover_builds, wanted_backends
from engine.llm.backends.llamacpp.hardware import hardware
from engine.llm.residency.gpu_memory import GpuMemory

GIB = 1024 ** 3


class FakeProbe:
    """A computer made of a dict: path -> file text (folders are the prefixes), plus executables and PATH entries."""

    def __init__(self, system="Linux", machine="x86_64", files=None, executables=(), path=None, env=None,
                 adapters=(), ram=None):
        self.system, self.machine = system, machine
        self.files = dict(files or {})
        self.executables = set(executables)
        self.path = dict(path or {})
        self.env = dict(env or {})
        self.adapters = list(adapters)
        self.ram = ram

    def which(self, name):
        return self.path.get(name)

    def read(self, path):
        return self.files.get(path)

    def listdir(self, path):
        prefix = path.rstrip("/\\") + ("\\" if "\\" in path else "/")
        names = {key[len(prefix):].replace("\\", "/").split("/")[0] for key in [*self.files, *self.executables]
                 if key.startswith(prefix)}
        return sorted(name for name in names if name)

    def exists(self, path):
        return path in self.files or path in self.executables or bool(self.listdir(path))

    def executable(self, path):
        return path in self.executables

    def glob(self, pattern):                      # as the real glob: "*" never crosses a folder separator
        compiled = re.compile("".join(r"[^/\\]*" if part == "*" else re.escape(part)
                                      for part in re.split(r"(\*)", pattern)) + "$")
        return sorted(key for key in [*self.files, *self.executables] if compiled.match(key))

    def windows_adapters(self):
        return self.adapters

    def ram_mb(self):
        return self.ram


def card(index, vendor, device="0x1234", **extra):
    base = f"/sys/class/drm/card{index}/device"
    files = {f"{base}/vendor": f"{vendor}\n", f"{base}/device": f"{device}\n",
             f"/sys/class/drm/card{index}-DP-1/status": "connected\n"}
    files.update({f"{base}/{name}": value for name, value in extra.items()})
    return files


# --------------------------------------------------------------------------- #
# Accelerators, one fake computer per vendor
# --------------------------------------------------------------------------- #

def test_linux_nvidia_takes_the_driver_name_and_prefers_cuda():
    probe = FakeProbe(files={**card(0, "0x10de", "0x249d"),
                             "/proc/driver/nvidia/gpus/0000:01:00.0/information": "Model: \t NVIDIA RTX 4090\nIRQ: 1\n",
                             "/proc/driver/nvidia/version": "NVRM\n",
                             "/usr/share/vulkan/icd.d/nvidia_icd.json": "{}"})
    [gpu] = detect_accelerators(probe)
    assert (gpu.vendor, gpu.name, gpu.backends()) == ("nvidia", "NVIDIA RTX 4090", ("cuda", "vulkan"))
    assert gpu.ready == {"cuda": True, "vulkan": True}


def test_linux_amd_with_rocm_prefers_rocm_and_without_it_vulkan():
    files = {**card(1, "0x1002", "0x744c", product_name="AMD Radeon RX 7900 XTX\n"),
             "/usr/share/vulkan/icd.d/radeon_icd.x86_64.json": "{}"}
    [gpu] = detect_accelerators(FakeProbe(files={**files, "/dev/kfd": ""}))
    assert (gpu.vendor, gpu.name, gpu.backends()) == ("amd", "AMD Radeon RX 7900 XTX", ("rocm", "vulkan"))
    [gpu] = detect_accelerators(FakeProbe(files=files))                     # no /dev/kfd: ROCm's driver missing
    assert gpu.backends() == ("vulkan", "rocm") and gpu.ready == {"rocm": False, "vulkan": True}


def test_linux_intel_with_oneapi_prefers_sycl_and_sits_after_a_discrete_gpu():
    intel = {**card(0, "0x8086", "0x56a0"), "/usr/share/vulkan/icd.d/intel_icd.x86_64.json": "{}"}
    [gpu] = detect_accelerators(FakeProbe(files=intel, env={"ONEAPI_ROOT": "/opt/intel/oneapi"}))
    assert (gpu.vendor, gpu.backends()) == ("intel", ("sycl", "vulkan"))
    [gpu] = detect_accelerators(FakeProbe(files=intel))
    assert gpu.backends() == ("vulkan", "sycl")
    both = detect_accelerators(FakeProbe(files={**intel, **card(1, "0x10de"), "/proc/driver/nvidia/version": ""}))
    assert [a.vendor for a in both] == ["nvidia", "intel"]


def test_two_cards_of_one_vendor_are_counted():
    [gpu] = detect_accelerators(FakeProbe(files={**card(0, "0x1002"), **card(1, "0x1002"), "/dev/kfd": ""}))
    assert gpu.count == 2


def test_macs_get_metal():
    [silicon] = detect_accelerators(FakeProbe(system="Darwin", machine="arm64"))
    assert (silicon.vendor, silicon.name, silicon.backends()) == ("apple", "Apple Silicon", ("metal",))
    [intel_mac] = detect_accelerators(FakeProbe(system="Darwin", machine="x86_64"))
    assert intel_mac.name == "Intel Mac"


@pytest.mark.parametrize("provider, description, vendor, backends", [
    ("NVIDIA", "NVIDIA GeForce RTX 3060", "nvidia", ("cuda", "vulkan")),
    ("Advanced Micro Devices, Inc.", "AMD Radeon RX 6800", "amd", ("rocm", "vulkan")),
    ("Intel Corporation", "Intel(R) Arc(TM) A770 Graphics", "intel", ("sycl", "vulkan")),
])
def test_windows_adapters_from_the_registry(provider, description, vendor, backends):
    system32 = "%SystemRoot%\\System32"
    probe = FakeProbe(system="Windows", adapters=[(provider, description), ("Microsoft", "Basic Display Adapter")],
                      path={"nvidia-smi": "C:\\Windows\\System32\\nvidia-smi.exe"} if vendor == "nvidia" else {},
                      files={f"{system32}\\amdhip64_6.dll": "", f"{system32}\\ze_loader.dll": "",
                             f"{system32}\\vulkan-1.dll": ""})
    [gpu] = detect_accelerators(probe)
    assert (gpu.vendor, gpu.name, gpu.backends()) == (vendor, description, backends)


def test_no_gpu_means_no_accelerator():
    assert detect_accelerators(FakeProbe(files=card(0, "0x1af4"))) == []       # a virtual display only
    assert detect_accelerators(FakeProbe(system="Windows")) == []


# --------------------------------------------------------------------------- #
# Memory of a GPU nvidia-smi does not see
# --------------------------------------------------------------------------- #

def test_amd_vram_from_sysfs():
    probe = FakeProbe(files=card(0, "0x1002", mem_info_vram_total=f"{24 * GIB}\n", mem_info_vram_used=f"{4 * GIB}\n"))
    assert accelerator_memory(detect_accelerators(probe), probe) == GpuMemory(24576, 4096, 20480, True)


def test_apple_unified_memory_share():
    probe = FakeProbe(system="Darwin", machine="arm64", ram=(16384, 9000))
    memory = accelerator_memory(detect_accelerators(probe), probe)
    assert (memory.total_mb, memory.free_mb, memory.available) == (10922, 9000, True)
    large = FakeProbe(system="Darwin", machine="arm64", ram=(65536, 60000))
    assert accelerator_memory(detect_accelerators(large), large).total_mb == 49152


def test_intel_vram_is_unknown():
    probe = FakeProbe(files=card(0, "0x8086"))
    assert accelerator_memory(detect_accelerators(probe), probe) == GpuMemory()


# --------------------------------------------------------------------------- #
# Builds
# --------------------------------------------------------------------------- #

def test_classify_by_libraries_folder_name_homebrew_and_cpu():
    probe = FakeProbe(system="Linux", files={"/b/cuda/libggml-cuda.so": "", "/b/hip/libggml-hip.so": "",
                                             "/b/v/libggml-vulkan.so": "", "/b/s/lib/libggml-sycl.so": "",
                                             "/b/cpu/libggml-cpu-haswell.so": ""})
    assert classify("/b/cuda/llama-server", probe) == ("cuda",)
    assert classify("/b/hip/llama-server", probe) == ("rocm",)
    assert classify("/b/v/llama-server", probe) == ("vulkan",)
    assert classify("/b/s/bin/llama-server", probe) == ("sycl",)              # a cmake install: bin/ + lib/
    assert classify("/b/cpu/llama-server", probe) == ("cpu",)
    assert classify("/x/llama-b6000-bin-ubuntu-vulkan-x64/build/bin/llama-server", probe) == ("vulkan",)
    assert classify("C:\\llama-b6000-bin-win-rocm-10.0-x64\\llama-server.exe", probe) == ("rocm",)
    assert classify("/usr/bin/llama-server", probe) == ()                      # a static build: unknown
    mac = FakeProbe(system="Darwin", machine="arm64")
    assert classify("/opt/homebrew/bin/llama-server", mac) == ("metal",)


def test_discover_keeps_the_path_first_then_folders_three_levels_down_without_duplicates():
    probe = FakeProbe(path={"llama-server": "/usr/bin/llama-server"},
                      executables={"/builds/llama-b5000-bin-ubuntu-vulkan-x64/build/bin/llama-server",
                                   "/builds/too/deep/a/b/llama-server", "/builds/llama-server"},
                      files={"/builds/libggml-cuda.so": ""})
    found = discover_builds(["/builds"], probe, conventional=())
    assert [(b.path, b.source, b.backends, b.version) for b in found] == [
        ("/usr/bin/llama-server", "path", (), 0),
        ("/builds/llama-server", "folder", ("cuda",), 0),
        ("/builds/llama-b5000-bin-ubuntu-vulkan-x64/build/bin/llama-server", "folder", ("vulkan",), 5000)]


def test_package_places_of_each_system():
    mac = FakeProbe(system="Darwin", machine="arm64", executables={"/opt/homebrew/bin/llama-server"})
    assert [(b.source, b.backends) for b in discover_builds([], mac, ())] == [("package", ("metal",))]
    links = "%LOCALAPPDATA%\\Microsoft\\WinGet\\Packages\\ggml.llamacpp_Microsoft.Winget.Source\\llama-server.exe"
    windows = FakeProbe(system="Windows", executables={links},
                        files={"%LOCALAPPDATA%\\Microsoft\\WinGet\\Packages\\ggml.llamacpp_Microsoft.Winget.Source"
                               "\\ggml-vulkan.dll": ""})
    assert [(b.path, b.backends) for b in discover_builds([], windows, ())] == [(links, ("vulkan",))]


def test_the_per_user_opt_folder_and_its_newest_build():
    """Releases unpacked by hand in ~/.local/opt/llama.cpp-b<N>/llama-b<N>/ (no PATH entry) are found, newest first."""
    old, new = ("~/.local/opt/llama.cpp-b11537/llama-b11537/llama-server",
                "~/.local/opt/llama.cpp-b12359/llama-b12359/llama-server")
    cuda = {os.path.expanduser(path).rsplit("/", 1)[0] + "/libggml-cuda.so": "" for path in (old, new)}
    probe = FakeProbe(executables={old, new}, files=cuda)
    found = discover_builds([], probe, conventional=())
    assert [(b.path, b.source, b.backends, b.version) for b in found] == [
        (old, "package", ("cuda",), 11537), (new, "package", ("cuda",), 12359)]
    assert choose_build(found, [NVIDIA]).build.path == new

NVIDIA = Accelerator("nvidia", "RTX", 1, {"cuda": True, "vulkan": True})
AMD_NO_ROCM = Accelerator("amd", "RX", 1, {"rocm": False, "vulkan": True})
APPLE = Accelerator("apple", "Apple Silicon", 1, {"metal": True})


def test_wanted_backends():
    assert wanted_backends([NVIDIA]) == ["cuda", "vulkan", "cpu"]
    assert wanted_backends([AMD_NO_ROCM]) == ["vulkan", "rocm", "cpu"]
    assert wanted_backends([]) == []
    assert wanted_backends([NVIDIA], "Vulkan") == ["vulkan"]
    assert wanted_backends([NVIDIA], "typo") == ["cuda", "vulkan", "cpu"]   # an unknown value counts as auto


def test_the_old_pick_stays_when_it_fits_or_is_unknown():
    path_cuda = Build("/usr/bin/llama-server", ("cuda",), "path")
    folder_cuda = Build("/b/llama-b9000/llama-server", ("cuda",), "folder", 9000)
    assert choose_build([path_cuda, folder_cuda], [NVIDIA]).build is path_cuda
    unknown = Build("/usr/bin/llama-server", (), "path")
    choice = choose_build([unknown, folder_cuda], [NVIDIA])
    assert choice.build is unknown and choice.backend == "" and not choice.matches
    assert choice.missing is None                                  # a CUDA build is there: nothing to fetch
    assert choose_build([unknown, folder_cuda], [NVIDIA], "cuda").build is folder_cuda   # a set backend wins


def test_a_known_mismatch_gives_way_to_the_newest_matching_build():
    path_cpu = Build("/usr/bin/llama-server", ("cpu",), "path")
    old = Build("/b/llama-b8000/llama-server", ("cuda",), "folder", 8000)
    new = Build("/b/llama-b9000/llama-server", ("cuda",), "folder", 9000)
    choice = choose_build([path_cpu, old, new], [NVIDIA])
    assert (choice.build, choice.backend, choice.matches, choice.missing) == (new, "cuda", True, None)


def test_a_second_best_build_is_used_and_the_best_one_named():
    vulkan = Build("/b/vulkan/llama-server", ("vulkan",), "folder")
    choice = choose_build([vulkan], [NVIDIA], system="Linux")
    assert (choice.build, choice.backend, choice.wanted, choice.matches) == (vulkan, "vulkan", "cuda", False)
    assert choice.missing["backend"] == "cuda" and "ubuntu-cuda" in choice.missing["asset"]
    assert choice.missing["releases_url"] == "https://github.com/ggml-org/llama.cpp/releases"


def test_missing_builds_are_named_per_system():
    none_found = choose_build([], [AMD_NO_ROCM], system="Windows")
    assert none_found.build is None and none_found.missing["asset"] == "llama-b<N>-bin-win-vulkan-x64.zip"
    mac = choose_build([], [APPLE], system="Darwin")
    assert mac.missing["package"] == "brew install llama.cpp" and "macos-arm64" in mac.missing["asset"]
    assert choose_build([], [], system="Linux").missing["asset"] == "llama-b<N>-bin-ubuntu-x64.tar.gz"


def test_a_set_preference_picks_that_backend():
    cuda = Build("/b/cuda/llama-server", ("cuda",), "folder")
    vulkan = Build("/b/vulkan/llama-server", ("vulkan",), "folder")
    choice = choose_build([cuda, vulkan], [NVIDIA], "vulkan")
    assert (choice.build, choice.matches) == (vulkan, True)


def test_nothing_matching_keeps_the_first_build_as_before():
    rocm = Build("/usr/bin/llama-server", ("rocm",), "path")
    choice = choose_build([rocm], [NVIDIA])
    assert choice.build is rocm and choice.missing["backend"] == "cuda"


# --------------------------------------------------------------------------- #
# The backend
# --------------------------------------------------------------------------- #

def test_hardware_of_a_configured_binary_is_that_build():
    probe = FakeProbe(files={**card(0, "0x1002"), "/dev/kfd": "", "/opt/b/libggml-vulkan.so": ""})
    found = hardware(replace(LlamaCppSettings(), binary="/opt/b/llama-server"), probe.which, (), "/opt/b/llama-server",
                     probe=probe)
    view = found.to_dict()
    assert (view["binary"], view["backend"], view["wanted"], view["configured"]) == (
        "/opt/b/llama-server", "vulkan", "rocm", True)
    assert view["accelerators"][0]["vendor"] == "amd" and view["missing"]["backend"] == "rocm"


def test_backend_binary_and_status_carry_the_choice(tmp_path, monkeypatch):
    monkeypatch.setattr(lb.process, "CONVENTIONAL_BINARIES", ())
    monkeypatch.setattr("engine.llm.backends.llamacpp.builds.PACKAGE_PLACES", {})              # never a build installed on this computer
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    server = tmp_path / "llama-server"
    server.write_text("#!/bin/sh\necho usage\n")
    server.chmod(server.stat().st_mode | stat.S_IEXEC)
    backend = lb.LlamaCppBackend(replace(LlamaCppSettings(), binary=""), None, tmp_path / "data",
                                 which=lambda name: str(server) if name == "llama-server" else None)
    assert backend.binary() == str(server)
    status = asyncio.run(backend.status([]))
    assert status["binary"] == str(server) and status["hardware"]["binary"] == str(server)
    assert status["hardware"]["builds"][0]["source"] == "path"
    nothing = lb.LlamaCppBackend(replace(LlamaCppSettings(), binary=""), None, tmp_path / "data2", which=lambda n: None)
    assert nothing.binary() is None


def test_backend_gpu_falls_back_to_the_accelerator_memory(tmp_path, monkeypatch):
    import engine.llm.backends.llamacpp.accelerators as accelerators
    import engine.llm.residency.memory_planner as planner

    async def no_nvidia():
        return GpuMemory()
    monkeypatch.setattr(planner, "query_gpu_memory", no_nvidia)
    monkeypatch.setattr(accelerators, "accelerator_memory", lambda found: GpuMemory(10922, 0, 10922, True)
                        if [a.vendor for a in found] == ["apple"] else GpuMemory())
    backend = lb.LlamaCppBackend(replace(LlamaCppSettings(), binary=""), None, tmp_path, which=lambda n: None)
    monkeypatch.setattr(backend, "hardware", lambda refresh=False: type("H", (), {"accelerators": [APPLE]})())
    assert asyncio.run(backend._gpu()) == GpuMemory(10922, 0, 10922, True)
