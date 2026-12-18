"""
What the guard in Blender must keep seen (pure Python, engine side): the plan's "guard" (blender_side/guard.py,
blender_side/kits/visibility.py; docs/SCENE3D.md, "The subject is seen").

    guard_for(shot, setting, watch, label, inside="", lives="ground") -> dict
        {"watch": [ids] | ["actors"], "inside": id, "label", "min_share", "horizon", "sky", "light": True}

The rules are data, the same for every scene: the subject's share of the frame's height by shot (MIN_SHARE: a wide
or aerial shot shows more of the place), and outdoors, where the land meets the sky, the highest a level horizon may
sit in the frame (HORIZON) and the part of the frame kept for the sky over the skyline (SKY; none indoors, under
water or in space). A scene with nothing to watch (bare scenery)
keeps the horizon and light rules.
"""

from __future__ import annotations

from engine.formats.scene3d.spec import OUTDOOR

# the median share of the frame's height the subject must take over the shot, by shot (the guard's minimum; the
# shot kits aim higher: a landscape's follow shot about 0.25-0.3)
MIN_SHARE = {"tracking": 0.2, "low": 0.2, "orbit": 0.18, "wide": 0.14, "aerial": 0.1}
# outdoors: the highest a level horizon may sit (0 bottom, 1 top), so the sky and what stands against it are seen
HORIZON = {"aerial": 0.88}
HORIZON_DEFAULT = 0.78
# outdoors: the part of the frame's height kept above the skyline (the mountains, a far wood), so the sky is seen
SKY = {"aerial": 0.06, "wide": 0.15, "low": 0.15}
SKY_DEFAULT = 0.1


def guard_for(shot: str, setting: str, watch: list[str], label: str = "", inside: str = "",
              lives: str = "ground") -> dict:
    """The plan's guard for a shot of `setting` about `watch` (module docstring). lives: where the subject lives
    (capabilities.py): a swimmer's shot is under the water, where there is no horizon and no sky."""
    open_air = setting in OUTDOOR and lives != "water"
    return {"watch": [str(w) for w in watch if w], "inside": str(inside or ""), "label": str(label or ""),
            "min_share": MIN_SHARE.get(shot, MIN_SHARE["tracking"]) if watch else 0.0,
            "horizon": HORIZON.get(shot, HORIZON_DEFAULT) if open_air else 0.0,
            "sky": SKY.get(shot, SKY_DEFAULT) if open_air else 0.0, "light": True}
