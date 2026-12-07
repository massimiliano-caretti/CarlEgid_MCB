"""
The face the companion window shows: CarlEgid's own (the Entity: there are no persons). The animated photograph is
moved like any avatar face: lip-sync with visemes, blinking, breathing, idle head motion, gaze and eye contact, 3D head.

  CarlEgid's private avatar instance (avatar_instance.py) shows his portrait (load_image, 0.5-1.8 s when the avatar
  app's calibration and key bank are cached) and his 3D head (load_avatar_3d, 0.1-0.4 s, read-only). One-off: the
  first time a new portrait is loaded the avatar app builds its key bank in the background (~15 min of niced CPU,
  cached on disk by the photo's content afterwards).

  who(...)        always "carlegid" (kept for the view's `who` field, which the interface reads)
  carlegid_photo  integrations.avatar_photo.carlegid_photo (default ~/facce di CarlEgid/1_frontale.png, ~ expanded)
  photo(...)      the photograph shown: his, else the configured one (integrations.avatar_photo.photo), else none
                  (the avatar app's own portrait)
  head_file(...)  his 3D head: carlegid_head_3d, else carlegid_head.npz in CarlEgid's media folder (built once by
                  scripts/dev/build_carlegid_head.py from his views), also read at the shared place of before until
                  migrated. None: no 3D head, the photograph only
  keep_face(...)  the instance shows his face (photograph, and 3D head when there is one); whether it holds his own 3D
                  head (else the 3D button stays off and the photograph is shown); force: the photograph checked now
                  (the window opens) instead of at most every PHOTO_EVERY_S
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

CarlEgid = "carlegid"
HEAD_FILE = "carlegid_head.npz"       # his 3D head in the instance's storage folder
RESTORED_HEAD = avatar_instance.RESTORED   # the head the avatar app restores at its start
HEAD_TIMEOUT_S = 30.0
CUE_HOLD_S = 8.0                      # a cue from his words fades back to his resting face after this long
# His face from the words he says (companion_mood.js), mild: a reaction, not a felt state (weights OURS)
CUES: dict[str, dict[str, float]] = {
    "happy": {"happy": 0.5}, "sad": {"sad": 0.35}, "surprised": {"surprise": 0.45},
    "thoughtful": {"thoughtful": 0.7}, "neutral": {"neutral": 1.0},
}
_state: dict[str, Any] = {"head": False, "starts": -1, "photo": None}
_cue: dict[str, Any] = {}
_locks: dict[int, asyncio.Lock] = {}


# --------------------------------------------------------------------------- #
# His face and its files
# --------------------------------------------------------------------------- #

def carlegid_photo(settings: Any) -> Path | None:
    """CarlEgid's frontal photograph, or None when unset or missing (being regenerated, moved...)."""
    found = str(avatar_photo.options(settings).get("carlegid_photo") or "").strip()
    if not found:
        return None
    path = Path(found).expanduser()
    return path.resolve() if path.is_file() else None


def who(settings: Any = None, self_on: bool | None = None) -> str:
    """The face shown: always CarlEgid's (the arguments are kept for the callers of before)."""
    return CarlEgid


def photo(settings: Any) -> Path | None:
    """The photograph shown: his, else the configured one, else None (the avatar app's own portrait)."""
    return carlegid_photo(settings) or avatar_photo.photo_path(settings)


def head_file(settings: Any) -> Path | None:
    """His saved 3D head (a file that exists), or None."""
    found = avatar_photo.options(settings)
    explicit = str(found.get("carlegid_head_3d") or "").strip()
    if explicit:
        path = Path(explicit).expanduser()
    else:
        data_dir = getattr(getattr(settings, "paths", None), "data_dir", None)
        where = avatar_instance.folders(found, data_dir) if avatar_instance.private(found) else None
        if where is None:
            return None
        path = where["storage"] / HEAD_FILE              # in CarlEgid's media folder
        if not path.is_file():
            path = where["legacy_storage"] / HEAD_FILE   # the shared place of before, until the migration moves it
    return path.resolve() if path.is_file() else None


# --------------------------------------------------------------------------- #
# The instance shows his face
# --------------------------------------------------------------------------- #

def _lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    return _locks.setdefault(id(loop), asyncio.Lock())


async def keep_face(settings: Any, face: str = CarlEgid, force: bool = False) -> bool:
    """His photograph and 3D head on the avatar; True when the instance holds his own 3D head."""
    async with _lock():
        if avatar_instance.INSTANCE.starts != _state["starts"]:   # (re)started: its own photo and head again
            _state.update(head=False, starts=avatar_instance.INSTANCE.starts, photo=None)
        path = photo(settings)
        if path is not None:
            await avatar_photo.keep_photo(settings, force=force or path != _state["photo"], path=path)
        _state["photo"] = path
        if not _state["head"]:
            head = head_file(settings)
            if head is not None:
                reply = await avatar_photo.send(settings, "load_avatar_3d", {"path": str(head)}, HEAD_TIMEOUT_S)
                if reply and reply.get("ok", True):
                    _state["head"] = True
                else:
                    logger.info("The avatar app did not load the 3D head %s: %s", head, (reply or {}).get("error"))
        return bool(_state["head"])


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
