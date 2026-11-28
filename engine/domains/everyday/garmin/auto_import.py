"""
Automatic import of a Garmin watch plugged in over USB (garmin.usb_auto_import, OFF by default).

When on, a system job of the scheduler looks every garmin.usb_poll_s seconds for a mounted GARMIN folder
(usb.find_watches) and imports its new FIT files (copies; the watch is never changed). A watch whose file list did
not change since the last look is not read again. Nothing runs while the Garmin agent is turned off
(agent.domain_agents / agent.domain_agents_disabled).
"""

from __future__ import annotations

import asyncio
import logging

from engine.core.i18n import mark
from engine.core.service_views import Scheduling, SettingsView

logger = logging.getLogger(__name__)

_seen: dict[str, tuple] = {}


def _signature(folder) -> tuple:
    from engine.domains.everyday.garmin.usb import fit_files

    files = fit_files(folder)
    return tuple(sorted((str(p), p.stat().st_size) for p in files if p.exists()))


def enabled(services: SettingsView) -> bool:
    from engine.domains.framework import registry

    settings = services.settings
    config = getattr(settings, "garmin", None)
    return bool(config is not None and config.usb_auto_import and registry.enabled(settings)
                and "garmin" not in registry.disabled_names(settings))


async def import_once(services: SettingsView) -> list[str]:
    """One look at the mounted watches; returns a line per watch imported (also logged)."""
    from engine.domains.everyday.garmin import usb
    from engine.domains.everyday.garmin.tools import copies_dir, store_for

    if not enabled(services):
        return []
    settings = services.settings
    lines = []
    for watch in await asyncio.to_thread(usb.find_watches, list(settings.garmin.usb_paths or [])):
        signature = await asyncio.to_thread(_signature, watch.garmin)
        if _seen.get(str(watch.garmin)) == signature:
            continue
        results = await asyncio.to_thread(usb.import_folder, watch.garmin, store_for(settings), copies_dir(settings))
        _seen[str(watch.garmin)] = signature
        new = sum(1 for r in results if not r.skipped)
        lines.append(f"{watch.label()}: {new} new files imported")
        logger.info("Garmin auto-import: %s", lines[-1])
    return lines


def register(services: Scheduling) -> None:
    """Adds the system job when garmin.usb_auto_import is on (nothing otherwise)."""
    if not enabled(services):
        return

    async def job() -> None:
        try:
            await import_once(services)
        except Exception as exc:                      # a broken watch folder never stops the scheduler
            logger.warning("Garmin auto-import failed: %s", exc)

    services.scheduler.add_system_job(mark("Garmin watch import"), max(10, int(services.settings.garmin.usb_poll_s)),
                                      job, run_soon=True)
