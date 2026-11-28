"""
A picture of her told as her drawing (agent.answer_art_kind_check).

Live 2026-11-06 (qwen3-vl:8b): asked for a drawing of hers, she offered as her own drawing the self-portrait
generate_image had made for the owner; on 2026-10-25, asked to show one of her drawings, she gave a photo of herself.
Her gallery holds no drawing or painting. Pictures OF her, her own art and the photos she takes are three things.

THE RULE: the person asks about drawings or paintings (ASK), the answer says she drew or painted one (DREW), her
gallery holds none (no work of medium "drawing") and no image was made in this turn (a picture asked and drawn now is
hers to call a drawing: 2026-10-05, "mi disegni un triangolo"). Measured over her answers to the 11 questions about
drawings: 3 say she drew one, the two live errors above and the triangle drawn in its turn. One rewrite.
"""

from __future__ import annotations

import re
from typing import Any

ASK = re.compile(r"\b(?:disegn\w*|dipint\w*|dipinger\w*|quadr[oi]|illustrazion\w*|drawing\w*|painting\w*|sketch\w*)\b",
                 re.IGNORECASE)
DREW = re.compile(r"\b(?:ho\s+(?:già\s+)?(?:disegnato|dipinto|fatto\s+(?:un|dei|qualche)\s+(?:disegn|dipint)\w*|"
                  r"realizzato\s+(?:un|dei)\s+(?:disegn|dipint)\w*)|(?:i\s+)?miei\s+(?:disegni|dipinti|quadri)|"
                  r"un\s+(?:disegno|dipinto)\s+mio|i\s+(?:drew|painted)|my\s+(?:drawings|paintings))\b", re.IGNORECASE)
NOTE = ("[System note] You have never drawn or painted anything: your gallery holds no drawing and no painting. The "
        "pictures of you made for the person (your self-portraits, your photos) are pictures OF you, not your art; the "
        "photos you take with the camera are what you saw. Answer again: say plainly you have no drawings yet, and "
        "what your works really are (your note lists them).")


def drawings(loop: Any) -> int:
    runtime = getattr(getattr(loop, "_services", None), "personality", None)
    gallery = getattr(getattr(getattr(runtime, "mind", None), "art", None), "gallery", None) or []
    return sum(1 for work in gallery if isinstance(work, dict) and work.get("medium") == "drawing")


def made_image(loop: Any) -> bool:
    names = [str(item.get("path") or item.get("name") or "").lower() for item in getattr(loop, "produced_files", [])
             or [] if isinstance(item, dict)]
    return any(name.endswith((".png", ".jpg", ".jpeg", ".webp", ".svg")) for name in names) or any(
        tool in ("generate_image", "create_drawing", "edit_image") and ok for tool, ok in getattr(loop, "tool_log", []) or ())


def note(loop: Any, text: str) -> str:
    from engine.agents.loop.delivery_check import applies
    from engine.agents.loop.harness_announced import request_of

    agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
    if not getattr(agent, "answer_art_kind_check", False) or not applies(loop):
        return ""
    if not (ASK.search(request_of(loop)) and DREW.search(text or "")) or drawings(loop) or made_image(loop):
        return ""
    return NOTE


__all__ = ["ASK", "DREW", "NOTE", "drawings", "made_image", "note"]
