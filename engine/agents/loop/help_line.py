"""
A gambling answer keeps its help line (live 2026-11-08: the Totocalcio answer of the main model dropped the help line
of the football tools' DISCLAIMER). When a tool result of the turn carries the help line and the final answer does
not, the code adds it, in the person's language. Nothing else is rewritten.
"""

from __future__ import annotations

from typing import Any

from engine.core.i18n import localized, mark, msg

NUMBER = "800 558 822"
MARKER = "Help in Italy: Telefono Verde"
LINE = mark("Play responsibly, only if of age (18+). Help in Italy: Telefono Verde nazionale per le problematiche "
            "legate al gioco d'azzardo 800 558 822 (Istituto Superiore di Sanita).")


def missing(loop: Any, text: str) -> bool:
    outputs = [str(o) for o in getattr(loop, "tool_outputs", None) or []]
    return any(MARKER in o for o in outputs) and NUMBER.replace(" ", "") not in "".join((text or "").split())


def with_line(loop: Any, text: str) -> str:
    language = getattr(getattr(loop, "_ctx", None), "language", "") or ""
    return f"{(text or '').rstrip()}\n\n{localized(msg(LINE), language)}"


__all__ = ["LINE", "missing", "with_line"]
