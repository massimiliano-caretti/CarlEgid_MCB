"""
A long video of the person keeps HER face (personality.video_face_anchor, off by default; the owner, 2026-11-22).

extend_video continues a video from the last frame of the previous segment only, so over several segments the face
of a video of her drifts away from hers. What the installed model allows (checked in ComfyUI's comfy_extras/
nodes_wan.py): Wan 2.2 TI2V 5B is driven by Wan22ImageToVideoLatent, whose only image input is `start_image`; the
nodes that take a reference image as extra conditioning (WanVaceToVideo, WanPhantomSubjectToVideo, the Fun / S2V /
HuMo ref_image inputs) belong to other model weights, not to TI2V 5B. So the anchor is the START FRAME of every
segment: before each extension the last frame is redrawn with her face restored from her own image, by the
reference image model already used for her pictures (comfyui.reference_model, FLUX.2 [klein]: image 1 = the last
frame, image 2 = her face; "image 1 as it is, with the face of the person in image 2"). Without a reference model
nothing can restore a face: the chain runs as before.

  anchor_for(arguments, prompts, context)   her face when the setting is on and the video is of her, else None
  anchored_frame(context, frame, face, w, h)  the last frame with her face restored (the frame itself on failure)
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from engine.integrations.comfyui.workflows import REFERENCE_UPLOAD_NODES, build_reference_image_workflow
from engine.core.service_views import SettingsView
from engine.tools.media import self_identity

logger = logging.getLogger(__name__)

ANCHOR_PROMPT = ("Image 1 exactly as it is: the same pose, clothes, scene, framing and light; the person in it has "
                 "the face of the person from image 2, with exactly the same face, eyes, hair and features.")


def enabled(services: SettingsView | None) -> bool:
    personality = getattr(getattr(services, "settings", None), "personality", None)
    return bool(getattr(personality, "video_face_anchor", False))


def _reference_model(services: SettingsView | None) -> dict:
    return getattr(getattr(getattr(services, "settings", None), "comfyui", None), "reference_model", None) or {}


def anchor_for(arguments: dict, prompts: list[str], context: Any) -> Path | None:
    """Her face for every segment: the setting on, a reference model installed, and the video of her
    (of_yourself, or her name / a self-portrait in a prompt)."""
    services = getattr(context, "services", None)
    if not enabled(services) or not _reference_model(services).get("unet"):
        return None
    if not self_identity.of_the_person({**arguments, "prompt": " ".join(prompts)}, context):
        return None
    return self_identity.portrait(context)


async def anchored_frame(context: Any, frame: Path, face: Path, width: int | None, height: int | None) -> Path:
    """The start frame of the next segment: `frame` with her face restored; `frame` itself when nothing is made."""
    from engine.tools.media.generation import run_comfy_workflow      # generation imports the video tools' helpers

    services: SettingsView = context.services
    workflow = build_reference_image_workflow(_reference_model(services), ANCHOR_PROMPT, 2,
                                              width=width, height=height)
    try:
        stills = await run_comfy_workflow(context, workflow, uploads={REFERENCE_UPLOAD_NODES[0]: frame,
                                                                      REFERENCE_UPLOAD_NODES[1]: face})
    except Exception as exc:                     # the segment still runs, from the plain last frame
        logger.warning("Face anchor not made, the plain last frame is used: %s", exc)
        return frame
    return stills[0] if stills else frame


__all__ = ["ANCHOR_PROMPT", "enabled", "anchor_for", "anchored_frame"]
