"""
Per-chat speech override: "speak slower / faster / shorter" said in a voice conversation.

The interface recognises the command on the transcribed voice message (interface/js/components/voice_commands.js,
or the "/speech" command) and sends it here instead of a normal turn; the chat remembers the result in
conversations.speech_override (JSON, NULL = no override):

    {"speed": 0.85}                  reading speed multiplier, applied on top of the persona's speed
    {"shorter": true}                spoken answers kept short (a line in the turn note, voice turns only)

How it is used:
  - speech synthesis (/api/speech/synthesize with the chat's id): the speed of the voice (Piper length scale) is the
    persona's speed times the override, clamped to the synthesis range;
  - chat turns in voice mode: with "shorter" on, one line joins the turn note (the dynamic part appended to the user
    message of the turn, like the "Explain my choices" note), never the stable prompt.
A chat without an override is exactly as before: same speed, nothing added to the prompt.
"""

from __future__ import annotations

import json
from typing import Any

from engine.assistant.speech.text_to_speech import MAX_SPEED, MIN_SPEED

SLOWER, FASTER, SHORTER, LONGER, RESET = "slower", "faster", "shorter", "longer", "reset"
COMMANDS = (SLOWER, FASTER, SHORTER, LONGER, RESET)
SPEED_STEP = 0.15                       # one "slower" / "faster" moves the multiplier by this much

SHORTER_NOTE = ("Spoken answers in this chat: the user asked you to be brief. Answer in one to three short "
                "sentences unless they explicitly ask for more detail.")


def normalized(raw: Any) -> dict[str, Any]:
    """The override as a clean dict ({} = none) from the stored JSON text or a dict."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return {}
    if not isinstance(raw, dict):
        return {}
    override: dict[str, Any] = {}
    try:
        speed = float(raw.get("speed", 1.0))
    except (TypeError, ValueError):
        speed = 1.0
    speed = round(min(MAX_SPEED, max(MIN_SPEED, speed)), 2)
    if abs(speed - 1.0) >= 0.005:
        override["speed"] = speed
    if raw.get("shorter") is True:
        override["shorter"] = True
    return override


def apply_command(raw: Any, command: str) -> dict[str, Any]:
    """The new override after a command (ValueError for an unknown one); RESET removes everything."""
    if command not in COMMANDS:
        raise ValueError(f"unknown speech command: {command}")
    override = normalized(raw)
    if command == RESET:
        return {}
    if command in (SLOWER, FASTER):
        step = SPEED_STEP if command == FASTER else -SPEED_STEP
        override["speed"] = override.get("speed", 1.0) + step
    elif command == SHORTER:
        override["shorter"] = True
    else:                                                    # LONGER: the answers go back to their usual length
        override.pop("shorter", None)
    return normalized(override)


def synthesis_speed(speed: float, raw: Any) -> float:
    """The speed of the synthesis with the chat's override applied (unchanged without one)."""
    multiplier = normalized(raw).get("speed")
    if multiplier is None:
        return speed
    return min(MAX_SPEED, max(MIN_SPEED, (speed or 1.0) * multiplier))


def turn_note(conversation: dict | None, voice_mode: bool) -> str:
    """The line the turn note gets in a voice turn of a chat with "shorter" on ("" = nothing added)."""
    if not voice_mode or not conversation:
        return ""
    return SHORTER_NOTE if normalized(conversation.get("speech_override")).get("shorter") else ""
