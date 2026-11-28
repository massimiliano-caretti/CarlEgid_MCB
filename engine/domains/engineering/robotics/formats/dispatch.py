"""The kind of a robotics file and the one reader the tool calls."""

from __future__ import annotations

import re
from pathlib import Path


from engine.domains.engineering.robotics import RoboticsError

from engine.domains.engineering.robotics.formats.descriptions import (
    read_urdf, read_sdf, read_mjcf, read_webots,
)
from engine.domains.engineering.robotics.formats.maps import (
    occupancy_map,
)
from engine.domains.engineering.robotics.formats.clouds import (
    read_pcd, read_ply_cloud, read_las,
)
from engine.domains.engineering.robotics.formats.ros_files import (
    read_calibration, read_launch, read_params,
)
from engine.domains.engineering.robotics.formats.robot_programs import (
    read_robot_program,
)


# --------------------------------------------------------------------------- #
# Dispatch
# --------------------------------------------------------------------------- #

def kind_of(path: Path) -> str:
    name = path.name.lower()
    suffix = path.suffix.lower()
    if name.endswith((".launch.py", ".launch.xml", ".launch.yaml", ".launch.yml")) or suffix == ".launch":
        return "launch"
    if suffix in (".urdf",):
        return "urdf"
    if suffix == ".xacro":
        return "xacro"
    if suffix in (".sdf", ".world"):
        return "sdf"
    if suffix in (".wbt", ".proto"):
        return "webots"
    if suffix == ".pgm":
        return "map"
    if suffix == ".pcd":
        return "pcd"
    if suffix == ".ply":
        return "ply"
    if suffix in (".las", ".laz"):
        return "las"
    if suffix in (".script", ".urscript", ".mod", ".prg", ".src"):
        return "program"
    if suffix in (".db3", ".mcap", ".bag", ".ulg", ".tlog") or (path.is_dir() and (path / "metadata.yaml").exists()):
        return "log"
    if suffix == ".xml":
        head = path.read_bytes()[:4096]
        if b"<mujoco" in head:
            return "mjcf"
        if b"<robot" in head:
            return "urdf"
        if b"<sdf" in head:
            return "sdf"
        if b"<launch" in head:
            return "launch"
        return "unknown"
    if suffix in (".yaml", ".yml"):
        head = path.read_text(encoding="utf-8", errors="replace")[:8192]
        if re.search(r"^image\s*:", head, flags=re.M) and "resolution" in head:
            return "map"
        if "camera_matrix" in head or "opencv-matrix" in head or re.search(r"^K\s*:", head, flags=re.M):
            return "calibration"
        if "ros__parameters" in head:
            return "params"
        if re.search(r"^launch\s*:", head, flags=re.M):
            return "launch"
        if "rosbag2_bagfile_information" in head:
            return "log"
    return "unknown"


def read(path: Path, joints: dict | None = None, speed_limit: float = 0.25) -> dict:
    kind = kind_of(path)
    if kind in ("urdf", "xacro"):
        return read_urdf(path, joints)
    readers = {"sdf": read_sdf, "mjcf": read_mjcf, "webots": read_webots, "map": occupancy_map, "pcd": read_pcd,
               "ply": read_ply_cloud, "las": read_las, "calibration": read_calibration, "launch": read_launch,
               "params": read_params}
    if kind in readers:
        return readers[kind](path)
    if kind == "program":
        return read_robot_program(path, speed_limit)
    if kind == "log":
        from engine.domains.engineering.robotics.logs import read_log

        return read_log(path)
    raise RoboticsError(f"{path.name}: not a robotics file this tool reads (URDF / xacro, SDF, MJCF, Webots, map "
                        ".yaml / .pgm, PCD / PLY / LAS, calibration / parameter / launch files, robot programs, "
                        "bags and flight logs)")
