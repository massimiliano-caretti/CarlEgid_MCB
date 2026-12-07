"""
listen_here: one short listen through the microphone of THIS computer, when the user asks what it hears (live
2026-11-02: from Telegram the owner asked to use the camera and the microphone, and there was no tool for either).

The listen is engine/assistant/speech/microphone.py capture: about a second of audio, kept in memory and dropped;
the answer is its level in dBFS. Never a recording, never a transcription. The user's request is his consent.
"""

from __future__ import annotations

from engine.tools.framework.base import Tool, ToolContext, ToolResult


LISTEN_S = 1.0                           # one short level sample


def loudness(dbfs: float) -> str:
    """The level in words (dBFS of a short sample of a laptop microphone)."""
    if dbfs < -60:
        return "silence"
    if dbfs < -45:
        return "very quiet"
    if dbfs < -30:
        return "quiet, some sound"
    if dbfs < -18:
        return "clear sound (voices, music...)"
    return "loud"


class ListenHereTool(Tool):
    name = "listen_here"
    read_only = True
    group = "media"
    description = (
        "Listens for about a second through the MICROPHONE of this computer (at home) and tells how loud it is. "
        "Use it whenever the user asks what you hear, whether it is quiet at home, or to use the microphone. "
        "Nothing is recorded or transcribed."
    )
    input_schema = {"type": "object", "properties": {}, "required": []}

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.assistant.speech import microphone

        try:
            pcm = await microphone.capture(LISTEN_S)
        except microphone.MicrophoneUnavailable as exc:
            return ToolResult(f"The microphone of this computer could not be used: {exc}", ok=False)
        dbfs = microphone.level_dbfs(pcm)
        del pcm                                                     # never kept
        return ToolResult(f"Listened through this computer's microphone: {dbfs:.1f} dBFS ({loudness(dbfs)}).")
