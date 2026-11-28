"""
Synthetic skeletons for the HS6 / HS8 tests, in the one representation of home safety (skeleton.py: the shared pose
helper's {MediaPipe index: (x, y, z, visibility)}, 0..1 of the frame, y down); torso 0.2 of the frame height.
"""

from __future__ import annotations

INDEX = {"nose": 0, "left_shoulder": 11, "right_shoulder": 12, "left_wrist": 15, "right_wrist": 16, "left_hip": 23,
         "right_hip": 24}


def _indexed(named: dict) -> dict:
    return {INDEX[name]: (x, y, 0.0, visibility) for name, (x, y, visibility) in named.items()}


def standing(cx: float = 0.5, wrists: tuple[tuple[float, float], tuple[float, float]] | None = None,
             nose: bool = True) -> dict:
    return _indexed(_standing(cx, wrists, nose))


def _standing(cx: float, wrists, nose: bool) -> dict:
    body = {"left_shoulder": (cx + 0.06, 0.4, 0.99), "right_shoulder": (cx - 0.06, 0.4, 0.99),
            "left_hip": (cx + 0.05, 0.6, 0.99), "right_hip": (cx - 0.05, 0.6, 0.99),
            "left_wrist": (cx + 0.08, 0.6, 0.99), "right_wrist": (cx - 0.08, 0.6, 0.99)}
    if nose:
        body["nose"] = (cx, 0.32, 0.99)
    if wrists is not None:
        body["left_wrist"] = (*wrists[0], 0.99)
        body["right_wrist"] = (*wrists[1], 0.99)
    return body


def hands_on_head(cx: float = 0.5) -> dict:
    return standing(cx, ((cx + 0.05, 0.3), (cx - 0.05, 0.3)))


def arms_crossed(cx: float = 0.5) -> dict:
    return standing(cx, ((cx - 0.04, 0.47), (cx + 0.04, 0.47)))


def lying(cx: float = 0.5) -> dict:
    return _indexed({"left_shoulder": (cx - 0.1, 0.85, 0.99), "right_shoulder": (cx - 0.1, 0.87, 0.99),
                     "left_hip": (cx + 0.1, 0.85, 0.99), "right_hip": (cx + 0.1, 0.87, 0.99),
                     "nose": (cx - 0.17, 0.86, 0.99)})
