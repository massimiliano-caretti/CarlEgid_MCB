"""
Readers of the robotics file formats (standard library + numpy; nothing is written here). Each returns a summary
with the facts computed from the file, plus warnings for the usual mistakes.

  URDF (.urdf, and .xacro without macros)  links, joints, limits, kinematic tree, total mass, link frames at a
                                           configuration (forward kinematics), missing inertias / limits / meshes
  SDF (.sdf, .world)                       worlds, models, links, joints, plugins, sensors
  MJCF (MuJoCo .xml)                       bodies, joints, actuators, geoms, sensors, options
  Webots (.wbt, .proto)                    PROTO names, robots and their controllers, node counts
  occupancy maps (.yaml + .pgm)            size, resolution, origin, free / occupied / unknown cells and area
  point clouds (.pcd ASCII / binary, .ply, .las / .laz header)   points, fields, bounding box, centroid
  camera calibration (.yaml: ROS camera_info or OpenCV)          intrinsics, distortion, field of view
  launch files (.launch.py, .launch.xml, .launch, .launch.yaml)  nodes, includes, arguments, parameters
  parameter files (ROS 2 .yaml)            nodes and their parameters, speed / acceleration limits found
  robot programs (URScript .script / .urscript, ABB RAPID .mod / .prg, KUKA KRL .src)   moves, speeds, warnings

xacro files with macros need the xacro program (the tool expands them first when it is installed).
"""

# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: common, descriptions, maps, clouds, ros_files, robot_programs, dispatch. Every name of
# the old module stays importable from here: its imports, then its definitions (re-exports).
import ast
import math
import re
import struct
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import numpy as np

from engine.domains.engineering.robotics import RoboticsError

from engine.domains.engineering.robotics.formats.common import (
    MAX_READ, MAX_LISTED, MAX_CHAINS, _parse_xml, _xml, _floats,
)
from engine.domains.engineering.robotics.formats.descriptions import (
    _rpy_matrix, _axis_rotation, parse_urdf, read_urdf, read_sdf, read_mjcf, read_webots,
)
from engine.domains.engineering.robotics.formats.maps import (
    read_pgm, occupancy_map,
)
from engine.domains.engineering.robotics.formats.clouds import (
    PCD_TYPES, _cloud_stats, read_pcd, read_ply_cloud, read_las,
)
from engine.domains.engineering.robotics.formats.ros_files import (
    _opencv_yaml, read_calibration, _launch_py, _launch_xml, read_launch, LIMIT_KEYS, read_params,
)
from engine.domains.engineering.robotics.formats.robot_programs import (
    URSCRIPT_SPEED_POSITION, _top_level_arguments, _urscript_speed, read_robot_program,
)
from engine.domains.engineering.robotics.formats.dispatch import (
    kind_of, read,
)
