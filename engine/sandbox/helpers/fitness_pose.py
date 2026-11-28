"""
Helper run in the agent's environment (sandboxed, network off): body landmarks of a training video with MediaPipe
Pose and OpenCV, for the fitness agent's technique check (the geometry is computed by the engine,
engine/domains/everyday/fitness/pose.py).

Usage:  python fitness_pose.py <video> <output.json> [max_fps] [max_frames] [model.task]

Writes {"fps": <fps of the frames kept>, "frames": [{"<index>": [x, y, z, visibility], ...} | {}], "size": [w, h]}
with only the landmarks the engine uses; prints "CARLEGID_POSE_RESULT <json>" with the summary, or
{"missing": "<module>"} when MediaPipe / OpenCV are not installed. The legacy `mediapipe.solutions.pose` (model bundled
in the wheel) is used when present; otherwise the Tasks API with the PoseLandmarker model file given. The detector
and the landmark rows are the shared pose helper's (pose_stream.py, also used by home safety's live stream).
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))       # the shared pose helper next to this file
from pose_stream import MARKER, USED, open_detector, points, say  # noqa: E402,F401


def main():
    video, output = sys.argv[1], sys.argv[2]
    max_fps = float(sys.argv[3]) if len(sys.argv) > 3 else 15.0
    max_frames = int(sys.argv[4]) if len(sys.argv) > 4 else 3000
    model = sys.argv[5] if len(sys.argv) > 5 else ""
    try:
        import cv2
    except ImportError:
        return say({"missing": "cv2"})
    detect, api = open_detector(model, 1)
    if detect is None:
        return say({"missing": api})
    capture = cv2.VideoCapture(video)
    if not capture.isOpened():
        return say({"error": "the video cannot be opened"})
    source_fps = capture.get(cv2.CAP_PROP_FPS) or 30.0
    stride = max(1, int(round(source_fps / max_fps)))
    width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
    height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
    frames, index = [], 0
    while len(frames) < max_frames:
        ok, frame = capture.read()
        if not ok:
            break
        if index % stride == 0:
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            frames.append(points(detect(rgb, int(index * 1000 / source_fps))))
        index += 1
    capture.release()
    fps = source_fps / stride
    with open(output, "w", encoding="utf-8") as handle:
        json.dump({"fps": fps, "frames": frames, "size": [width, height]}, handle)
    say({"fps": fps, "frames": len(frames), "with_person": sum(1 for f in frames if f), "size": [width, height],
         "api": api})


if __name__ == "__main__":
    main()
