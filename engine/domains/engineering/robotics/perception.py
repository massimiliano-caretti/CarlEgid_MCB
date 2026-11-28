"""
Perception figures for robots and drones: stereo depth and its error, camera field of view, ground sampling distance
and image footprint of a survey camera (the lane spacing and trigger distance for an overlap), LiDAR point spacing.
"""

from __future__ import annotations

import math
from typing import Any

from engine.core.checks import unverified_check
from engine.domains.engineering.mechanics.units import q
from engine.domains.engineering.robotics import RoboticsError


def stereo_depth(baseline: Any, focal_px: float, disparity_px: float | None = None, depth: Any = None,
                 disparity_error_px: float = 0.25) -> dict:
    """Z = f B / d and the depth error dZ = Z^2 / (f B) * dd (give the disparity or a depth)."""
    b = q(baseline, "length", "baseline")
    f = float(focal_px)
    if disparity_px is not None:
        if disparity_px <= 0:
            raise RoboticsError("disparity must be positive")
        z = f * b / float(disparity_px)
        d = float(disparity_px)
    elif depth is not None:
        z = q(depth, "length", "depth")
        d = f * b / z
    else:
        raise RoboticsError("give disparity_px or depth")
    error = z * z / (f * b) * float(disparity_error_px)
    return {"depth_m": z, "disparity_px": d, "depth_error_m": error, "relative_error": error / z,
            "check": unverified_check("pinhole stereo closed form z = f b / d; no second method")}


def camera_fov(image_width_px: int, image_height_px: int, focal_px: float | None = None, focal_length: Any = None,
               sensor_width: Any = None) -> dict:
    """Horizontal, vertical and diagonal field of view (focal in pixels, or focal length with the sensor width)."""
    w, h = int(image_width_px), int(image_height_px)
    if focal_px is None:
        if focal_length is None or sensor_width is None:
            raise RoboticsError("give focal_px, or focal_length and sensor_width")
        focal_px = q(focal_length, "length", "focal_length") / q(sensor_width, "length", "sensor_width") * w
    f = float(focal_px)
    fov = {name: math.degrees(2 * math.atan(size / (2 * f)))
           for name, size in (("horizontal_deg", w), ("vertical_deg", h), ("diagonal_deg", math.hypot(w, h)))}
    return {**fov, "focal_px": f,
            "check": unverified_check("pinhole camera closed form; no second method")}


def survey_camera(altitude: Any, focal_length: Any, sensor_width: Any, sensor_height: Any, image_width_px: int,
                  image_height_px: int, front_overlap: float = 0.75, side_overlap: float = 0.65,
                  speed: Any = None) -> dict:
    """Ground sampling distance and footprint of a nadir camera, lane spacing and trigger distance for the overlaps."""
    hgt = q(altitude, "length", "altitude")
    f = q(focal_length, "length", "focal_length")
    sw, sh = q(sensor_width, "length", "sensor_width"), q(sensor_height, "length", "sensor_height")
    if not (0 <= front_overlap < 1 and 0 <= side_overlap < 1):
        raise RoboticsError("overlaps in [0, 1)")
    gsd = sw * hgt / (f * int(image_width_px))
    width, height = sw * hgt / f, sh * hgt / f
    result = {"gsd_cm_per_px": gsd * 100, "footprint_width_m": width, "footprint_height_m": height,
              "lane_spacing_m": width * (1 - side_overlap), "trigger_distance_m": height * (1 - front_overlap),
              "check": unverified_check("pinhole camera closed form; no second method")}
    if speed is not None:
        v = q(speed, "velocity", "speed")
        result["trigger_interval_s"] = result["trigger_distance_m"] / v
        result["motion_blur_px_at_1ms_exposure"] = v * 1e-3 / gsd
    result["note"] = "lane_spacing_m is the swath for the coverage planner (coverage with this swath, overlap 0)"
    return result


def lidar_spacing(distance: Any, horizontal_resolution: Any, vertical_resolution: Any = None) -> dict:
    """Distance between neighbouring LiDAR points at a range (angular resolutions in degrees)."""
    r = q(distance, "length", "distance")
    from engine.domains.engineering.robotics.mobile import angle

    dh = angle(horizontal_resolution, "horizontal_resolution")
    result = {"horizontal_spacing_m": 2 * r * math.tan(dh / 2)}
    if vertical_resolution is not None:
        result["vertical_spacing_m"] = 2 * r * math.tan(angle(vertical_resolution, "vertical_resolution") / 2)
    result["check"] = {"method": "arc length approximation r * angle", "agrees": abs(r * dh - result[
        "horizontal_spacing_m"]) <= 0.01 * max(r * dh, 1e-12)}
    return result
