"""
The camera and the microphone only when the person asks for them (live 2026-11-02, 22:51: he wrote he was going to
take a shower, and the model called look_through_camera and opened his webcam unasked, "Guarda se vedo qualcosa di
interessante").

refusal() is checked before a sense tool runs: the person's request of the turn (its own words, a channel's note
removed) must ask to look or to listen, or say yes to the assistant's own proposal of its last answer; otherwise the
call is refused and the model is told to say why it wants to look and to ask first (owner, 2026-11-03: "se vuole aprire la telecamera per
vedere perché lo vuole voglio che lo dica"). Pure text, no model.
"""

from __future__ import annotations

import re
from typing import Any

SENSE_TOOLS = frozenset({"look_through_camera", "listen_here"})
ASKED = re.compile(
    r"webcam|camera|telecamer\w*|fotocamer\w*|\bfoto\w*|selfie|guard(?:a|ami|are|i|ate)\b|vedi\b|vedermi|mi\s+vedi|"
    r"cosa\s+vedi|inquadr\w*|microfon\w*|\bsenti\b|ascolt\w*|rumor\w*|suon[oi]\b|silenzio|"
    r"\blook\b|\bsee\b|photo|picture|snapshot|microphone|\bhear\b|listen|\bsound",
    re.IGNORECASE)
YES = re.compile(r"^\W*(?:s[iì]|ok|okay|va\s+bene|certo|dai|vai|pure|fallo|yes|sure|go\s+ahead)\b", re.IGNORECASE)
REFUSAL = ("Not run: {tool} opens the person's {device}, and their message did not ask you to {verb}. Never open it "
           "unasked. If you want to {verb}, answer their message, then say plainly why you want to and ask them; "
           "open it only after they say yes.")


def refusal(loop: Any, name: str) -> str:
    """"" when the call may run, else why not (a sense tool the request never asked for)."""
    if name not in SENSE_TOOLS:
        return ""
    from engine.agents.loop.harness_announced import request_of

    request = request_of(loop)
    if ASKED.search(request) or (YES.search(request) and ASKED.search(_previous(loop))):
        return ""            # asked, or a yes to the assistant's own "may I look? because..." of its last answer
    camera = name == "look_through_camera"
    return REFUSAL.format(tool=name, device="camera" if camera else "microphone", verb="look" if camera else "listen")


def _previous(loop: Any) -> str:
    """The chat's last answer before this turn: the loop's own copy, else one row of the store ("" without one)."""
    known = getattr(loop, "_previous_answer", None)
    if known:
        return str(known)
    store = getattr(getattr(loop, "_services", None), "conversations", None)
    conversation = getattr(getattr(loop, "_ctx", None), "conversation_id", None)
    try:
        return str(store.last_assistant_text(conversation) or "") if conversation and callable(
            getattr(store, "last_assistant_text", None)) else ""
    except Exception:                                  # a help: no previous answer, only this request counts
        return ""
