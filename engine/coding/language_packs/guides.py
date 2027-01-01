"""
The language guides of the packs: config/instruction_packs/languages/<pack name>.md, in the format of the instruction
packs (engine/agents/prompts/instruction_packs.py: a --- header with name, description and the `triggers` regular expression,
then the procedure).

A guide joins the specialised instructions of a turn ONLY when the chat's pack is that language AND the request matches
its triggers (e.g. "eslint", "tsconfig", "EXPLAIN", "index"). The folder is not the instruction packs' one, so the
guides are NOT in the index of the stable prompt and never matched in other chats: without a pack, or with a request
that does not match, the prompt is unchanged.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from engine.core.settings import PROJECT_ROOT

GUIDES_DIR = PROJECT_ROOT / "config" / "instruction_packs" / "languages"

_cache: dict[Path, tuple[float, Any]] = {}
_lock = threading.Lock()


def _load(path: Path):
    from engine.agents.prompts.instruction_packs import parse_pack

    try:
        stamp = path.stat().st_mtime
    except OSError:
        return None
    with _lock:
        hit = _cache.get(path)
        if hit and hit[0] == stamp:
            return hit[1]
    guide = parse_pack(path, "built-in")
    with _lock:
        _cache[path] = (stamp, guide)
    return guide


def guide_for(pack: Any, request_text: str, folder: Path | None = None):
    """The pack's guide (an InstructionPack) when the request matches its triggers, else None."""
    if pack is None or not request_text:
        return None
    guide = _load((folder or GUIDES_DIR) / f"{pack.name}.md")
    return guide if guide is not None and guide.matches(request_text) > 0 else None


def with_guide(matched: list, pack: Any, request_text: str) -> list:
    """The turn's matched instruction packs plus the pack's guide (once; the same list when no guide applies)."""
    try:
        guide = guide_for(pack, request_text)
    except Exception:                               # a guide never breaks a turn
        return matched
    if guide is None or any(getattr(item, "name", "") == guide.name for item in matched):
        return matched
    return [*matched, guide]
