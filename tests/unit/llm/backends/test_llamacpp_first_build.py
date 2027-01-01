"""
STR-1: the llama.cpp engine for this card, at install and at first start. The release scheme of today (the "latest"
release is a versioned one pointing at its b<N> build in nightly-tag.txt), the ARM64 builds (DGX Spark), the CUDA
version the driver runs and the CUDA runtime only when the computer lacks it (updates.py); whether this computer needs
a build and which one (hardware.py); the installer's ONE line (scripts/install/llamacpp_step.py, setup_carlegid.py);
GET /api/llamacpp/hardware. Fake computers and fake releases: nothing is downloaded, GitHub is never asked.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from argparse import Namespace
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.core.settings import LlamaCppSettings
from engine.llm.backends.llamacpp import updates
from engine.llm.backends.llamacpp.accelerators import Accelerator
from engine.llm.backends.llamacpp.builds import Build, BuildChoice
from engine.llm.backends.llamacpp.hardware import computer_offer, hardware, needs_build
from tests.unit.llm.backends.test_llamacpp_hardware import FakeProbe, card

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "scripts" / "install"))
import llamacpp_step  # noqa: E402

NVIDIA = Accelerator("nvidia", "NVIDIA RTX 4090", ("cuda", "vulkan"))
SMI = "| NVIDIA-SMI 550.54   Driver Version: 550.54   CUDA Version: 12.4 |\n"


def asset(name, size=100):
    return {"name": name, "size": size, "browser_download_url": f"https://example.invalid/{name}"}


BUILD = {"tag_name": "b8000", "html_url": "h", "published_at": "p", "assets": [
    asset("llama-b8000-bin-ubuntu-cuda-12.4-x64.tar.gz", 300),
    asset("llama-b8000-bin-ubuntu-cuda-13.1-x64.tar.gz", 310),
    asset("cudart-llama-b8000-bin-ubuntu-cuda-12.4-x64.tar.gz", 500),
    asset("cudart-llama-b8000-bin-ubuntu-cuda-13.1-x64.tar.gz", 520),
    asset("llama-b8000-bin-ubuntu-cuda-13.1-arm64.tar.gz", 280), asset("llama-b8000-bin-ubuntu-arm64.tar.gz", 40),
    asset("llama-b8000-bin-ubuntu-vulkan-x64.tar.gz", 60), asset("llama-b8000-bin-ubuntu-x64.tar.gz", 30),
    asset("llama-b8000-bin-win-cpu-arm64.zip", 20)]}
VERSIONED = {"tag_name": "v1.1.1", "assets": [asset("nightly-tag.txt", 6)]}


def fake_github(**pages):
    def fetch(url):
        for key, page in pages.items():
            if url.endswith(key):
                return page
        raise OSError(f"not faked: {url}")
    return fetch


# --------------------------------------------------------------------------- #
# The release and the offer
# --------------------------------------------------------------------------- #

def test_a_versioned_latest_release_leads_to_its_build_through_nightly_tag():
    read = []
    release = updates.latest_release(fake_github(latest=VERSIONED, b8000=BUILD),
                                     lambda url: read.append(url) or "b8000\n")
    assert (release["tag"], release["number"], release["version"]) == ("b8000", 8000, "v1.1.1")
    assert read == ["https://example.invalid/nightly-tag.txt"] and len(release["assets"]) == 9
    listed = updates.latest_release(fake_github(latest=VERSIONED, **{"per_page=30": [
        {"tag_name": "v1.1.0", "assets": []}, {"tag_name": "b7999", "draft": True, "assets": BUILD["assets"]}, BUILD]}),
        lambda url: "not a tag")
    assert listed["tag"] == "b8000"                         # the pointer unreadable: the newest b<N> listed
    assert updates.latest_release(fake_github(latest=BUILD))["version"] == ""   # the old scheme, as before


def test_the_cuda_build_follows_the_driver_and_the_processor():
    release = updates.latest_release(fake_github(latest=BUILD))
    newest = updates.offer(release, "cuda", "Linux")
    assert newest["cuda"] == "13.1" and newest["bytes"] == 310
    driver = updates.offer(release, "cuda", "Linux", cuda_max=updates.driver_cuda(SMI))
    assert driver["cuda"] == "12.4" and [a["name"] for a in driver["assets"]] == [
        "llama-b8000-bin-ubuntu-cuda-12.4-x64.tar.gz"]
    runtime = updates.offer(release, "cuda", "Linux", cuda_max="12.4", runtime=True)
    assert [a["name"] for a in runtime["assets"]][1] == "cudart-llama-b8000-bin-ubuntu-cuda-12.4-x64.tar.gz"
    assert runtime["bytes"] == 800
    assert updates.offer(release, "cuda", "Linux", cuda_max="11.8") is None      # too old a driver: no CUDA build
    spark = updates.first_offer(release, ["cuda", "vulkan", "cpu"], "Linux", machine="aarch64")
    assert spark["assets"][0]["name"] == "llama-b8000-bin-ubuntu-cuda-13.1-arm64.tar.gz"
    assert updates.offer(release, "cpu", "Linux", machine="aarch64")["bytes"] == 40
    assert updates.offer(release, "cpu", "Windows", machine="ARM64")["bytes"] == 20
    assert updates.offer(release, "vulkan", "Linux", machine="aarch64") is None   # not in this release
    assert updates.first_offer(release, ["rocm"], "Linux") is None
    assert updates.driver_cuda("no header") == ""


def test_the_cuda_runtime_is_looked_for_where_linux_keeps_it(tmp_path):
    (tmp_path / "libcudart.so.12.4.127").write_text("")
    assert not updates.cuda_runtime_present("12", (str(tmp_path),))            # cuBLAS missing
    (tmp_path / "libcublas.so.12").write_text("")
    assert updates.cuda_runtime_present("12", (), extra=str(tmp_path))
    assert not updates.cuda_runtime_present("13", (str(tmp_path),)) and not updates.cuda_runtime_present("")


def test_a_folder_that_already_holds_a_build_is_never_written_into(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setattr(updates.sys, "platform", "linux")
    proposal = updates.offer({"tag": "b8000", "number": 8000, "assets": [
        {"name": "llama-b8000-bin-ubuntu-x64.tar.gz", "size": 5, "url": "file:///nowhere", "digest": ""}]}, "cpu",
        "Linux")
    server = Path(proposal["target"]) / "build" / "bin" / "llama-server"
    server.parent.mkdir(parents=True)
    server.write_text("in use")
    with pytest.raises(updates.UpdateError, match="already installed"):
        updates.install(proposal, 5)
    assert server.read_text() == "in use"


# --------------------------------------------------------------------------- #
# Does this computer need a build, and which one
# --------------------------------------------------------------------------- #

def choice(build=None, backend="", wanted="cuda"):
    return BuildChoice(build=build, backend=backend, wanted=wanted, builds=[build] if build else [])


def test_needs_build_when_none_suits_a_gpu_never_when_the_binary_is_set():
    cpu = Build("/usr/bin/llama-server", ("cpu",), "path")
    vulkan = Build("/b/llama-server", ("vulkan",), "folder")
    assert needs_build(choice(), [NVIDIA], False) and needs_build(choice(), [], False)
    assert needs_build(choice(cpu, "cpu"), [NVIDIA], False)              # a CPU build beside an NVIDIA card
    assert not needs_build(choice(vulkan, "vulkan"), [NVIDIA], False)    # a slower GPU build: offered, not missing
    assert not needs_build(choice(cpu, "cpu", "cpu"), [], False)         # no GPU: the CPU build is the right one
    assert not needs_build(choice(), [NVIDIA], True)


def test_the_offer_for_this_computer_asks_the_driver_and_adds_the_runtime_only_when_missing(monkeypatch):
    release = updates.latest_release(fake_github(latest=BUILD))
    probe = SimpleNamespace(run=lambda args: SMI if args == ["nvidia-smi"] else None, env={})
    found = SimpleNamespace(choice=choice(), system="Linux", machine="x86_64", accelerators=[NVIDIA],
                            preference="auto")
    monkeypatch.setattr(updates, "cuda_runtime_present", lambda major, extra="": True)
    assert [a["name"] for a in computer_offer(release, found, probe)["assets"]] == [
        "llama-b8000-bin-ubuntu-cuda-12.4-x64.tar.gz"]
    monkeypatch.setattr(updates, "cuda_runtime_present", lambda major, extra="": False)
    assert len(computer_offer(release, found, probe)["assets"]) == 2
    cpu_only = SimpleNamespace(choice=choice(wanted="cpu"), system="Linux")
    assert computer_offer(release, cpu_only)["assets"][0]["name"] == "llama-b8000-bin-ubuntu-x64.tar.gz"


# --------------------------------------------------------------------------- #
# The installer's line
# --------------------------------------------------------------------------- #

SETTINGS = """server:
  binary: "/not/this"
llamacpp:                              # comment
  binary: "~/llama/llama-server"       # the owner's
  accelerator: vulkan
  local_models:
    binary: nested
  build_dirs:
    - /opt/a     # one
    - "~/b"
other:
  accelerator: cuda
"""


def test_the_settings_are_read_without_yaml():
    found = llamacpp_step.llamacpp_settings(SETTINGS)
    assert (found.binary, found.accelerator, found.build_dirs) == ("~/llama/llama-server", "vulkan", ["/opt/a", "~/b"])
    inline = llamacpp_step.llamacpp_settings("llamacpp:\n  build_dirs: ['/x', \"/y\"]\n  binary: ''\n")
    assert (inline.binary, inline.accelerator, inline.build_dirs) == ("", "auto", ["/x", "/y"])


def linux_nvidia(**extra):
    files = {**card(0, "0x10de", "0x2684"), "/proc/driver/nvidia/version": "NVRM\n",
             "/proc/driver/nvidia/gpus/0000:01:00.0/information": "Model: \t NVIDIA RTX 4090\n"}
    probe = FakeProbe(files=files, path={"nvidia-smi": "/usr/bin/nvidia-smi"}, **extra)
    probe.run = lambda args, timeout=10.0: SMI if args == ["nvidia-smi"] else None
    return probe


def test_the_plan_line_names_the_build_its_size_and_licence(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setattr(updates, "cuda_runtime_present", lambda major, extra="": False)
    release = updates.latest_release(fake_github(latest=BUILD))
    plan = llamacpp_step.plan_llamacpp("", linux_nvidia(), lambda: release)
    assert plan.title == ("llama.cpp b8000 for NVIDIA RTX 4090 (CUDA 12.4 with its CUDA runtime): the official build, "
                          f"licence MIT, into {tmp_path}/carlegid/llama.cpp/b8000")
    assert plan.download_gb == round(800 / 1024 ** 3, 2) and plan.offer["bytes"] == 800
    in_settings = "llamacpp:\n  binary: /x/llama-server\n"
    assert llamacpp_step.plan_llamacpp(in_settings, linux_nvidia(), lambda: release) is None

    def offline():
        raise OSError("no network")
    unread = llamacpp_step.plan_llamacpp("", linux_nvidia(), offline)
    assert unread.offer is None and unread.download_gb == 0 and "could not be read (no network)" in unread.title
    none = llamacpp_step.plan_llamacpp("", linux_nvidia(), lambda: {**release, "assets": []})
    assert none.offer is None and "has no build for this computer" in none.title
    llamacpp_step.install(none)                             # nothing to fetch: nothing done


def test_a_failed_install_reads_as_the_installer_error(monkeypatch):
    def refuse(offer, size):
        raise updates.UpdateError("its SHA-256 differs")
    monkeypatch.setattr(updates, "install", refuse)
    with pytest.raises(RuntimeError, match="llama.cpp: its SHA-256 differs"):
        llamacpp_step.install(llamacpp_step.LlamaCppPlan("t", 0.1, {"bytes": 1}))


def test_the_installer_python_runs_only_the_standard_library_modules():
    blocked = ("httpx", "yaml", "pydantic", "fastapi", "numpy")
    code = f"""
import importlib.abc, sys
class Block(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] in {blocked!r}:
            raise ImportError("blocked: " + name)
sys.meta_path.insert(0, Block())
sys.path.insert(0, {str(ROOT / "scripts" / "install")!r})
import llamacpp_step
hardware = llamacpp_step.engine_module("engine.llm.backends.llamacpp.hardware")
updates = llamacpp_step.engine_module("engine.llm.backends.llamacpp.updates")
loaded = sorted(name for name in sys.modules if name.split(".")[0] in {blocked!r})
print(hardware.needs_build.__name__, updates.LICENCE, loaded)
"""
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60, cwd=ROOT)
    assert done.returncode == 0, done.stderr[-2000:]
    assert done.stdout.split() == ["needs_build", "MIT", "[]"]


def load_setup():
    spec = importlib.util.spec_from_file_location("setup_carlegid", ROOT / "scripts" / "install" / "setup_carlegid.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["setup_carlegid"] = module
    spec.loader.exec_module(module)
    return module


def test_the_one_plan_gets_one_line_unless_asked_not_to(monkeypatch, tmp_path):
    setup = load_setup()
    monkeypatch.setattr(setup, "LOCAL_SETTINGS", tmp_path / "settings.local.yaml")
    plan = llamacpp_step.LlamaCppPlan("llama.cpp b8000 for RTX (CUDA 12.4): the official build", 0.5, {"bytes": 1})
    monkeypatch.setattr(llamacpp_step, "plan_llamacpp", lambda text: plan)
    installed = []
    monkeypatch.setattr(llamacpp_step, "install", lambda found: installed.append(found))
    [step] = setup.llamacpp_steps(None)
    assert (step.title, step.download_gb) == (plan.title, 0.5)
    step.run()
    assert installed == [plan]
    monkeypatch.setattr(llamacpp_step, "plan_llamacpp", lambda text: None)
    assert setup.llamacpp_steps(None) == []

    def broken(text):
        raise KeyError("odd settings")
    monkeypatch.setattr(llamacpp_step, "plan_llamacpp", broken)
    [line] = setup.llamacpp_steps(None)
    assert line.title.startswith("llama.cpp: not checked here") and line.download_gb == 0
    monkeypatch.setattr(setup, "llamacpp_steps", lambda facts: [setup.Step("LLAMA", lambda: None)])
    for name in ("playwright_folder", "installed_models", "conda_envs"):
        monkeypatch.setattr(setup, name, lambda *args: set() if name != "playwright_folder" else Path("/nowhere"))
    facts = setup.Facts(system="Linux", machine="x86_64", ram_gb=32.0, disk_free_gb=200.0, gpu="nvidia", vram_gb=8.0,
                        conda="/c/bin/conda", has={"git": True, "bwrap": True, "ollama": True}, envs=set())
    base = {"no_models": True, "model": None, "no_browser_runtime": True, "no_start": True, "profile": "full"}
    assert "LLAMA" in [s.title for s in setup.plan(facts, Namespace(**base))]
    assert "LLAMA" not in [s.title for s in setup.plan(facts, Namespace(**base, no_llamacpp=True))]
    seen = []
    monkeypatch.setattr(setup, "detect", lambda conda: facts)
    monkeypatch.setattr(setup, "plan", lambda f, o: seen.append(o.no_llamacpp) or [])
    monkeypatch.setattr(setup, "release_signature", lambda root=None: (True, ""))
    assert setup.main(["--conda", "/c/bin/conda", "--dry-run", "--no-llamacpp"]) == 0 and seen == [True]


# --------------------------------------------------------------------------- #
# GET /api/llamacpp/hardware
# --------------------------------------------------------------------------- #

def test_the_hardware_route_reads_every_card(isolated_settings, tmp_path, monkeypatch):
    from engine.llm.backends import llamacpp as lb
    from tests.unit.api.test_web_contracts_owner_devices import _client, _ok

    monkeypatch.setattr(lb.process, "CONVENTIONAL_BINARIES", ())
    monkeypatch.setattr("engine.llm.backends.llamacpp.builds.PACKAGE_PLACES", {})
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    backend = lb.LlamaCppBackend(replace(LlamaCppSettings(), binary=""), None, tmp_path / "data", which=lambda n: None)
    probe = linux_nvidia()
    monkeypatch.setattr(backend, "hardware", lambda refresh=False: hardware(backend._settings, probe.which, (), None,
                                                                            probe))

    async def cards(accelerators=None):
        from engine.llm.backends.llamacpp.gpu_cards import nvidia_cards
        return nvidia_cards("0, NVIDIA RTX 4090, 24564, 64, 24500\n1, NVIDIA RTX 4090, 24564, 64, 24500\n", probe)
    monkeypatch.setattr(backend, "gpu_cards", cards)
    with _client() as client:
        client.app.state.services.llamacpp = backend
        view = _ok(client.get("/api/llamacpp/hardware"))
    assert view["needs_build"] is True and view["accelerators"][0]["vendor"] == "nvidia"
    assert [c["free_mb"] for c in view["cards"]] == [24500, 24500] and view["split"]["main"] == 0
    assert json.dumps(view)                                  # one plain JSON answer
