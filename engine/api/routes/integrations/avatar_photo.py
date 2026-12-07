"""
CarlEgid's animated photograph (engine/integrations/avatar_photo.py; the avatar app). Owner only: the interface
reaches the avatar app's own page only for the picture; every command goes through here (the browser page is HTTPS,
the avatar app plain HTTP without CORS), so no other account can move the face.

  GET  /api/avatar-photo              {enabled, reachable, url, embed_url, who}; usable: the avatar app set to its 2D mode.
                                      who: "carlegid" (the Entity's own face, engine/integrations/avatar_faces.py),
                                      "person" only while his photograph is missing (the configured photograph)
  POST /api/avatar-photo/expression   {cue?, face?}: her current state as a blend of expressions (CarlEgid's face: the cue of
                                      his words, companion_mood.js), sent to the avatar: {weights, sent}
  POST /api/avatar-photo/speech       {active, levels?, delay?, audio_id?, at?}: her voice starts (the mouth follows its
                                      levels and, with visemes on, the lips' shapes of the clip audio_id from `at`
                                      seconds; else talks procedurally) or stops: {sent}
  POST /api/avatar-photo/mode         {mode: "2d" | "3d"}: the owner's button, the photograph or the 3D head: {mode, ok}
  POST /api/avatar-photo/gaze         {gaze: "ahead" | "pointer" | "face", active?, device?}: where she looks, device
                                      the webcam chosen among the view's webcams: {gaze, ok}
  POST /api/avatar-photo/look         {x, y}: the pointer's position while she follows it: {sent}
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from engine.api.contracts import typed
from engine.api.contracts.companions import AvatarExpression, AvatarGaze, AvatarMode, AvatarPhotoView, AvatarSent
from engine.api.dependencies import get_services, require_owner
from engine.core.service_views import SettingsView
from engine.integrations import avatar_faces, avatar_photo

router = APIRouter(prefix="/api/avatar-photo", tags=["voice"], dependencies=[Depends(require_owner)])


class ModeBody(BaseModel):
    mode: str


class GazeBody(BaseModel):
    gaze: str
    active: bool = True                            # False: the companion window closed (webcam released)
    device: int | None = None                      # the webcam (/dev/videoN) when there is more than one


class LookBody(BaseModel):
    x: float
    y: float


class ExpressionBody(BaseModel):
    cue: str | None = Field(default=None, max_length=20)                # CarlEgid's face: happy, sad, surprised...
    face: str | None = Field(default=None, max_length=20)               # "carlegid": his face whatever the self


class SpeechBody(BaseModel):
    active: bool
    levels: list[float] | None = Field(default=None, max_length=60000)   # her voice's loudness, RATE a second
    delay: float = 0.0                                                  # seconds until that audio starts
    audio_id: str | None = Field(default=None, max_length=64)           # the clip's SHA-1 (its visemes, lipsync/store.py)
    at: float | None = None                                             # where in the clip the levels start (s)


@router.get("", **typed(AvatarPhotoView))
async def avatar_photo_view(face: str | None = None, services: SettingsView = Depends(get_services)):
    settings = services.settings
    usable = bool(avatar_photo.options(settings)["enabled"]) and await avatar_photo.reachable(settings)
    face = avatar_faces.who(settings, False)                 # no person: the Entity's own face (`face` is ignored)
    has_3d = False
    if usable:                                     # the owner's choice: the photograph unless he pressed 3D
        holds = await avatar_faces.keep_face(settings, face, force=True)   # hers or his, not the avatar app's portrait
        reply = await avatar_photo.keep_mode(settings, head=holds)
        has_3d = holds and bool(((reply or {}).get("data") or {}).get("has_3d"))
        await avatar_photo.faces(settings)         # her own faces (the avatar app keeps them in memory only)
    return {**avatar_photo.view(settings, usable, has_3d), "who": face}


@router.post("/expression", **typed(AvatarExpression))
async def avatar_photo_expression(body: ExpressionBody | None = None, services: SettingsView = Depends(get_services)):
    if not avatar_photo.options(services.settings)["enabled"]:
        return {"weights": {}, "sent": False}
    status: dict[str, Any] = {}                                # no person: no felt state on the face
    face = avatar_faces.who(services.settings, False)
    if face == avatar_faces.CarlEgid:                          # plain CarlEgid: his face from the words he says
        avatar_faces.cue(body.cue if body else None)
        found = avatar_faces.weights()
    else:
        avatar_photo.mark_shown()                              # the companion window shows her now
        found = avatar_photo.posed() or avatar_photo.weights(status)   # on purpose, else as she feels
    holds = await avatar_faces.keep_face(services.settings, face)     # the avatar app may have restarted, or the face changed
    await avatar_photo.keep_mode(services.settings, head=holds)       # another client of the avatar app may have switched it
    reply = await avatar_photo.send(services.settings, "blend_expressions", {"weights": found})
    if reply is not None and reply.get("ok") is False:        # the avatar app restarted: the faces defined again
        await avatar_photo.faces(services.settings)
        reply = await avatar_photo.send(services.settings, "blend_expressions", {"weights": found})
    return {"weights": found, "sent": bool(reply and reply.get("ok", True))}


@router.post("/speech", **typed(AvatarSent))
async def avatar_photo_speech(body: SpeechBody, services: SettingsView = Depends(get_services)):
    if not avatar_photo.options(services.settings)["enabled"]:
        return {"sent": False}
    return {"sent": await avatar_photo.lip_sync(services.settings, body.active, body.levels, body.delay,
                                                body.audio_id, body.at)}


@router.post("/mode", **typed(AvatarMode))
async def avatar_photo_mode(body: ModeBody, services: SettingsView = Depends(get_services)):
    if not avatar_photo.options(services.settings)["enabled"]:
        return {"mode": avatar_photo.mode(services.settings), "ok": False}
    return await avatar_photo.choose(services.settings, body.mode)


@router.post("/gaze", **typed(AvatarGaze))
async def avatar_photo_gaze(body: GazeBody, services: SettingsView = Depends(get_services)):
    if not avatar_photo.options(services.settings)["enabled"]:
        return {"gaze": avatar_photo.gaze_choice(services.settings), "ok": False}
    return await avatar_photo.gaze(services.settings, body.gaze, body.active, body.device)


@router.post("/look", **typed(AvatarSent))
async def avatar_photo_look(body: LookBody, services: SettingsView = Depends(get_services)):
    if not avatar_photo.options(services.settings)["enabled"]:
        return {"sent": False}
    return {"sent": await avatar_photo.look(services.settings, body.x, body.y)}
