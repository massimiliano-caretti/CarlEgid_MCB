"""
Whose face the companion window shows (owner 2026-11-16): her animated photograph while her self is on (the button
with her name), CarlEgid's own while it is off (the Garr button: plain CarlEgid answers). Everything else of the avatar is
the same for both: lip-sync with visemes, blinking, breathing, idle head motion, gaze and eye contact, 3D head.

  ONE INSTANCE, TWO FACES (measured 2026-11-16, a test instance on this laptop beside the live one, key banks
  cached): CarlEgid's private avatar instance (avatar_instance.py) switches portrait with load_image in 0.5-1.8 s (the
  calibration back from the avatar app's content-addressed landmark store, the key bank from its disk cache) and 3D head
  with load_avatar_3d in 0.1-0.4 s (read-only); idle ~1 % CPU and ~540 MB RSS holding both faces, against ~310 MB
  for hers alone. A second instance would add its own ~8 s start, ~310 MB, idle loop and webcam for a face never
  shown at the same time as the other: the idle cost doubled, so it is not used. One-off: the first time a new
  portrait is loaded the avatar app builds its key bank in the background (~15 min of niced CPU here, the neural model
  then held in that process, ~2.5 GB, until it restarts), cached on disk by the photo's content afterwards.

  who(...)        "person" or "carlegid" for a self on / off; CarlEgid's photograph (or hers) missing: "person" (her
                  face, as before: nothing fails)
  carlegid_photo  integrations.avatar_photo.carlegid_photo (default ~/facce di CarlEgid/1_frontale.png, ~ expanded)
  head_file(...)  the 3D head to load for each: hers = head_3d, else the head the instance restores at its start
                  (<storage>/current.npz, her media folder); his = carlegid_head_3d, else carlegid_head.npz in
                  CarlEgid's media folder (built once by scripts/dev/build_carlegid_head.py from his views); each
                  also read at the shared place of before until migrated. None: no 3D head, the photograph only
  keep_face(...)  the instance shows that face (photograph, and 3D head when there is one); whether it holds that
                  face's own 3D head (else the 3D button stays off and the photograph is shown); force: the
                  photograph checked now (the window opens) instead of at most every PHOTO_EVERY_S
  cue(...)        CarlEgid has no felt state: his face follows the words he says (companion_mood.js names a cue:
                  happy, sad, surprised, thoughtful), mild and held CUE_HOLD_S; weights() what to show now
"""

from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path
from typing import Any

from engine.integrations import avatar_instance, avatar_photo

logger = logging.getLogger(__name__)

PERSON, CarlEgid = "person", "carlegid"
HEAD_FILE = "carlegid_head.npz"       # his 3D head in the instance's storage folder
RESTORED_HEAD = avatar_instance.RESTORED   # the head the avatar app restores at its start
HEAD_TIMEOUT_S = 30.0
CUE_HOLD_S = 8.0                      # a cue from his words fades back to his resting face after this long
# His face from the words he says (companion_mood.js), mild: a reaction, not a felt state (weights OURS)
CUES: dict[str, dict[str, float]] = {
    "happy": {"happy": 0.5}, "sad": {"sad": 0.35}, "surprised": {"surprise": 0.45},
    "thoughtful": {"thoughtful": 0.7}, "neutral": {"neutral": 1.0},
}
_state: dict[str, Any] = {"who": PERSON, "head": PERSON, "starts": -1}
_cue: dict[str, Any] = {}
_locks: dict[int, asyncio.Lock] = {}


# --------------------------------------------------------------------------- #
# Whose face, and its files
# --------------------------------------------------------------------------- #

def carlegid_photo(settings: Any) -> Path | None:
    """CarlEgid's frontal photograph, or None when unset or missing (being regenerated, moved...)."""
    found = str(avatar_photo.options(settings).get("carlegid_photo") or "").strip()
    if not found:
        return None
    path = Path(found).expanduser()
    return path.resolve() if path.is_file() else None


def who(settings: Any, self_on: bool | None) -> str:
    """Whose face to show: hers with her self on; CarlEgid's with it off, when his photograph exists (and hers is set:
    without it the avatar app's own sample portrait could not come back)."""
    if self_on or carlegid_photo(settings) is None or avatar_photo.photo_path(settings) is None:
        return PERSON
    return CarlEgid


def photo_of(settings: Any, face: str) -> Path | None:
    return carlegid_photo(settings) if face == CarlEgid else avatar_photo.photo_path(settings)


def head_file(settings: Any, face: str) -> Path | None:
    """The saved 3D head of that face (a file that exists), or None."""
    found = avatar_photo.options(settings)
    explicit = str(found.get("carlegid_head_3d" if face == CarlEgid else "head_3d") or "").strip()
    if explicit:
        path = Path(explicit).expanduser()
    else:
        data_dir = getattr(getattr(settings, "paths", None), "data_dir", None)
        where = avatar_instance.folders(found, data_dir, face) if avatar_instance.private(found) else None
        if where is None:
            return None
        name = HEAD_FILE if face == CarlEgid else RESTORED_HEAD
        path = where["storage"] / name                   # his in CarlEgid's media folder, hers in hers
        if not path.is_file():
            path = where["legacy_storage"] / name        # the shared place of before, until the migration moves it
    return path.resolve() if path.is_file() else None


# --------------------------------------------------------------------------- #
# The instance shows that face
# --------------------------------------------------------------------------- #

def _lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    return _locks.setdefault(id(loop), asyncio.Lock())


async def keep_face(settings: Any, face: str, force: bool = False) -> bool:
    """Her or his photograph and 3D head on the avatar; True when the instance holds this face's own 3D head."""
    async with _lock():
        switched = face != _state["who"]
        if avatar_instance.INSTANCE.starts != _state["starts"]:   # (re)started: her photo and head again
            _state.update(head=PERSON, starts=avatar_instance.INSTANCE.starts)
        path = photo_of(settings, face)
        if path is not None:
            await avatar_photo.keep_photo(settings, force=force or switched, path=path)
        _state["who"] = face
        if _state["head"] != face:
            head = head_file(settings, face)
            if head is not None:
                reply = await avatar_photo.send(settings, "load_avatar_3d", {"path": str(head)}, HEAD_TIMEOUT_S)
                if reply and reply.get("ok", True):
                    _state["head"] = face
                else:
                    logger.info("The avatar app did not load the 3D head %s: %s", head, (reply or {}).get("error"))
        return _state["head"] == face


def shown() -> str:
    """The face the companion window was last given."""
    return str(_state["who"])


# --------------------------------------------------------------------------- #
# CarlEgid's expression from his words
# --------------------------------------------------------------------------- #

def cue(name: str | None, now: float | None = None) -> None:
    """A cue of his words (companion_mood.js); unknown names are ignored, "neutral" ends the current one."""
    if name in CUES:
        _cue.update(name=name, until=(time.time() if now is None else now) + CUE_HOLD_S)


def weights(now: float | None = None) -> dict[str, float]:
    """His face now: the last cue while it lasts, else his resting face."""
    if _cue and (time.time() if now is None else now) < _cue["until"]:
        return dict(CUES[_cue["name"]])
    return {"neutral": 1.0}
