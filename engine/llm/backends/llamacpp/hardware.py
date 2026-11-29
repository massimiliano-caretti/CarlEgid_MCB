"""
The accelerator of this computer and the llama.cpp build that matches it, for the llama.cpp backend (detection.py)
and Settings > Models (GET /api/llamacpp "hardware"). Loaded on first use, never at the engine's start.

  llamacpp.binary set          that build, as before (its backend is still shown, with a hint when it does not match)
  llamacpp.binary ""           the builds found (builds.py), chosen for the accelerator (accelerators.py) by
                               llamacpp.accelerator (auto, or a backend name)
  a missing build              named with the official release asset to fetch (nothing is downloaded)
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Callable

from engine.llm.backends.llamacpp.accelerators import Accelerator, detect_accelerators
from engine.llm.backends.llamacpp.builds import Build, BuildChoice, choose_build, classify, discover_builds
from engine.llm.backends.llamacpp.host_probe import HostProbe


@dataclass
class Hardware:
    accelerators: list[Accelerator]
    choice: BuildChoice
    configured: bool                              # llamacpp.binary is set
    preference: str
    system: str

    def to_dict(self) -> dict:
        return {"accelerators": [a.to_dict() for a in self.accelerators], **self.choice.to_dict(),
                "configured": self.configured, "preference": self.preference, "system": self.system}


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
    return Hardware(accelerators, choice, configured, preference, probe.system)

