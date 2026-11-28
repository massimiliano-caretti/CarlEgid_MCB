"""
The personal-chat style rules leave a program's content alone (agent.program_request_free_content, a repair: on).

Live 2026-11-25 (a person's chat, agent.plain_conversation on): "costruiscila scrivendola in python" was answered under
the rule "about as long as their message (one line from them: 1-3 lines from you)" and the voice line "about as long
as their message". The code the person asked for, and what the turn says about the file it made, are not chat: their
length is the program's. For a PROGRAM request (engine/coding/turn/program_request.py) of a personal turn:

  - plain_talk.asked() gives "ample" (the voice line's "room to explain", never "about as long as their message");
  - one line in the TURN NOTE (the dynamic part: the stable prompt and its RULES stay byte-identical, the prompt cache
    holds) says the length rule does not apply to the program and to the account of its file;
  - plain_talk.review() (the ritual-question trim, the repeated-phrase log) and the echo guard (a final answer close
    to the previous one withdrawn: a corrected script IS close to the first) do not run on that turn's answers.
Every other turn, ordinary chat replies included, is unchanged. Off = all of it as before.

  enabled(services)                                    the switch
  frees_text(services, text, person)                   the message is a program request and the switch is on
  frees_loop(loop)                                     the loop's turn is one (AgentConfig.program) and the switch is on
  note(services, request, coding, plan, agent, program) the turn note's line ("" otherwise)
"""

from __future__ import annotations

import logging
from typing import Any

from engine.core.service_views import SettingsView

logger = logging.getLogger(__name__)

SETTING = "program_request_free_content"
NOTE = ("[This message asks for a program. The length rule of this conversation does not apply to it: write the "
        "whole program, and say plainly what the file it made shows and where it is.]")


def enabled(services: SettingsView | None) -> bool:
    agent = getattr(getattr(services, "settings", None), "agent", None)
    return bool(getattr(agent, SETTING, True))


def frees_text(services: SettingsView | None, text: str, person: bool = True) -> bool:
    """The message asks for a program and the switch is on (the voice line's concision reads it)."""
    if not enabled(services):
        return False
    from engine.coding.turn.program_request import is_program_request
    return is_program_request(text, person=person)


def frees_loop(loop: Any) -> bool:
    """The loop's turn is a program request (AgentConfig.program) and the switch is on."""
    return bool(getattr(getattr(loop, "_config", None), "program", False)) and enabled(getattr(loop, "_services", None))


def note(services: SettingsView | None, request: Any, coding: bool, plan: bool, agent_definition: Any,
         program: bool) -> str:
    """NOTE for a program request of a personal turn whose prompt has the plain-talk rules; "" otherwise."""
    if not program or coding or not enabled(services):
        return ""
    try:
        from engine.assistant.style import plain_talk
        from engine.assistant.style.assistant_identity import personal_turn

        return NOTE if plain_talk.enabled(services) and personal_turn(request, coding, plan, agent_definition) else ""
    except Exception as exc:                              # a help: the turn never waits on it
        logger.debug("Program content note skipped: %s", exc)
        return ""


__all__ = ["SETTING", "NOTE", "enabled", "frees_text", "frees_loop", "note"]
