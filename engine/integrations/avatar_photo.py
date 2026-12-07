"""
The animated photograph (owner 2026-11-11): the 2D avatar of the avatar app (a separate local application,
`<command> serve`) in the companion window instead of the drawn character, its face moved by the state it is given
and its mouth by the voice. Off by default (integrations.avatar_photo); owner only; with the avatar app not
installed the drawn character stays, nothing fails.
  CarlEgid'S OWN INSTANCE (owner 2026-11-11: "carlegid usa sì la libreria ma in modo indipendente"): every operation
  goes to a private, muted avatar app that CarlEgid starts and stops (engine/integrations/avatar_instance.py, port
  8786 by default), never to the owner's own studio (8765); an explicit url only on purpose.

  FACE FROM HER STATE (not from the answer's words, as companion_mood.js guesses): her named emotion and its intensity
  (affect.name_emotion, Barrett / OCC) become a blend of the avatar's prototype expressions (neutral, happy, sad,
  surprise, angry, and her own faces below), each emotion's blend after the prototypes of the facial-expression
  literature (Ekman & Friesen 1978 FACS; Ekman 1992: happiness, sadness, surprise, fear, anger); the weights and the
  emotions without a prototype of their own (worry, dejection, unease, guilt...) are OURS. Without a named emotion,
  core affect alone (Russell 1980): valence > 0 a smile, < 0 sadness, scaled. Intensity is capped (MAX_WEIGHT): a
  face never more extreme than her state, and anger only for an emotion that is never aimed at the person (her
  frustration with the world; affect.py's bounds). Asleep: neutral.
  HER OWN FACES (FACES, defined on the avatar with define_expression, again at every view: the avatar app keeps them in
  memory only), landmark offsets after the FACS action units (Ekman & Friesen 1978; magnitudes OURS, on the scale of
  the avatar app's own built-ins): fear (AU 1+2+4+5+20), tenderness (a soft smile, lids a little lowered), tired (AU 43
  lids drooping, brows down) and fever (heavy lids, the inner brows raised in discomfort, lips apart: the owner's
  rule, a hot body is a FEVER). Tired follows her alertness (clock.alertness, groggy); fever her body's need to cool.
  MOUTH FROM HER VOICE: the interface measures the loudness of her voice's audio (levels 0..1, RATE a second) and the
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
  CarlEgid'S OWN FACE (owner 2026-11-16): with her self off (the Garr button) the same instance shows CarlEgid's
                photograph (carlegid_photo) and 3D head (carlegid_head_3d) instead of hers: avatar_faces.py
  weights(...)  {expression: weight} for her current state
  faces(...)    her own faces defined on the avatar (fear, tenderness, tired, fever)
  lip_sync(...) the mouth following her voice's levels (and its visemes), else the procedural mouth
  HER PHOTOGRAPH (owner 2026-11-11: the talking photograph must be hers): the avatar app starts with its own
  bundled sample portrait, so the photograph shown is hers only when she is loaded: settings photo (the path of her
  frontal photo) is set on the avatar whenever it shows another one (the avatar app's state tells which photo it shows,
  image.source), checked when the window opens and then at most every PHOTO_EVERY_S with her faces.
  keep_photo(...) her photograph on the avatar (loaded only when it shows another)
  PHOTO OR 3D HEAD (owner 2026-11-11): the animated photograph by default (settings mode "2d", again at every engine
  start), the 3D head only when the owner presses its button under the companion window (choose).
  keep_mode(...) the chosen presentation: the avatar app's mode is one for all its clients (its Studio may switch it), so
                 it is set again at every face sent
  choose(...)   the owner's button: "2d" or "3d"
  WHERE SHE LOOKS (owner 2026-11-11): ahead by default; two more buttons make her eyes follow the pointer (the
  interface sends where it is, look_at) or the face of whoever speaks in front of this computer's webcam (the avatar app's
  own eye contact, its default camera; released whenever the companion window closes).
  gaze(...)     the owner's gaze button: "ahead", "pointer" or "face"; look(...) one pointer position
  ON PURPOSE (engine/assistant/personality/face.py, personality.face): pose(...) holds an expression she chose for a
  few seconds (posed() wins over her state meanwhile), then her felt face comes back by itself; seen(...) reads what
  the avatar really shows (the feedback of her own movement); shown() whether the companion window shows her now
  (it asks for her face every REFRESH_S while open, mark_shown).
  webcams()     this computer's webcams {device, name} (Linux: video4linux capture nodes, the metadata nodes left
                out); with more than one the interface offers a choice, the eye contact then reads that one
  send(...)     one avatar operation over its HTTP API (POST /api/operations/<name>), short timeout, never raises
                (None while the private instance is not running)
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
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
PHOTO_EVERY_S = 20.0                  # her photograph is checked at most this often (the avatar app may have restarted)
_photo_checked: dict[str, float] = {}  # when it was last checked
MAX_WEIGHT = 0.9
MIN_SHOWN = 0.25                      # a named emotion's face is visible from this weight (OURS)
# Her named emotions (affect.py) as blends of the avatar's prototypes (see the module docstring)
BLENDS: dict[str, dict[str, float]] = {
    "joy": {"happy": 1.0}, "excitement": {"happy": 0.8, "surprise": 0.4}, "content": {"happy": 0.45},
    "pride": {"happy": 0.8}, "gratitude": {"happy": 0.5, "tenderness": 0.45}, "relief": {"happy": 0.6},
    "interest": {"surprise": 0.35, "happy": 0.25},
    "worry": {"sad": 0.4, "fear": 0.3}, "fear": {"fear": 0.8, "surprise": 0.2},
    "frustration": {"angry": 0.55, "sad": 0.15}, "displeasure": {"angry": 0.4, "sad": 0.2},
    "dejection": {"sad": 0.8}, "sadness": {"sad": 1.0}, "disappointment": {"sad": 0.7},
    "loneliness": {"sad": 0.6, "tenderness": 0.2}, "unease": {"fear": 0.35, "sad": 0.2}, "guilt": {"sad": 0.65},
    "concern": {"sad": 0.35, "tenderness": 0.35}, "embarrassment": {"sad": 0.3, "happy": 0.25},
    "calm": {}, "": {},
}
FACES: dict[str, dict[str, list[float]]] = {
    "fear": {"brow_l_inner": [0.004, -0.02], "brow_r_inner": [-0.004, -0.02], "brow_l_mid": [0.0, -0.016],
             "brow_r_mid": [0.0, -0.016], "brow_l_outer": [0.0, -0.01], "brow_r_outer": [0.0, -0.01],
             "eye_l_top": [0.0, -0.005], "eye_r_top": [0.0, -0.005], "mouth_l": [-0.008, 0.004],
             "mouth_r": [0.008, 0.004], "mouth_bottom": [0.0, 0.008]},
    "tenderness": {"mouth_l": [-0.003, -0.006], "mouth_r": [0.003, -0.006], "eye_l_top": [0.0, 0.002],
                   "eye_r_top": [0.0, 0.002], "brow_l_inner": [0.0, -0.004], "brow_r_inner": [0.0, -0.004]},
    "tired": {"eye_l_top": [0.0, 0.006], "eye_r_top": [0.0, 0.006], "brow_l_outer": [0.0, 0.006],
              "brow_r_outer": [0.0, 0.006], "mouth_l": [0.0, 0.004], "mouth_r": [0.0, 0.004]},
    # a smile of the mouth alone (AU 12 without AU 6, the cheek raiser): the social, voluntary smile (Ekman, Davidson
    # & Friesen 1990: the Duchenne marker AU 6 goes with felt enjoyment; the built-in "happy" moves the eyes too).
    # Renders of 2026-11-11 (the owner: "non ha fatto il sorriso che gli avevo chiesto"): at 0.004 / 0.008 the
    # corners did not visibly move; 0.010 / 0.018 is a smile one sees
    "social_smile": {"mouth_l": [-0.010, -0.018], "mouth_r": [0.010, -0.018], "mouth_bottom": [0.0, -0.002]},
    "fever": {"eye_l_top": [0.0, 0.005], "eye_r_top": [0.0, 0.005], "brow_l_inner": [0.0, -0.009],
              "brow_r_inner": [0.0, -0.009], "mouth_bottom": [0.0, 0.006], "mouth_l": [0.0, 0.006],
              "mouth_r": [0.0, 0.006]},
    # CarlEgid's concentration (avatar_faces.CUES "thoughtful"): the brow lowerer, light (AU 4: brows down and drawn
    # together, the face of mental effort; Rozin & Cohen 2003), the lips a little pressed (AU 24); magnitudes OURS
    "thoughtful": {"brow_l_inner": [0.004, 0.006], "brow_r_inner": [-0.004, 0.006], "brow_l_mid": [0.0, 0.003],
                   "brow_r_mid": [0.0, 0.003], "mouth_l": [0.002, 0.0], "mouth_r": [-0.002, 0.0]},
}
VIDEO4LINUX = Path("/sys/class/video4linux")
REFRESH_S = 30                        # the companion window asks for her face this often while open (companion_photo.js)
SHOWN_S = 2.5 * REFRESH_S             # no request for this long: the window is closed (or the browser asleep)
_posed: dict[str, Any] = {}           # {weights, until}: an expression she makes on purpose, held until `until`
_shown: dict[str, float] = {}         # {at}: the last time the companion window asked for her face
RATE = 100                            # lip-sync levels a second
LIPSYNC_WAIT_S = 0.4                  # her clip's track is waited for this long at most (built when it was synthesized)
TIRED_BELOW, FEVER_ABOVE = 0.4, 0.5   # alertness under which she looks tired, cooling need over which a fever shows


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


def weights(status: dict) -> dict[str, float]:
    """{expression: weight} for her state (runtime.status()): her emotion's face plus how tired or feverish her
    body is; {"neutral": 1.0} when nothing shows."""
    if not status.get("on") or (status.get("clock") or {}).get("asleep"):
        return {"neutral": 1.0}
    found = _emotion(status)
    body = _body(status)
    if body:
        found = {**{key: value for key, value in found.items() if key != "neutral"}, **body}
    return found or {"neutral": 1.0}


def _body(status: dict) -> dict[str, float]:
    clock = status.get("clock") or {}
    alertness = clock.get("alertness")
    tired = 0.6 if clock.get("groggy") else (TIRED_BELOW - float(alertness)) / TIRED_BELOW * 0.8 \
        if isinstance(alertness, (int, float)) and alertness < TIRED_BELOW else 0.0
    cooling = float(((status.get("body") or {}).get("needs") or {}).get("cooling") or 0.0)
    fever = min(MAX_WEIGHT, (cooling - FEVER_ABOVE) * 2) if cooling > FEVER_ABOVE else 0.0
    return {key: round(value, 3) for key, value in (("tired", tired), ("fever", fever)) if value > 0}


def _emotion(status: dict) -> dict[str, float]:
    affect = (status.get("mind") or {}).get("affect") or {}
    emotion = affect.get("emotion") or {}
    name, intensity = str(emotion.get("name") or ""), float(emotion.get("intensity") or 0.0)
    if name and name in BLENDS:
        blend = BLENDS[name]
        if not blend:                                         # calm: her resting face
            return {"neutral": 1.0}
        scale = min(MAX_WEIGHT, max(MIN_SHOWN, intensity))
        return {key: round(min(MAX_WEIGHT, value * scale), 3) for key, value in blend.items()}
    valence = float(affect.get("valence") or 0.0)            # no category: core affect alone (Russell 1980)
    if abs(valence) < 0.1:
        return {"neutral": 1.0}
    return {"happy" if valence > 0 else "sad": round(min(MAX_WEIGHT, abs(valence)), 3)}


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
    """Her photograph's file (settings photo, ~ expanded), or None when unset or missing."""
    found = str(options(settings).get("photo") or "").strip()
    if not found:
        return None
    path = Path(found).expanduser().resolve()
    return path if path.is_file() else None


async def keep_photo(settings: Any, force: bool = False, path: Path | None = None) -> bool:
    """Her photograph (or `path`: CarlEgid's, avatar_faces.py) on the avatar: loaded when the avatar app shows another (its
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
        logger.info("The avatar app did not load her photograph %s: %s", path, (reply or {}).get("error"))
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
    """Her mouth takes the lips' shapes from what she says (integrations.avatar_photo.visemes), not only her loudness."""
    found = options(settings)
    return bool(found["enabled"]) and bool(found.get("visemes"))


def visemes_aligned(settings: Any) -> bool:
    """...also for a voice that does not tell its phonemes' timings (the saved voices): the text's phonemes aligned to
    the audio (visemes_aligned, off: measured 2026-11-16, lips shut on more loud vowels than with the loudness)."""
    return visemes_on(settings) and bool(options(settings).get("visemes_aligned"))


def _shaped(settings: Any, levels: list[float], audio_id: str | None, at: float | None,
            started: float) -> tuple[list[float], dict | None]:
    """The levels and her clip's viseme channels from the same moment of her voice: `at` (where the levels start, s)
    plus the time spent here plus the lead (lipsync_lead_s: what the request and the picture take to reach the screen,
    measured), so the mouth shows what she is saying when it is seen. Without a track: the levels as they came."""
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
    """The mouth follows her voice's levels (lip_sync) and, with visemes on and her clip known (audio_id: the SHA-1
    of the clip, at: where in it the levels start), the lips' shapes; else talks procedurally; stopped when her voice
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


def mark_shown(now: float | None = None) -> None:
    _shown["at"] = time.time() if now is None else now


def shown(now: float | None = None) -> bool:
    """The companion window showed her face lately (it asks for it every REFRESH_S while open)."""
    return (time.time() if now is None else now) - _shown.get("at", float("-inf")) < SHOWN_S


def posed(now: float | None = None) -> dict[str, float] | None:
    """The expression she holds on purpose, while it lasts (else None: her felt face)."""
    if _posed and (time.time() if now is None else now) < _posed["until"]:
        return dict(_posed["weights"])
    return None


async def pose(settings: Any, blend: dict[str, float], seconds: float, felt: Callable[[], dict[str, float]]) -> bool:
    """Her face makes `blend` now and holds it `seconds`; then her felt face (felt(), read at that moment) comes back."""
    until = time.time() + seconds
    _posed.update(weights=dict(blend), until=until)
    reply = await send(settings, "blend_expressions", {"weights": blend})
    if reply is not None and reply.get("ok") is False:        # the avatar app restarted: the faces defined again
        await faces(settings)
        reply = await send(settings, "blend_expressions", {"weights": blend})

    async def release() -> None:
        await asyncio.sleep(seconds)
        if _posed.get("until") == until:                      # no newer pose meanwhile
            _posed.clear()
            await send(settings, "blend_expressions", {"weights": felt()})
    asyncio.get_running_loop().create_task(release())
    return bool(reply and reply.get("ok", True))


ACTIONS = ("laugh", "sneeze", "cough")   # the avatar app's movements in time (perform), added to the face of the moment


async def act(settings: Any, action: str, seconds: float | None = None, count: int = 1, strength: float = 1.0) -> float:
    """Her face and head act out `action` now (a laugh of `seconds`, a sneeze, `count` coughs); its length in seconds,
    0.0 when the avatar did not do it."""
    arguments: dict = {"action": action, "strength": round(max(0.0, min(1.5, strength)), 2),
                       "count": max(1, min(5, int(count)))}
    if action == "laugh" and seconds:
        arguments["duration"] = round(max(0.8, min(20.0, float(seconds))), 1)
    reply = await send(settings, "perform", arguments)
    if not reply or reply.get("ok") is False:
        return 0.0
    return float(((reply.get("data") or {}).get("seconds")) or 0.0)


async def seen(settings: Any) -> dict[str, float]:
    """What her face really shows now ({expression: weight}, from the avatar's own state; {} when unknown)."""
    reply = await send(settings, "get_state", {})
    data = (reply or {}).get("data") or {}
    weights = (data.get("expression") or {}).get("weights") or {}
    return {str(name): round(float(value), 2) for name, value in weights.items() if float(value) >= 0.05}
