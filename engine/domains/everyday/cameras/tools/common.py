"""Helpers shared by the tools."""

from __future__ import annotations

from pathlib import Path

from engine.domains.everyday.cameras.blink import BlinkSession
from engine.tools.framework.base import ToolContext
from engine.domains.everyday.cameras.tool_helpers import (
    _require,
)
from engine.core.service_views import SettingsView



# --------------------------------------------------------------------------- #
# Blink (online: the user's OK first, D41)
# --------------------------------------------------------------------------- #

def _blink_service():
    from engine.domains.everyday.cameras.agent import BLINK
    return BLINK


def _session(context: ToolContext) -> BlinkSession:
    services: SettingsView = context.services
    return BlinkSession(Path(services.settings.paths.data_dir), context.user_id or "owner")


async def _blink_ready(context: ToolContext, purpose: str) -> str:
    """"" when blinkpy is installed and the user allowed Blink; else the failure text (nothing contacted)."""
    from engine.domains.framework import online

    problem = _require(context, "blinkpy")
    if problem:
        return problem
    return await online.ensure_online(context, _blink_service(), purpose)
