"""
engine/domains/engineering/robotics, computed against values derived independently (closed forms, hand calculations), and the readers /
writers on small files built here byte by byte (no ROS, no robot, no network):

  - wheeled kinematics, odometry, drive and battery sizing; arm kinematics (forward vs closed form, inverse round
    trip, singularity, workspace bound, statics); legged balance; A* / RRT / coverage / formations; PID, tuning, LQR;
    marine, perception and safety figures;
  - URDF / SDF / MJCF / Webots, maps, PCD / PLY / LAS, calibration, launch and parameter files, robot programs;
    ROS 2 bags (.db3, metadata.yaml, MCAP with and without a summary), ROS 1 bag, PX4 ULog, MAVLink .tlog;
  - writers: URScript / RAPID / KRL (read back), missions (.plan JSON, .waypoints), URDF models (read back).
"""

from __future__ import annotations

import json
import math
import sqlite3
import struct

import numpy as np
import pytest

from engine.domains.engineering.robotics import RoboticsError

G = 9.80665


# --------------------------------------------------------------------------- #
# Wheeled robots
# --------------------------------------------------------------------------- #

def test_diff_drive_forward_and_inverse():
    from engine.domains.engineering.robotics.mobile import diff_drive

    r = diff_drive("5 cm", "30 cm", left="60 rpm", right="90 rpm")
    wl, wr = 2 * math.pi, 3 * math.pi                         # rad/s
    assert r["v_m_s"] == pytest.approx(0.05 * (wl + wr) / 2)
    assert r["omega_rad_s"] == pytest.approx(0.05 * (wr - wl) / 0.30)
    assert r["turning_radius_m"] == pytest.approx(r["v_m_s"] / r["omega_rad_s"]) and r["check"]["agrees"]
    back = diff_drive("5 cm", "30 cm", v="0.2 m/s", omega=0)
    assert back["left_wheel_rad_s"] == pytest.approx(4.0) and back["turning_radius_m"] == "straight line"
    skid = diff_drive("5 cm", "30 cm", v="0 m/s", omega="1 rad/s", slip_factor=1.5)
    assert skid["right_wheel_rad_s"] == pytest.approx(0.45 / 2 / 0.05)
    with pytest.raises(RoboticsError):
        diff_drive("5 cm", "30 cm")
    with pytest.raises(ValueError):
        diff_drive("5 kg", "30 cm", v=1, omega=0)                 # a wrong unit is refused


def test_ackermann_and_mecanum():
    from engine.domains.engineering.robotics.mobile import ackermann, mecanum

    a = ackermann("2.5 m", "1.5 m", steering_angle=20)
    assert a["radius_rear_axle_m"] == pytest.approx(2.5 / math.tan(math.radians(20)))
    assert a["inner_wheel_deg"] > 20 > a["outer_wheel_deg"] and a["check"]["agrees"]
    assert ackermann("2.5 m", "1.5 m", radius="10 m")["steering_angle_deg"] == pytest.approx(
        math.degrees(math.atan(0.25)))
    limited = ackermann("2.5 m", "1.5 m", steering_angle=35, max_steering_angle=30)
    assert "warning" in limited
    sideways = mecanum("5 cm", "0.2 m", "0.15 m", vy="0.5 m/s")
    wheels = sideways["wheels_rad_s"]
    assert wheels["front_left"] == pytest.approx(-10) and wheels["front_right"] == pytest.approx(10)
    assert wheels["rear_left"] == pytest.approx(10) and wheels["rear_right"] == pytest.approx(-10)
    forward = mecanum("5 cm", "0.2 m", "0.15 m", wheels=[10, 10, 10, 10])
    assert forward["vx_m_s"] == pytest.approx(0.5) and forward["vy_m_s"] == pytest.approx(0)
    assert forward["check"]["agrees"]


def test_odometry_straight_and_turn_in_place():
    from engine.domains.engineering.robotics.mobile import odometry

    per_tick = 2 * math.pi * 0.05 / 1000
    straight = odometry("5 cm", "30 cm", 1000, [0, 500, 1000], [0, 500, 1000])
    assert straight["final_pose"]["x_m"] == pytest.approx(1000 * per_tick)
    assert straight["final_pose"]["y_m"] == pytest.approx(0, abs=1e-12)
    ticks = 0.30 * math.pi / per_tick                         # each wheel travels a circle of diameter = track
    spin = odometry("5 cm", "30 cm", 1000, [0, -ticks], [0, ticks])
    assert spin["final_pose"]["theta_deg"] == pytest.approx(360.0)
    assert spin["final_pose"]["x_m"] == pytest.approx(0, abs=1e-9) and spin["check"]["agrees"]
    # a quarter circle of radius 1 m: exact arc integration puts the robot at (1, 1)
    r_in, r_out = 1 - 0.15, 1 + 0.15
    arc = math.pi / 2
    quarter = odometry("5 cm", "30 cm", 1000, [0, r_in * arc / per_tick], [0, r_out * arc / per_tick])
    assert quarter["final_pose"]["x_m"] == pytest.approx(1.0) and quarter["final_pose"]["y_m"] == pytest.approx(1.0)


def test_drive_sizing_and_battery():
    from engine.domains.engineering.robotics.mobile import battery, drive_sizing

    flat = drive_sizing("20 kg", "0.1 m", 2, "1 m/s", acceleration=0, rolling_coefficient=0.02, efficiency=1)
    force = 20 * G * 0.02
    assert flat["traction_force_N"] == pytest.approx(force)
    assert flat["torque_per_wheel_Nm"] == pytest.approx(force * 0.1 / 2)
    assert flat["peak_power_per_motor_W"] == pytest.approx(force * 1 / 2) and flat["check"]["status"] == "unverified"
    steep = drive_sizing("20 kg", "0.1 m", 2, "1 m/s", slope="100%", friction_coefficient=0.5, total_wheels=4)
    assert "warning" in steep                                  # 45 degrees with two of four wheels driven slips
    b = battery("40 W", capacity_Ah=5, voltage_V=12)
    assert b["runtime_h"] == pytest.approx(60 * 0.8 * 0.9 / 40)
    assert b["average_current_A"] == pytest.approx(40 / 12 / 0.9)
    with pytest.raises(RoboticsError):
        battery("40 W")


# --------------------------------------------------------------------------- #
# Arms
# --------------------------------------------------------------------------- #

PLANAR = [{"a": "0.4 m", "limits": [-170, 170]}, {"a": "0.3 m", "limits": [-170, 170]}]


def test_arm_forward_matches_closed_form_and_mechanics():
    from engine.domains.engineering.robotics.arms import forward

    fk = forward(PLANAR, [30, 45])
    x = 0.4 * math.cos(math.radians(30)) + 0.3 * math.cos(math.radians(75))
    y = 0.4 * math.sin(math.radians(30)) + 0.3 * math.sin(math.radians(75))
    assert fk["end_position_m"][:2] == pytest.approx([x, y]) and fk["check"]["agrees"]
    assert fk["end_rpy_deg"][2] == pytest.approx(75)
    assert "warning" in forward(PLANAR, [175, 0])               # outside the joint limits


def test_arm_inverse_round_trip_and_both_elbows():
    from engine.domains.engineering.robotics.arms import forward, inverse

    target = forward(PLANAR, [20, 60])["end_position_m"]
    ik = inverse(PLANAR, target)
    assert ik["reached"] and ik["check"]["agrees"]
    elbows = sorted(round(s["joints"][1]) for s in ik["solutions"])
    assert elbows == [-60, 60]                                 # elbow up and elbow down
    for solution in ik["solutions"]:
        assert forward(PLANAR, solution["joints"])["end_position_m"] == pytest.approx(target, abs=1e-6)
    far = inverse(PLANAR, [2, 0, 0])
    assert not far["reached"] and "out of reach" in far["warning"]
    spatial = [{"a": 0, "alpha": 90, "d": "0.3 m"}, {"a": "0.4 m"}, {"a": "0.3 m"}]
    goal = forward(spatial, [30, 20, -40])["end_position_m"]
    assert inverse(spatial, goal)["check"]["agrees"]


def test_manipulability_workspace_statics_gripper():
    from engine.domains.engineering.robotics.arms import arm_statics, gripper_force, manipulability, workspace

    stretched = manipulability(PLANAR, [0, 0])
    assert stretched["singular"] and "warning" in stretched
    bent = manipulability(PLANAR, [0, 90])
    assert bent["manipulability_position"] == pytest.approx(0.4 * 0.3 * 1.0, rel=1e-6)   # |l1 l2 sin(q2)|
    ws = workspace(PLANAR, samples=3000)
    assert ws["max_reach_m"] <= 0.7 + 1e-9 and ws["max_reach_m"] > 0.68 and ws["check"]["agrees"]
    one = arm_statics(["0.5 m"], [0], ["2 kg"], payload="1 kg")
    assert one["holding_torques_Nm"][0] == pytest.approx(2 * G * 0.25 + 1 * G * 0.5) and one["check"]["agrees"]
    two = arm_statics(["0.4 m", "0.3 m"], [90, -90], ["2 kg", "1 kg"], "0.5 kg", ["0.4 kg"], gear_ratio=100)
    assert two["holding_torques_Nm"][0] == pytest.approx(1 * G * 0.15 + 0.5 * G * 0.3)
    assert two["motor_torque_Nm"][0] == pytest.approx(two["worst_case_horizontal_Nm"][0] / 100 / 0.9)
    grip = gripper_force("1 kg", 0.5, fingers=2, safety_factor=2)
    assert grip["force_per_finger_N"] == pytest.approx(G * 2 / (0.5 * 2))


# --------------------------------------------------------------------------- #
# Legged robots
# --------------------------------------------------------------------------- #

def test_capture_point_zmp_support_gait():
    from engine.domains.engineering.robotics.legged import capture_point, gait, support_margin, zmp

    cp = capture_point("0.8 m", "0.1 m", "0.5 m/s")
    assert cp["capture_point_m"] == pytest.approx(0.1 + 0.5 * math.sqrt(0.8 / G)) and cp["check"]["agrees"]
    z = zmp("0.8 m", position="0.05 m", acceleration="1 m/s2", support=[0, 0.1])
    assert z["zmp_m"] == pytest.approx(0.05 - 0.8 / G) and not z["inside_support"] and "warning" in z
    t = np.linspace(0, 1, 51)
    path = zmp("0.8 m", times=t.tolist(), positions=(0.5 * 0.2 * t ** 2).tolist())
    assert path["com_acceleration_m_s2"][25] == pytest.approx(0.2, rel=1e-6)
    square = [[0, 0], [0.4, 0], [0.4, 0.3], [0, 0.3]]
    stable = support_margin(square, [0.2, 0.1])
    assert stable["stable"] and stable["stability_margin_m"] == pytest.approx(0.1)
    assert stable["support_area_m2"] == pytest.approx(0.12) and stable["check"]["agrees"]
    falling = support_margin(square, [0.5, 0.1])
    assert not falling["stable"] and falling["stability_margin_m"] == pytest.approx(-0.1) and falling["check"]["agrees"]
    g = gait("0.9 m", "1.4 m/s", step_length="0.7 m", duty_factor=0.6)
    assert g["froude_number"] == pytest.approx(1.96 / (G * 0.9)) and g["regime"] == "walking"
    assert g["cadence_steps_s"] == pytest.approx(2.0)


# --------------------------------------------------------------------------- #
# Planning
# --------------------------------------------------------------------------- #

def test_astar_shortest_path_inflation_and_unreachable():
    from engine.domains.engineering.robotics.planning import astar

    grid = [".....", ".###.", "...#.", ".#..."]
    four = astar(grid, [0, 0], [3, 4], diagonal=False, resolution="0.1 m")
    assert four["length_cells"] == 7 and four["length_m"] == pytest.approx(0.7) and four["check"]["agrees"]
    assert four["path"][0] == [0, 0] and four["path"][-1] == [3, 4]
    eight = astar(grid, [0, 0], [3, 4])
    assert eight["length_cells"] <= 7 and eight["check"]["agrees"]
    walled = astar(["..#..", "..#..", "..#.."], [0, 0], [0, 4])
    assert not walled["found"]
    with pytest.raises(RoboticsError):
        astar(["..", ".#"], [0, 0], [1, 1])                    # goal on an obstacle
    open_grid = ["." * 9] * 9
    open_grid[4] = "....#...."
    with pytest.raises(RoboticsError):
        astar(open_grid, [4, 0], [4, 6], resolution="1 m", robot_radius="2 m")  # the goal is inside the inflation


def test_rrt_coverage_formation():
    from engine.domains.engineering.robotics.planning import coverage, formation, rrt

    obstacles = [{"x": 5, "y": 5, "r": 2}, {"xmin": 2, "ymin": 6, "xmax": 3, "ymax": 10}]
    first = rrt([0, 0, 10, 10], [1, 1], [9, 9], obstacles, seed=3)
    again = rrt([0, 0, 10, 10], [1, 1], [9, 9], obstacles, seed=3)
    assert first["found"] and first["check"]["agrees"] and first["waypoints_m"] == again["waypoints_m"]
    assert first["length_m"] >= math.dist([1, 1], [9, 9])
    with pytest.raises(RoboticsError):
        rrt([0, 0, 10, 10], [5, 5], [9, 9], obstacles)
    lanes = coverage("20 m", "50 m", "4 m", overlap=0.2, speed="1 m/s", turn_time="5 s")
    assert lanes["lanes"] == 6 and lanes["lane_spacing_m"] == pytest.approx(3.2) and lanes["check"]["agrees"]
    assert lanes["path_length_m"] == pytest.approx(6 * 50 + 5 * 3.2)
    assert lanes["time_s"] == pytest.approx(lanes["path_length_m"] + 25)
    geo = coverage("20 m", "50 m", "4 m", origin=[45.0, 9.0], heading=0)
    assert geo["waypoints_latlon"][1][0] > geo["waypoints_latlon"][0][0]          # northward along the height
    for shape in ("line", "grid", "circle", "v"):
        assert formation(shape, 7, "5 m")["check"]["agrees"], shape
    circle = formation("circle", 6, "5 m")
    assert math.dist(circle["positions_m"][0], [0, 0]) == pytest.approx(5.0)      # hexagon: radius = side


# --------------------------------------------------------------------------- #
# Control
# --------------------------------------------------------------------------- #

def test_pid_step_metrics_and_final_value():
    from engine.domains.engineering.robotics.control import pid_step

    p_only = pid_step({"type": "first_order", "K": 2, "tau": "1 s"}, Kp=1)
    assert p_only["final_value"] == pytest.approx(2 / 3, rel=1e-3) and p_only["check"]["agrees"]
    assert p_only["rise_time_s"] == pytest.approx(math.log(9) / 3, rel=0.02)      # tau_cl = 1/3 s
    pi = pid_step({"type": "first_order", "K": 2, "tau": "1 s", "delay": "0.2 s"}, Kp=1, Ki=1)
    assert pi["steady_state_error"] == pytest.approx(0, abs=1e-3) and pi["check"]["agrees"]
    msd = pid_step({"type": "mass_spring_damper", "m": "1 kg", "c": "0.5 Ns/m"}, Kp=20, Ki=5, Kd=6, u_max=50,
                   u_min=-50)
    assert msd["settled"] and msd["check"]["agrees"] and msd["peak_effort"] <= 50
    unstable = pid_step({"type": "second_order", "K": 1, "wn": "2 rad/s", "zeta": 0.1}, Kp=50, Ki=200)
    assert unstable["stable"] is False


def test_pid_tune_and_lqr():
    from engine.domains.engineering.robotics.control import lqr, pid_tune

    zn = pid_tune("ziegler_nichols", Ku=10, Tu="2 s")
    assert (zn["Kp"], zn["Ki"], zn["Kd"]) == pytest.approx((6.0, 6.0, 1.5))
    simc = pid_tune("simc", K=2, T="5 s", L="1 s")
    assert simc["Kp"] == pytest.approx(5 / (2 * 2)) and simc["Ti_s"] == pytest.approx(5)
    double = lqr([[0, 1], [0, 0]], [[0], [1]], [[1, 0], [0, 1]], [[1]])
    assert double["K"][0] == pytest.approx([1.0, math.sqrt(3)]) and double["check"]["agrees"]
    with pytest.raises(RoboticsError):
        lqr([[1, 0], [0, 1]], [[0], [0]], [[1, 0], [0, 1]], [[1]])               # not stabilisable


# --------------------------------------------------------------------------- #
# Marine, perception, safety
# --------------------------------------------------------------------------- #

def test_marine():
    from engine.domains.engineering.robotics.marine import acoustic_link, buoyancy, sound_speed, thruster, trim

    heavy = buoyancy("12 kg", "10 l")
    assert heavy["net_buoyancy_kg"] == pytest.approx(10.25 - 12)
    assert heavy["foam_volume_for_neutral_l"] == pytest.approx(1.75 / (1025 - 200) * 1000)
    light = buoyancy("12 kg", "13 l", "fresh")
    assert light["net_buoyancy_kg"] == pytest.approx(1.0) and "ballast_mass_for_neutral_kg" in light
    t = trim("12 kg", ["0.02 m", "0 m"], ["0 m", "0.05 m"])
    assert t["static_pitch_deg"] == pytest.approx(math.degrees(math.atan(0.4))) and t["check"]["status"] == "unverified"
    assert not trim("12 kg", [0, "0.1 m"], [0, 0])["stable"]
    th = thruster("1 m/s", "0.1 m2", drag_coefficient=1.0, thrusters=2, propulsive_efficiency=0.5)
    assert th["drag_N"] == pytest.approx(0.5 * 1025 * 0.1) and th["electrical_power_W"] == pytest.approx(102.5)
    c = sound_speed("15 °C", 35, 0)
    assert c["speed_m_s"] == pytest.approx(1506.7, abs=0.2) and c["check"]["agrees"]
    link = acoustic_link("1500 m", 100, 10)
    assert link["transmit_time_s"] == pytest.approx(0.8) and link["time_of_flight_s"] == pytest.approx(
        1500 / link["sound_speed_m_s"])


def test_perception_and_safety():
    from engine.domains.engineering.robotics.perception import camera_fov, lidar_spacing, stereo_depth, survey_camera
    from engine.domains.engineering.robotics.safety import separation_distance, stopping_distance

    stereo = stereo_depth("12 cm", 700, disparity_px=20)
    assert stereo["depth_m"] == pytest.approx(4.2) and stereo["depth_error_m"] == pytest.approx(4.2 ** 2 / 84 * 0.25)
    fov = camera_fov(1000, 500, focal_px=500)
    assert fov["horizontal_deg"] == pytest.approx(90.0)
    survey = survey_camera("100 m", "10 mm", "10 mm", "8 mm", 5000, 4000, front_overlap=0.8, side_overlap=0.6)
    assert survey["gsd_cm_per_px"] == pytest.approx(2.0) and survey["footprint_width_m"] == pytest.approx(100)
    assert survey["lane_spacing_m"] == pytest.approx(40) and survey["trigger_distance_m"] == pytest.approx(16)
    assert lidar_spacing("10 m", 1)["horizontal_spacing_m"] == pytest.approx(2 * 10 * math.tan(math.radians(0.5)))
    stop = stopping_distance("2 m/s", "1 m/s2", "0.5 s")
    assert stop["stopping_distance_m"] == pytest.approx(1 + 2) and stop["check"]["agrees"]
    ssm = separation_distance("1 m/s", "0.1 s", "0.4 s", robot_stopping_distance="0.15 m", intrusion_distance="0.1 m")
    assert ssm["protective_separation_m"] == pytest.approx(1.6 * 0.5 + 0.1 + 0.15 + 0.1)


# --------------------------------------------------------------------------- #
# Robot files
# --------------------------------------------------------------------------- #

URDF = """<?xml version="1.0"?>
<robot name="two_link">
  <link name="base_link"/>
  <link name="link1"><inertial><mass value="2"/><inertia ixx="1" ixy="0" ixz="0" iyy="1" iyz="0" izz="1"/></inertial>
    <visual><geometry><mesh filename="meshes/link1.stl"/></geometry></visual></link>
  <link name="link2"/>
  <joint name="j1" type="revolute"><parent link="base_link"/><child link="link1"/>
    <origin xyz="0 0 0.1"/><axis xyz="0 0 1"/><limit lower="-3.14" upper="3.14" effort="10" velocity="1"/></joint>
  <joint name="j2" type="revolute"><parent link="link1"/><child link="link2"/>
    <origin xyz="0.5 0 0"/><axis xyz="0 0 1"/></joint>
</robot>
"""


def test_urdf_reader(tmp_path):
    from engine.domains.engineering.robotics.formats import read

    path = tmp_path / "arm.urdf"
    path.write_text(URDF)
    data = read(path, joints={"j1": math.pi / 2})
    assert data["robot"] == "two_link" and data["links"] == 3 and data["degrees_of_freedom"] == 2
    assert data["root"] == "base_link" and data["chains"] == ["base_link -> link1 -> link2"]
    assert data["link_positions_m"]["link2"] == pytest.approx([0, 0.5, 0.1], abs=1e-9)
    warnings = " ".join(data["warnings"])
    assert "j2 (revolute) has no <limit>" in warnings and "link link2 moves but has no <inertial>" in warnings
    assert "mesh not found" in warnings and data["total_mass_kg"] == 2
    macro = tmp_path / "arm.xacro"
    macro.write_text('<robot xmlns:xacro="http://ros.org/wiki/xacro" name="r"><xacro:property name="l" '
                     'value="1"/></robot>')
    with pytest.raises(RoboticsError, match="xacro"):
        read(macro)
    bomb = tmp_path / "bomb.urdf"
    bomb.write_text('<?xml version="1.0"?><!DOCTYPE r [<!ENTITY a "aaaa">]><robot name="&a;"/>')
    with pytest.raises(RoboticsError, match="entity"):
        read(bomb)


def test_urdf_with_many_repeated_joints_stays_bounded():
    from engine.domains.engineering.robotics.formats import parse_urdf

    # 30 levels, each link joined twice to the next: 2^30 root-to-leaf paths if walked naively
    links = "".join(f'<link name="l{i}"/>' for i in range(31))
    joints = "".join(f'<joint name="j{i}{k}" type="fixed"><parent link="l{i}"/><child link="l{i + 1}"/></joint>'
                     for i in range(30) for k in range(2))
    data = parse_urdf(f'<robot name="r">{links}{joints}</robot>')
    assert len(data["chains"]) == 20 and data["root"] == "l0"


def test_sdf_mjcf_webots_readers(tmp_path):
    from engine.domains.engineering.robotics.formats import read

    sdf = tmp_path / "world.sdf"
    sdf.write_text('<sdf version="1.9"><world name="w"><model name="rover"><link name="base"/><link name="wheel"/>'
                   '<joint name="j" type="revolute"/><plugin filename="gz-sim-diff-drive-system" name="dd"/>'
                   '</model></world></sdf>')
    data = read(sdf)
    assert data["worlds"] == ["w"] and data["models"][0]["links"] == 2 and "gz-sim-diff-drive-system" in data["plugins"]
    mjcf = tmp_path / "hand.xml"
    mjcf.write_text('<mujoco model="m"><option timestep="0.001"/><worldbody><body><joint name="h" type="hinge" '
                    'range="-1 1"/><geom type="box"/><body><geom type="sphere"/></body></body></worldbody>'
                    '<actuator><motor name="a" joint="h" gear="50"/></actuator></mujoco>')
    data = read(mjcf)
    assert data["bodies"] == 2 and data["geoms"] == 2 and data["actuators"][0]["gear"] == "50"
    assert data["timestep_s"] == 0.001
    wbt = tmp_path / "arena.wbt"
    wbt.write_text('#VRML_SIM R2023b utf8\nEXTERNPROTO "x.proto"\nWorldInfo {\n}\nRobot {\n  controller "my_ctrl"\n}\n')
    data = read(wbt)
    assert data["controllers"] == ["my_ctrl"] and data["node_counts"]["Robot"] == 1


def test_occupancy_map(tmp_path):
    from engine.domains.engineering.robotics.formats import read
    from engine.domains.engineering.robotics.planning import astar

    pixels = bytes([254, 254, 254, 254, 0, 0, 254, 254, 205, 254, 254, 254])        # 4 x 3, one unknown
    (tmp_path / "map.pgm").write_bytes(b"P5\n# made by test\n4 3\n255\n" + pixels)
    (tmp_path / "map.yaml").write_text("image: map.pgm\nresolution: 0.05\norigin: [-1.0, -2.0, 0.0]\nnegate: 0\n"
                                       "occupied_thresh: 0.65\nfree_thresh: 0.196\n")
    data = read(tmp_path / "map.yaml")
    assert data["cells"] == {"free": 9, "occupied": 2, "unknown": 1}
    assert data["free_area_m2"] == pytest.approx(9 * 0.0025) and data["size_m"] == pytest.approx([0.2, 0.15])
    path = astar(data["_occupied"], [0, 0], [2, 3], resolution=data["resolution_m"])
    assert path["found"] and path["check"]["agrees"]


def test_point_clouds(tmp_path):
    from engine.domains.engineering.robotics.formats import read

    ascii_pcd = tmp_path / "a.pcd"
    ascii_pcd.write_text("# .PCD v0.7\nVERSION 0.7\nFIELDS x y z\nSIZE 4 4 4\nTYPE F F F\nCOUNT 1 1 1\nWIDTH 3\n"
                         "HEIGHT 1\nPOINTS 3\nDATA ascii\n0 0 0\n1 2 3\n-1 0 1\n")
    data = read(ascii_pcd)
    assert data["points"] == 3 and data["bounding_box_min"] == [-1, 0, 0] and data["bounding_box_max"] == [1, 2, 3]
    points = np.array([[0, 0, 0, 5], [2, 4, 6, 7]], dtype="<f4")
    binary = tmp_path / "b.pcd"
    binary.write_bytes(b"VERSION 0.7\nFIELDS x y z intensity\nSIZE 4 4 4 4\nTYPE F F F F\nCOUNT 1 1 1 1\nWIDTH 2\n"
                       b"HEIGHT 1\nVIEWPOINT 0 0 0 1 0 0 0\nPOINTS 2\nDATA binary\n" + points.tobytes())
    data = read(binary)
    assert data["centroid"] == pytest.approx([1, 2, 3]) and data["check"]["agrees"]
    ply = tmp_path / "c.ply"
    ply.write_text("ply\nformat ascii 1.0\nelement vertex 2\nproperty float x\nproperty float y\nproperty float z\n"
                   "end_header\n0 0 0\n1 1 1\n")
    data = read(ply)
    assert data["points"] == 2 and data["kind"] == "point cloud" and data["size"] == pytest.approx([1, 1, 1])
    header = bytearray(227)
    header[0:4] = b"LASF"
    header[24], header[25] = 1, 2
    struct.pack_into("<I", header, 107, 1234)
    struct.pack_into("<3d", header, 131, 0.01, 0.01, 0.01)
    struct.pack_into("<6d", header, 179, 10, 0, 20, 5, 3, 1)
    las = tmp_path / "d.las"
    las.write_bytes(bytes(header))
    data = read(las)
    assert data["points"] == 1234 and data["size"] == [10, 15, 2] and data["format"] == "LAS"


def test_calibration_launch_params(tmp_path):
    from engine.domains.engineering.robotics.formats import read

    calib = tmp_path / "camera_info.yaml"
    calib.write_text("image_width: 640\nimage_height: 480\ncamera_name: cam\ncamera_matrix:\n  rows: 3\n  cols: 3\n"
                     "  data: [320, 0, 320, 0, 320, 240, 0, 0, 1]\ndistortion_model: plumb_bob\n"
                     "distortion_coefficients:\n  rows: 1\n  cols: 5\n  data: [0.1, -0.05, 0, 0, 0]\n")
    data = read(calib)
    assert data["fov_horizontal_deg"] == pytest.approx(90) and data["fov_vertical_deg"] == pytest.approx(
        2 * math.degrees(math.atan(240 / 320)))
    assert data["principal_point_offset"] == pytest.approx(0) and data["warnings"] == []
    opencv = tmp_path / "calib.yaml"
    opencv.write_text("%YAML:1.0\n---\nimage_width: 100\nimage_height: 100\ncamera_matrix: !!opencv-matrix\n"
                      "   rows: 3\n   cols: 3\n   dt: d\n   data: [ 50., 0., 50., 0., 50., 50., 0., 0., 1. ]\n")
    assert read(opencv)["fov_horizontal_deg"] == pytest.approx(90)
    launch = tmp_path / "bringup.launch.py"
    launch.write_text("from launch import LaunchDescription\nfrom launch_ros.actions import Node\n"
                      "from launch.actions import DeclareLaunchArgument\n"
                      "def generate_launch_description():\n"
                      "    return LaunchDescription([DeclareLaunchArgument('use_sim_time', default_value='false'),\n"
                      "        Node(package='nav2_controller', executable='controller_server', name='controller',\n"
                      "             parameters=['nav2.yaml'])])\n")
    data = read(launch)
    assert data["nodes"][0]["package"] == "nav2_controller" and data["arguments"][0]["default"] == "false"
    xml = tmp_path / "robot.launch.xml"
    xml.write_text('<launch><arg name="x" default="1"/><node pkg="demo" exec="talker" name="t"/>'
                   '<include file="other.launch.xml"/></launch>')
    data = read(xml)
    assert data["node_count"] == 1 and data["includes"] == ["other.launch.xml"] and data["ros_version"] == "ROS 2"
    params = tmp_path / "nav2_params.yaml"
    params.write_text("controller_server:\n  ros__parameters:\n    FollowPath:\n      max_vel_x: 0.26\n"
                      "      min_vel_x: 0.0\n    controller_frequency: 20.0\n")
    data = read(params)
    assert data["nodes"] == {"controller_server": 3}
    assert data["speed_and_acceleration_limits"] == {"controller_server: FollowPath.max_vel_x": 0.26}


def test_robot_programs_read(tmp_path):
    from engine.domains.engineering.robotics.formats import read

    script = tmp_path / "pick.script"
    script.write_text("def pick():\n  movej([0,0,0,0,0,0], a=1.4, v=1.05)\n  movel(p[0.4,0,0.3,0,3.14,0], a=1.2, "
                      "v=0.5)\nend\n")
    data = read(script)
    assert data["moves"] == {"movej": 1, "movel": 1} and data["warnings"]           # 0.5 m/s linear > 0.25
    positional = tmp_path / "fast.script"
    positional.write_text("def fast():\n  movel(p[0.4,0,0.3,0,3.14,0], 1.2, 0.8)\n"
                          "  movec(p[0.1,0,0.3,0,3.14,0], p[0.2,0.1,0.3,0,3.14,0], 1.2, 0.6)\nend\n")
    data = read(positional)
    assert data["speeds_found"] == [0.6, 0.8] and data["warnings"]                     # positional v found too
    rapid = tmp_path / "Main.mod"
    rapid.write_text("MODULE M\n PROC main()\n  MoveJ p1, v1000, z50, tool0;\n  MoveL p2, v100, fine, tool0;\n"
                     " ENDPROC\nENDMODULE\n")
    data = read(rapid)
    assert data["total_moves"] == 2 and data["warnings"] == [] and data["max_speed"] == 1.0
    krl = tmp_path / "prog.src"
    krl.write_text("DEF prog()\n$VEL.CP = 0.8\nPTP HOME\nLIN {X 1, Y 2, Z 3}\nEND\n")
    data = read(krl)
    assert data["moves"] == {"PTP": 1, "LIN": 1} and data["warnings"]


# --------------------------------------------------------------------------- #
# Logs
# --------------------------------------------------------------------------- #

def test_ros2_db3_and_metadata(tmp_path):
    from engine.domains.engineering.robotics.logs import read_log

    db = tmp_path / "run_0.db3"
    connection = sqlite3.connect(db)
    connection.execute("CREATE TABLE topics (id INTEGER PRIMARY KEY, name TEXT, type TEXT, serialization_format TEXT, "
                       "offered_qos_profiles TEXT)")
    connection.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, topic_id INTEGER, timestamp INTEGER, "
                       "data BLOB)")
    connection.execute("INSERT INTO topics VALUES (1, '/scan', 'sensor_msgs/msg/LaserScan', 'cdr', '')")
    connection.execute("INSERT INTO topics VALUES (2, '/odom', 'nav_msgs/msg/Odometry', 'cdr', '')")
    for i in range(11):
        connection.execute("INSERT INTO messages (topic_id, timestamp, data) VALUES (1, ?, x'00')",
                           (10**9 + i * 10**8,))
    for i in range(3):
        connection.execute("INSERT INTO messages (topic_id, timestamp, data) VALUES (2, ?, x'00')",
                           (10**9 + i * 5 * 10**8,))
    connection.commit()
    connection.close()
    before = db.read_bytes()
    data = read_log(db)
    assert data["messages"] == 14 and data["duration_s"] == pytest.approx(1.0) and data["check"]["agrees"]
    scan = next(t for t in data["topics"] if t["topic"] == "/scan")
    assert scan["count"] == 11 and scan["rate_hz"] == pytest.approx(11.0)
    assert db.read_bytes() == before                                              # opened read-only
    (tmp_path / "metadata.yaml").write_text(
        "rosbag2_bagfile_information:\n  version: 5\n  storage_identifier: mcap\n  relative_file_paths: [b.mcap]\n"
        "  duration: {nanoseconds: 2000000000}\n  starting_time: {nanoseconds_since_epoch: 1000000000}\n"
        "  message_count: 40\n  topics_with_message_count:\n"
        "    - topic_metadata: {name: /imu, type: sensor_msgs/msg/Imu, serialization_format: cdr}\n"
        "      message_count: 40\n")
    meta = read_log(tmp_path)
    assert meta["format"] == "ROS 2 bag (mcap)" and meta["topics"][0]["rate_hz"] == pytest.approx(20.0)


def _record(opcode: int, body: bytes) -> bytes:
    return struct.pack("<BQ", opcode, len(body)) + body


def _s(text: str) -> bytes:
    return struct.pack("<I", len(text)) + text.encode()


def _mcap(summary: bool) -> bytes:
    from engine.domains.engineering.robotics.logs import MCAP_MAGIC

    schema = _record(0x03, struct.pack("<H", 1) + _s("sensor_msgs/msg/Imu") + _s("ros2msg") + _s(""))
    channel = _record(0x04, struct.pack("<HH", 7, 1) + _s("/imu") + _s("cdr") + struct.pack("<I", 0))
    messages = b"".join(_record(0x05, struct.pack("<HIQQ", 7, i, 10**9 + i * 10**8, 0) + b"\x00") for i in range(5))
    data = MCAP_MAGIC + _record(0x01, _s("ros2") + _s("test")) + schema + channel + messages + _record(
        0x0F, struct.pack("<I", 0))
    if not summary:
        return data + MCAP_MAGIC
    start = len(data)
    stats = struct.pack("<QHIIII", 5, 1, 1, 0, 0, 0) + struct.pack("<QQ", 10**9, 10**9 + 4 * 10**8)
    stats += struct.pack("<I", 10) + struct.pack("<HQ", 7, 5)
    summary_block = schema + channel + _record(0x0B, stats)
    footer = _record(0x02, struct.pack("<QQI", start, 0, 0))
    return data + summary_block + footer + MCAP_MAGIC


def test_mcap_with_and_without_summary(tmp_path):
    from engine.domains.engineering.robotics.logs import read_log

    for summary in (True, False):
        path = tmp_path / f"bag_{summary}.mcap"
        path.write_bytes(_mcap(summary))
        data = read_log(path)
        assert data["messages"] == 5 and data["duration_s"] == pytest.approx(0.4), summary
        assert data["topics"] == [{"topic": "/imu", "type": "sensor_msgs/msg/Imu", "encoding": "cdr", "count": 5,
                                   "rate_hz": pytest.approx(12.5)}]
        assert data["source"].startswith("summary" if summary else "scan")
    (tmp_path / "bad.mcap").write_bytes(b"nope")
    with pytest.raises(RoboticsError):
        read_log(tmp_path / "bad.mcap")


def _fields(**values: bytes) -> bytes:
    out = b""
    for name, value in values.items():
        item = name.encode() + b"=" + value
        out += struct.pack("<I", len(item)) + item
    return out


def _ros1_record(header: bytes, data: bytes) -> bytes:
    return struct.pack("<I", len(header)) + header + struct.pack("<I", len(data)) + data


def test_ros1_bag(tmp_path):
    from engine.domains.engineering.robotics.logs import read_log

    prefix = b"#ROSBAG V2.0\n"
    header_len = len(_ros1_record(_fields(op=b"\x03", index_pos=b"\0" * 8, conn_count=b"\0" * 4,
                                          chunk_count=b"\0" * 4), b" " * 16))
    index_pos = len(prefix) + header_len
    bag_header = _ros1_record(_fields(op=b"\x03", index_pos=struct.pack("<Q", index_pos),
                                      conn_count=struct.pack("<I", 1), chunk_count=struct.pack("<I", 1)), b" " * 16)
    connection = _ros1_record(_fields(op=b"\x07", conn=struct.pack("<I", 0), topic=b"/cmd_vel"),
                              _fields(topic=b"/cmd_vel", type=b"geometry_msgs/Twist", md5sum=b"x"))
    chunk_info = _ros1_record(_fields(op=b"\x06", ver=struct.pack("<I", 1), chunk_pos=struct.pack("<Q", 0),
                                      start_time=struct.pack("<II", 100, 0), end_time=struct.pack("<II", 104, 0),
                                      count=struct.pack("<I", 1)), struct.pack("<II", 0, 20))
    path = tmp_path / "old.bag"
    path.write_bytes(prefix + bag_header + connection + chunk_info)
    data = read_log(path)
    assert data["messages"] == 20 and data["duration_s"] == pytest.approx(4.0)
    assert data["topics"] == [{"topic": "/cmd_vel", "type": "geometry_msgs/Twist", "count": 20,
                               "rate_hz": pytest.approx(5.0)}]


def _ulog_message(kind: str, body: bytes) -> bytes:
    return struct.pack("<HB", len(body), ord(kind)) + body


def test_px4_ulog(tmp_path):
    from engine.domains.engineering.robotics.logs import ULOG_MAGIC, read_log

    data = ULOG_MAGIC + bytes([1]) + struct.pack("<Q", 123)
    data += _ulog_message("F", b"vehicle_status:uint64_t timestamp;uint8_t arming_state;")
    key = b"char[3] sys_name"
    data += _ulog_message("I", bytes([len(key)]) + key + b"PX4")
    param = b"float MPC_XY_VEL_MAX"
    data += _ulog_message("P", bytes([len(param)]) + param + struct.pack("<f", 12.0))
    data += _ulog_message("A", struct.pack("<BH", 0, 3) + b"vehicle_status")
    for i in range(4):
        data += _ulog_message("D", struct.pack("<HQB", 3, 1_000_000 + i * 500_000, 1))
    data += _ulog_message("L", bytes([ord("4")]) + struct.pack("<Q", 1_200_000) + b"Low battery")
    path = tmp_path / "flight.ulg"
    path.write_bytes(data)
    summary = read_log(path)
    assert summary["system"] == {"sys_name": "PX4"} and summary["duration_s"] == pytest.approx(1.5)
    assert summary["topics"] == [{"topic": "vehicle_status", "count": 4, "rate_hz": pytest.approx(4 / 1.5, abs=1e-3)}]
    assert summary["selected_parameters"]["MPC_XY_VEL_MAX"] == pytest.approx(12.0)
    assert summary["warnings_and_errors"][0]["text"] == "Low battery"


def test_mavlink_tlog(tmp_path):
    from engine.domains.engineering.robotics.logs import read_log

    data = b""
    for i in range(3):                                       # v1 HEARTBEAT, 9-byte payload
        data += struct.pack(">Q", 10**15 + i * 10**6) + bytes([0xFE, 9, i, 1, 1, 0]) + b"\0" * 9 + b"\0\0"
    data += struct.pack(">Q", 10**15 + 3 * 10**6) + bytes([0xFD, 2, 0, 0, 4, 1, 1, 30, 0, 0]) + b"\0\0" + b"\0\0"
    path = tmp_path / "flight.tlog"
    path.write_bytes(data)
    summary = read_log(path)
    assert summary["packets"] == 4 and summary["mavlink_v1"] == 3 and summary["mavlink_v2"] == 1
    assert summary["duration_s"] == pytest.approx(3.0) and summary["messages"][0]["name"] == "HEARTBEAT"
    assert summary["bytes_skipped"] == 0


# --------------------------------------------------------------------------- #
# Writers
# --------------------------------------------------------------------------- #

WAYPOINTS = [{"position": ["400 mm", "0 mm", "300 mm"], "rpy": [180, 0, 0]},
             {"position": [0.4, 0.2, 0.3], "gripper": "close"}]


def test_industrial_programs_written_and_read_back(tmp_path):
    from engine.domains.engineering.robotics import programs
    from engine.domains.engineering.robotics.formats import read

    ur = programs.urscript(WAYPOINTS + [{"joints": [0, -90, 90, 0, 90, 0]}])
    assert "movel(p[0.400000, 0.000000, 0.300000, 3.141593, 0.000000, 0.000000], a=0.5000, v=0.1000" in ur["text"]
    assert "Run it FIRST in simulation (URSim)" in ur["text"]
    (tmp_path / "p.script").write_text(ur["text"])
    back = read(tmp_path / "p.script")
    assert back["moves"] == {"movel": 2, "movej": 1} and back["warnings"] == []
    rapid = programs.rapid(WAYPOINTS)
    assert "[[400.00,0.00,300.00],[0.000000,1.000000,0.000000,0.000000]" in rapid["text"]   # 180 deg about x
    krl = programs.krl(WAYPOINTS)
    assert "LIN {X 400.00, Y 0.00, Z 300.00, A 0.000, B 0.000, C 180.000}" in krl["text"]
    with pytest.raises(RoboticsError, match="above the limit"):
        programs.urscript(WAYPOINTS, speed="1 m/s")
    with pytest.raises(RoboticsError, match="beyond the reach"):
        programs.krl(WAYPOINTS, reach="0.3 m")


def test_mission_plan_and_waypoints():
    from engine.formats.geodata.measure import haversine_m
    from engine.domains.engineering.robotics import programs

    mission = programs.mission([[45.001, 9.0, 30], [45.001, 9.001, 30]], [45.0, 9.0, 100], speed="5 m/s")
    plan = json.loads(mission["plan"])
    items = plan["mission"]["items"]
    assert [i["command"] for i in items] == [22, 16, 16, 20] and plan["mission"]["vehicleType"] == 2
    horizontal = (haversine_m(45, 9, 45.001, 9) + haversine_m(45.001, 9, 45.001, 9.001)
                  + haversine_m(45.001, 9.001, 45, 9))
    assert mission["distance_m"] == pytest.approx(horizontal + 60) and mission["check"]["agrees"]
    assert mission["time_s"] == pytest.approx(mission["distance_m"] / 5)
    assert mission["waypoints_text"].startswith("QGC WPL 110\n0\t1\t0\t16")
    with pytest.raises(RoboticsError, match="ceiling"):
        programs.mission([[45.001, 9.0, 150]], [45.0, 9.0, 100])
    boat = programs.mission([[45.001, 9.0]], [45.0, 9.0], vehicle="boat", return_home=False)
    assert [i["command"] for i in json.loads(boat["plan"])["mission"]["items"]] == [16]


def test_urdf_writers_read_back():
    from engine.domains.engineering.robotics import programs

    arm = programs.urdf_arm([{"length": "0.3 m", "axis": "z", "mass": "1.5 kg"},
                             {"length": "0.25 m", "axis": "y", "mass": "0.8 kg", "limits": [-90, 90]}])
    assert arm["check"]["agrees"] and arm["summary"]["degrees_of_freedom"] == 2
    assert arm["summary"]["link_positions_m"]["tool0"] == pytest.approx([0, 0, 0.05 + 0.3 + 0.25])
    rover = programs.urdf_diff_drive(["0.4 m", "0.3 m", "0.1 m"], "5 kg", "5 cm", "3 cm", "0.34 m")
    assert rover["check"]["agrees"] and rover["summary"]["joint_types"]["continuous"] == 2
    assert rover["summary"]["total_mass_kg"] == pytest.approx(5 + 0.6 + 0.05)


def test_ros_classification_and_velocity_limits():
    from engine.domains.engineering.robotics import ros

    assert ros.classify(["topic", "list"]) == "read" and ros.classify(["doctor", "--report"]) == "read"
    for act in (["topic", "pub", "/cmd_vel", "geometry_msgs/msg/Twist", "{}"], ["launch", "pkg", "x.launch.py"],
                ["param", "set", "/n", "p", "1"], ["bag", "play", "b"], ["service", "call", "/s", "t"],
                ["something", "new"]):
        assert ros.classify(act) == "act", act
    with pytest.raises(RoboticsError):
        ros.classify(["topic", "list;", "rm"])
    assert ros.prepare(["topic", "echo", "/odom"])[-1] == "--once"
    assert ros.prepare(["topic", "pub", "/c", "t", "{}", "-t", "3"])[-1] == "3"
    pub = ["topic", "pub", "/cmd_vel", "geometry_msgs/msg/Twist", "{linear: {x: 0.8}, angular: {z: 0.1}}"]
    assert "above the limit" in ros.velocity_check(pub, 0.5, 1.0)
    assert ros.velocity_check(pub, 1.0, 1.0) == ""
    stamped = ["topic", "pub", "/c", "geometry_msgs/msg/TwistStamped", "{twist: {angular: {z: 3}}}"]
    assert "angular speed" in ros.velocity_check(stamped, 0.5, 1.0)


def test_workspace_bound_with_a_negative_offset_prismatic_joint():
    from engine.domains.engineering.robotics import arms

    # d = -0.5 m with a 0..0.2 m stroke: the frame moves at most 0.5 m along z, not 0.3 m
    data = arms.workspace([{"a": 0, "d": -0.5, "joint": "prismatic", "limits": [0, 0.2]}], samples=200)
    assert data["max_reach_m"] == pytest.approx(0.5, abs=0.01) and data["check"]["agrees"]


def test_velocity_limits_cannot_be_dodged_by_options_or_odd_values():
    from engine.domains.engineering.robotics import ros

    # option values before the topic used to shift the message out of its expected position
    shifted = ["topic", "pub", "-r", "10", "/cmd_vel", "geometry_msgs/msg/Twist", "{linear: {x: 5.0}}"]
    assert "above the limit" in ros.velocity_check(shifted, 0.5, 1.0)
    qos = ["topic", "pub", "--qos-profile", "sensor_data", "/cmd_vel", "geometry_msgs/msg/Twist",
           "{angular: {z: 4}}"]
    assert "angular speed" in ros.velocity_check(qos, 0.5, 1.0)
    nan = ["topic", "pub", "/cmd_vel", "geometry_msgs/msg/Twist", "{linear: {x: .nan}}"]
    assert "finite" in ros.velocity_check(nan, 0.5, 1.0)
    covariance = ["topic", "pub", "/c", "geometry_msgs/msg/TwistWithCovarianceStamped",
                  "{twist: {twist: {linear: {x: 2}}}}"]
    assert "above the limit" in ros.velocity_check(covariance, 0.5, 1.0)
    from_file = ["topic", "pub", "/cmd_vel", "geometry_msgs/msg/Twist", "--yaml-file", "fast.yaml"]
    assert "file" in ros.velocity_check(from_file, 0.5, 1.0)
    assert ros.velocity_check(["topic", "pub", "-r", "10", "/c", "std_msgs/msg/String", "{data: hi}"], 0.5, 1) == ""
