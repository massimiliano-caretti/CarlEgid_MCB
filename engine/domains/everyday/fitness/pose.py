"""
Technique observations from body landmarks (the 33 points of MediaPipe Pose, normalised image coordinates: x to the
right, y DOWN, 0-1). The landmarks come from engine/sandbox/helpers/fitness_pose.py (MediaPipe Pose + OpenCV in the
agent's Python, optional-if-installed); everything here is plain geometry, testable on synthetic landmarks.

  angle(a, b, c)        the angle at b in degrees (0-180)
  knee / hip / elbow    per side, the side most visible to the camera chosen per frame
  squat depth           the hip below the top of the knee (hip y > knee y) at the bottom of a repetition
  knee valgus           frontal view: knees closer together than the ankles (knee width / ankle width < VALGUS_RATIO)
  torso angle           inclination of the shoulder-hip line from the vertical (back position in deadlifts / squats)
  bar path              horizontal drift of the wrists during the repetitions, in image widths (and cm with a scale)
  repetitions           a hysteresis counter on the joint angle: down below `low`, back above `high` = 1 rep
  velocity (VBT)        mean concentric velocity of the wrists when a scale (metres per image height) is known

They are OBSERVATIONS of a 2-D projection (camera angle, lens and occlusions change them), not a medical or
biomechanical judgement: the texts say so.
"""

from __future__ import annotations

import math
from statistics import median

# MediaPipe Pose landmark indices
NOSE = 0
L_SHOULDER, R_SHOULDER, L_ELBOW, R_ELBOW, L_WRIST, R_WRIST = 11, 12, 13, 14, 15, 16
L_HIP, R_HIP, L_KNEE, R_KNEE, L_ANKLE, R_ANKLE = 23, 24, 25, 26, 27, 28
USED = (NOSE, L_SHOULDER, R_SHOULDER, L_ELBOW, R_ELBOW, L_WRIST, R_WRIST, L_HIP, R_HIP, L_KNEE, R_KNEE, L_ANKLE,
        R_ANKLE)
SIDES = {"left": (L_SHOULDER, L_ELBOW, L_WRIST, L_HIP, L_KNEE, L_ANKLE),
         "right": (R_SHOULDER, R_ELBOW, R_WRIST, R_HIP, R_KNEE, R_ANKLE)}
# exercise -> (joint whose angle drives the count, low threshold, high threshold)
REP_RULES = {"squat": ("knee", 100.0, 160.0), "deadlift": ("hip", 110.0, 165.0), "bench": ("elbow", 100.0, 155.0),
             "push_up": ("elbow", 100.0, 155.0), "pull_up": ("elbow", 90.0, 150.0), "curl": ("elbow", 60.0, 140.0),
             "overhead_press": ("elbow", 95.0, 160.0), "lunge": ("knee", 105.0, 160.0)}
VALGUS_RATIO = 0.8
MIN_VISIBILITY = 0.5


def angle(a, b, c) -> float:
    """Angle ABC in degrees (points as (x, y, ...))."""
    v1 = (a[0] - b[0], a[1] - b[1])
    v2 = (c[0] - b[0], c[1] - b[1])
    n1, n2 = math.hypot(*v1), math.hypot(*v2)
    if n1 == 0 or n2 == 0:
        raise ValueError("two points coincide")
    cosine = max(-1.0, min(1.0, (v1[0] * v2[0] + v1[1] * v2[1]) / (n1 * n2)))
    return math.degrees(math.acos(cosine))


def _visibility(point) -> float:
    return float(point[3]) if len(point) > 3 and point[3] is not None else 1.0


def side_of(frame: dict) -> str:
    """The side whose landmarks are the most visible in this frame."""
    scores = {side: sum(_visibility(frame[i]) for i in idx if i in frame) for side, idx in SIDES.items()}
    return max(scores, key=scores.get)


def joint_angles(frame: dict, side: str = "") -> dict:
    """{"knee", "hip", "elbow", "torso"} angles of one frame ({index: (x, y, z, visibility)})."""
    side = side or side_of(frame)
    shoulder, elbow, wrist, hip, knee, ankle = SIDES[side]
    out = {"side": side}
    try:
        out["knee"] = angle(frame[hip], frame[knee], frame[ankle])
        out["hip"] = angle(frame[shoulder], frame[hip], frame[knee])
        out["elbow"] = angle(frame[shoulder], frame[elbow], frame[wrist])
        out["torso"] = torso_angle(frame[shoulder], frame[hip])
    except (KeyError, ValueError):
        pass
    return out


def torso_angle(shoulder, hip) -> float:
    """Inclination of the hip -> shoulder line from the vertical, degrees (0 = upright, 90 = horizontal)."""
    dx, dy = shoulder[0] - hip[0], hip[1] - shoulder[1]          # y grows downward
    return abs(math.degrees(math.atan2(dx, dy)))


def below_parallel(frame: dict, side: str = "") -> bool:
    side = side or side_of(frame)
    _, _, _, hip, knee, _ = SIDES[side]
    return frame[hip][1] > frame[knee][1]


def valgus_ratio(frame: dict) -> float | None:
    """Knee width / ankle width in a frontal view (None when the ankles overlap: not a frontal view)."""
    ankles = abs(frame[L_ANKLE][0] - frame[R_ANKLE][0])
    if ankles < 1e-3:
        return None
    return abs(frame[L_KNEE][0] - frame[R_KNEE][0]) / ankles


def smooth(values: list[float], window: int = 5) -> list[float]:
    """Centred moving median (robust to a landmark jumping for one frame)."""
    if window <= 1 or len(values) < 3:
        return list(values)
    half = window // 2
    return [median(values[max(0, i - half):i + half + 1]) for i in range(len(values))]


def count_reps(values: list[float], low: float, high: float) -> list[tuple[int, int, int]]:
    """
    Hysteresis counter on an angle series: a repetition starts at the top (above `high`), goes below `low` and comes
    back above `high`. Returns (start, bottom, end) frame indices of each repetition.
    """
    reps = []
    state = "unknown"
    start = bottom = 0
    for index, value in enumerate(values):
        if value is None:
            continue
        if state in ("unknown", "top") and value >= high:
            state, start = "top", index
        elif state == "top" and value <= low:
            state, bottom = "bottom", index
        elif state == "bottom":
            if value < values[bottom]:
                bottom = index
            if value >= high:
                reps.append((start, bottom, index))
                state, start = "top", index
    return reps


def analyse(frames: list[dict], fps: float, exercise: str = "squat", view: str = "side",
            metres_per_height: float | None = None) -> dict:
    """
    Repetitions and observations of a lift. frames: [{index: (x, y, z, visibility)}] in time order; fps of the frames
    given; metres_per_height = metres covered by the image height (for the bar speed).
    """
    exercise = exercise if exercise in REP_RULES else "squat"
    joint, low, high = REP_RULES[exercise]
    usable = [f for f in frames if f]
    if not usable:
        raise ValueError("no person was detected in the video")
    side = max(SIDES, key=lambda s: sum(side_of(f) == s for f in usable))
    angles = [joint_angles(f, side) if f else {} for f in frames]
    raw = [a.get(joint) for a in angles if a.get(joint) is not None]
    series = smooth(raw)                                    # for counting; the reported angles are the raw ones
    indexed = [i for i, a in enumerate(angles) if a.get(joint) is not None]
    reps = count_reps(series, low, high)
    result: dict = {"exercise": exercise, "side": side, "frames": len(frames), "fps": fps, "joint": joint,
                    "thresholds": [low, high], "repetitions": len(reps), "reps": []}
    wrist = SIDES[side][2]
    for number, (start, bottom, end) in enumerate(reps, 1):
        bottom = min(range(start, end + 1), key=lambda i: raw[i])
        frame = frames[indexed[bottom]]
        rep = {"rep": number, "start_s": round(indexed[start] / fps, 2), "end_s": round(indexed[end] / fps, 2),
               f"min_{joint}_angle": round(raw[bottom], 1)}
        bottom_angles = angles[indexed[bottom]]
        if "torso" in bottom_angles:
            rep["torso_from_vertical_deg"] = round(bottom_angles["torso"], 1)
        if exercise in ("squat", "lunge") and view == "side":
            rep["below_parallel"] = below_parallel(frame, side)
        if view == "front" and exercise in ("squat", "lunge", "deadlift"):
            ratios = [valgus_ratio(frames[indexed[i]]) for i in range(start, end + 1)]
            ratios = [r for r in ratios if r is not None]
            if ratios:
                rep["min_knee_ankle_width_ratio"] = round(min(ratios), 2)
                rep["knees_inside_ankles"] = min(ratios) < VALGUS_RATIO
        xs = [frames[indexed[i]][wrist][0] for i in range(start, end + 1) if wrist in frames[indexed[i]]]
        if xs:
            rep["wrist_horizontal_drift"] = round(max(xs) - min(xs), 3)
        concentric = (indexed[end] - indexed[bottom]) / fps
        rep["concentric_s"] = round(concentric, 2)
        if metres_per_height and concentric > 0 and wrist in frame and wrist in frames[indexed[end]]:
            rise = abs(frame[wrist][1] - frames[indexed[end]][wrist][1]) * metres_per_height
            rep["mean_concentric_velocity_m_s"] = round(rise / concentric, 2)
        result["reps"].append(rep)
    if len(reps) >= 2:
        first, last = reps[0], reps[-1]
        t1 = (indexed[first[2]] - indexed[first[1]]) / fps
        t2 = (indexed[last[2]] - indexed[last[1]]) / fps
        if t1 > 0:
            result["concentric_slowdown_percent"] = round((t2 - t1) / t1 * 100, 1)
    result["note"] = ("observations of a 2-D video (camera angle and occlusions change them), not a medical or "
                      "biomechanical judgement")
    return result
