"""Whether an item is already done, checked by a safe command inferred from it."""

from __future__ import annotations

import shutil
from pathlib import Path
from engine.core.i18n import msg
from engine.core.service_views import ModelAccess
from engine.memory.user_actions.probes import KINDS, probe
from engine.memory.user_actions.store import OPEN, PROPOSED, logger, public


async def check_item(services: ModelAccess | None, item: dict, cached_only: bool = False) -> dict | None:
    """{"done": bool, "reason": text} for an item with a check, None otherwise (never raises)."""
    check = item.get("check")
    if not isinstance(check, dict) or item.get("status") not in (OPEN, PROPOSED):
        return None
    try:
        kind = check.get("kind")
        if kind == "ollama_tuning":
            from engine.llm.residency import ollama_tuning
            if cached_only or services is None:
                cached = ollama_tuning._cache
                status = (cached[1] if cached else {}).get("status")
            else:
                result = await ollama_tuning.check(services.ollama, services.settings.ollama.base_url)
                status = result.get("status")
            if status == "tuned":
                return {"done": True, "reason": msg("Ollama tuning detected (compressed context cache).")}
            return {"done": False, "reason": ""}
        if kind == "program":
            name = str(check.get("name") or "")
            if name and shutil.which(name):
                return {"done": True, "reason": msg("{program} is now installed", program=name)}
            return {"done": False, "reason": ""}
        if kind == "path":
            path = Path(str(check.get("path") or "")).expanduser()
            if str(path) not in ("", ".") and path.exists():
                return {"done": True, "reason": msg("{path} now exists", path=str(path))}
            return {"done": False, "reason": ""}
        if kind in KINDS:
            outcome = probe(check, getattr(services, "settings", None))
            if outcome is None:
                return None
            return {"done": True, "reason": msg(outcome[0], **outcome[1])} if outcome else {"done": False, "reason": ""}
    except Exception as exc:                          # a help: never breaks a listing
        logger.info("To-do check not run: %s", exc)
    return None


async def with_detection(services: ModelAccess | None, items: list[dict], restricted: bool = False,
                         cached_only: bool = False) -> list[dict]:
    """Public items with the outcome of their checks (no checks of the host computer for network users)."""
    shown = []
    for item in items:
        detection = None if restricted else await check_item(services, item, cached_only=cached_only)
        shown.append(public(item, detection))
    return shown
