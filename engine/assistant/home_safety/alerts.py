"""
The alert paths of home safety: a STUB on purpose. Who receives the alerts and who may switch the safety off is the
owner's decision HS12; the contacts, the household's consent and the photo yes / no are HS15. Until then no alert
ever leaves this computer: send() sends nothing, answers NOT_CONFIGURED and the caller logs it (monitor.py).

Each path keeps its own switch (home_safety.alert_push, home_safety.alert_telegram) so the panel shows it; turning
one on changes nothing yet. Never an emergency number: no path will ever call 112 or any other by itself.
A decision of the aggression path carries "silent": the alert is the only thing that happens (nothing said aloud,
nothing on the screen of the room), and a path built later must keep it so.
"""

from __future__ import annotations

from typing import Any

from engine.core.i18n import localization_fields, mark, msg

NOT_CONFIGURED = "not_configured"
NOT_CONFIGURED_TEXT = mark("alerts not configured: waiting for the owner's choice of contacts (HS12/HS15)")
PATHS = (("push", "alert_push"), ("telegram", "alert_telegram"))


def paths(settings: Any) -> list[dict]:
    """Every alert path, its switch and its status (all NOT_CONFIGURED today)."""
    return [{"name": name, "setting": f"home_safety.{setting}", "on": getattr(settings, setting, False) is True,
             "status": NOT_CONFIGURED} for name, setting in PATHS]


def send(settings: Any, decision: dict, test: bool = False) -> dict:
    """The stub: nothing is sent anywhere. The outcome the caller logs and shows."""
    text = msg(NOT_CONFIGURED_TEXT)
    return {"status": NOT_CONFIGURED, "sent": [], "test": bool(test), "silent": decision.get("silent") is True,
            "message": str(text),
            **localization_fields(text, "message_"), "paths": paths(settings)}


__all__ = ["NOT_CONFIGURED", "NOT_CONFIGURED_TEXT", "PATHS", "paths", "send"]
