"""
The subject reads as the subject (pure Python, deterministic): a swimmer in a container is sized to it, swims in the
part of the water nearer the camera, and the container's weed grows on the far side, so a goldfish in its bowl is
what the picture is about and the weed never hides it for long (blender_side/kits/framing.subject_view checks it).

    swimmer_size(size, region, count, asked) -> size     a goldfish's body about 1/4-1/3 of its bowl's inner width
    toward_camera(shot, view) -> (x, y)                  where the camera stands on average, seen from the subject
    face_camera(instances, toward)                       swim regions to the front, containers' "back" for the weed

The camera's mean azimuth per shot is shot_math.SHOTS on the Blender side (an orbit sweeps evenly about it); the two
tables are kept equal by a test, since the engine never imports the Blender side at run time.
"""

from __future__ import annotations

import math

# a swimmer's whole length (its tail included) to the container's inner width: a goldfish's body (about 0.62 of its
# length) is then about 0.28 of its bowl's width, so it reads as the subject and still has room to turn
SWIMMER_SHARE = 0.45
SWIMMER_GROWTH = 1.6          # at most this much bigger than the library's size (a goldfish grows to 15-20 cm)
CAMERA_AZIMUTH = {"tracking": -102.0, "wide": -100.0, "low": -98.0, "aerial": -110.0, "orbit": -125.0}


def inner_width(region: dict) -> float:
    """The width of a container's inner volume at its widest (a bowl's diameter, a tank's shorter side)."""
    if region.get("shape") in ("sphere", "cylinder"):
        return 2.0 * float(region["radius"])
    return min(region["max"][0] - region["min"][0], region["max"][1] - region["min"][1])


def swimmer_size(size, region: dict, count: int = 1, asked: bool = False) -> tuple[float, float, float]:
    """
    A swimmer's size in this container: grown (never shrunk: the layout fits it) until its length is SWIMMER_SHARE
    of the inner width, less for a shoal (the share over the square root of the count), at most SWIMMER_GROWTH times.
    A size the name asked ("a tiny fish": `asked`) is kept.
    """
    length = max(size[0], size[1])
    if asked or length <= 0 or not region:
        return tuple(size)
    wanted = SWIMMER_SHARE * inner_width(region) / math.sqrt(max(1, count))
    grow = max(1.0, min(SWIMMER_GROWTH, wanted / length))
    return tuple(round(v * grow, 4) for v in size)


def toward_camera(shot: str, view: int = 1) -> tuple[float, float]:
    """The unit direction (x, y) from the subject towards the camera's mean position for this shot."""
    azimuth = CAMERA_AZIMUTH.get(shot, CAMERA_AZIMUTH["tracking"]) + (180.0 if view < 0 else 0.0)
    a = math.radians(azimuth)
    return round(math.cos(a), 4), round(math.sin(a), 4)


def face_camera(instances: list[dict], toward: tuple[float, float]) -> None:
    """
    In place: every swimmer in a container gets region["front"] (it swims in the half of the water nearer the
    camera: compose_motion.track), every container with an inner volume gets inner["back"], the far side in its own
    axes (its yaw undone), where lib_glass grows the weed.
    """
    tx, ty = toward
    for item in instances:
        motion = item.get("motion") or {}
        region = motion.get("region")
        if motion.get("kind") == "swim" and region and item.get("relation") == "in":
            region["front"] = [tx, ty]
        if item.get("inner"):
            yaw = math.radians(float(item.get("yaw") or 0.0))
            c, s = math.cos(-yaw), math.sin(-yaw)
            item["inner"]["back"] = [round(-(c * tx - s * ty), 4), round(-(s * tx + c * ty), 4)]
