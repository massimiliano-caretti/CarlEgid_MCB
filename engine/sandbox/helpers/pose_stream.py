"""
The shared pose helper (HS2), run in the agent's environment with no network: MediaPipe Pose on frames, used by the
fitness technique check (fitness_pose.py, a whole video) and by home safety (a live stream of raw frames).

  open_detector(model, complexity)  (detect(rgb, ms) -> landmarks | None, api) or (None, missing module / "pose_model")
  points(landmarks)                 {"<index>": [x, y, z, visibility]} of the landmarks the engine uses (USED)

As a program, the STREAM mode (home safety):

    python pose_stream.py --raw <width> <height> <fps> [complexity] [model.task] [--poses=N]

(--poses=N with the model file: up to N people a frame, the Tasks API; a frame's line then also carries "ps", the
list of every person, HS8) reads raw RGB frames (width * height * 3 bytes each, as ffmpeg's "-f rawvideo -pix_fmt rgb24" writes them) from
stdin until it closes and prints, per frame, one line "CARLEGID_POSE_FRAME {"i": n, "t": ms, "p": {...} | {}}". The
first line is "CARLEGID_POSE_RESULT {"ready": true, "api": ...}" or {"missing": "<module>"}. Frames are never kept:
each is dropped once its landmarks are printed.
"""

import json
import sys

MARKER = "CARLEGID_POSE_RESULT "
FRAME_MARKER = "CARLEGID_POSE_FRAME "
USED = (0, 11, 12, 13, 14, 15, 16, 23, 24, 25, 26, 27, 28)


def say(data):
    print(MARKER + json.dumps(data), flush=True)


# ---------------------------------------------------------------------------
# The detector (legacy solutions API when the wheel bundles its model, else the Tasks API with a model file)
# ---------------------------------------------------------------------------

def open_detector(model="", complexity=1, poses=1):
    """poses > 1 (home safety's two-skeleton interaction) needs the Tasks API and its model file: the legacy API
    sees one person. detect() then returns the list of the people found (first = the one of a single-pose detector)."""
    try:
        import mediapipe as mp
    except ImportError:
        return None, "mediapipe"
    legacy = getattr(getattr(mp, "solutions", None), "pose", None)
    if legacy is not None and not (poses > 1 and model):
        detector = legacy.Pose(static_image_mode=False, model_complexity=max(0, min(int(complexity), 2)))

        def detect(rgb, _ms):
            found = detector.process(rgb).pose_landmarks
            return found.landmark if found else None
        return detect, "solutions"
    if not model:
        return None, "pose_model"
    from mediapipe.tasks.python import BaseOptions
    from mediapipe.tasks.python.vision import PoseLandmarker, PoseLandmarkerOptions, RunningMode

    detector = PoseLandmarker.create_from_options(PoseLandmarkerOptions(
        base_options=BaseOptions(model_asset_path=model), running_mode=RunningMode.VIDEO,
        num_poses=max(1, int(poses))))

    def detect(rgb, ms):
        image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
        found = detector.detect_for_video(image, ms).pose_landmarks
        if poses > 1:
            return list(found or [])
        return found[0] if found else None
    return detect, "tasks"


def points(landmarks):
    if not landmarks:
        return {}
    return {str(i): [round(landmarks[i].x, 4), round(landmarks[i].y, 4), round(landmarks[i].z, 4),
                     round(getattr(landmarks[i], "visibility", 1.0) or 0.0, 3)] for i in USED}


# ---------------------------------------------------------------------------
# The stream mode
# ---------------------------------------------------------------------------

def _read_exactly(stream, size):
    chunks, left = [], size
    while left > 0:
        chunk = stream.read(left)
        if not chunk:
            return None
        chunks.append(chunk)
        left -= len(chunk)
    return b"".join(chunks)


def frame_line(index, ms, found, poses):
    """One frame's line: "p" the first person (falls, long lie), "ps" every person when several are asked (HS8)."""
    if poses > 1 and isinstance(found, list):              # the Tasks API asked for several people
        people = [points(person) for person in found]
        return {"i": index, "t": ms, "p": people[0] if people else {}, "ps": people}
    return {"i": index, "t": ms, "p": points(found)}


def stream(width, height, fps, complexity=1, model="", poses=1):
    try:
        import numpy as np
    except ImportError:
        return say({"missing": "numpy"})
    detect, api = open_detector(model, complexity, poses)
    if detect is None:
        return say({"missing": api})
    say({"ready": True, "api": api, "size": [width, height], "fps": fps,
         **({"poses": poses if api == "tasks" else 1} if poses > 1 else {})})
    size, index, source = width * height * 3, 0, sys.stdin.buffer
    while True:
        raw = _read_exactly(source, size)
        if raw is None:
            break
        rgb = np.frombuffer(raw, dtype=np.uint8).reshape(height, width, 3)
        ms = int(index * 1000 / fps)
        print(FRAME_MARKER + json.dumps(frame_line(index, ms, detect(rgb, ms), poses)), flush=True)
        index += 1


def main():
    args = sys.argv[1:]
    poses = 1
    for arg in [a for a in args if a.startswith("--poses=")]:
        poses = max(1, int(arg.split("=", 1)[1] or 1))
        args.remove(arg)
    if len(args) < 4 or args[0] != "--raw":
        return say({"error": "usage: pose_stream.py --raw <width> <height> <fps> [complexity] [model.task] "
                             "[--poses=N]"})
    complexity = int(args[4]) if len(args) > 4 else 1
    stream(int(args[1]), int(args[2]), float(args[3]), complexity, args[5] if len(args) > 5 else "", poses)


if __name__ == "__main__":
    main()
