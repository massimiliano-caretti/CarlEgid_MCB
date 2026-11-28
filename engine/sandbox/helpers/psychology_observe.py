"""
Helper run in the agent's environment (sandboxed, network off): body and face landmarks of a session video with
MediaPipe (Pose + Face Mesh) and OpenCV, for the psychology agent's behavioural observation (the measures are
computed by the engine, engine/domains/humanities/psychology/observation.py).

Usage:  python psychology_observe.py <video> <output.json> [max_fps] [max_frames]

Writes {"fps": <fps of the frames kept>, "frames": [{"pose": {"<i>": [x, y, visibility]}, "face": {"<i>": [x, y]}}]}
with only the landmarks the engine uses; prints "CARLEGID_OBSERVE_RESULT <json>" with the summary, or
{"missing": "<module>"} when MediaPipe / OpenCV are not installed, or {"missing": "legacy_solutions"} when this
MediaPipe has no bundled models (mediapipe.solutions). Nothing leaves the computer; no image is saved.
"""

import json
import sys

MARKER = "CARLEGID_OBSERVE_RESULT "
POSE = tuple(range(0, 17)) + (23, 24, 25, 26, 27, 28)
FACE = (1, 13, 14, 61, 105, 145, 159, 234, 291, 334, 374, 386, 454)


def say(data):
    print(MARKER + json.dumps(data), flush=True)


def main():
    video, output = sys.argv[1], sys.argv[2]
    max_fps = float(sys.argv[3]) if len(sys.argv) > 3 else 15.0
    max_frames = int(sys.argv[4]) if len(sys.argv) > 4 else 20000
    try:
        import cv2
    except ImportError:
        return say({"missing": "cv2"})
    try:
        import mediapipe as mp
    except ImportError:
        return say({"missing": "mediapipe"})
    solutions = getattr(mp, "solutions", None)
    if solutions is None or not hasattr(solutions, "pose"):
        return say({"missing": "legacy_solutions"})
    capture = cv2.VideoCapture(video)
    if not capture.isOpened():
        return say({"error": "the video cannot be opened"})
    source_fps = capture.get(cv2.CAP_PROP_FPS) or 30.0
    stride = max(1, int(round(source_fps / max_fps)))
    pose = solutions.pose.Pose(static_image_mode=False, model_complexity=1)
    face = solutions.face_mesh.FaceMesh(static_image_mode=False, max_num_faces=1) \
        if hasattr(solutions, "face_mesh") else None
    frames, index = [], 0
    while len(frames) < max_frames:
        ok, frame = capture.read()
        if not ok:
            break
        if index % stride == 0:
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            item = {}
            body = pose.process(rgb).pose_landmarks
            if body:
                marks = body.landmark
                item["pose"] = {str(i): [round(marks[i].x, 4), round(marks[i].y, 4),
                                         round(getattr(marks[i], "visibility", 1.0) or 0.0, 3)] for i in POSE}
            if face is not None:
                found = face.process(rgb).multi_face_landmarks
                if found:
                    marks = found[0].landmark
                    item["face"] = {str(i): [round(marks[i].x, 4), round(marks[i].y, 4)] for i in FACE}
            frames.append(item)
        index += 1
    capture.release()
    fps = source_fps / stride
    with open(output, "w", encoding="utf-8") as handle:
        json.dump({"fps": fps, "frames": frames}, handle)
    say({"frames": len(frames), "fps": fps, "with_body": sum(1 for f in frames if f.get("pose")),
         "with_face": sum(1 for f in frames if f.get("face"))})


if __name__ == "__main__":
    main()
