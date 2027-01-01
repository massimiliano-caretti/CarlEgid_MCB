"""
Real progress of a ComfyUI generation (WebSocket events).

ComfyUI sends on the /ws channel of the client that queued the workflow:
  - "executing"  which node is running (model loading, prompt, sampling...)
  - "progress"   current step / total steps of the sampler

The tracker turns them into readable sentences with an estimate of the time left, e.g.
"Generation: step 5/8 · about 2 min left".
"""

from __future__ import annotations

import json
import logging
import time
from typing import Awaitable, Callable

import websockets

from engine.core.i18n import mark, msg

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[str], Awaitable[None]]

# Phase shown to the user according to the type of node being executed
# (whole sentences, so the interface can translate them)
PHASE_LABELS = {
    "UNETLoader": mark("Loading the diffusion model..."),
    "UnetLoaderGGUF": mark("Loading the diffusion model..."),   # a GGUF image (FLUX 3) or video (Wan) model
    "CLIPLoader": mark("Loading the text encoder..."),
    "VAELoader": mark("Loading the decoder..."),
    "CLIPTextEncode": mark("Interpreting the description..."),
    "KSampler": "Generation",                # not shown as a phase: its progress is reported step by step
    "VAEDecode": mark("Decoding the result..."),
    "SaveImage": mark("Saving the file..."),
    "SaveAnimatedWEBP": mark("Saving the video..."),
    "Wan22ImageToVideoLatent": mark("Preparing the video..."),
    "LoadImage": mark("Loading the starting image..."),
}


def format_remaining(step: int, total: int, seconds: float) -> str:
    """Step line with the estimated time left (one template per sentence, so it can be translated)."""
    if seconds < 60:
        return msg("Generation: step {step}/{total} · about {seconds} s left",
                   step=step, total=total, seconds=max(1, round(seconds)))
    return msg("Generation: step {step}/{total} · about {minutes} min left",
               step=step, total=total, minutes=round(seconds / 60))


class ProgressTracker:
    def __init__(self, base_url: str, client_id: str, prompt_id: str, node_types: dict[str, str], on_progress: ProgressCallback):
        self._ws_url = base_url.replace("http://", "ws://").replace("https://", "wss://") + f"/ws?clientId={client_id}"
        self._prompt_id = prompt_id
        self._node_types = node_types
        self._on_progress = on_progress
        self._step_started: float | None = None
        self._step_durations: list[float] = []
        self.last_update = 0.0

    async def run(self) -> None:
        """Listens to the events until the task is cancelled (by the caller when the generation is over)."""
        try:
            async with websockets.connect(self._ws_url, max_size=None, open_timeout=10) as socket:
                async for raw in socket:
                    if isinstance(raw, bytes):        # binary previews: ignored
                        continue
                    await self._handle(json.loads(raw))
        except (OSError, ValueError, TypeError, websockets.WebSocketException) as exc:   # malformed event: stop
            logger.info("ComfyUI progress not available (%s): using only the elapsed time", exc)

    async def _handle(self, message: dict) -> None:
        data = message.get("data") or {}
        if data.get("prompt_id") not in (None, self._prompt_id):
            return
        kind = message.get("type")
        if kind == "executing" and data.get("node"):
            node_type = self._node_types.get(str(data["node"]), "")
            label = PHASE_LABELS.get(node_type)
            if label and node_type != "KSampler":
                await self._emit(msg(label))
        elif kind == "progress":
            await self._on_step(int(data.get("value", 0)), int(data.get("max", 0)))

    async def _on_step(self, value: int, maximum: int) -> None:
        now = time.monotonic()
        if self._step_started is not None and value > 0:
            self._step_durations.append(now - self._step_started)
        self._step_started = now
        text = msg("Generation: step {step}/{total}", step=value, total=maximum)
        if self._step_durations and maximum:
            recent = self._step_durations[-3:]
            remaining = (maximum - value) * (sum(recent) / len(recent))
            if value < maximum:
                text = format_remaining(value, maximum, remaining)
            else:
                text = msg("Generation: step {step}/{total} · almost done", step=value, total=maximum)
        await self._emit(text)

    async def _emit(self, text: str) -> None:
        self.last_update = time.monotonic()
        await self._on_progress(text)
