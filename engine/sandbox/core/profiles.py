"""Sandbox profiles and purposes (shared constants, profile names normalised), the logger."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    pass


logger = logging.getLogger("engine.sandbox.core")

PROFILE_OFF, PROFILE_WORKSPACE, PROFILE_TASK = "off", "workspace", "task"
PROFILES = (PROFILE_TASK, PROFILE_WORKSPACE, PROFILE_OFF)

# Purposes of a run: they decide the default network policy of the task profile (the persistent terminal and its
# background processes, PURPOSE_SESSION, are offline like scripts: a command that needs the network asks for it)
PURPOSE_TESTS, PURPOSE_SCRIPT, PURPOSE_SHELL, PURPOSE_HOOK = "tests", "script", "shell", "hook"
PURPOSE_INSTALL, PURPOSE_APP, PURPOSE_SESSION = "install", "app", "session"
NETWORK_ON_PURPOSES = {PURPOSE_INSTALL, PURPOSE_APP}
PROFILE_HOST = "host"                         # an approved call that runs outside the isolation (plan_for isolate=False)


def normalize_profile(mode: Any) -> str:
    text = str(mode or "").strip().lower()
    return text if text in PROFILES else PROFILE_TASK
