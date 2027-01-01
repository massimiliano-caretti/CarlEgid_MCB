"""
After a restart of the computer: a repair the technician's fix made before it, and nobody checked since, is named once
to its owner in a notice that opens its chat. Some repairs count only after the restart (a kernel module, a service at
start), and the verification runs only when that chat asks for it. Nothing is run from here: no check, no fix.
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path

from engine.core.i18n import msg
from engine.core.service_views import Scheduling
from engine.domains.computing.sysadmin.technician import store

logger = logging.getLogger(__name__)

MAX_AGE_S = 14 * 86400.0                   # an older case is history, not a pending check
BOOT_ID = Path("/proc/sys/kernel/random/boot_id")


def boot_id() -> str:
    try:
        return BOOT_ID.read_text(encoding="ascii").strip()
    except (OSError, ValueError):
        return ""                              # not Linux: no reminder


def waiting(data_dir: Path | str, boot: str, now: float) -> list[tuple[str, dict]]:
    """(chat, its case) with a fix run before this start of the computer, not verified and not reminded yet."""
    found = []
    for path in sorted(store.folder(data_dir).glob("*.json")) if boot else ():
        try:
            chat = str(json.loads(path.read_text(encoding="utf-8")).get("chat") or path.stem)
        except (OSError, ValueError, AttributeError):
            continue
        case = store.load(data_dir, chat)
        if case.get("applied") and not case.get("resolved") and not case.get("reminded") \
                and case.get("boot_id") not in ("", None, boot) and now - float(case.get("updated") or 0) < MAX_AGE_S:
            found.append((chat, case))
    return found


def remind(services: Scheduling) -> int:
    """The notices, one per case and only once; how many."""
    data_dir, sent = services.settings.paths.data_dir, 0
    for chat, case in waiting(data_dir, boot_id(), time.time()):
        conversation = services.conversations.get_conversation(chat)
        if not conversation:                   # the chat was deleted: its case has nobody to tell
            continue
        store.save(data_dir, chat, {**case, "reminded": True})      # first: a failed notice is not repeated for ever
        services.scheduler.tasks.notify(
            conversation.get("user_id"), msg("The computer was restarted: check the repair"),
            msg("A repair made before the restart has not been checked yet. Open this chat and ask whether the problem "
                "is solved: nothing runs again by itself."), chat)
        sent += 1
    if sent:
        logger.info("Technician: %d repair(s) to check after the restart", sent)
    return sent


__all__ = ["boot_id", "remind", "waiting"]
