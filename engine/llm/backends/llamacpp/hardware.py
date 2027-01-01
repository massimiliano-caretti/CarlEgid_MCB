"""
The accelerator of this computer and the llama.cpp build that matches it, for the llama.cpp backend (detection.py)
and Settings > Models (GET /api/llamacpp "hardware"). Loaded on first use, never at the engine's start.

  llamacpp.binary set          that build, as before (its backend is still shown, with a hint when it does not match)
  llamacpp.binary ""           the builds found (builds.py), chosen for the accelerator (accelerators.py) by
                               llamacpp.accelerator (auto, or a backend name)
  a missing build              named with the official release asset to fetch; needs_build says the computer has no
                               usable one (none at all, or only a CPU build beside a GPU), and computer_offer is the
                               official build for it (STR-1: the installer's plan, the first-run guide, Settings >
                               Models), fetched only after the owner confirms its size (updates.install)

Standard library only: the installer loads it (scripts/install/llamacpp_step.py).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Callable

from engine.llm.backends.llamacpp.accelerators import Accelerator, detect_accelerators
from engine.llm.backends.llamacpp.builds import (Build, BuildChoice, choose_build, classify, discover_builds,
                                                 wanted_backends)
from engine.llm.backends.llamacpp.host_probe import HostProbe


@dataclass
class Hardware:
    accelerators: list[Accelerator]
    choice: BuildChoice
    configured: bool                              # llamacpp.binary is set
    preference: str
    system: str
    machine: str = ""                             # x86_64 | aarch64 | arm64 | amd64

    @property
    def needs_build(self) -> bool:
        return needs_build(self.choice, self.accelerators, self.configured)

    def to_dict(self) -> dict:
        return {"accelerators": [a.to_dict() for a in self.accelerators], **self.choice.to_dict(),
                "configured": self.configured, "preference": self.preference, "system": self.system,
                "machine": self.machine, "needs_build": self.needs_build}


def hardware(settings, which: Callable[[str], str | None], conventional: tuple[str, ...],
             configured_binary: str | None, probe: HostProbe | None = None) -> Hardware:
    """configured_binary: what llamacpp.binary resolves to (None = unset or not found)."""
    probe = probe or HostProbe(which)
    accelerators = detect_accelerators(probe)
    preference = str(getattr(settings, "accelerator", "auto") or "auto")
    configured = bool(str(getattr(settings, "binary", "") or "").strip())
    if configured:
        builds = [Build(configured_binary, classify(configured_binary, probe), "configured")] if configured_binary else []
        choice = choose_build(builds, accelerators, preference, probe.system)
    else:
        dirs = [os.path.expanduser(str(d)) for d in (getattr(settings, "build_dirs", None) or [])]
        from engine.llm.backends.llamacpp.updates import managed_root      # the builds installed on request (OWN-2)
        if managed_root().is_dir():
            dirs.append(str(managed_root()))
        choice = choose_build(discover_builds(dirs, probe, conventional), accelerators, preference, probe.system)
    return Hardware(accelerators, choice, configured, preference, probe.system, getattr(probe, "machine", ""))


def needs_build(choice: BuildChoice, accelerators: list[Accelerator], configured: bool) -> bool:
    """No usable build here: none at all, or none for a GPU of this computer (a CPU build beside an NVIDIA card).
    Never when the owner set llamacpp.binary."""
    if configured:
        return False
    if choice.build is None:
        return True
    gpu_backends = {backend for accelerator in accelerators for backend in accelerator.backends()}
    return bool(gpu_backends) and choice.backend not in gpu_backends


def computer_offer(release: dict[str, Any], found: Any, probe: HostProbe | None = None) -> dict[str, Any] | None:
    """The official build of the release for this computer: its backends best first, its processor, the newest CUDA
    version its NVIDIA driver runs (plain nvidia-smi's header), the CUDA runtime archive on Linux when the computer has
    no CUDA runtime libraries. `found`: a Hardware (or anything with choice, system and, optionally, accelerators,
    preference and machine). None when the release has no build for it."""
    from engine.llm.backends.llamacpp import updates

    choice = found.choice
    backends = wanted_backends(list(getattr(found, "accelerators", None) or []),
                               str(getattr(found, "preference", "auto") or "auto")) or [choice.wanted or "cpu"]
    installed = choice.build.version if choice.build else 0
    machine = str(getattr(found, "machine", "") or "")
    cuda_max = ""
    if "cuda" in backends and probe is not None and callable(getattr(probe, "run", None)):
        cuda_max = updates.driver_cuda(probe.run(["nvidia-smi"]) or "")
    offer = updates.first_offer(release, backends, found.system, installed, machine, cuda_max)
    if offer and offer["backend"] == "cuda" and found.system == "Linux":
        extra = (getattr(probe, "env", None) or {}).get("LD_LIBRARY_PATH", "")
        if not updates.cuda_runtime_present(offer["cuda"].split(".")[0], extra=extra):
            offer = updates.offer(release, "cuda", found.system, installed, machine, cuda_max, runtime=True) or offer
    return offer
