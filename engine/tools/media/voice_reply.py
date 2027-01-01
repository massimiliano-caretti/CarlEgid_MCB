"""
Answers read aloud in real time by the web interface (speech synthesis, sentence by sentence while they are written).

speak_replies turns this on for the next answers (or until turned off) with a "voice_replies" card: the interface
reads the current answer and the following ones. It is not text_to_audio (an audio FILE). Channels without the
interface (Telegram...) never get it.
"""

from __future__ import annotations

from engine.core.ids import new_id
from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

MAX_COUNT = 50


class SpeakRepliesTool(Tool):
    name = "speak_replies"
    read_only = True
    group = "media"
    description = (
        "Turns ON/OFF reading your answers ALOUD in real time in the web interface (speech synthesis). Use it when "
        "the user asks you to answer/speak/talk by voice or out loud. The interface speaks this answer too: just "
        "answer normally, never write that you said it aloud. Audio FILE: text_to_audio."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "enabled": {"type": "boolean", "description": "true = speak, false = stop speaking"},
            "count": {"type": "integer", "description": "Next answers to speak, 1-50, clamped (omit: until off)"},
        },
        "required": ["enabled"],
    }
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        enabled = arguments.get("enabled") is not False
        try:
            count = int(arguments["count"]) if arguments.get("count") not in (None, "") else None
        except (TypeError, ValueError):
            count = None
        if count is not None:
            count = max(1, min(MAX_COUNT, count))
        card = {"id": new_id(), "kind": "voice_replies", "name": "voice", "enabled": enabled, "count": count}
        if not enabled:
            return ToolResult("Voice replies turned off: answers are only written.", cards=[card])
        scope = f"the next {count} answers" if count else "every answer until the user turns it off"
        return ToolResult(f"Voice replies on: the interface reads this answer and {scope} aloud. Confirm it in one short "
                          "sentence; in later answers never mention the voice setting again, just answer in short "
                          "spoken-style sentences (no tables, no code, no emoji).", cards=[card])
