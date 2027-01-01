"""
The likeness guard (TODO_LIST OBJ-4, the owner's decision of 2026-12-18): a photograph showing a recognisable person
is not turned into a 3D model by default. The check is code (face_detection.py), never a prompt, and costs no model
call; it is always on (a protection, not a feature: no switch).

  admit_photo(context, photo, purpose)   the gate EVERY photo-to-3D route passes before it builds anything (the one
                                         caller is engine/tools/media/photo3d.py, the route's entry point). Returns
                                         an Admission: allowed or not, the face check, and the text the tool result
                                         carries (what the guard did and why, for the model to tell the user).

  - no face found: allowed, and the result says the check ran (detector, views);
  - a face found, or the photo could not be checked (no detector on this computer, an image that cannot be read):
    refused by default, with the reason. The person at the CarlEgid window may confirm THIS request only, in the
    permission dialog: always asked (full access, "always allow", grants and hooks never answer it), no "always
    allow" offered (extra "once_only": the dialog shows Deny / Allow once), nothing remembered: the next photograph,
    even the same one, asks again. The pattern of the live Blender / FreeCAD bridges (OWN-4).
  - only a person's own click counts (report "by" == "user"): a dialog answered by an automation's grants, an SDK
    script, the away hold or a timeout is a refusal. A turn where nobody can answer (an automation, a scheduled task,
    a remote channel, a sub-agent: context.interactive False) is refused without a dialog.

What is built after a confirmation is still a reconstruction: it carries the AI-generated mark with the route "photo"
(engine/storage/ai_mark_3d.py) and the strongest notice (engine/formats/mesh3d/route_notice.py), like any other.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from engine.core.i18n import mark, msg
from engine.security.guards import face_detection as faces

if TYPE_CHECKING:
    from engine.core.service_views import PermissionsSandbox

logger = logging.getLogger(__name__)

PERMISSION_TOOL = "photo_likeness"       # the name the permission dialog shows (not a model tool)
ONCE_ONLY = "once_only"                  # the dialog's field: no "always allow" buttons
CONFIRMED_BY = "user"                    # the only answer that counts


@dataclass
class Admission:
    allowed: bool
    check: faces.FaceCheck
    confirmed: bool = False              # allowed by the person's click (a face found or no check possible)
    text: str = ""                       # for the tool result: what the guard did and why


def _summary(check: faces.FaceCheck, photo: str):
    """The dialog's text (translated by the interface)."""
    if check.status == faces.FACES:
        return msg("The photograph {photo} shows {count} face(s): a person who may be recognisable. CarlEgid does not "
                   "turn a recognisable person into a 3D model unless you confirm it for this one request. Confirm "
                   "only if you have the right to use this likeness (your own, or with the consent of the person "
                   "shown). Nothing is remembered: the next photograph asks again.", photo=photo, count=check.faces)
    if check.kind == faces.UNREADABLE:
        return msg("The photograph {photo} could not be checked for faces: the image cannot be read. CarlEgid treats "
                   "it as if it showed a person and goes on only if you confirm it for this one request. Nothing is "
                   "remembered: the next photograph asks again.", photo=photo)
    return msg("The photograph {photo} could not be checked for faces: the face detector is not available on this "
               "computer. CarlEgid treats it as if it showed a person and goes on only if you confirm it for this one "
               "request. Nothing is remembered: the next photograph asks again.", photo=photo)


WARNING = mark("A 3D model reconstructed from a photograph is invented geometry, not a measurement: the unseen "
               "sides are guesses. It always carries the AI-generated mark.")


def _finding(check: faces.FaceCheck) -> str:
    """What the check found, in English for the model."""
    if check.status == faces.FACES:
        return (f"the photograph shows {check.faces} face(s) (largest about {check.largest_px} px; {check.detector}, "
                f"{check.views} views checked), so a person who may be recognisable")
    if check.status == faces.UNCHECKED:
        return f"the photograph could not be checked for faces: {check.reason}"
    return f"no face found ({check.detector}, {check.views} views checked)"


def _refused(check: faces.FaceCheck, why: str) -> Admission:
    text = (f"REFUSED by the likeness guard: {_finding(check)}. {why} Nothing was built. Tell the user plainly: "
            "CarlEgid does not turn a recognisable person (or a photograph it could not check) into a 3D model by "
            "default; they can ask again and confirm in the dialog for that one request, only if they have the right "
            "to use the likeness; nothing is remembered, every photograph asks again.")
    return Admission(False, check, text=text)


async def admit_photo(context: Any, photo: Path | str, purpose: str = "3D reconstruction") -> Admission:
    """The gate of a photo-to-3D route (module docstring). Never raises: an error is a refusal."""
    photo = Path(photo)
    services: PermissionsSandbox = context.services
    try:
        await context.status(msg("Checking the photograph {photo} for faces", photo=photo.name))
        model = faces.model_path(services.settings)
        check = await asyncio.to_thread(faces.check, photo, model)
    except Exception as exc:                          # the check itself broke: what cannot be checked is refused
        logger.warning("Likeness check failed on %s: %s: %s", photo.name, type(exc).__name__, exc)
        check = faces.FaceCheck(faces.UNCHECKED, reason=f"the check failed ({type(exc).__name__})",
                                kind=faces.NO_DETECTOR)
    logger.info("Likeness check of %s: %s (%s faces, %s views) %s", photo.name, check.status, check.faces,
                check.views, check.reason)
    if not check.refused:
        return Admission(True, check, text=f"Likeness guard: {_finding(check)}; the photograph may be used.")
    if not getattr(context, "interactive", False):
        return _refused(check, "Nobody at the CarlEgid window can confirm in this turn (an automation, a scheduled "
                               "task, a remote channel or a sub-agent), so it is refused without asking.")
    report: dict = {}
    arguments = {"photo": photo.name, "purpose": purpose, "check": check.status, "faces": check.faces,
                 "detector": check.detector}
    try:
        allowed = await services.permissions.request(
            context.conversation_id, PERMISSION_TOOL, arguments, _summary(check, photo.name), context.emit,
            force_ask=True, always_ask=True, destructive_checked=True, warning=msg(WARNING), report=report,
            extra={ONCE_ONLY: True})
    except Exception as exc:                          # no dialog possible: refused
        logger.warning("Likeness confirmation not asked: %s: %s", type(exc).__name__, exc)
        allowed = False
    if allowed and report.get("by") == CONFIRMED_BY and report.get("answered") is True:
        return Admission(True, check, confirmed=True,
                         text=f"Likeness guard: {_finding(check)}; the user confirmed THIS request only in the dialog "
                              "(nothing remembered: the next photograph asks again).")
    if allowed:                                       # approved, but not by a person's click
        return _refused(check, f"The dialog was not answered by the user ({report.get('by') or 'unknown'}).")
    return _refused(check, "The user did not confirm it in the dialog." if report.get("answered")
                    else "The dialog was not answered.")
