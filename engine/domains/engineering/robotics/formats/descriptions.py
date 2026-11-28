"""Robot and world descriptions: URDF (with forward kinematics), SDF, MJCF, Webots."""

from __future__ import annotations

import math
import re
from pathlib import Path

import numpy as np

from engine.domains.engineering.robotics import RoboticsError

from engine.domains.engineering.robotics.formats.common import (
    MAX_LISTED, MAX_CHAINS, _parse_xml, _xml, _floats,
)


# --------------------------------------------------------------------------- #
# URDF
# --------------------------------------------------------------------------- #

def _rpy_matrix(roll: float, pitch: float, yaw: float) -> np.ndarray:
    from engine.domains.engineering.robotics.arms import rotation_rpy

    return rotation_rpy(roll, pitch, yaw)


def _axis_rotation(axis: np.ndarray, angle: float) -> np.ndarray:
    axis = axis / (np.linalg.norm(axis) or 1.0)
    x, y, z = axis
    c, s, t = math.cos(angle), math.sin(angle), 1 - math.cos(angle)
    return np.array([[t * x * x + c, t * x * y - s * z, t * x * z + s * y],
                     [t * x * y + s * z, t * y * y + c, t * y * z - s * x],
                     [t * x * z - s * y, t * y * z + s * x, t * z * z + c]])


def parse_urdf(text: str | bytes, base: Path | None = None, joints: dict | None = None) -> dict:
    """Summary of a URDF document; joints = {name: value} (rad / m) for the link frames."""
    root = _parse_xml(text, "URDF")
    if root.tag != "robot":
        raise RoboticsError(f"the root element is <{root.tag}>, a URDF starts with <robot>")
    if any(el.tag.startswith("{") and "xacro" in el.tag for el in root.iter()):
        raise RoboticsError("this file uses xacro macros: expand it with xacro first")
    warnings: list[str] = []
    links: dict[str, dict] = {}
    for link in root.findall("link"):
        name = link.get("name", "")
        inertial = link.find("inertial")
        mass = None
        if inertial is not None and inertial.find("mass") is not None:
            mass = float(inertial.find("mass").get("value", "0"))
        meshes = [m.get("filename", "") for m in link.iter("mesh")]
        links[name] = {"mass_kg": mass, "visual": link.find("visual") is not None,
                       "collision": link.find("collision") is not None, "meshes": meshes}
    joint_list = []
    children: dict[str, list[dict]] = {}
    child_links = set()
    for joint in root.findall("joint"):
        kind = joint.get("type", "")
        parent = joint.find("parent").get("link", "") if joint.find("parent") is not None else ""
        child = joint.find("child").get("link", "") if joint.find("child") is not None else ""
        origin = joint.find("origin")
        xyz = _floats(origin.get("xyz") if origin is not None else None, 3)
        rpy = _floats(origin.get("rpy") if origin is not None else None, 3)
        axis = _floats(joint.find("axis").get("xyz") if joint.find("axis") is not None else "1 0 0", 3)
        limit = joint.find("limit")
        entry = {"name": joint.get("name", ""), "type": kind, "parent": parent, "child": child, "xyz": xyz,
                 "rpy": rpy, "axis": axis}
        if limit is not None:
            entry["limit"] = {k: float(limit.get(k)) for k in ("lower", "upper", "effort", "velocity")
                              if limit.get(k) is not None}
        elif kind in ("revolute", "prismatic"):
            warnings.append(f"joint {entry['name']} ({kind}) has no <limit> (URDF requires one)")
        if joint.find("mimic") is not None:
            entry["mimic"] = joint.find("mimic").get("joint")
        for name in (parent, child):
            if name not in links:
                warnings.append(f"joint {entry['name']} refers to the missing link {name!r}")
        joint_list.append(entry)
        children.setdefault(parent, []).append(entry)
        child_links.add(child)
    roots = [name for name in links if name not in child_links]
    if len(roots) != 1:
        warnings.append(f"a URDF is a tree with one root link; roots found: {roots}")
    for name, info in links.items():
        if info["mass_kg"] is None and name in child_links:
            parent_joint = next(j for j in joint_list if j["child"] == name)
            if parent_joint["type"] != "fixed":
                warnings.append(f"link {name} moves but has no <inertial> (simulators need mass and inertia)")
        if info["mass_kg"] is not None and info["mass_kg"] <= 0:
            warnings.append(f"link {name} has a non-positive mass")
        if base is not None:
            for mesh in info["meshes"]:
                if mesh and not mesh.startswith(("package://", "file://", "model://", "http")):
                    if not (base / mesh).exists():
                        warnings.append(f"mesh not found next to the file: {mesh}")
    # link frames at the configuration (all zero by default)
    values = joints or {}
    frames: dict[str, np.ndarray] = {}
    if len(roots) >= 1:
        stack = [(roots[0], np.eye(4))]
        while stack:
            name, transform = stack.pop()
            frames[name] = transform
            for joint in children.get(name, []):
                step = np.eye(4)
                step[:3, :3] = _rpy_matrix(*joint["rpy"])
                step[:3, 3] = joint["xyz"]
                motion = np.eye(4)
                value = float(values.get(joint["name"], 0.0))
                if joint["type"] in ("revolute", "continuous"):
                    motion[:3, :3] = _axis_rotation(np.array(joint["axis"]), value)
                elif joint["type"] == "prismatic":
                    motion[:3, 3] = np.array(joint["axis"]) / (np.linalg.norm(joint["axis"]) or 1) * value
                if joint["child"] in frames:
                    warnings.append(f"the kinematic graph has a loop at {joint['child']}")
                    continue
                stack.append((joint["child"], transform @ step @ motion))
    movable = [j for j in joint_list if j["type"] not in ("fixed",)]
    chains: list[list[str]] = []
    if roots:
        # depth first, a link never twice on one chain (a loop ends it) and a bounded number of chains: a malformed
        # file with repeated joints would otherwise multiply the paths exponentially
        stack = [(roots[0], [])]
        while stack and len(chains) < MAX_CHAINS:
            name, path = stack.pop()
            nexts = [j for j in children.get(name, []) if j["child"] not in path and j["child"] != name]
            if not nexts or len(path) >= 200:
                chains.append(path + [name])
                continue
            stack.extend((joint["child"], path + [name]) for joint in reversed(nexts))
    masses = [info["mass_kg"] for info in links.values() if info["mass_kg"]]
    return {"format": "URDF", "robot": root.get("name", ""), "links": len(links), "joints": len(joint_list),
            "degrees_of_freedom": len([j for j in movable if j["type"] != "floating" and "mimic" not in j]),
            "joint_types": {t: sum(1 for j in joint_list if j["type"] == t) for t in sorted({j["type"] for j in
                                                                                          joint_list})},
            "root": roots[0] if roots else "", "total_mass_kg": sum(masses) if masses else None,
            "movable_joints": [{"name": j["name"], "type": j["type"], "parent": j["parent"], "child": j["child"],
                                "axis": j["axis"], **({"limit": j["limit"]} if "limit" in j else {})}
                               for j in movable][:MAX_LISTED],
            "chains": [" -> ".join(c) for c in chains[:20]],
            "link_positions_m": {name: frames[name][:3, 3].round(6).tolist() for name in list(frames)[:MAX_LISTED]},
            "configuration": values or "all joints at zero",
            "warnings": warnings}


def read_urdf(path: Path, joints: dict | None = None) -> dict:
    data = path.read_bytes()
    if b"xmlns:xacro" in data and re.search(rb"<xacro:(macro|include|property|arg)", data):
        raise RoboticsError("xacro file with macros: expand it with xacro first (the tool does it when xacro is "
                            "installed)")
    result = parse_urdf(data, path.parent, joints)
    result["file"] = str(path)
    return result


# --------------------------------------------------------------------------- #
# SDF, MJCF, Webots
# --------------------------------------------------------------------------- #

def read_sdf(path: Path) -> dict:
    root = _xml(path)
    if root.tag != "sdf":
        raise RoboticsError(f"the root element is <{root.tag}>, an SDF starts with <sdf>")
    models = []
    for model in root.iter("model"):
        models.append({"name": model.get("name", ""), "links": len(model.findall("link")),
                       "joints": [{"name": j.get("name", ""), "type": j.get("type", "")} for j in
                                  model.findall("joint")][:MAX_LISTED],
                       "static": (model.findtext("static") or "false").strip() == "true",
                       "includes": [i.findtext("uri") for i in model.findall("include")]})
    return {"format": "SDF", "version": root.get("version", ""),
            "worlds": [w.get("name", "") for w in root.iter("world")], "models": models[:MAX_LISTED],
            "includes": [i.findtext("uri") for i in root.iter("include")][:MAX_LISTED],
            "plugins": sorted({p.get("filename", "") or p.get("name", "") for p in root.iter("plugin")}),
            "sensors": [{"name": s.get("name", ""), "type": s.get("type", "")} for s in root.iter("sensor")][
                :MAX_LISTED],
            "physics": [p.get("type", "") for p in root.iter("physics")]}


def read_mjcf(path: Path) -> dict:
    root = _xml(path)
    if root.tag != "mujoco":
        raise RoboticsError(f"the root element is <{root.tag}>, a MuJoCo model starts with <mujoco>")
    option = root.find("option")
    actuators = root.find("actuator")
    return {"format": "MJCF (MuJoCo)", "model": root.get("model", ""),
            "bodies": len(list(root.iter("body"))), "geoms": len(list(root.iter("geom"))),
            "joints": [{"name": j.get("name", ""), "type": j.get("type", "hinge"), "range": j.get("range")}
                       for j in root.iter("joint")][:MAX_LISTED],
            "free_joints": len(list(root.iter("freejoint"))),
            "actuators": [{"kind": a.tag, "name": a.get("name", ""), "joint": a.get("joint"),
                           "gear": a.get("gear"), "ctrlrange": a.get("ctrlrange")}
                          for a in (list(actuators) if actuators is not None else [])][:MAX_LISTED],
            "sensors": [s.tag for s in (list(root.find("sensor")) if root.find("sensor") is not None else [])],
            "timestep_s": float(option.get("timestep")) if option is not None and option.get("timestep") else 0.002,
            "includes": [i.get("file") for i in root.iter("include")]}


def read_webots(path: Path) -> dict:
    text = path.read_text(encoding="utf-8", errors="replace")
    if not text.startswith("#VRML_SIM") and path.suffix.lower() != ".proto":
        raise RoboticsError("not a Webots world (no #VRML_SIM header)")
    version = text.splitlines()[0] if text else ""
    nodes = re.findall(r"(?:DEF\s+\w+\s+)?\b([A-Z]\w*)\s*\{", text)
    counts: dict[str, int] = {}
    for node in nodes:
        counts[node] = counts.get(node, 0) + 1
    robots = re.findall(r"\b(?:Robot|[A-Z]\w*)\s*\{[^{}]*?controller\s+\"([^\"]+)\"", text)
    return {"format": "Webots " + ("PROTO" if path.suffix.lower() == ".proto" else "world"), "header": version,
            "protos_declared": re.findall(r"^\s*PROTO\s+(\w+)", text, flags=re.M),
            "externprotos": re.findall(r"EXTERNPROTO\s+\"([^\"]+)\"", text)[:MAX_LISTED],
            "controllers": sorted(set(robots)), "node_counts": dict(sorted(counts.items(), key=lambda kv: -kv[1])[:40])}
