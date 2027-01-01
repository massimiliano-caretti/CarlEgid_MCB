"""
The "robotics" domain agent (engine/domains/engineering/robotics/agent.py), everything mocked (no model, no ROS, no robot,
no network):

  - declaration valid and built in; offering on Italian / English triggers, file formats (attached and written),
    "@robotics"; near-miss sentences never offer it; owner only;
  - ChatRunner multi-turn: an unrelated turn byte-identical to agent.domain_agents off, a robotics turn offers it with
    the same enum and turn note in every request, the next unrelated turn identical again; network users never;
  - a delegated run: its tools (agent tools in, delegation out), the playbook with the golden rule and the safety
    rules, a value computed by robot_compute reaching the model;
  - dependencies: install hints for every OS, the per-OS simulators; xacro / ros2 missing -> "not installed: ask
    the user", nothing run;
  - robot_ros safety: read-only commands run (mocked) without the explicit dialog; commands that can move a robot are
    refused unless the user asked, in an interactive turn, under the velocity limits and with the setting on, and
    then ALWAYS ask in an explicit dialog (always_ask) before anything runs; a denial runs nothing;
  - robot_files / robot_compute / robot_program / robot_plot through the tools: new files only, sources untouched.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import math
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.unit.agents.chat.test_agents_turns import first_request, setup, stable, stable_without_summary
from tests.unit.domains.framework.test_framework_on_demand import _enum, _requests, _turn, _whole, fake_services
from tests.unit.agents.chat.test_workflow_examples import MODEL, call

URDF = ('<robot name="r"><link name="base_link"/><link name="l1"><inertial><mass value="1"/><inertia ixx="1" '
        'ixy="0" ixz="0" iyy="1" iyz="0" izz="1"/></inertial></link><joint name="j1" type="revolute"><parent '
        'link="base_link"/><child link="l1"/><axis xyz="0 0 1"/><limit lower="-1" upper="1" effort="1" '
        'velocity="1"/></joint></robot>')


def _agent():
    from engine.domains.framework import registry

    return registry.get("robotics")


def _only_robotics(services):
    """The other built-in domain agents stay out of the ChatRunner tests (their similarity is noise here)."""
    from engine.domains.framework import registry

    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"robotics"})


def _with_delegation(services):
    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("search_code", "read_file", "write_file", "delegate_task")]
    return select


def _context(services, restricted=False, interactive=False):
    from engine.tools.framework.base import ToolContext

    events = []

    async def emit(event):
        events.append(event)

    conversation = services.conversations.create_conversation(model=MODEL)
    context = ToolContext(conversation_id=conversation["id"], model_name=MODEL, services=services, emit=emit,
                          restricted=restricted, interactive=interactive)
    return context, events


def _candidates(restricted=False):
    from engine.domains.framework import registry

    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=[]))
    return [c for c in registry.candidates(settings, restricted=restricted) if c.name == "robotics"]


def _run(tool, arguments, context):
    return asyncio.run(tool.run(arguments, context))


def _status(monkeypatch, installed=(), missing=()):
    """The named dependencies reported installed / missing; the others keep their real status."""
    from engine.domains.framework import dependencies

    dependencies.clear_cache()
    real_check = dependencies.check

    def check(deps, settings=None, os_name=None):
        out = []
        for s in real_check(deps, settings, os_name):
            if s.dependency.key in installed:
                s = dataclasses.replace(s, installed=True, found="/usr/bin/" + s.dependency.key)
            elif s.dependency.key in missing:
                s = dataclasses.replace(s, installed=False, found="")
            out.append(s)
        return out

    monkeypatch.setattr(dependencies, "check", check)


def _fake_execute(monkeypatch, output="ok", code=0):
    from engine.domains.engineering.robotics import tools as robotics_tools

    calls = []

    async def execute(context, command, readable, timeout_s, network, label):
        calls.append({"command": command, "network": network, "timeout": timeout_s})
        return code, output

    monkeypatch.setattr(robotics_tools, "_execute", execute)
    return calls


def _fake_dialog(services, monkeypatch, answer):
    asked = []

    async def request(conversation_id, tool_name, arguments, summary, emit, **kwargs):
        asked.append({"tool": tool_name, "summary": str(summary), **kwargs})
        return answer

    monkeypatch.setattr(services.permissions, "request", request)
    return asked


# --------------------------------------------------------------------------- #
# Declaration and offering
# --------------------------------------------------------------------------- #

def test_declaration_valid_and_built_in():
    from engine.domains.framework import registry

    agent = _agent()
    assert "engine.domains.engineering.robotics.agent" in registry.BUILTIN_MODULES
    assert list(registry.BUILTIN_MODULES) == sorted(registry.BUILTIN_MODULES)
    assert agent is not None and registry.validate(agent) == [] and agent.owner_only and agent.online == ()
    names = {factory.name for factory in agent.agent_tools}
    assert names == {"robot_compute", "robot_plot", "robot_files", "robot_program", "robot_ros"}
    assert set(agent.auto_tools) == {"robot_compute", "robot_files"}
    assert all(factory().read_only for factory in agent.agent_tools if factory.name in agent.auto_tools)
    assert "robot_ros" not in agent.auto_tools and agent.main_tools == ()


@pytest.mark.parametrize("message", [
    "calcola l'odometria di un robot a trazione differenziale", "progetto un robot quadrupede",
    "un braccio con manipolatore per il pick and place", "pianifica la missione del drone sul campo",
    "quanta schiuma serve al mio robot subacqueo?", "configuro il robot tagliaerba con OpenMower",
    "compute the wheel speeds of a mecanum wheel robot", "where is the capture point of my biped robot?",
    "write a URScript program for the cobot", "analyse this rosbag from ROS 2", "tune Nav2 for my TurtleBot",
    "simulate the rover in Gazebo first", "my ROV needs more thrust", "a drone swarm in formation",
    "set up a PX4 SITL mission", "the ZMP leaves the support polygon",
])
def test_triggers_offer_the_agent(message):
    from engine.domains.framework.on_demand import decide

    decision = asyncio.run(decide(fake_services(), _candidates(), message, files=[]))
    assert decision.names == ["robotics"] and decision.offered[0].reason == "trigger", message


@pytest.mark.parametrize("message", [
    "I'm not a robot, the captcha keeps failing", "plan my trip to Rome", "the wheel of my bike is bent",
    "rapid prototyping of a website", "my arm hurts after the gym", "pick a place for dinner",
    "rose and roses in the garden", "a slam dunk in basketball", "the drone footage looks great",
    "control the volume of the music", "che bella mappa di Roma", "porta il mio cane dal veterinario",
])
def test_near_misses_do_not_offer_it(message):
    from engine.domains.framework.on_demand import decide

    vectors = {}

    async def embed(model, texts):                       # orthogonal vectors: no similarity offer
        return [vectors.setdefault(t, [1.0 if i == len(vectors) % 8 else 0.0 for i in range(8)]) for t in texts]

    services = SimpleNamespace(settings=SimpleNamespace(memory=SimpleNamespace(embedding_model="emb")),
                               ollama=SimpleNamespace(embed=embed))
    assert asyncio.run(decide(services, _candidates(), message, files=[])).names == [], message


def test_file_formats_and_mention():
    from engine.domains.framework.on_demand import decide

    for message, files in (("read it", ["arm.urdf"]), ("open the model.xacro please", []),
                           ("summarise run_0.db3", []), ("what is in flight.ulg", []), ("check bag.mcap", []),
                           ("look at robot.launch.py", []), ("open nav2_params.yaml", []), ("old.bag", []),
                           ("telemetry", ["2026-10-01.tlog"]), ("scan.pcd please", []), ("pick.urscript", [])):
        decision = asyncio.run(decide(fake_services(), _candidates(), message, files=files))
        assert decision.names == ["robotics"] and decision.offered[0].reason == "file", message
    decision = asyncio.run(decide(fake_services(), _candidates(), "@robotics help me", files=[]))
    assert decision.offered[0].reason == "mention"
    assert _candidates(restricted=True) == []                                        # owner only


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def test_unrelated_turns_byte_identical_robotics_turns_offered(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_robotics(services)
    services.tool_selector.select = _with_delegation(services)
    unrelated = "tell me about the history of rome please"
    services.settings.agent.domain_agents = False
    off_chat = services.conversations.create_conversation(model=MODEL)
    _turn(runner, fake, off_chat, unrelated)
    off = first_request(seen, 0)

    services.settings.agent.domain_agents = True
    chat = services.conversations.create_conversation(model=MODEL)
    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    plain = first_request(seen, start)
    ids = (off_chat["id"], chat["id"])
    assert plain["schemas"] == off["schemas"] and _whole(plain, *ids) == _whole(off, *ids)
    assert "robotics" not in _enum(plain)

    for message in ("calcola la cinematica del robot a trazione differenziale", "check the URDF of my robot arm",
                    "@robotics a plan"):
        start = len(seen)
        _turn(runner, fake, chat, message,
              scripts=[call("read_file", path="calc.py"), {"message": {"content": "Ok."}, "done": True}])
        requests = _requests(seen, start)
        assert len(requests) >= 2
        assert all("robotics" in _enum(r) for r in requests) and len({r["schemas"] for r in requests}) == 1
        first = json.dumps(requests[0]["messages"], ensure_ascii=False)
        later = json.dumps(requests[-1]["messages"], ensure_ascii=False)
        assert "- robotics: domain agent (Robotics): robotics expert" in first
        assert "- robotics: domain agent (Robotics)" in later

    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    after = first_request(seen, start)
    assert after["schemas"] == off["schemas"]
    assert stable_without_summary(after["messages"][0]["content"], *ids) == stable(off["messages"][0]["content"], *ids)


def test_network_user_never_gets_it(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_robotics(services)
    services.tool_selector.select = _with_delegation(services)
    conversation = services.conversations.create_conversation(model=MODEL, user_id="lan-user")
    _turn(runner, fake, conversation, "calcola l'odometria del robot mobile", user_id="lan-user", restricted=True,
          computer_access=False)
    request = first_request(seen, 0)
    assert "- robotics: domain agent" not in json.dumps(request["messages"]) and '"robotics"' not in request["schemas"]
    context, _events = _context(services, restricted=True)
    report, _ = asyncio.run(run_specialist("robotics", "x", context))
    assert report.startswith("Unknown agent")


# --------------------------------------------------------------------------- #
# A delegated run
# --------------------------------------------------------------------------- #

def test_delegated_run_tools_playbook_and_computed_result(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.permissions.set_policy("robot_compute", "auto")
    context, _events = _context(services)
    start = len(seen)
    fake.scripts = [call("robot_compute", operation="diff_drive",
                         args={"wheel_radius": "5 cm", "track_width": "30 cm", "left": "60 rpm", "right": "90 rpm"}),
                    {"message": {"content": "0.393 m/s."}, "done": True}]
    report, _ = asyncio.run(run_specialist("robotics", "velocità del robot differenziale", context))
    assert report == "0.393 m/s."
    # The request after the tool call (on the 8k test model a compaction side question may come in between)
    first, second = seen[start], next(c for c in seen[start + 1:] if any(m["role"] == "tool" for m in c["messages"]))
    tools = set(first["tools"])
    assert {"robot_compute", "robot_plot", "robot_files", "robot_program", "robot_ros", "read_file",
            "run_python"} <= tools
    assert not tools & {"delegate_task", "delegate_parallel", "find_tools", "arena", "team_task"}
    system = first["messages"][0]["content"]
    assert 'You are CarlEgid\'s "Robotics" agent' in system and "## Method (Robotics)" in system
    assert "Golden rule" in system and "FIRM REFUSAL" in system and "## Tools on this computer" in system
    assert '\\"v_m_s\\": 0.392699' in json.dumps(second["messages"], ensure_ascii=False)


# --------------------------------------------------------------------------- #
# Dependencies
# --------------------------------------------------------------------------- #

def test_every_dependency_has_an_install_hint_per_os():
    from engine.domains.framework import dependencies

    by_key = {dep.key: dep for dep in _agent().dependencies}
    for dep in by_key.values():
        assert dep.licence
        for os_name in dep.oses or ("linux", "windows", "macos"):
            text = dependencies.missing_message(dep, os_name)
            assert "is not installed: ask the user" in text and "Do not install it yourself" in text
            assert dependencies.install_command(dep, os_name) or dep.url
    # the best free simulator / SITL per OS
    for os_name, expected in (("linux", {"gazebo", "webots", "px4_sitl", "ardupilot_sitl"}),
                              ("macos", {"gazebo", "webots", "px4_sitl", "ardupilot_sitl"}),
                              ("windows", {"webots", "mission_planner"})):
        sims = {k for k in ("gazebo", "webots", "px4_sitl", "ardupilot_sitl", "mission_planner")
                if dependencies.applies(by_key[k], os_name)}
        assert sims == expected, os_name
    assert "winget install Cyberbotics.Webots" in dependencies.missing_message(by_key["webots"], "windows")
    assert "robostack" in dependencies.missing_message(by_key["ros2"], "macos")
    assert {"roboticstoolbox", "pinocchio", "open3d", "mujoco", "pybullet", "casadi", "ompl", "gymnasium",
            "stable_baselines3", "rosbags", "pupil_apriltags", "lerobot", "ros2", "xacro"} <= set(by_key)


def test_missing_xacro_and_ros2_answer_with_the_install_command(services, tmp_path, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.engineering.robotics.tools import RobotFilesTool, RobotRosTool

    _status(monkeypatch, missing=("xacro", "ros2"))
    calls = _fake_execute(monkeypatch)
    context, _events = _context(services, interactive=True)
    macro = tmp_path / "arm.xacro"
    macro.write_text('<robot xmlns:xacro="http://ros.org/wiki/xacro" name="r"><xacro:property name="l" value="1"/>'
                     '</robot>')
    try:
        result = _run(RobotFilesTool(), {"path": str(macro)}, context)
        assert not result.ok and "xacro is not installed: ask the user" in result.output
        ros = _run(RobotRosTool(), {"args": ["topic", "list"]}, context)
        assert not ros.ok and "is not installed: ask the user" in ros.output
    finally:
        dependencies.clear_cache()
    assert calls == []


def test_xacro_expanded_when_installed(services, tmp_path, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.engineering.robotics.tools import RobotFilesTool

    _status(monkeypatch, installed=("xacro",))
    calls = _fake_execute(monkeypatch, output='<?xml version="1.0"?>\n' + URDF)
    context, _events = _context(services)
    macro = tmp_path / "arm.xacro"
    macro.write_text('<robot xmlns:xacro="http://ros.org/wiki/xacro" name="r"><xacro:macro name="m"/></robot>')
    try:
        result = _run(RobotFilesTool(), {"path": str(macro)}, context)
    finally:
        dependencies.clear_cache()
    assert result.ok and '"expanded_with": "xacro"' in result.output and '"degrees_of_freedom": 1' in result.output
    assert calls[0]["command"][-1] == str(macro) and calls[0]["network"] is False


# --------------------------------------------------------------------------- #
# robot_ros: nothing moves without the user's explicit OK
# --------------------------------------------------------------------------- #

def test_ros_read_only_commands_run_without_the_explicit_dialog(services, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.engineering.robotics.tools import RobotRosTool

    _status(monkeypatch, installed=("ros2",))
    calls = _fake_execute(monkeypatch, output="/odom\n/scan")
    asked = _fake_dialog(services, monkeypatch, True)
    context, _events = _context(services)
    tool = RobotRosTool()
    try:
        assert not tool.requires_confirmation({"args": ["topic", "list"]}, context)
        assert tool.permission_plan({"args": ["topic", "list"]}, context) is None
        result = _run(tool, {"args": ["topic", "echo", "/odom"]}, context)
    finally:
        dependencies.clear_cache()
    assert result.ok and "/scan" in result.output and asked == []
    assert calls[0]["command"][1:] == ["topic", "echo", "/odom", "--once"]


@pytest.mark.parametrize("arguments,interactive,reason", [
    ({"args": ["topic", "pub", "/cmd_vel", "geometry_msgs/msg/Twist", "{linear: {x: 0.2}}"]}, True,
     "only when the user explicitly asks"),
    ({"args": ["topic", "pub", "/cmd_vel", "geometry_msgs/msg/Twist", "{linear: {x: 0.2}}"], "user_asked": True},
     False, "only in a chat turn with the user present"),
    ({"args": ["topic", "pub", "/cmd_vel", "geometry_msgs/msg/Twist", "{linear: {x: 3}}"], "user_asked": True},
     True, "above the limit"),
    ({"args": ["topic", "list;", "rm", "-rf"]}, True, "no shell operators"),
])
def test_ros_actions_refused_before_any_dialog(services, monkeypatch, arguments, interactive, reason):
    from engine.domains.framework import dependencies
    from engine.domains.engineering.robotics.tools import RobotRosTool

    _status(monkeypatch, installed=("ros2",))
    calls = _fake_execute(monkeypatch)
    asked = _fake_dialog(services, monkeypatch, True)
    context, _events = _context(services, interactive=interactive)
    try:
        result = _run(RobotRosTool(), arguments, context)
    finally:
        dependencies.clear_cache()
    assert not result.ok and reason in result.output
    assert calls == [] and asked == []


def test_a_map_inside_args_is_seen_by_the_path_rules(services):
    from engine.domains.engineering.robotics.tools import RobotComputeTool, RobotPlotTool

    context, _events = _context(services, interactive=True)
    arguments = {"operation": "astar", "args": {"map": "maps/floor.yaml", "start": [0, 0], "goal": [1, 1]}}
    for tool in (RobotComputeTool(), RobotPlotTool()):
        targets = tool.target_paths(arguments, context)
        assert [p.name for p in targets] == ["floor.yaml"] and targets[0].is_absolute()
    assert RobotComputeTool().target_paths({"operation": "pid", "args": {}}, context) == []


def test_ros_time_limit_is_kept_sane(services, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.engineering.robotics.tools import RobotRosTool

    _status(monkeypatch, installed=("ros2",))
    calls = _fake_execute(monkeypatch)
    context, _events = _context(services, interactive=True)
    try:
        for value in (-5, "soon", 10 ** 9):
            assert _run(RobotRosTool(), {"args": ["topic", "list"], "timeout_s": value}, context).ok
    finally:
        dependencies.clear_cache()
    limit = float(services.settings.robotics.command_timeout_s)
    assert [c["timeout"] for c in calls] == [1.0, limit, limit * 3]


def test_ros_actions_always_ask_explicitly(services, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.tools.framework.base import PermissionPlan
    from engine.domains.engineering.robotics.tools import RobotRosTool

    _status(monkeypatch, installed=("ros2",))
    calls = _fake_execute(monkeypatch, output="publishing")
    context, _events = _context(services, interactive=True)
    tool = RobotRosTool()
    arguments = {"args": ["topic", "pub", "/cmd_vel", "geometry_msgs/msg/Twist", "{linear: {x: 0.2}}"],
                 "user_asked": True}
    assert tool.requires_confirmation(arguments, context)
    assert tool.permission_plan(arguments, context) == PermissionPlan(confirms_itself=True)
    assert "MAY MOVE OR CHANGE A REAL ROBOT" in tool.permission_summary(arguments)
    try:
        asked = _fake_dialog(services, monkeypatch, False)
        denied = _run(tool, arguments, context)
        assert not denied.ok and "DENIED" in denied.output and calls == []
        assert asked[0]["always_ask"] is True and "MAY MOVE" in asked[0]["summary"]
        asked = _fake_dialog(services, monkeypatch, True)
        done = _run(tool, arguments, context)
    finally:
        dependencies.clear_cache()
    assert done.ok and asked[0]["always_ask"] is True
    assert calls[0]["command"][-1] == "--once" and calls[0]["network"] is True
    services.settings.robotics.real_robot_commands = False
    try:
        _status(monkeypatch, installed=("ros2",))
        off = _run(tool, arguments, context)
    finally:
        services.settings.robotics.real_robot_commands = True
        dependencies.clear_cache()
    assert not off.ok and "turned off" in off.output and len(calls) == 1


# --------------------------------------------------------------------------- #
# The other tools
# --------------------------------------------------------------------------- #

def test_compute_files_program_plot_tools(services, tmp_path):
    from engine.domains.engineering.robotics.tools import RobotComputeTool, RobotFilesTool, RobotPlotTool, RobotProgramTool

    context, _events = _context(services)
    ik = _run(RobotComputeTool(), {"operation": "arm_ik", "args": {
        "dh": [{"a": "0.4 m"}, {"a": "0.3 m"}], "position": ["0.5 m", "0.2 m", 0]}}, context)
    assert ik.ok and '"reached": true' in ik.output and "computed by CarlEgid" in ik.output
    bad = _run(RobotComputeTool(), {"operation": "diff_drive", "args": {"wheel_radius": "5 kg", "track_width": 1,
                                                                        "v": 1, "omega": 0}}, context)
    assert not bad.ok and "not computed" in bad.output
    pixels = bytes([254] * 12)
    (tmp_path / "map.pgm").write_bytes(b"P5\n4 3\n255\n" + pixels)
    (tmp_path / "map.yaml").write_text("image: map.pgm\nresolution: 0.1\norigin: [0, 0, 0]\n")
    planned = _run(RobotComputeTool(), {"operation": "astar", "args": {"map": str(tmp_path / "map.yaml"),
                                                                       "start": [0, 0], "goal": [2, 3]}}, context)
    assert planned.ok and '"length_m": 0.382843' in planned.output                 # 2 diagonals + 1 straight
    urdf = tmp_path / "r.urdf"
    urdf.write_text(URDF)
    before = urdf.read_bytes()
    read = _run(RobotFilesTool(), {"path": str(urdf)}, context)
    assert read.ok and '"degrees_of_freedom": 1' in read.output and urdf.read_bytes() == before
    arguments = {"kind": "urscript", "args": {"waypoints": [{"position": [0.4, 0, 0.3]}], "speed": "0.1 m/s"},
                 "filename": "pick"}
    first = _run(RobotProgramTool(), arguments, context)
    second = _run(RobotProgramTool(), arguments, context)
    assert first.ok and second.ok and first.files[0] != second.files[0]                 # never overwritten
    assert [Path(f).name for f in (first.files[0], second.files[0])] == ["pick.script", "pick_2.script"]
    fast = _run(RobotProgramTool(), {"kind": "urscript", "args": {"waypoints": [{"position": [0.4, 0, 0.3]}],
                                                                  "speed": "1 m/s"}}, context)
    assert not fast.ok and "robotics.max_program_speed" in fast.output
    mission = _run(RobotProgramTool(), {"kind": "mission", "args": {"waypoints": [[45.001, 9.0, 30]],
                                                                    "home": [45.0, 9.0, 100]}}, context)
    assert mission.ok and sorted(Path(f).suffix for f in mission.files) == [".plan", ".waypoints"]
    assert json.loads(Path(next(f for f in mission.files if str(f).endswith(".plan"))).read_text())["fileType"] == \
        "Plan"
    high = _run(RobotProgramTool(), {"kind": "mission", "args": {"waypoints": [[45.001, 9.0, 300]],
                                                                 "home": [45.0, 9.0, 100]}}, context)
    assert not high.ok and "ceiling" in high.output
    chart = _run(RobotPlotTool(), {"operation": "rrt", "args": {"bounds": [0, 0, 10, 10], "start": [1, 1],
                                                                "goal": [9, 9], "obstacles": [{"x": 5, "y": 5,
                                                                                               "r": 2}]}}, context)
    assert chart.ok and Path(chart.files[0]).suffix == ".png" and Path(chart.files[0]).exists()
    step = _run(RobotPlotTool(), {"operation": "pid_step", "args": {"plant": {"type": "first_order", "K": 1,
                                                                              "tau": "1 s"}, "Kp": 2, "Ki": 1}},
                context)
    assert step.ok and len(step.files) == 2
    assert math.isclose(len(list((context.workspace / "outputs").glob("*.png"))), 3)
