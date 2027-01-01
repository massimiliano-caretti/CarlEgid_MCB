"""
Settings of the session container (PC-3.1, engine/sandbox/session): `sandbox.*` in settings.yaml. The other sandbox
settings (profile, backend, image, limits, network) stay `agent.sandbox_*`; the default image of a project that
declares none is agent.sandbox_container_image.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class SandboxSettings:
    """
    session_container on: a coding session's commands run in ONE Podman / Docker container kept for the whole
    session (started at its first command, reused by every later command and turn, stopped when idle or at the end).
    Off (the default): every run is its own bubblewrap sandbox, as before.
    """
    session_container: bool = False
    container_idle_s: int = 900              # a session container unused for this long is stopped (removed)
    container_setup_timeout_s: int = 600     # the project's setup commands, all together, in a new container
