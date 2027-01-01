"""
Robotics computations of the "robotics" domain agent (engine/domains/engineering/robotics/agent.py), in CarlEgid's own
process with numpy and the standard library: every number the agent reports is computed here (or by the free programs
the user installed), never by the model.

  mobile      wheeled robots: differential / skid-steer / tracked, Ackermann, mecanum kinematics, wheel odometry,
              drive motor and battery sizing
  arms        robot arms on a Denavit-Hartenberg model: Jacobian, manipulability, numerical inverse kinematics,
              workspace, static joint torques, gripper force (forward kinematics reuses engine/domains/engineering/mechanics/dynamics)
  legged      legged robots and bipeds: capture point, ZMP (cart-table), support-polygon margin, gait figures
  planning    A* on occupancy grids, RRT among obstacles, coverage (lawn-mower) paths, swarm formations
  control     PID simulation and tuning, LQR
  marine      USV / ROV / AUV: buoyancy and trim, thrusters, underwater sound speed and acoustic links
  perception  stereo depth, camera field of view, ground sampling distance and survey footprints
  safety      stopping distances, ISO/TS 15066 speed-and-separation distance
  formats     robot description, map, point-cloud, calibration, launch, parameter and robot-program files
  logs        ROS 2 bags (.db3, MCAP), ROS 1 bags, PX4 ULog and MAVLink telemetry logs (summaries without ROS)
  programs    writers: URScript / ABB RAPID / KUKA KRL programs, drone missions (QGroundControl), URDF models
  ros         the ros2 command line: which sub-commands only read and which can move a robot

Quantities are read with engine/domains/engineering/mechanics/units (a wrong unit is refused, a bare number is SI and recorded as such).
"""


class RoboticsError(ValueError):
    pass
