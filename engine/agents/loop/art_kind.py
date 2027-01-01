"""
A generated picture told as CarlEgid's own drawing (agent.answer_art_kind_check).

Small models (seen with qwen3-vl:8b) offer as CarlEgid's own drawing a picture that generate_image made for the person,
or a generated photo. There is no gallery of drawings or paintings of its own.

THE RULE: the person asks about drawings or paintings (ASK), the answer says it drew or painted one (DREW) and no
image was made in this turn (a picture asked and drawn now may be called a drawing: "mi disegni un
cerchio"). Measured over the answers to the 11 questions about drawings: 3 say it drew one, the two errors
above and a picture drawn in its turn. One rewrite.
"""

from __future__ import annotations

import re
from typing import Any

ASK = re.compile(r"\b(?:disegn\w*|dipint\w*|dipinger\w*|quadr[oi]|illustrazion\w*|drawing\w*|painting\w*|sketch\w*)\b",
                 re.IGNORECASE)
DREW = re.compile(r"\b(?:ho\s+(?:già\s+)?(?:disegnato|dipinto|fatto\s+(?:un|dei|qualche)\s+(?:disegn|dipint)\w*|"
                  r"realizzato\s+(?:un|dei)\s+(?:disegn|dipint)\w*)|(?:i\s+)?miei\s+(?:disegni|dipinti|quadri)|"
                  r"un\s+(?:disegno|dipinto)\s+mio|i\s+(?:drew|painted)|my\s+(?:drawings|paintings))\b", re.IGNORECASE)
NOTE = ("[System note] You keep no drawings or paintings of your own. The pictures you generate are made for the person, when "
        "they ask for one; the photos from the camera show what was there. Answer again: say so plainly, and offer to "
        "draw something now if they want it.")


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
    if not (ASK.search(request_of(loop)) and DREW.search(text or "")) or made_image(loop):
        return ""
    return NOTE


__all__ = ["ASK", "DREW", "NOTE", "made_image", "note"]
