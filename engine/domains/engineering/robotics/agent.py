"""
The "robotics" domain agent: wheeled ground robots, legged robots and bipeds, robot arms, the autonomy of flying
drones (missions, mapping, swarms; the aircraft itself belongs to aeronautics) and marine robots (USV, ROV, AUV), with
robot vacuums and mowers, exoskeletons and hands, cobots and industrial robot programs, ROS 2, simulation and robot
learning.

Golden rule: kinematics, dynamics, trajectories, plans, controllers and sizing are computed by engine/domains/engineering/robotics (numpy
and the standard library in CarlEgid's process; arm forward kinematics and joint trajectories reuse engine/domains/engineering/mechanics)
or by the free programs the user installed (ROS 2, Gazebo, Webots, MuJoCo, PyBullet, PX4 / ArduPilot SITL, through
run_python or robot_ros), never by the model. Structures, CAD and machine elements stay with the Mechanics agent,
boards and motor drivers with the electronics work, voice interaction with Presence, 3D printing / CNC of parts with
Digital Fabrication.

Safety: no tool of this agent moves a real robot except robot_ros, and robot_ros asks the user in an explicit dialog
for every command that can move or change a robot (full access and "always allow" never answer it), only in a chat
turn the user asked for, with the velocity limits of the settings; generated programs and missions are files with
speed / altitude limits and a "simulation first" header. Armed robots and drones are refused (playbook).
Offered only in the turns that need it (engine/domains/framework/on_demand.py): unrelated turns are byte-identical.
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.framework.agent_files import load_agent
from engine.domains.framework.spec import PROGRAM, PYTHON, Dependency
from engine.domains.engineering.robotics.tools import AGENT_TOOLS

AGENT_ENV = "in the agent's Python environment (agent.python_executable): "
ROS_DOCS = "https://docs.ros.org/en/jazzy/Installation.html"


def _pip(module: str) -> dict:
    return {"any": AGENT_ENV + f"pip install {module}"}


def _conda(package: str, channel: str = "conda-forge") -> dict:
    return {"any": AGENT_ENV + f"conda install -c {channel} {package}"}


AGENT = load_agent(
    Path(__file__).with_name("robotics.md"),
    agent_tools=AGENT_TOOLS,
    dependencies=(
        # Python libraries of the agent's environment (run_python): the light ones
        Dependency("roboticstoolbox", "Robotics Toolbox for Python (Corke)", PYTHON, "roboticstoolbox", "robot arm "
                   "models of real robots (UR, Panda, Puma), Jacobians, trajectories, mobile robot planners",
                   "MIT", _pip("roboticstoolbox-python"),
                   url="https://github.com/petercorke/robotics-toolbox-python"),
        Dependency("pinocchio", "Pinocchio", PYTHON, "pinocchio", "rigid-body dynamics from URDF: inverse / forward "
                   "dynamics, centroidal quantities, derivatives (legged robots)", "BSD-2-Clause", _pip("pin"),
                   url="https://github.com/stack-of-tasks/pinocchio"),
        Dependency("open3d", "Open3D", PYTHON, "open3d", "point clouds: filtering, registration (ICP), normals, "
                   "meshes, compressed PCD", "MIT", _pip("open3d"), url="https://www.open3d.org"),
        Dependency("mujoco", "MuJoCo", PYTHON, "mujoco", "physics simulation of MJCF / URDF robots (legged, arms, "
                   "hands), contacts, learning environments", "Apache-2.0", _pip("mujoco"),
                   url="https://mujoco.org"),
        Dependency("pybullet", "PyBullet", PYTHON, "pybullet", "physics simulation of URDF robots, collision checks, "
                   "inverse kinematics", "zlib", _pip("pybullet"), url="https://pybullet.org"),
        Dependency("casadi", "CasADi", PYTHON, "casadi", "optimal control and MPC (model predictive control), "
                   "trajectory optimisation", "LGPL-3.0", _pip("casadi"), url="https://web.casadi.org"),
        Dependency("control", "python-control", PYTHON, "control", "transfer functions, Bode / root locus, "
                   "discrete LQR, observers (a second opinion on robot_compute)", "BSD-3-Clause", _pip("control"),
                   url="https://python-control.org"),
        Dependency("ompl", "OMPL", PYTHON, "ompl", "sampling-based motion planning (RRT*, PRM...) in many "
                   "dimensions", "BSD-3-Clause", _conda("ompl"), url="https://ompl.kavrakilab.org"),
        Dependency("gymnasium", "Gymnasium", PYTHON, "gymnasium", "reinforcement-learning environments (with "
                   "MuJoCo)", "MIT", _pip("gymnasium[mujoco]"), url="https://gymnasium.farama.org"),
        Dependency("stable_baselines3", "Stable-Baselines3", PYTHON, "stable_baselines3", "reinforcement-learning "
                   "algorithms (PPO, SAC) within this computer's GPU / CPU limits", "MIT", _pip("stable-baselines3"),
                   url="https://stable-baselines3.readthedocs.io"),
        Dependency("rosbags", "rosbags", PYTHON, "rosbags", "decoding ROS 1 / ROS 2 bag messages without ROS, "
                   "conversion between them", "Apache-2.0", _pip("rosbags"),
                   url="https://gitlab.com/ternaris/rosbags"),
        Dependency("mcap", "MCAP (Python)", PYTHON, "mcap", "reading / writing MCAP files message by message",
                   "MIT", _pip("mcap mcap-ros2-support"), url="https://mcap.dev"),
        Dependency("pyulog", "pyulog", PYTHON, "pyulog", "PX4 ULog flight logs to tables / CSV (ulog2csv)",
                   "BSD-3-Clause", _pip("pyulog"), url="https://github.com/PX4/pyulog"),
        Dependency("pymavlink", "pymavlink", PYTHON, "pymavlink", "decoding MAVLink telemetry logs and ArduPilot "
                   ".bin dataflash logs", "LGPL-3.0", _pip("pymavlink"),
                   url="https://github.com/ArduPilot/pymavlink"),
        Dependency("pupil_apriltags", "pupil-apriltags", PYTHON, "pupil_apriltags", "AprilTag fiducial detection and "
                   "pose (docking, hand-eye calibration)", "MIT (AprilTag: BSD-2-Clause)", _pip("pupil-apriltags"),
                   url="https://github.com/pupil-labs/apriltags"),
        Dependency("opencv", "OpenCV", PYTHON, "cv2", "camera calibration, image processing, ArUco markers, stereo "
                   "matching", "Apache-2.0", _pip("opencv-python"), url="https://opencv.org"),
        Dependency("lerobot", "LeRobot (heavy, optional)", PYTHON, "lerobot", "imitation learning for low-cost arms "
                   "(SO-100 / Koch), datasets and policies", "Apache-2.0", _pip("lerobot"),
                   url="https://github.com/huggingface/lerobot"),
        # programs
        Dependency("ros2", "ROS 2 (Jazzy; heavy, optional)", PROGRAM, "ros2", "the ros2 command line: topics, "
                   "nodes, parameters, bags, launch; Nav2, MoveIt 2 and slam_toolbox come with it", "Apache-2.0",
                   {"linux": "Ubuntu 24.04: add the ROS 2 apt repository (see the URL), then sudo apt install "
                             "ros-jazzy-desktop ros-jazzy-navigation2 ros-jazzy-moveit ros-jazzy-slam-toolbox",
                    "windows": "pixi / RoboStack: conda install -c robostack-staging -c conda-forge "
                               "ros-jazzy-desktop (in a dedicated environment; see the URL)",
                    "macos": "RoboStack: conda install -c robostack-staging -c conda-forge ros-jazzy-desktop (in a "
                             "dedicated environment; Apple Silicon supported)"},
                   url=ROS_DOCS),
        Dependency("xacro", "xacro", PROGRAM, "xacro", "expanding .xacro robot descriptions into URDF (robot_files "
                   "does it in the sandbox)", "BSD-3-Clause",
                   {"linux": "sudo apt install ros-jazzy-xacro (with ROS 2), or pip install xacro (standalone)",
                    "windows": "pip install xacro (standalone, no ROS needed; add its Scripts folder to "
                               "tools.extra_program_dirs)",
                    "macos": "pip install xacro (standalone, no ROS needed)"},
                   url="https://github.com/ros/xacro"),
        # simulators: the best free one per OS
        Dependency("gazebo", "Gazebo (Harmonic)", PROGRAM, "gz", "3D robot simulation with ROS 2 (sensors, worlds, "
                   "SDF)", "Apache-2.0",
                   {"linux": "sudo apt install gz-harmonic (after adding the OSRF apt repository: "
                             "gazebosim.org/docs/harmonic/install_ubuntu)",
                    "macos": "brew tap osrf/simulation && brew install gz-harmonic"},
                   url="https://gazebosim.org", oses=("linux", "macos")),
        Dependency("webots", "Webots", PROGRAM, "webots", "3D robot simulation (the most complete free simulator "
                   "on Windows; also Linux and macOS)", "Apache-2.0",
                   {"linux": "sudo snap install webots (or the .deb from cyberbotics.com)",
                    "windows": "winget install Cyberbotics.Webots",
                    "macos": "brew install --cask webots"},
                   url="https://cyberbotics.com"),
        Dependency("px4_sitl", "PX4 SITL", PROGRAM, "px4", "software-in-the-loop drone / rover / boat simulation "
                   "with the PX4 autopilot", "BSD-3-Clause",
                   {"linux": "git clone https://github.com/PX4/PX4-Autopilot --recursive && bash "
                             "PX4-Autopilot/Tools/setup/ubuntu.sh && make -C PX4-Autopilot px4_sitl",
                    "macos": "git clone https://github.com/PX4/PX4-Autopilot --recursive && bash "
                             "PX4-Autopilot/Tools/setup/macos.sh && make -C PX4-Autopilot px4_sitl"},
                   url="https://docs.px4.io/main/en/simulation/", oses=("linux", "macos")),
        Dependency("ardupilot_sitl", "ArduPilot SITL", PROGRAM, "sim_vehicle.py", "software-in-the-loop simulation "
                   "of ArduCopter / Rover / ArduSub with the ArduPilot autopilot", "GPL-3.0",
                   {"linux": "git clone --recurse-submodules https://github.com/ArduPilot/ardupilot && "
                             "ardupilot/Tools/environment_install/install-prereqs-ubuntu.sh -y",
                    "macos": "git clone --recurse-submodules https://github.com/ArduPilot/ardupilot && "
                             "ardupilot/Tools/environment_install/install-prereqs-mac.sh"},
                   url="https://ardupilot.org/dev/docs/sitl-simulator-software-in-the-loop.html",
                   oses=("linux", "macos")),
        Dependency("mission_planner", "Mission Planner (with its built-in SITL)", PROGRAM,
                   "MissionPlanner|MissionPlanner.exe", "ArduPilot ground station and simulator on Windows: "
                   "missions, logs, SITL", "GPL-3.0",
                   {"windows": "download the installer from https://firmware.ardupilot.org/Tools/MissionPlanner/ "
                               "(MissionPlanner-latest.msi)"},
                   url="https://ardupilot.org/planner/", oses=("windows",)),
        Dependency("qgroundcontrol", "QGroundControl", PROGRAM, "QGroundControl|qgroundcontrol|"
                   "QGroundControl.AppImage", "ground station: opens the .plan missions written here, PX4 / ArduPilot "
                   "setup and logs", "Apache-2.0 / GPL-3.0",
                   {"linux": "download QGroundControl.AppImage from qgroundcontrol.com, chmod +x it, add its folder "
                             "to tools.extra_program_dirs",
                    "windows": "download QGroundControl-installer.exe from qgroundcontrol.com",
                    "macos": "download QGroundControl.dmg from qgroundcontrol.com"},
                   url="https://qgroundcontrol.com"),
    ),
)
