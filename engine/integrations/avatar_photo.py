"""
The animated photograph (owner 2026-11-11): the 2D avatar of the avatar app (a separate local application,
`<command> serve`) in the companion window instead of the drawn character, its face moved by the state it is given
and its mouth by the voice. Off by default (integrations.avatar_photo); owner only; with the avatar app not
installed the drawn character stays, nothing fails.
  CarlEgid'S OWN INSTANCE (owner 2026-11-11: "carlegid usa sì la libreria ma in modo indipendente"): every operation
  goes to a private, muted avatar app that CarlEgid starts and stops (engine/integrations/avatar_instance.py, port
  8786 by default), never to the owner's own studio (8765); an explicit url only on purpose.

  ITS EXPRESSION: CarlEgid has no felt state; its face follows the cue of the words it says (avatar_faces.py). FACES
  holds the one expression of its own the avatar app does not have built in (thoughtful), defined with
  define_expression again at every view (the avatar app keeps it in memory only).
  MOUTH FROM ITS VOICE: the interface measures the loudness of the voice's audio (levels 0..1, RATE a second) and the
  avatar's lip_sync follows it without playing anything; without levels the procedural mouth (set_talking).
  VISEMES (owner 2026-11-16: "sincronizza meglio il labiale ... non regredire"; settings visemes, on): the interface
  also names the clip it plays (its SHA-1) and where in it the levels start; the clip's track of the lips' shapes,
  built when it was synthesized (engine/integrations/lipsync), goes with the levels: the jaw from the phonemes, the
  lips spread, rounded, pressed (m b p) or on the teeth (f v), the whole moved earlier by lipsync_lead_s. An
  avatar app that does not know the channels gets the levels alone, as before.

  settings      integrations.avatar_photo: {enabled: false, url: "" (CarlEgid's own instance), port: 8786,
                command: COMMAND, storage_dir: "" (the media folder's avatar/heads), head_3d: "" (a saved 3D
                head loaded read-only), embed_path: "/embed", photo: "" (the configured frontal photograph; empty:
                the avatar app's own portrait), visemes: true (the lips' shapes too), lipsync_lead_s: 0.03,
                carlegid_photo: "~/facce di CarlEgid/1_frontale.png", carlegid_head_3d: "" (<storage>/carlegid_head.npz)}
  ready(...)    CarlEgid's own instance answers (started when needed); start(...) the same at engine start
  view(...)     what the interface needs: enabled, reachable, the embed page's URL
  CarlEgid'S OWN FACE (owner 2026-11-16): the instance shows CarlEgid's photograph (carlegid_photo, else the
                configured photo) and 3D head (carlegid_head_3d): avatar_faces.py
  faces(...)    its own expressions defined on the avatar (FACES)
  lip_sync(...) the mouth following the voice's levels (and its visemes), else the procedural mouth
  THE PHOTOGRAPH: the avatar app starts with its own bundled sample portrait (or settings photo), so the photograph
  shown is set on the avatar whenever it shows another one (the avatar app's state tells which photo it shows,
  image.source), checked when the window opens and then at most every PHOTO_EVERY_S.
  keep_photo(...) a photograph on the avatar (loaded only when it shows another)
  PHOTO OR 3D HEAD (owner 2026-11-11): the animated photograph by default (settings mode "2d", again at every engine
  start), the 3D head only when the owner presses its button under the companion window (choose).
  keep_mode(...) the chosen presentation: the avatar app's mode is one for all its clients (its Studio may switch it), so
                 it is set again at every face sent
  choose(...)   the owner's button: "2d" or "3d"
  WHERE IT LOOKS (owner 2026-11-11): ahead by default; two more buttons make its eyes follow the pointer (the
  interface sends where it is, look_at) or the face of whoever speaks in front of this computer's webcam (the avatar app's
  own eye contact, its default camera; released whenever the companion window closes).
  gaze(...)     the owner's gaze button: "ahead", "pointer" or "face"; look(...) one pointer position
  webcams()     this computer's webcams {device, name} (Linux: video4linux capture nodes, the metadata nodes left
                out); with more than one the interface offers a choice, the eye contact then reads that one
  send(...)     one avatar operation over its HTTP API (POST /api/operations/<name>), short timeout, never raises
                (None while the private instance is not running)
"""

from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path
from typing import Any

import httpx

from engine.core.platform.http_client import LOCAL, make_client
from engine.integrations import avatar_instance

logger = logging.getLogger(__name__)

DEFAULTS = {"enabled": False, "url": "", "port": 8786, "command": avatar_instance.COMMAND, "storage_dir": "", "head_3d": "",
            "embed_path": "/embed", "mode": "2d", "gaze": "ahead", "photo": "", "visemes": True, "visemes_aligned": False,
            "lipsync_lead_s": 0.03, "carlegid_photo": "~/facce di CarlEgid/1_frontale.png", "carlegid_head_3d": ""}
GAZES = ("ahead", "pointer", "face")  # straight ahead, the pointer, the speaker's face (webcam)
MODES = ("2d", "3d")                  # the animated photograph, the reconstructed 3D head
_chosen: dict[str, str] = {}          # the owner's button choice until the engine restarts (then the default again)
TIMEOUT_S = 2.0
LOAD_TIMEOUT_S = 20.0                 # loading a portrait reads and analyses the photo
PHOTO_EVERY_S = 20.0                  # the photograph is checked at most this often (the avatar app may have restarted)
_photo_checked: dict[str, float] = {}  # when it was last checked
FACES: dict[str, dict[str, list[float]]] = {
    # CarlEgid's concentration (avatar_faces.CUES "thoughtful"): the brow lowerer, light (AU 4: brows down and drawn
    # together, the face of mental effort; Rozin & Cohen 2003), the lips a little pressed (AU 24); magnitudes OURS
    "thoughtful": {"brow_l_inner": [0.004, 0.006], "brow_r_inner": [-0.004, 0.006], "brow_l_mid": [0.0, 0.003],
                   "brow_r_mid": [0.0, 0.003], "mouth_l": [0.002, 0.0], "mouth_r": [-0.002, 0.0]},
}
VIDEO4LINUX = Path("/sys/class/video4linux")
RATE = 100                            # lip-sync levels a second
LIPSYNC_WAIT_S = 0.4                  # a clip's track is waited for this long at most (built when it was synthesized)


def options(settings: Any) -> dict:
    found = (getattr(settings, "integrations", None) or {}).get("avatar_photo") or {}
    merged = {**DEFAULTS, **(found if isinstance(found, dict) else {})}
    merged["command"] = str(merged.get("command") or "").strip() or avatar_instance.COMMAND   # "": the app's own
    return merged


def base_url(settings: Any) -> str:
    """Where every operation goes: CarlEgid's own instance (or the url set on purpose)."""
    return avatar_instance.base_url(options(settings))


async def ready(settings: Any) -> bool:
    """CarlEgid's own instance answers, started (again) when needed; True for an url set on purpose."""
    data_dir = getattr(getattr(settings, "paths", None), "data_dir", None)
    return await avatar_instance.INSTANCE.ensure(options(settings), data_dir, photo_path(settings), mode(settings))


async def start(settings: Any) -> str:
    """At engine start (warm_up): the instance started in the background; "" or why it is not there."""
    if not options(settings)["enabled"]:
        return ""
    return "" if await ready(settings) else "CarlEgid's avatar instance not running: the drawn companion stays"


def view(settings: Any, reachable: bool, has_3d: bool = False) -> dict:
    found = options(settings)
    base = base_url(settings)
    return {"enabled": bool(found["enabled"]), "reachable": reachable, "url": base,
            "embed_url": f"{base}{found['embed_path']}", "mode": mode(settings), "has_3d": has_3d,
            "gaze": gaze_choice(settings), "webcams": webcams()}


def gaze_choice(settings: Any) -> str:
    found = _chosen.get("gaze") or str(options(settings)["gaze"])
    return found if found in GAZES else "ahead"


def mode(settings: Any) -> str:
    """The presentation shown: the owner's button choice, else the settings default (the photograph)."""
    found = _chosen.get("mode") or str(options(settings)["mode"])
    return found if found in MODES else "2d"


async def send(settings: Any, operation: str, arguments: dict, timeout: float = TIMEOUT_S) -> dict | None:
    """The operation's reply, or None when the avatar app does not answer (never raises)."""
    if not await ready(settings):
        return None
    url = f"{base_url(settings)}/api/operations/{operation}"
    try:
        async with make_client(LOCAL, timeout=timeout) as client:
            reply = await client.post(url, json=arguments)
        return reply.json() if reply.status_code < 500 else None
    except (httpx.HTTPError, ValueError) as exc:
        logger.debug("Avatar operation %s: the app was not reached: %s", operation, exc)
        return None


def photo_path(settings: Any) -> Path | None:
    """The configured photograph's file (settings photo, ~ expanded), or None when unset or missing."""
    found = str(options(settings).get("photo") or "").strip()
    if not found:
        return None
    path = Path(found).expanduser().resolve()
    return path if path.is_file() else None


async def keep_photo(settings: Any, force: bool = False, path: Path | None = None) -> bool:
    """The configured photograph (or `path`: CarlEgid's, avatar_faces.py) on the avatar: loaded when the avatar app shows another (its
    bundled sample after a start, or a photo another client loaded). At most every PHOTO_EVERY_S unless force. True
    when that photograph is shown."""
    path = path or photo_path(settings)
    if path is None:
        return False
    now = time.monotonic()
    if not force and now - _photo_checked.get(str(path), -PHOTO_EVERY_S) < PHOTO_EVERY_S:
        return True
    _photo_checked[str(path)] = now
    state = await send(settings, "get_state", {})
    shown = (((state or {}).get("data") or {}).get("image") or {}).get("source")
    if shown == str(path):
        return True
    reply = await send(settings, "load_image", {"source": str(path)}, timeout=LOAD_TIMEOUT_S)
    loaded = bool(reply and reply.get("ok", True))
    if not loaded:
        _photo_checked.pop(str(path), None)                 # try again with the next face
        logger.info("The avatar app did not load the photograph %s: %s", path, (reply or {}).get("error"))
    return loaded


async def reachable(settings: Any) -> bool:
    """The avatar app answers AND serves its avatar-only page (until that page exists the drawn companion stays: never a
    blank frame or the whole Studio in the companion window)."""
    if not await ready(settings):
        return False
    url = f"{base_url(settings)}{options(settings)['embed_path']}"
    try:
        async with make_client(LOCAL, timeout=TIMEOUT_S) as client:
            return (await client.get(url)).status_code == 200
    except httpx.HTTPError:
        return False


async def keep_mode(settings: Any, head: bool = True) -> dict | None:
    """The chosen presentation set on the avatar (its reply: has_3d tells whether a 3D head exists). head False: the
    face shown has no 3D head of its own in the instance (CarlEgid without one): the photograph, the choice kept."""
    if not head:
        return await send(settings, "set_mode", {"mode": "2d"})
    reply = await send(settings, "set_mode", {"mode": mode(settings)})
    if reply is not None and reply.get("ok") is False and mode(settings) != "2d":   # no 3D head (any more): the photo
        _chosen["mode"] = "2d"
        reply = await send(settings, "set_mode", {"mode": "2d"})
    return reply


async def choose(settings: Any, wanted: str) -> dict:
    """The owner's button: {mode, ok}; a 3D head that does not exist leaves the photograph."""
    if wanted not in MODES:
        return {"mode": mode(settings), "ok": False}
    reply = await send(settings, "set_mode", {"mode": wanted})
    ok = bool(reply and reply.get("ok", True))
    if ok:
        _chosen["mode"] = wanted
    return {"mode": mode(settings), "ok": ok}


async def faces(settings: Any) -> None:
    for name, offsets in FACES.items():
        await send(settings, "define_expression", {"name": name, "offsets": offsets})


def visemes_on(settings: Any) -> bool:
    """The mouth takes the lips' shapes from what is said (integrations.avatar_photo.visemes), not only the loudness."""
    found = options(settings)
    return bool(found["enabled"]) and bool(found.get("visemes"))


def visemes_aligned(settings: Any) -> bool:
    """...also for a voice that does not tell its phonemes' timings (the saved voices): the text's phonemes aligned to
    the audio (visemes_aligned, off: measured 2026-11-16, lips shut on more loud vowels than with the loudness)."""
    return visemes_on(settings) and bool(options(settings).get("visemes_aligned"))


def _shaped(settings: Any, levels: list[float], audio_id: str | None, at: float | None,
            started: float) -> tuple[list[float], dict | None]:
    """The levels and the clip's viseme channels from the same moment of the voice: `at` (where the levels start, s)
    plus the time spent here plus the lead (lipsync_lead_s: what the request and the picture take to reach the screen,
    measured), so the mouth shows what is being said when it is seen. Without a track: the levels as they came."""
    from engine.integrations.lipsync import store

    found = store.track_for(audio_id, LIPSYNC_WAIT_S) if audio_id and at is not None else None
    usable = {"phonemes", "aligned"} if visemes_aligned(settings) else {"phonemes"}
    if found is None or found.source not in usable:          # the audio alone: never (measured worse than loudness)
        return levels, None
    lead = min(0.5, max(0.0, float(options(settings).get("lipsync_lead_s") or 0.0)))
    extra = int(round((time.perf_counter() - started + lead) * RATE))
    channels = found.sliced(max(0.0, float(at)) + extra / RATE)
    levels = levels[extra:]
    return levels, {name: values[:len(levels)] for name, values in channels.items()}


async def lip_sync(settings: Any, active: bool, levels: list[float] | None = None, delay: float = 0.0,
                   audio_id: str | None = None, at: float | None = None) -> bool:
    """The mouth follows the voice's levels (lip_sync) and, with visemes on and the clip known (audio_id: the SHA-1
    of the clip, at: where in it the levels start), the lips' shapes; else talks procedurally; stopped when the voice
    ends. An avatar app without viseme channels is sent the levels alone."""
    started = time.perf_counter()
    if not active:
        reply = await send(settings, "stop_speaking", {})
        await send(settings, "set_talking", {"active": False})
        return bool(reply)
    if levels:
        shapes = None
        if visemes_on(settings) and audio_id:
            levels, shapes = await asyncio.to_thread(_shaped, settings, list(levels), audio_id, at, started)
        clean = [round(min(1.0, max(0.0, float(value))), 3) for value in levels]
        arguments = {"levels": clean, "rate": RATE, "delay": max(0.0, min(10.0, delay))}
        if shapes and clean:
            reply = await send(settings, "lip_sync", {**arguments, "visemes": shapes})
            if reply and reply.get("ok", True):
                return True
        if clean:
            reply = await send(settings, "lip_sync", arguments)
            if reply and reply.get("ok", True):
                return True
    reply = await send(settings, "set_talking", {"active": True})
    return bool(reply and reply.get("ok", True))


def webcams(root: Path = VIDEO4LINUX) -> list[dict]:
    """[{device, name}] of this computer's webcams, device = the N of /dev/videoN (OpenCV's index on Linux); a
    webcam's second node (index 1, its metadata) is not one. Elsewhere (no video4linux): [] = the avatar app's default."""
    found = []
    try:
        for node in root.glob("video*"):
            index = (node / "index").read_text().strip() if (node / "index").exists() else "0"
            if index == "0" and node.name[5:].isdigit():
                name = (node / "name").read_text().strip()
                head, _, tail = name.partition(": ")
                found.append({"device": int(node.name[5:]), "name": head if head == tail else name})   # "X: X" -> "X"
    except OSError:
        return []
    return sorted(found, key=lambda camera: camera["device"])


async def gaze(settings: Any, wanted: str, active: bool = True, device: int | None = None) -> dict:
    """The owner's gaze button ({gaze, ok}). active False (the companion window closed): the webcam released, the
    choice kept for the next time it opens. device: the webcam chosen among webcams() (else the avatar app's default)."""
    if wanted not in GAZES:
        return {"gaze": gaze_choice(settings), "ok": False}
    if wanted == "face" and active:
        arguments: dict[str, Any] = {"source": "camera"}
        if device is not None and any(camera["device"] == device for camera in webcams()):
            arguments["device"] = device
        await send(settings, "stop_eye_contact", {})           # another webcam chosen: the old one released first
        reply = await send(settings, "start_eye_contact", arguments)
        ok = bool(reply and reply.get("ok", True))
    else:
        await send(settings, "stop_eye_contact", {})
        reply = await send(settings, "look_at", {"x": 0.0, "y": 0.0})       # ahead (the pointer moves it from here)
        ok = reply is not None
    if active and ok:
        _chosen["gaze"] = wanted
    return {"gaze": gaze_choice(settings), "ok": ok}


async def look(settings: Any, x: float, y: float) -> bool:
    """One pointer position, [-1, 1] each way from the picture's centre (negative x: image left; positive y: down)."""
    reply = await send(settings, "look_at", {"x": round(max(-1.0, min(1.0, x)), 3), "y": round(max(-1.0, min(1.0, y)), 3)})
    return bool(reply and reply.get("ok", True))
