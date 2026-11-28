"""
Freeing with the owner's consent, through the Trash only.

  make_plan(ids)   the exact moves of the items the owner ticked (targets.targets), each checked (targets.check_target),
                   the ones left because they are in use, the ones refused and why, under a one-time token
                   (PLAN_TTL_S); nothing moves yet. The page shows this list in its confirmation.
  free(token)      only after that confirmation: every move of the plan into the Trash (engine/storage/trash.py
                   Trash.keep: a rename on the same disk, a copy within safety.deletion_snapshot_max_bytes from
                   another one, never an unlink of something not kept). Each target is checked once more just before
                   it moves; a folder moved whole is made again, empty, for the code that writes into it. It stops at
                   once when a chat turn starts or a person begins her own free time (busy()).
The space comes back when the Trash is emptied (or after safety.trash_days); until then every entry can be restored.
"""

from __future__ import annotations

import os
import secrets
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from engine.core.i18n import mark
from engine.core.service_views import LivingSelves
from engine.maintenance.cache_cleanup import catalog, measure
from engine.maintenance.cache_cleanup.catalog import WHOLE
from engine.maintenance.cache_cleanup.targets import check_target, targets

PLAN_TTL_S = 600
MAX_PLANS = 8
SOURCE = "cache_cleanup"


@dataclass
class Plan:
    token: str
    created: float
    moves: list[tuple[str, str]] = field(default_factory=list)            # (item id, absolute path)
    kept: dict[str, int] = field(default_factory=dict)                    # item id -> entries in use, left
    refused: list[dict[str, str]] = field(default_factory=list)           # {item, path, reason}

    def public(self) -> dict[str, Any]:
        items: dict[str, dict[str, Any]] = {}
        for item_id, path in self.moves:
            entry = items.setdefault(item_id, {"id": item_id, "paths": [], "bytes": measure.LAST.get(item_id, {}).get("bytes")})
            entry["paths"].append(path)
        for item_id, count in self.kept.items():
            items.setdefault(item_id, {"id": item_id, "paths": [], "bytes": None})["kept"] = count
        return {"token": self.token, "expires_in_s": PLAN_TTL_S, "items": list(items.values()),
                "moves": len(self.moves), "refused": self.refused}


_PLANS: dict[str, Plan] = {}
_LOCK = threading.Lock()


def make_plan(item_ids: list[str], settings: Any, now: float | None = None) -> Plan:
    """The moves of these items (catalog order, each once); ValueError for an id not in the catalog."""
    unknown = [item_id for item_id in item_ids if item_id not in catalog.BY_ID]
    if unknown:
        raise ValueError(", ".join(unknown[:5]))
    now = time.time() if now is None else now
    plan = Plan(secrets.token_urlsafe(18), now)
    wanted = set(item_ids)
    for place in catalog.places(settings):
        if place.item.id not in wanted:
            continue
        if place.protected:
            plan.refused.append({"item": place.item.id, "path": str(place.root), "reason": place.protected})
            continue
        found, kept = targets(place, now)
        if kept:
            plan.kept[place.item.id] = kept
        for path in found:
            reason = check_target(path, place, settings)
            if reason:
                plan.refused.append({"item": place.item.id, "path": str(path), "reason": reason})
            else:
                plan.moves.append((place.item.id, os.path.abspath(path)))
    with _LOCK:
        for token in [token for token, old in _PLANS.items() if now - old.created > PLAN_TTL_S]:
            del _PLANS[token]
        while len(_PLANS) >= MAX_PLANS:
            del _PLANS[min(_PLANS, key=lambda token: _PLANS[token].created)]
        _PLANS[plan.token] = plan
    return plan


def take_plan(token: str, now: float | None = None) -> Plan | None:
    """The plan of this token, once (a second free with it, or after PLAN_TTL_S, finds nothing)."""
    now = time.time() if now is None else now
    with _LOCK:
        plan = _PLANS.pop(str(token or ""), None)
    return plan if plan is not None and now - plan.created <= PLAN_TTL_S else None


def free(plan: Plan, settings: Any, trash: Any, busy: Callable[[], str] = lambda: "") -> dict[str, Any]:
    """The plan's moves into the Trash (module docstring); what moved, what did not and why, and why it stopped."""
    moved: list[dict[str, Any]] = []
    failed: list[dict[str, str]] = []
    stopped = ""
    for item_id, raw in plan.moves:
        stopped = busy()
        if stopped:
            break
        place = catalog.place_of(item_id, settings)
        path = Path(raw)
        reason = check_target(path, place, settings) if place is not None else mark("Not in the catalog")
        if reason:
            failed.append({"item": item_id, "path": raw, "reason": reason})
            continue
        remake = place.item.mode == WHOLE and path.is_dir()
        entry = trash.keep(path, reason=f"Cache cleanup: {place.item.title}", source=SOURCE)
        if entry is None:
            failed.append({"item": item_id, "path": raw,
                           "reason": mark("Not moved: on another disk and larger than the Trash can copy")})
            continue
        if remake:
            path.mkdir(parents=True, exist_ok=True)
        measure.LAST.pop(item_id, None)                  # its size changed: measured again when the page asks
        moved.append({"item": item_id, "path": raw, "bytes": entry.size, "entry": entry.id})
    return {"moved": moved, "failed": failed, "bytes": sum(item["bytes"] for item in moved), "stopped": stopped,
            "left": len(plan.moves) - len(moved) - len(failed)}


def busy_reason(runner: Any, services: LivingSelves) -> str:
    """Why nothing may be freed now ('' = free): a chat turn runs, or a person is busy with her own free time."""
    if runner is not None and runner.active_conversations():
        return mark("A chat turn is running: try again when it ends")
    household = getattr(services, "household", None)
    selves = household.selves() if household is not None else [getattr(services, "personality", None)]
    if any(getattr(getattr(person, "leisure", None), "running", False) for person in selves if person is not None):
        return mark("A person is busy with her own free time: try again in a moment")
    return ""
