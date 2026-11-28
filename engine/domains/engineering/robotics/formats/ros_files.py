"""Camera calibration, launch files and ROS 2 parameter files."""

from __future__ import annotations

import ast
import math
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import numpy as np

from engine.domains.engineering.robotics import RoboticsError

from engine.domains.engineering.robotics.formats.common import (
    MAX_LISTED, _xml,
)


# --------------------------------------------------------------------------- #
# Calibration, launch, parameters
# --------------------------------------------------------------------------- #

def _opencv_yaml(text: str) -> dict:
    import yaml

    text = re.sub(r"^%YAML[:\s]\S*", "", text, count=1, flags=re.M)
    text = text.replace("!!opencv-matrix", "")
    return yaml.safe_load(text) or {}


def read_calibration(path: Path) -> dict:
    """ROS camera_info YAML or OpenCV FileStorage YAML: intrinsics, distortion, field of view."""
    data = _opencv_yaml(path.read_text(encoding="utf-8", errors="replace"))

    def matrix(*keys):
        for key in keys:
            value = data.get(key)
            if isinstance(value, dict) and "data" in value:
                return np.array(value["data"], dtype=float)
            if isinstance(value, list):
                return np.array(value, dtype=float).ravel()
        return None

    k = matrix("camera_matrix", "K", "k", "cameraMatrix", "Camera_Matrix")
    if k is None or k.size != 9:
        raise RoboticsError("no 3x3 camera matrix found (camera_matrix / K)")
    width = int(data.get("image_width") or data.get("width") or data.get("image_Width") or 0)
    height = int(data.get("image_height") or data.get("height") or data.get("image_Height") or 0)
    distortion = matrix("distortion_coefficients", "D", "d", "dist_coeffs", "distCoeffs",
                        "Distortion_Coefficients")
    fx, fy, cx, cy = k[0], k[4], k[2], k[5]
    result = {"format": "camera calibration", "camera": data.get("camera_name", ""), "image_size": [width, height],
              "fx": fx, "fy": fy, "cx": cx, "cy": cy, "skew": k[1],
              "distortion_model": data.get("distortion_model", "plumb_bob" if distortion is not None else ""),
              "distortion": distortion.tolist() if distortion is not None else [],
              "aspect_ratio_fy_fx": fy / fx if fx else None, "warnings": []}
    if width and height:
        result["fov_horizontal_deg"] = math.degrees(2 * math.atan(width / (2 * fx)))
        result["fov_vertical_deg"] = math.degrees(2 * math.atan(height / (2 * fy)))
        offset = math.hypot(cx - width / 2, cy - height / 2) / math.hypot(width, height)
        result["principal_point_offset"] = offset
        if offset > 0.1:
            result["warnings"].append("the principal point is far from the image centre: check the calibration")
    if fx and abs(fy / fx - 1) > 0.1:
        result["warnings"].append("fx and fy differ by more than 10%: unusual for square pixels")
    if distortion is not None and np.any(np.abs(distortion[:2]) > 2):
        result["warnings"].append("very large radial distortion coefficients: possibly an over-fitted calibration")
    return result


def _launch_py(text: str) -> dict:
    tree = ast.parse(text)
    nodes, includes, arguments = [], [], []

    def const(node):
        return node.value if isinstance(node, ast.Constant) else ast.unparse(node)[:80]
    for call in ast.walk(tree):
        if not isinstance(call, ast.Call):
            continue
        name = call.func.attr if isinstance(call.func, ast.Attribute) else getattr(call.func, "id", "")
        keywords = {k.arg: k.value for k in call.keywords if k.arg}
        if name in ("Node", "ComposableNode", "LifecycleNode"):
            nodes.append({"kind": name, **{key: const(keywords[key]) for key in
                                           ("package", "executable", "plugin", "name", "namespace")
                                           if key in keywords},
                          "parameters": "parameters" in keywords, "remappings": "remappings" in keywords})
        elif name == "IncludeLaunchDescription":
            includes.append(ast.unparse(call.args[0])[:160] if call.args else "")
        elif name == "DeclareLaunchArgument":
            arguments.append({"name": const(call.args[0]) if call.args else "",
                              "default": const(keywords["default_value"]) if "default_value" in keywords else None})
    return {"nodes": nodes, "includes": includes, "arguments": arguments}


def _launch_xml(root: ET.Element) -> dict:
    return {"nodes": [{"package": n.get("pkg"), "executable": n.get("exec") or n.get("type"), "name": n.get("name"),
                       "namespace": n.get("ns") or n.get("namespace"),
                       "parameters": [p.get("name") or p.get("from") for p in n.findall("param")]}
                      for n in root.iter("node")],
            "includes": [i.get("file") for i in root.iter("include")],
            "arguments": [{"name": a.get("name"), "default": a.get("default")} for a in root.iter("arg")],
            "ros_version": "ROS 1" if any(n.get("type") for n in root.iter("node")) else "ROS 2"}


def read_launch(path: Path) -> dict:
    text = path.read_text(encoding="utf-8", errors="replace")
    name = path.name.lower()
    if name.endswith(".py"):
        try:
            summary = _launch_py(text)
        except SyntaxError as exc:
            raise RoboticsError(f"Python syntax error in the launch file: {exc}") from None
        summary["ros_version"] = "ROS 2"
    elif name.endswith((".yaml", ".yml")):
        import yaml

        loaded = yaml.safe_load(text) or {}
        items = loaded.get("launch", []) if isinstance(loaded, dict) else []
        summary = {"nodes": [i["node"] for i in items if isinstance(i, dict) and "node" in i],
                   "includes": [i["include"].get("file") for i in items if isinstance(i, dict) and "include" in i],
                   "arguments": [i["arg"] for i in items if isinstance(i, dict) and "arg" in i],
                   "ros_version": "ROS 2"}
    else:
        summary = _launch_xml(_xml(path))
    summary["format"] = "launch file"
    summary["node_count"] = len(summary["nodes"])
    return summary


LIMIT_KEYS = re.compile(r"(max_vel|max_speed|vel_lim|velocity_limit|max_accel|acc_lim|max_linear|max_angular|"
                        r"speed_lim|max_rot)", re.I)


def read_params(path: Path) -> dict:
    """ROS 2 parameter file: {node: {ros__parameters: {...}}}; the speed / acceleration limits are listed."""
    import yaml

    loaded = yaml.safe_load(path.read_text(encoding="utf-8", errors="replace")) or {}
    if not isinstance(loaded, dict):
        raise RoboticsError("not a parameter YAML (a mapping is expected)")
    nodes: dict[str, int] = {}
    limits: dict[str, Any] = {}

    def flatten(prefix: str, value: Any, node: str):
        if isinstance(value, dict):
            for key, item in value.items():
                flatten(f"{prefix}.{key}" if prefix else str(key), item, node)
        else:
            nodes[node] = nodes.get(node, 0) + 1
            if LIMIT_KEYS.search(prefix):
                limits[f"{node}: {prefix}"] = value

    def visit(name: str, value: Any):
        if isinstance(value, dict) and "ros__parameters" in value:
            flatten("", value["ros__parameters"], name)
        elif isinstance(value, dict):
            for key, item in value.items():
                visit(f"{name}/{key}".strip("/"), item)
    visit("", loaded)
    if not nodes:
        raise RoboticsError("no ros__parameters section found: not a ROS 2 parameter file")
    return {"format": "ROS 2 parameters", "nodes": nodes, "speed_and_acceleration_limits": dict(
        list(limits.items())[:MAX_LISTED])}
