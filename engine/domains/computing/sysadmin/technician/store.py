"""
The case kept per chat: <data_dir>/technician/cases/<chat>.json (folder 0700, file 0600, written atomically). It
holds what the verification needs without re-running anything: the case, the cause found first and the check it
rests on, the proposed typed action, whether sys_fix ran it (and its result), the owner's consent to the minimal
capture, and the boot id, so after a reboot the case resumes with the verification, never with the fix again.

No secret is kept: the case's lines are redacted already (kernel log lines go through redact_text); no frame, no
password, no file content. A store that cannot be read is an empty one (the case starts again from the checks).
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

VERSION = 1
SAFE_ID = re.compile(r"[^A-Za-z0-9_.-]")


def folder(data_dir: Path | str) -> Path:
    return Path(data_dir) / "technician" / "cases"


def path_of(data_dir: Path | str, conversation_id: str) -> Path:
    name = SAFE_ID.sub("_", str(conversation_id or "none"))[:120] or "none"
    return folder(data_dir) / f"{name}.json"


def load(data_dir: Path | str, conversation_id: str) -> dict:
    try:
        data = json.loads(path_of(data_dir, conversation_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) and data.get("version") == VERSION else {}


def save(data_dir: Path | str, conversation_id: str, state: dict) -> None:
    from engine.core.atomic_write import atomic_write

    target = path_of(data_dir, conversation_id)
    target.parent.mkdir(parents=True, exist_ok=True)
    for directory in (target.parent, target.parent.parent):
        try:
            os.chmod(directory, 0o700)
        except OSError:
            pass
    state = {**state, "version": VERSION, "chat": conversation_id, "updated": time.time()}
    atomic_write(target, json.dumps(state, ensure_ascii=False, indent=1))
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass


def note_applied(data_dir: Path | str, conversation_id: str, arguments: dict, outcome: str, undo: str = "") -> str:
    """sys_fix ran the case's proposed action: kept with its undo, so the next check verifies instead of proposing it
    again. The case's kind ("" when the call was not the case's action)."""
    from engine.domains.computing.sysadmin.technician import actions

    state = load(data_dir, conversation_id)
    action = state.get("action") or {}
    if not state or not actions.matches(action, arguments):
        return ""
    state["applied"] = {"action": action.get("kind", ""), "outcome": outcome, "undo": undo[:300], "at": time.time()}
    save(data_dir, conversation_id, state)
    return str(state.get("kind") or "case")
