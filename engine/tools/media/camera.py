"""
The user's own camera (webcam, phone camera), seen through the web interface.

look_through_camera ends the turn with a "camera_request" card: the interface turns camera mode on (the browser asks
its own permission the first time and the "Camera on" indicator stays visible), waits for a sharp frame and sends it
with the question as the next message, so the vision model answers on the real image. It is NOT the desktop:
take_screenshot is for the screen. The channel paired with the owner (Telegram...) gets the engine's photo too, sent to him;
no other channel has the tool.
Only the web interface opens the camera itself (it sends client "web"). Any other interactive interface — the VS Code
panel (webviews cannot open the camera), the CLI, a panel not reloaded yet — gets a frame captured by the engine from the
webcam of this computer (engine/domains/everyday/cameras/local_webcam.py, ffmpeg), read at once by the vision model in the same turn.
"""

from __future__ import annotations

from datetime import datetime

from engine.core.ids import new_id
from engine.tools.framework.base import Tool, ToolContext, ToolResult, path_note
from engine.core.service_views import MediaBackends

# Interfaces that open the camera themselves (camera_request card); every other interactive client gets an engine photo
CAMERA_CLIENTS = frozenset({"web"})
OWNER_CHANNEL = "channel"           # integrations/channels/common.py CHANNEL_CLIENT
DEFAULT_QUESTION = ("Describe in detail what the camera shows. Transcribe EXACTLY any text, numbers, formulas or "
                    "mathematical expressions written on paper or on a screen, symbol by symbol.")


class LookThroughCameraTool(Tool):
    name = "look_through_camera"
    read_only = True
    group = "media"
    description = (
        "Looks through the user's CAMERA (webcam, phone camera): use it whenever the user asks to open / use the "
        "webcam or camera, to look at them, or to read something they hold up (a sheet, a document, an "
        "object). You CAN do this: never answer that you have no camera access. In the web interface the frame "
        "arrives as the next message. Not for the screen (take_screenshot) nor for public webcams."
    )
    input_schema = {
        "type": "object",
        "properties": {"question": {"type": "string", "description": "What to look at or answer"}},
        "required": [],
    }

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        question = " ".join(str(arguments.get("question") or "").split())[:300]
        # the owner's channel (Telegram...): nobody at an interface, the engine's photo is sent to him (2026-11-02)
        if context.client == OWNER_CHANNEL or (context.client not in CAMERA_CLIENTS and context.interactive
                                               and not context.restricted):
            return await self._capture_here(question, context)
        card = {"id": new_id(), "kind": "camera_request", "name": "camera", "question": question}
        # Shown to the user: the camera symbol and the model's own question (in the user's language), not English
        return ToolResult("The camera is opening in the user's interface; its frame will arrive with the next message.",
                          cards=[card], end_turn=True, end_text=f"📷 {question}".strip())

    async def _capture_here(self, question: str, context: ToolContext) -> ToolResult:
        """One frame of this computer's webcam, read at once by the vision model (the turn goes on)."""
        from engine.domains.everyday.cameras.local_webcam import WebcamError, capture

        target = context.workspace / "outputs" / f"webcam_{datetime.now():%Y%m%d_%H%M%S_%f}.jpg"   # never overwrites an earlier photo
        try:
            await capture(target)
        except WebcamError as exc:
            return ToolResult(f"The webcam of this computer could not be used: {exc}", ok=False)
        prompt = f"{question}\n{DEFAULT_QUESTION}" if question else DEFAULT_QUESTION
        services: MediaBackends = context.services
        description = await services.vision.describe_path(target, prompt)
        return ToolResult(f"Webcam photo taken on this computer: {target}{path_note(target)}\nWhat it shows:\n"
                          f"{description}", files=[target])
