"""
The installer's llama.cpp step (STR-1, 2026-12-09, for scripts/install/setup_carlegid.py): when this computer has no
usable llama.cpp build for its graphics card, the ONE plan gets ONE more line, the official llama.cpp build for this
card with its size and its licence (MIT); it is fetched with the rest after the ONE question.

  plan_llamacpp(settings_text)   None when a usable build is here or llamacpp.binary is set (no line); else a
                                 LlamaCppPlan: the line, the download size and the offer (None when there is nothing
                                 to fetch: no network, or no official build for this computer, and the line says so)
  install(plan)                  the confirmed build into the per-user folder (updates.managed_root()), where the
                                 engine finds it by itself; checked against the SHA-256 the release lists; a build
                                 already there is never replaced

The engine's own code decides (engine/llm/backends/llamacpp: accelerators.py, gpu_cards.py, builds.py, hardware.py,
updates.py, all standard library): engine_module loads those modules even where the packages' __init__ files cannot
run (the installer's Python lacks CarlEgid's packages). The release is read from api.github.com while the plan is made
(its list of files and sizes); nothing is downloaded before the owner's yes.
"""

from __future__ import annotations

import importlib
import os
import sys
import types
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[2]
PACKAGES = ("engine", "engine.llm", "engine.llm.backends", "engine.llm.backends.llamacpp", "engine.llm.residency")
CONVENTIONAL = ("~/llama.cpp/build/bin/llama-server", "~/llama.cpp/llama-server")
BACKEND_NAMES = {"cuda": "CUDA", "rocm": "ROCm", "vulkan": "Vulkan", "sycl": "SYCL (oneAPI)", "metal": "Metal",
                 "openvino": "OpenVINO", "cpu": "CPU"}
GB = 1024 ** 3


@dataclass
class LlamaCppPlan:
    title: str                                   # the plan's line
    download_gb: float = 0.0
    offer: dict[str, Any] | None = None          # updates.offer(): None = nothing to fetch


def engine_module(name: str, root: Path = ROOT):
    """An engine module of the llama.cpp backend. The packages are imported as usual where they can be (CarlEgid's
    environment); otherwise each one is an empty package pointing at its folder, so that only the standard-library
    modules asked for run."""
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    try:
        return importlib.import_module(name)
    except ImportError:
        pass
    for package in PACKAGES:
        if not isinstance(getattr(sys.modules.get(package), "__path__", None), list):
            module = types.ModuleType(package)
            module.__path__ = [str(root.joinpath(*package.split(".")))]
            sys.modules[package] = module
    return importlib.import_module(name)


def llamacpp_settings(text: str) -> types.SimpleNamespace:
    """binary, accelerator and build_dirs of the llamacpp section of a settings file (a plain reading: no YAML)."""
    found: dict[str, Any] = {"binary": "", "accelerator": "auto", "build_dirs": []}
    inside, listing = False, False
    for line in (text or "").splitlines():
        if line and not line[0].isspace() and not line.startswith("#"):
            inside, listing = line.split("#", 1)[0].strip() == "llamacpp:", False
            continue
        if not inside or not line.strip() or line.strip().startswith("#"):
            continue
        body = line.split(" #", 1)[0].strip()
        if listing and body.startswith("- "):
            found["build_dirs"].append(_plain(body[2:]))
            continue
        listing = False
        key, _, value = body.partition(":")
        value = value.strip()
        if key == "build_dirs":
            listing = not value
            if value.startswith("[") and value.endswith("]"):
                found["build_dirs"] = [_plain(item) for item in value[1:-1].split(",") if _plain(item)]
        elif key in ("binary", "accelerator") and line.startswith("  ") and not line.startswith("   "):
            found[key] = _plain(value) or found[key]
    return types.SimpleNamespace(**found)


def _plain(value: str) -> str:
    return value.strip().strip("\"'").strip()


def plan_llamacpp(settings_text: str = "", probe=None, release: Callable[[], dict] | None = None,
                  root: Path = ROOT) -> LlamaCppPlan | None:
    hardware_module = engine_module("engine.llm.backends.llamacpp.hardware", root)
    updates = engine_module("engine.llm.backends.llamacpp.updates", root)
    if probe is None:
        probe = engine_module("engine.llm.backends.llamacpp.host_probe", root).HostProbe()
    settings = llamacpp_settings(settings_text)
    binary = os.path.expanduser(settings.binary) if settings.binary else ""
    found = hardware_module.hardware(settings, probe.which, CONVENTIONAL,
                                     binary if binary and probe.executable(binary) else None, probe)
    if not found.needs_build:
        return None
    card = _card(found)
    try:
        latest = (release or updates.latest_release)()
    except (OSError, ValueError) as exc:
        return LlamaCppPlan(f"llama.cpp for {card}: the official releases could not be read ({str(exc)[:80]}); "
                            "Settings > Models > llama.cpp offers the build later")
    offer = hardware_module.computer_offer(latest, found, probe)
    if offer is None:
        return LlamaCppPlan(f"llama.cpp for {card}: the latest official release has no build for this computer; "
                            "Settings > Models > llama.cpp names where to get one")
    backend = BACKEND_NAMES.get(offer["backend"], offer["backend"])
    if offer.get("cuda"):
        backend += f" {offer['cuda']}"
    runtime = " with its CUDA runtime" if len(offer["assets"]) > 1 else ""
    return LlamaCppPlan(f"llama.cpp {offer['tag']} for {card} ({backend}{runtime}): the official build, licence "
                        f"{offer['licence']}, into {offer['target']}", round(offer["bytes"] / GB, 2), offer)


def _card(found) -> str:
    """The graphics card the build is for ("this computer's processor" without one)."""
    accelerator = next(iter(found.accelerators), None)
    if accelerator is None:
        return "this computer's processor"
    return accelerator.name + (f" x{accelerator.count}" if accelerator.count > 1 else "")


def install(plan: LlamaCppPlan, root: Path = ROOT) -> None:
    """The build the owner said yes to (its size is the one the plan showed)."""
    if plan.offer is None:
        return
    updates = engine_module("engine.llm.backends.llamacpp.updates", root)
    try:
        updates.install(plan.offer, plan.offer["bytes"])
    except updates.UpdateError as exc:
        raise RuntimeError(f"llama.cpp: {exc}") from exc


__all__ = ["LlamaCppPlan", "engine_module", "install", "llamacpp_settings", "plan_llamacpp"]
