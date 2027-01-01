"""
Joint moves of generated robot programs are speed-limited too (review 2026-10-29): URScript movej refuses a joint
speed above the limit, KRL PTP moves run at a low $VEL_AXIS.
"""

from __future__ import annotations

import pytest

from engine.domains.engineering.robotics import RoboticsError, programs

JOINTS = [{"joints": [0, -90, 90, -90, -90, 0]}, {"position": [0.4, 0, 0.3]}]


def test_urscript_joint_speed_is_capped():
    text = programs.urscript(JOINTS, joint_speed="30 deg/s")["text"]
    assert "movej([" in text and "v=0.5236" in text
    for too_fast in ("180 deg/s", 400, "3 rad/s", 0, "-10 deg/s"):
        with pytest.raises(RoboticsError, match="joint speed"):
            programs.urscript(JOINTS, joint_speed=too_fast)
    assert "v=1.0472" in programs.urscript(JOINTS, joint_speed=60)["text"]


def test_krl_ptp_moves_get_a_low_axis_speed():
    text = programs.krl([{"position": [0.4, 0, 0.3], "move": "PTP"}])["text"]
    lines = text.splitlines()
    assert [f"$VEL_AXIS[{axis}] = {programs.PTP_AXIS_PERCENT}" for axis in range(1, 7)] == \
        [line for line in lines if line.startswith("$VEL_AXIS")]
    assert lines.index("$VEL_AXIS[6] = 10") < lines.index("PTP $POS_ACT")
