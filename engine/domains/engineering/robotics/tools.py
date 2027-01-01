"""
Tools of the "robotics" domain agent (engine/domains/engineering/robotics/agent.py). Every number is COMPUTED by
engine/domains/engineering/robotics (numpy and the standard library, in CarlEgid's process; arm forward kinematics and joint trajectories
reuse engine/domains/engineering/mechanics) or by the free programs the user installed, never by the model.

  robot_compute  (read-only) wheeled kinematics, odometry, drive and battery sizing, arm kinematics (forward,
                 inverse, Jacobian, workspace, statics, grippers), legged balance (capture point, ZMP, support
                 margin, gait), planning (A*, RRT, coverage, formations), control (PID, tuning, LQR), marine
                 (buoyancy, trim, thrusters, acoustics), perception (stereo, field of view, survey camera, LiDAR),
                 safety distances
  robot_plot     (writes PNG charts in the chat's outputs folder) planned paths, coverage lanes, odometry tracks,
                 step responses, workspaces, formations, joint trajectories
  robot_files    (read-only) URDF / xacro, SDF, MJCF, Webots, occupancy maps, point clouds, calibration, launch and
                 parameter files, robot programs, ROS 1 / ROS 2 bags, MCAP, PX4 ULog, MAVLink logs
  robot_program  (writes NEW files in the outputs folder) URScript / RAPID / KRL programs, drone / rover / boat
                 missions (QGroundControl .plan + .waypoints), URDF models; speeds and altitudes within the limits
  robot_ros      the ros2 command line: read-only sub-commands (topics, nodes, parameters, bag info, doctor) and,
                 ONLY when the user asked and confirms in a dialog every time, the sub-commands that can move a robot

Nothing here sends a command to a robot except robot_ros, and robot_ros never does it without the user's explicit
confirmation in that same chat turn (full access and "always allow" do not apply).
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, Callable

import numpy as np

from engine.core.i18n import msg
from engine.tools.framework.base import Tool, ToolContext, ToolResult, truncate
from engine.domains.framework.compute_catalogue import CATALOGUE
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.framework.operation_specs import catalogue_answer
from engine.domains.engineering.mechanics.main_tools import _call, _clean, _flags
from engine.domains.engineering.robotics import tool_specs
from engine.tools.framework.definition import ToolAnnotations
from engine.core.service_views import PermissionsSandbox, SettingsView

MAX_RESULT_CHARS = 24_000
RESULT_NOTE = ("Report these computed values as they are (never add numbers of your own); give the units and the "
               "assumptions, and say whether the check agrees. Before a REAL robot moves: simulation first, reduced "
               "speed, emergency stop at hand, the user's explicit OK.")


def _errors() -> tuple[type[Exception], ...]:
    from engine.domains.engineering.robotics import RoboticsError

    return (RoboticsError, ValueError, KeyError, IndexError, TypeError, ZeroDivisionError, OverflowError,
            np.linalg.LinAlgError)


def _agent():
    from engine.domains.engineering.robotics.agent import AGENT

    return AGENT


def _require(context: ToolContext, keys: list[str]) -> str:
    from engine.domains.framework import dependencies

    services: SettingsView = context.services
    return dependencies.require(_agent(), keys, services.settings)


def robotics_settings(context: ToolContext):
    from engine.core.settings import RoboticsSettings

    services: SettingsView = context.services
    return getattr(services.settings, "robotics", None) or RoboticsSettings()


def _path(raw: Any, context: ToolContext, folder_ok: bool = False) -> Path:
    from engine.coding.workspace.paths import resolve_code_path
    from engine.domains.engineering.robotics import RoboticsError

    text = str(raw or "").strip()
    if not text:
        raise RoboticsError("path is required")
    path = resolve_code_path(text, context)
    if not (path.is_file() or (folder_ok and path.is_dir())):
        raise RoboticsError(f"{path} does not exist" + ("" if folder_ok else " or is not a file"))
    return path


def _result(title: str, data: Any, inputs: list[str], files: list[Path] | None = None) -> ToolResult:
    clean = _clean(data)
    text = f"{title} — computed by CarlEgid."
    if inputs:
        text += "\nInputs understood (SI): " + "; ".join(inputs)
    text += "\nResult: " + truncate(json.dumps(clean, ensure_ascii=False, separators=(", ", ": ")), MAX_RESULT_CHARS)
    flags = list(dict.fromkeys(_flags(clean)))
    if flags:
        text += "\nATTENTION: " + " | ".join(flags)
    if files:
        text += "\nCreated:\n" + "\n".join(f"- {f}" for f in files)
    return ToolResult(f"{text}\n{RESULT_NOTE}", files=list(files or []))


# --------------------------------------------------------------------------- #
# robot_compute
# --------------------------------------------------------------------------- #

def _operations() -> dict[str, Callable]:
    from engine.domains.engineering.mechanics import dynamics, units
    from engine.domains.engineering.robotics import arms, control, legged, marine, mobile, perception, planning, safety

    return {
        "convert": units.convert,
        # wheeled robots
        "diff_drive": mobile.diff_drive, "ackermann": mobile.ackermann, "mecanum": mobile.mecanum,
        "odometry": mobile.odometry, "drive_sizing": mobile.drive_sizing, "battery": mobile.battery,
        # arms
        "arm_fk": arms.forward, "arm_ik": arms.inverse, "planar_ik": dynamics.planar_ik,
        "manipulability": arms.manipulability, "workspace": arms.workspace, "arm_statics": arms.arm_statics,
        "gripper_force": arms.gripper_force, "joint_trajectory": dynamics.trajectory,
        # legged robots
        "capture_point": legged.capture_point, "zmp": legged.zmp, "support_margin": legged.support_margin,
        "gait": legged.gait,
        # planning and swarms
        "astar": planning.astar, "rrt": planning.rrt, "coverage": planning.coverage, "formation": planning.formation,
        # control
        "pid_step": control.pid_step, "pid_tune": control.pid_tune, "lqr": control.lqr,
        # marine robots
        "buoyancy": marine.buoyancy, "trim": marine.trim, "thruster": marine.thruster,
        "sound_speed": marine.sound_speed, "acoustic_link": marine.acoustic_link,
        # perception
        "stereo_depth": perception.stereo_depth, "camera_fov": perception.camera_fov,
        "survey_camera": perception.survey_camera, "lidar_spacing": perception.lidar_spacing,
        # safety
        "stopping_distance": safety.stopping_distance, "separation_distance": safety.separation_distance,
    }


COMPUTE_OPERATIONS = (
    "convert", "diff_drive", "ackermann", "mecanum", "odometry", "drive_sizing", "battery", "arm_fk", "arm_ik",
    "planar_ik", "manipulability", "workspace", "arm_statics", "gripper_force", "joint_trajectory", "capture_point",
    "zmp", "support_margin", "gait", "astar", "rrt", "coverage", "formation", "pid_step", "pid_tune", "lqr",
    "buoyancy", "trim", "thruster", "sound_speed", "acoustic_link", "stereo_depth", "camera_fov", "survey_camera",
    "lidar_spacing", "stopping_distance", "separation_distance",
)


def _map_paths(tool: Tool, arguments: dict, context: ToolContext) -> list[Path]:
    from engine.domains.science.chemistry.tools import _nested_paths

    return _nested_paths(tool, arguments, context, ("map",))


def _map_args(operation: str, args: dict, context: ToolContext) -> dict:
    """astar on a map file: the occupancy grid and its resolution come from the map (unknown cells are blocked)."""
    if operation != "astar" or not args.get("map"):
        return args
    from engine.domains.engineering.robotics.formats import occupancy_map

    loaded = occupancy_map(_path(args.pop("map"), context))
    args["grid"] = loaded["_occupied"]
    if loaded.get("resolution_m") and "resolution" not in args:
        args["resolution"] = loaded["resolution_m"]
    return args


def _compute(operation: str, args: dict) -> tuple[Any, list[str]]:
    from engine.domains.engineering.mechanics import units

    with units.recording() as inputs:
        data = _call(_operations()[operation], args)
    return data, list(inputs)


class RobotComputeTool(DomainTool):
    name = "robot_compute"
    group = "science"
    read_only = True                    # computes in CarlEgid's process (a map file is only read)
    path_scope = "file_read"
    path_arguments = ()
    description = (
        "Robotics numbers computed by CarlEgid's code (deterministic, numpy in-process): wheeled kinematics, "
        "odometry, drive and battery sizing, arm kinematics (DH forward / inverse, manipulability, workspace, "
        "statics, gripper force), legged balance (capture point, ZMP, support margin, gait), planning (A*, RRT, "
        "coverage, formations), control (PID step response and tuning, LQR), marine robots (buoyancy, trim, "
        "thrusters, sound speed, acoustic links), perception (stereo depth, field of view, survey camera, LiDAR "
        "spacing), safety distances. Use it instead of estimating; charts: robot_plot. Quantities with units "
        "('0.3 m', '120 rpm', '2 kg'); a bare length / speed / mass is SI, bare angles are degrees. astar takes a "
        "grid (rows of '.' free / '#' blocked) or a map file. Each operation's arguments: operation='catalogue' "
        "with args {operation: '<name>'}. The result lists the inputs understood, a check where one exists and "
        "ATTENTION lines; nothing is sent to a robot.")

    def target_paths(self, arguments: dict, context: ToolContext) -> list[Path]:
        """The occupancy map given inside args (astar): the path permission rules see the file that is read."""
        return _map_paths(self, arguments, context)
    input_schema = {"type": "object", "properties": {
        "operation": {"type": "string", "enum": [CATALOGUE, *COMPUTE_OPERATIONS],
                      "description": "The computation ('catalogue': the arguments of one operation)"},
        "args": {"type": "object", "description": "The operation's keyword arguments (operation='catalogue')"}},
        "required": ["operation"]}
    operations = tool_specs.compute_catalogue(_operations, COMPUTE_OPERATIONS)
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Robotics computation: {operation}", operation=str(arguments.get("operation") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        operation = str(arguments.get("operation") or "").strip().lower()
        if operation == CATALOGUE:
            return ToolResult(catalogue_answer(self, arguments.get("args")))
        if operation not in COMPUTE_OPERATIONS:
            return ToolResult.failure(f"unknown operation {operation!r}: one of {', '.join(COMPUTE_OPERATIONS)}")
        args = dict(arguments.get("args")) if isinstance(arguments.get("args"), dict) else {}
        await context.status(msg("Robotics: computing {operation}", operation=operation.replace("_", " ")))
        try:
            args = _map_args(operation, args, context)
            data, inputs = await asyncio.to_thread(_compute, operation, args)
        except _errors() as exc:
            return ToolResult.failure(f"not computed: {exc}")
        return _result(f"robotics {operation}", data, inputs)


# --------------------------------------------------------------------------- #
# robot_plot
# --------------------------------------------------------------------------- #

PLOT_OPERATIONS = ("astar", "rrt", "coverage", "odometry", "pid_step", "workspace", "formation", "joint_trajectory")


def _circle(x: float, y: float, r: float) -> dict:
    angles = np.linspace(0, 2 * np.pi, 73)
    return {"x": x + r * np.cos(angles), "y": y + r * np.sin(angles), "label": ""}


def _charts(operation: str, args: dict, folder: Path, stem: str) -> tuple[list[Path], Any, list[str]]:
    from engine.domains.science.chemistry.plots import chart
    from engine.domains.engineering.mechanics import units

    files: list[Path] = []

    def draw(series, name, title, xlabel, ylabel):
        files.append(chart(series, folder, f"{stem}_{name}" if name else stem, title, xlabel, ylabel))

    functions = _operations()
    with units.recording() as inputs:
        data = _call(functions[operation], args)
        if operation == "astar":
            if not data.get("found"):
                raise ValueError("no path to draw: the goal is not reachable")
            grid = data["_grid"]
            rows, cols = np.nonzero(grid)
            path = np.array(data["path"])
            draw([{"x": cols, "y": -rows, "label": "obstacles", "style": "points"},
                  {"x": path[:, 1], "y": -path[:, 0], "label": "path"}], "", "A* path (row down, column right)",
                 "column", "-row")
        elif operation == "rrt":
            if not data.get("found"):
                raise ValueError("no path to draw")
            nodes, parents = data["_tree"]
            series = [_circle(s[1], s[2], s[3]) if s[0] == "circle" else
                      {"x": [s[1], s[3], s[3], s[1], s[1]], "y": [s[2], s[2], s[4], s[4], s[2]], "label": ""}
                      for s in data["_shapes"]]
            points = np.array(nodes)
            series.append({"x": points[:, 0], "y": points[:, 1], "label": "tree nodes", "style": "points"})
            way = np.array(data["waypoints_m"])
            series.append({"x": way[:, 0], "y": way[:, 1], "label": f"path {data['length_m']:.3g} m"})
            draw(series, "", "RRT path among the obstacles (axes not to scale)", "x (m)", "y (m)")
        elif operation == "coverage":
            way = np.array(data["_waypoints"])
            draw([{"x": way[:, 0], "y": way[:, 1], "label": f"{data['lanes']} lanes"}], "",
                 "Coverage path (axes not to scale)", "x (m)", "y (m)")
        elif operation == "odometry":
            poses = np.array(data["_poses"])
            draw([{"x": poses[:, 0], "y": poses[:, 1], "label": "track"}], "", "Odometry track (axes not to scale)",
                 "x (m)", "y (m)")
        elif operation == "pid_step":
            if "_t" not in data:
                raise ValueError("the loop diverged: nothing to draw")
            draw([{"x": data["_t"], "y": data["_y"], "label": "output"},
                  {"x": data["_t"], "y": [args.get("setpoint", 1.0)] * len(data["_t"]), "label": "setpoint"}],
                 "response", "Closed-loop step response", "t (s)", "output")
            draw([{"x": data["_t"], "y": data["_u"], "label": "control effort"}], "effort", "Control effort",
                 "t (s)", "u")
        elif operation == "workspace":
            pts = data["_points"]
            draw([{"x": pts[:, 0], "y": pts[:, 1], "label": "reachable", "style": "points"}], "top",
                 "Workspace, top view (axes not to scale)", "x (m)", "y (m)")
            draw([{"x": np.hypot(pts[:, 0], pts[:, 1]), "y": pts[:, 2], "label": "reachable", "style": "points"}],
                 "side", "Workspace, side view (axes not to scale)", "horizontal distance (m)", "z (m)")
        elif operation == "formation":
            pts = np.array(data["positions_m"])
            draw([{"x": pts[:, 0], "y": pts[:, 1], "label": "robots", "style": "points"}], "",
                 "Formation (axes not to scale)", "x (m)", "y (m)")
        elif operation == "joint_trajectory":
            draw([{"x": data["_t"], "y": data["_q"], "label": "q"}, {"x": data["_t"], "y": data["_v"], "label": "dq/dt"},
                  {"x": data["_t"], "y": data["_a"], "label": "d²q/dt²"}], "", "Joint trajectory", "t (s)", "")
    return files, data, list(inputs)


class RobotPlotTool(DomainTool):
    name = "robot_plot"
    group = "science"
    read_only = False                   # writes new PNG files in the chat's outputs folder
    path_scope = "file_read"            # an occupancy map given inside args is read (target_paths)
    path_arguments = ()
    description = ("Draws robotics charts as new PNG files in the chat's outputs folder (an existing name gets a "
                   "numbered suffix, nothing is overwritten), computed by CarlEgid's code from the same args as "
                   "robot_compute: astar (grid and path), rrt (obstacles, tree, path), coverage (lanes), odometry "
                   "(track), pid_step (response and effort), workspace (top and side views), formation, "
                   "joint_trajectory. Numbers alone: robot_compute. Each chart's arguments: find_tools "
                   "'robot_plot <operation>'.")
    input_schema = {"type": "object", "properties": {
        "operation": {"type": "string", "enum": list(PLOT_OPERATIONS), "description": "The chart"},
        "args": {"type": "object", "description": "Arguments of the computation (as in robot_compute)"},
        "filename": {"type": "string", "description": "File name without extension (robotics_<operation> when "
                                                      "absent)"}}, "required": ["operation"]}
    operations = tool_specs.plot_catalogue(_operations, PLOT_OPERATIONS)
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    def target_paths(self, arguments: dict, context: ToolContext) -> list[Path]:
        return _map_paths(self, arguments, context)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Robotics chart ({operation}) in the chat's outputs folder",
                   operation=str(arguments.get("operation") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        operation = str(arguments.get("operation") or "").strip().lower()
        if operation not in PLOT_OPERATIONS:
            return ToolResult.failure(f"unknown chart {operation!r}: one of {', '.join(PLOT_OPERATIONS)}")
        args = dict(arguments.get("args")) if isinstance(arguments.get("args"), dict) else {}
        stem = str(arguments.get("filename") or f"robotics_{operation}")
        await context.status(msg("Robotics: drawing {operation}", operation=operation.replace("_", " ")))
        try:
            args = _map_args(operation, args, context)
            files, data, inputs = await asyncio.to_thread(_charts, operation, args, context.workspace / "outputs",
                                                          stem)
        except _errors() as exc:
            return ToolResult.failure(f"not drawn: {exc}")
        return _result(f"robotics chart {operation}", data, inputs, files)


# --------------------------------------------------------------------------- #
# robot_files
# --------------------------------------------------------------------------- #

async def _execute(context: ToolContext, command: list[str], readable: list[Path], timeout_s: float, network: bool,
                   label: str) -> tuple[int, str]:
    """A program in the task sandbox (only the given paths readable, nothing writable); (exit code, output)."""
    from engine.sandbox.core import PURPOSE_SCRIPT, plan_for, run_sandboxed

    program = Path(command[0]).resolve()
    plan = plan_for(context, purpose=PURPOSE_SCRIPT, readable=[*readable, program.parent.parent], writable=[],
                    cwd=context.workspace, network=network, include_project=False, timeout_s=timeout_s)
    run = await run_sandboxed(plan, command, context.workspace, timeout_s, workspace=context.workspace, label=label)
    return run.code, run.output


class RobotFilesTool(DomainTool):
    name = "robot_files"
    group = "files"
    read_only = True                    # reads only; xacro (when installed) runs in the sandbox, network off
    path_scope = "file_read"
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    description = ("Reads a robotics file and reports what is computed from it: URDF / xacro (links, joints, limits, "
                   "tree, mass, link positions at a configuration, missing inertias / meshes), SDF / .world, MuJoCo "
                   "MJCF, Webots .wbt / .proto, occupancy maps (.yaml + .pgm), point clouds (.pcd, .ply, .las / .laz "
                   "header), camera calibration YAML, launch files (.launch.py / .xml / .yaml), ROS 2 parameter YAML, "
                   "URScript / RAPID / KRL programs (moves, speeds), ROS 2 bags (folder, .db3, .mcap), ROS 1 .bag, "
                   "PX4 .ulg, MAVLink .tlog. A xacro with macros is expanded by the xacro program when installed "
                   "(sandbox, network off). Reads only.")
    input_schema = {"type": "object", "properties": {
        "path": {"type": "string", "description": "the file (or a ROS 2 bag folder)"},
        "joints": {"type": "object", "additionalProperties": {"type": "number"},
                   "description": "URDF: {joint name: value in rad or m} for the link positions"}},
        "required": ["path"]}
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.engineering.robotics import RoboticsError, formats

        try:
            path = _path(arguments.get("path"), context, folder_ok=True)
        except (RoboticsError, OSError) as exc:
            return ToolResult.failure(str(exc))
        joints = arguments.get("joints") if isinstance(arguments.get("joints"), dict) else None
        limit = float(robotics_settings(context).max_program_speed)
        await context.status(msg("Robotics: reading {name}", name=path.name))
        try:
            data = await asyncio.to_thread(formats.read, path, joints, limit)
        except RoboticsError as exc:
            if path.suffix.lower() == ".xacro" and "xacro" in str(exc):
                return await self._xacro(path, joints, context)
            return ToolResult.failure(f"not read: {exc}")
        except (*_errors(), OSError, UnicodeDecodeError) as exc:
            return ToolResult.failure(f"not read: {exc}")
        return _result(f"robotics file {path.name}", data, [])

    async def _xacro(self, path: Path, joints: dict | None, context: ToolContext) -> ToolResult:
        """A xacro with macros: expanded by the user's xacro program (sandbox, network off), then read as URDF."""
        from engine.core.platform import program_paths
        from engine.domains.engineering.robotics import RoboticsError, formats

        problem = _require(context, ["xacro"])
        if problem:
            return ToolResult.failure(f"{path.name} uses xacro macros. {problem}")
        program = program_paths.which("xacro") or "xacro"
        code, output = await _execute(context, [program, str(path)], [path.parent],
                                      float(robotics_settings(context).command_timeout_s), False,
                                      f"xacro {path.name}")
        start = output.find("<?xml") if "<?xml" in output else output.find("<robot")
        if code != 0 or start < 0:
            return ToolResult.failure(f"xacro failed (exit {code}): {truncate(output.strip(), 1500)}")
        try:
            data = await asyncio.to_thread(formats.parse_urdf, output[start:].encode("utf-8"), path.parent, joints)
        except RoboticsError as exc:
            return ToolResult.failure(f"the expanded URDF is not valid: {exc}")
        data["file"] = str(path)
        data["expanded_with"] = "xacro"
        return _result(f"robotics file {path.name}", data, [])


# --------------------------------------------------------------------------- #
# robot_program
# --------------------------------------------------------------------------- #

PROGRAM_KINDS = ("urscript", "rapid", "krl", "mission", "urdf_arm", "urdf_diff_drive")


class RobotProgramTool(DomainTool):
    name = "robot_program"
    group = "documents"
    read_only = False                   # writes NEW files in the chat's outputs folder; nothing is sent to a robot
    description = ("Writes a robot program, mission or model as new files in the chat's outputs folder (an existing "
                   "name gets a numbered suffix; nothing is sent to a robot): urscript / rapid / krl arm programs "
                   "from waypoints (speeds above the configured limit are refused), mission (QGroundControl .plan + "
                   ".waypoints for multirotor / fixed_wing / vtol / rover / boat, PX4 or ArduPilot; altitudes "
                   "within the configured limit), urdf_arm (serial arm) and urdf_diff_drive (differential-drive "
                   "base) URDF models. Each kind's arguments: find_tools 'robot_program <kind>'.")
    input_schema = {"type": "object", "properties": {
        "kind": {"type": "string", "enum": list(PROGRAM_KINDS), "description": "What to write"},
        "args": {"type": "object", "description": "The arguments of the kind"},
        "filename": {"type": "string", "description": "File name without extension (robot_<kind> when absent)"}},
        "required": ["kind", "args"]}
    operation_key = "kind"
    operations = tool_specs.program_catalogue(PROGRAM_KINDS)
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Robot program ({kind}) written to the chat's outputs folder (not sent to any robot)",
                   kind=str(arguments.get("kind") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.engineering.mechanics import units
        from engine.domains.engineering.robotics import programs
        from engine.formats.scientific_files.plot import unique_output

        kind = str(arguments.get("kind") or "").strip().lower()
        if kind not in PROGRAM_KINDS:
            return ToolResult.failure(f"unknown kind {kind!r}: one of {', '.join(PROGRAM_KINDS)}")
        args = dict(arguments.get("args")) if isinstance(arguments.get("args"), dict) else {}
        settings = robotics_settings(context)
        if kind in ("urscript", "rapid", "krl"):
            args["speed_limit"] = float(settings.max_program_speed)
        elif kind == "mission":
            args["max_altitude"] = float(settings.max_drone_altitude)
        function = getattr(programs, kind)
        try:
            with units.recording() as inputs:
                built = await asyncio.to_thread(_call, function, args)
        except _errors() as exc:
            return ToolResult.failure(f"not written: {exc}")
        folder = context.workspace / "outputs"
        stem = str(arguments.get("filename") or f"robot_{kind}")
        files: list[Path] = []
        if kind == "mission":
            for text, suffix in ((built.pop("plan"), ".plan"), (built.pop("waypoints_text"), ".waypoints")):
                target = unique_output(folder, stem, suffix)
                target.write_text(text, encoding="utf-8")
                files.append(target)
        else:
            target = unique_output(folder, stem, built["suffix"])
            target.write_text(built.pop("text"), encoding="utf-8")
            files.append(target)
            if kind in ("urscript", "rapid", "krl"):
                built["next_steps"] = ("simulate it first (URSim / RobotStudio / KUKA.Sim), then run it on the robot "
                                       "in reduced speed with the emergency stop at hand")
        return _result(f"robot {kind}", built, list(inputs), files)


# --------------------------------------------------------------------------- #
# robot_ros
# --------------------------------------------------------------------------- #

class RobotRosTool(DomainTool):
    name = "robot_ros"
    group = "computer"
    owner_only = True
    description = ("Runs the ros2 command line (args without 'ros2', e.g. ['topic', 'list']). Read-only commands: "
                   "topic list / info / echo (one message) / hz, node list / info, param list / get / dump, service / "
                   "action list, interface, pkg, bag info, doctor, control list_controllers. Commands that can MOVE OR "
                   "CHANGE a robot (topic pub, service call, action send_goal, param set, run, launch, bag play, "
                   "controller switches) only when the user asked for that exact action: the user confirms each one "
                   "in a dialog; velocities above the configured limits are refused. Needs ros2 installed; runs in "
                   "the sandbox with network access (the ROS graph).")
    input_schema = {"type": "object", "properties": {
        "args": {"type": "array", "items": {"type": "string"}, "minItems": 1,
                 "description": "ros2 arguments without 'ros2', e.g. ['topic', 'list']; no shell operators"},
        "user_asked": {"type": "boolean", "description": "true only if the user explicitly asked for this action",
                       "default": False},
        "timeout_s": {"type": "number", "description": "Time limit in seconds (streams such as hz are cut there); "
                                                       "robotics.command_timeout_s when absent, at most 3 times it"}},
        "required": ["args"]}
    annotations = ToolAnnotations(open_world_hint=True)

    def _kind(self, arguments: dict) -> str:
        from engine.domains.engineering.robotics import RoboticsError, ros

        try:
            return ros.classify([str(a) for a in arguments.get("args") or []])
        except RoboticsError:
            return "invalid"

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return self._kind(arguments) != "read"           # even with an "auto" policy

    def permission_plan(self, arguments: dict, context: ToolContext):
        from engine.tools.framework.base import PermissionPlan

        if self._kind(arguments) == "read":
            return None
        # an action: the tool shows its own explicit dialog right before running it (always_ask: full access and
        # "always allow" never answer it), so the normal dialog is left to the tool
        return PermissionPlan(confirms_itself=True)

    def permission_summary(self, arguments: dict) -> str:
        command = " ".join(str(a) for a in arguments.get("args") or [])
        if self._kind(arguments) == "read":
            return msg("Read the robot's ROS 2 graph: ros2 {command}", command=command)
        return msg("MAY MOVE OR CHANGE A REAL ROBOT: ros2 {command}. Keep the emergency stop at hand and the area "
                   "clear before you allow it.", command=command)

    async def _confirm(self, arguments: dict, context: ToolContext) -> bool:
        services: PermissionsSandbox = context.services
        return await services.permissions.request(
            context.conversation_id, self.name, arguments, self.permission_summary(arguments), context.emit,
            always_ask=True, destructive_checked=True,
            warning=msg("This command can move a real robot or change its configuration."))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.core.platform import program_paths
        from engine.domains.engineering.robotics import RoboticsError, ros

        if self._kind(arguments) != "read":              # taken at once: never left pending on an early return
            services: PermissionsSandbox = context.services
            services.permissions.take_deferred(context.conversation_id, self.name, arguments)
        try:
            args = [str(a) for a in arguments.get("args") or []]
            kind = ros.classify(args)
        except RoboticsError as exc:
            return ToolResult.failure(str(exc))
        settings = robotics_settings(context)
        if kind == "act":
            if not settings.real_robot_commands:
                return ToolResult.failure("commands that can move a robot are turned off "
                                          "(robotics.real_robot_commands: false): only read-only ros2 commands run")
            if not arguments.get("user_asked"):
                return ToolResult.failure("a command that can move or change a robot runs only when the user "
                                          "explicitly asks for it: ask the user first")
            if not getattr(context, "interactive", False):
                return ToolResult.failure("robots are commanded only in a chat turn with the user present (never "
                                          "from automations, schedules or remote channels)")
            reason = ros.velocity_check(args, float(settings.max_linear_speed), float(settings.max_angular_speed))
            if reason:
                return ToolResult.failure(f"refused: {reason}")
        problem = _require(context, ["ros2"])
        if problem:
            return ToolResult.failure(problem)
        if kind == "act" and not await self._confirm(arguments, context):
            return ToolResult.failure("the user DENIED this robot command. Do not retry it: propose an alternative.")
        program = program_paths.which("ros2") or "ros2"
        default = float(settings.command_timeout_s)
        try:
            asked = float(arguments.get("timeout_s") or default)
        except (TypeError, ValueError):
            asked = default
        timeout = min(max(asked, 1.0), default * 3)         # a zero / negative time limit never reaches the sandbox
        command = [program, *ros.prepare(args)]
        await context.status(msg("Robotics: ros2 {command}", command=" ".join(args[:3])))
        code, output = await _execute(context, command, [], timeout, True, "ros2 " + " ".join(args[:4]))
        text = f"ros2 {' '.join(command[1:])} (exit {code}):\n{truncate(output.strip(), MAX_RESULT_CHARS)}"
        if kind == "act":
            text += "\nReminder: watch the robot; stop it with the emergency stop if it does not behave as expected."
        return ToolResult(text) if code == 0 else ToolResult.failure(text)


AGENT_TOOLS = (RobotComputeTool, RobotPlotTool, RobotFilesTool, RobotProgramTool, RobotRosTool)
