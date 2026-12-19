"""
Faces in a photograph, found by code before any photo-to-3D route runs (TODO_LIST OBJ-4, the likeness guard; the
gate itself is likeness_guard.py). No model call: a small face detector runs on this computer, on the CPU.

The detector is YuNet (OpenCV Zoo, MIT licence: face_detection_yunet_2023mar.onnx, 232 KB), run with onnxruntime,
which the engine already has. It ships inside CarlEgid (owner, 2026-12-19): vendor/face_detection_yunet_2023mar.onnx
next to this file, its licence vendor/LICENSE-yunet (docs/THIRD_PARTY_NOTICES.md). It is never downloaded. The
bundled copy is used first when its SHA-256 is the one pinned below; else, as before, the copy in the models folder
(paths.models_dir, e.g. ~/00_MODELLI_LLM/face_detection_yunet_2023mar/face_detection_yunet_2023mar.onnx, or the file
directly in that folder), again only with the pinned SHA-256. A file with another hash is never used. Nothing is
imported or loaded until a photo route runs.

  check(photo, model)   FaceCheck: status FACES (at least one face), NONE (the check ran and found none) or
                        UNCHECKED (the check could not run: no detector, a different file, no onnxruntime, an image
                        that cannot be read). UNCHECKED is treated as FACES by the gate: what cannot be checked is
                        refused, and the reason is said.

Conservative toward refusal: the score threshold is lower than the detector's usual 0.9 (SCORE); the image is also
checked turned by 90, 180 and 270 degrees (a sideways phone photo), and a large one in overlapping tiles too, so a
small face in a big photograph is seen at a useful size; EXIF orientation is applied first; an animated image is
checked frame by frame (MAX_FRAMES). A face drawn, painted or printed counts as a face. Measured on 2026-12-19 (this
computer, the price of leaning toward refusal): synthetic faces of five skin tones and four sizes all found (scores
0.91-0.93, a 40-pixel face in a 4000x3000 photo 0.71 through the tiles); of 22 images without people (objects,
animals, textures, text, a microscope slide) 20 passed and 2 asked for the confirmation (a motorcycle seen upside
down, 0.73; tiles of a deep-field star image, 0.75); about 16 ms a view, 0.1 s for a 640-pixel photo, 0.6 s for
4000x3000.
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

FACES, NONE, UNCHECKED = "faces", "none", "unchecked"
MODEL_FOLDER = "face_detection_yunet_2023mar"
MODEL_FILE = "face_detection_yunet_2023mar.onnx"
MODEL_SHA256 = "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"
BUNDLED = Path(__file__).resolve().with_name("vendor") / MODEL_FILE    # shipped in the repository (MIT, LICENSE-yunet)
DETECTOR = "YuNet 2023mar (OpenCV Zoo, MIT)"
INPUT = 640                       # the model's fixed input side
STRIDES = (8, 16, 32)
SCORE = 0.6                       # below the detector's usual 0.9: a doubtful face is a face (refused by default)
NMS_IOU = 0.3
TILE_FROM = 960                   # a photo whose longer side passes this is also checked in tiles
MAX_SPLIT = 4                     # at most 4 tiles along the longer side (about 25 tiles in all)
MAX_FRAMES = 16                   # frames of an animated image checked
MAX_BYTES = 200 * 1024 * 1024     # a bigger file is not opened: unchecked
MAX_PIXELS = 120_000_000          # a bigger image is not decoded: unchecked

# Why a check could not run (the gate words its message by kind)
NO_DETECTOR, UNREADABLE = "no_detector", "unreadable"

_SESSIONS: dict[tuple[str, int, int], Any] = {}


@dataclass
class FaceCheck:
    status: str                                  # FACES | NONE | UNCHECKED
    faces: int = 0                               # the most faces seen in one view
    largest_px: int = 0                          # the largest face's side, in pixels of the photo
    reason: str = ""                             # UNCHECKED: what stopped the check (English, for the log)
    kind: str = ""                               # UNCHECKED: NO_DETECTOR | UNREADABLE
    views: int = 0
    detector: str = DETECTOR
    scores: list[float] = field(default_factory=list)

    @property
    def refused(self) -> bool:
        """Refused by default: a face, or no check at all."""
        return self.status != NONE


def _pinned(model: Path) -> bool:
    """The file is the pinned YuNet (its SHA-256)."""
    try:
        return model.is_file() and hashlib.sha256(model.read_bytes()).hexdigest() == MODEL_SHA256
    except OSError:
        return False


def model_path(settings: Any) -> Path:
    """Where the detector is read: the bundled copy when it is the pinned file, else the models folder's
    (<paths.models_dir>/face_detection_yunet_2023mar/<file>, else the file directly there). A bundled copy that is not
    the pinned file, with none in the models folder, is returned as it is: _session refuses it and says why."""
    if _pinned(BUNDLED):
        return BUNDLED
    root = Path(str(getattr(getattr(settings, "paths", None), "models_dir", "") or "~/models")).expanduser()
    nested = root / MODEL_FOLDER / MODEL_FILE
    found = nested if nested.is_file() or not (root / MODEL_FILE).is_file() else root / MODEL_FILE
    return found if found.is_file() or not BUNDLED.is_file() else BUNDLED


def _session(model: Path):
    """The onnxruntime session of the pinned detector (kept per file and version), or a reason string."""
    try:
        stat = model.stat()
    except OSError:
        return f"the face detector {MODEL_FILE} is neither bundled with CarlEgid nor in the models folder " \
               f"({model.parent})"
    key = (str(model), stat.st_mtime_ns, stat.st_size)
    if key in _SESSIONS:
        return _SESSIONS[key]
    if hashlib.sha256(model.read_bytes()).hexdigest() != MODEL_SHA256:
        return f"{model.name} is not the expected YuNet file (its SHA-256 differs)"
    try:
        import onnxruntime as ort
    except ImportError:
        return "onnxruntime is not installed"
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.log_severity_level = 3
    session = ort.InferenceSession(str(model), options, providers=["CPUExecutionProvider"])
    _SESSIONS.clear()
    _SESSIONS[key] = session
    return session


def _frames(photo: Path) -> list:
    """The photo's frames as RGB images (EXIF orientation applied), at most MAX_FRAMES."""
    from PIL import Image, ImageOps, ImageSequence

    with Image.open(photo) as image:
        width, height = image.size
        if width * height > MAX_PIXELS:
            raise ValueError(f"{width}x{height} pixels is larger than the check reads")
        found = []
        for frame in ImageSequence.Iterator(image):
            frame = ImageOps.exif_transpose(frame) if not found else frame
            if frame.mode in ("RGBA", "LA", "PA") or (frame.mode == "P" and "transparency" in frame.info):
                rgba = frame.convert("RGBA")
                base = Image.new("RGB", rgba.size, (128, 128, 128))
                base.paste(rgba, mask=rgba.getchannel("A"))
                frame = base
            found.append(frame.convert("RGB"))
            if len(found) >= MAX_FRAMES:
                break
    return found


def _views(image) -> list:
    """The image turned four ways, and its overlapping tiles when it is large."""
    from PIL import Image

    views = [image] + [image.transpose(turn) for turn in (Image.Transpose.ROTATE_90, Image.Transpose.ROTATE_180,
                                                          Image.Transpose.ROTATE_270)]
    width, height = image.size
    longer = max(width, height)
    if longer <= TILE_FROM:
        return views
    split = min(MAX_SPLIT, math.ceil(longer / INPUT))
    side = min(min(width, height), math.ceil(longer / split * 1.25))
    step = max(1, int(side * 0.75))
    for top in _starts(height, side, step):
        for left in _starts(width, side, step):
            views.append(image.crop((left, top, left + side, top + side)))
    return views


def _starts(length: int, side: int, step: int) -> list[int]:
    starts = list(range(0, max(1, length - side + 1), step))
    if starts[-1] + side < length:
        starts.append(length - side)
    return starts


def _detect(session, image) -> tuple[list[float], list[float]]:
    """(scores, box sides in the image's pixels) of the faces YuNet finds in one view, after non-maximum suppression."""
    import numpy as np

    width, height = image.size
    scale = INPUT / max(width, height)
    resized = image.resize((max(1, round(width * scale)), max(1, round(height * scale))))
    canvas = np.zeros((INPUT, INPUT, 3), np.float32)
    pixels = np.asarray(resized, np.float32)[..., ::-1]                     # RGB -> BGR, values 0-255 as trained
    canvas[:pixels.shape[0], :pixels.shape[1]] = pixels
    outputs = dict(zip([o.name for o in session.get_outputs()],
                       session.run(None, {session.get_inputs()[0].name: canvas.transpose(2, 0, 1)[None]})))
    boxes, scores = [], []
    for stride in STRIDES:
        score = np.sqrt(np.clip(outputs[f"cls_{stride}"][0, :, 0], 0, 1) * np.clip(outputs[f"obj_{stride}"][0, :, 0], 0, 1))
        keep = np.nonzero(score >= SCORE)[0]
        if not keep.size:
            continue
        columns = INPUT // stride
        box = outputs[f"bbox_{stride}"][0, keep]
        cx = (keep % columns + box[:, 0]) * stride
        cy = (keep // columns + box[:, 1]) * stride
        w, h = np.exp(box[:, 2]) * stride, np.exp(box[:, 3]) * stride
        boxes += np.stack([cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2], axis=1).tolist()
        scores += score[keep].tolist()
    kept = _suppress(boxes, scores)
    return [scores[i] for i in kept], [max(boxes[i][2] - boxes[i][0], boxes[i][3] - boxes[i][1]) / scale for i in kept]


def _suppress(boxes: list[list[float]], scores: list[float]) -> list[int]:
    """Greedy non-maximum suppression: the indices kept, best first."""
    order = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)
    kept: list[int] = []
    for index in order:
        x1, y1, x2, y2 = boxes[index]
        if all(_iou((x1, y1, x2, y2), boxes[other]) <= NMS_IOU for other in kept):
            kept.append(index)
    return kept


def _iou(a, b) -> float:
    width = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    height = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = width * height
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def check(photo: Path | str, model: Path | str) -> FaceCheck:
    """The faces of a photograph (module docstring). Blocking: call it in a thread. Never raises."""
    photo, model = Path(photo), Path(model)
    try:
        session = _session(model)
    except Exception as exc:                       # a damaged file onnxruntime refuses
        session = f"the face detector could not start ({type(exc).__name__})"
    if isinstance(session, str):
        return FaceCheck(UNCHECKED, reason=session, kind=NO_DETECTOR)
    try:
        if photo.stat().st_size > MAX_BYTES:
            raise ValueError("the file is larger than the check reads")
        frames = _frames(photo)
    except Exception as exc:
        return FaceCheck(UNCHECKED, reason=f"the image could not be read ({type(exc).__name__}: {exc})"[:300],
                         kind=UNREADABLE)
    found = FaceCheck(NONE)
    try:
        for frame in frames:
            for view in _views(frame):
                scores, sides = _detect(session, view)
                found.views += 1
                found.scores += scores
                found.faces = max(found.faces, len(scores))
                found.largest_px = max([found.largest_px, *(round(side) for side in sides)])
    except Exception as exc:
        return FaceCheck(UNCHECKED, reason=f"the face detector failed ({type(exc).__name__}: {exc})"[:300],
                         kind=NO_DETECTOR)
    found.status = FACES if found.faces else NONE
    found.scores = sorted((round(score, 3) for score in found.scores), reverse=True)[:10]
    return found
