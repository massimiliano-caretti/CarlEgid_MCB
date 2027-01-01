"""
The ros2 command line seen from safety: which sub-commands only READ the robot graph (topics, nodes, parameters,
interfaces, bag info, doctor) and which can MOVE a robot or change it (publishing, service calls, action goals,
parameter changes, running or launching nodes, playing a bag, switching controllers or lifecycle states).

Default-deny: anything not on the read-only list counts as acting on the robot, so the tool asks the user every time
(engine/domains/engineering/robotics/tools.py RobotRosTool). A velocity command published to a topic is also checked against the
speed limits of the settings; a publication always goes out once (`--once` added when no count is given), never as
an endless stream.
"""

from __future__ import annotations

import math

from engine.domains.engineering.robotics import RoboticsError

# (command, sub-command) pairs that never change the robot; "*" = every sub-command
READ_ONLY = {
    "topic": {"list", "info", "echo", "hz", "bw", "type", "find", "delay"},
    "node": {"list", "info"},
    "service": {"list", "type", "find", "info"},
    "action": {"list", "info", "type"},
    "param": {"list", "get", "describe", "dump"},
    "interface": {"*"},
    "pkg": {"list", "prefix", "executables", "xml"},
    "bag": {"info", "list"},
    "doctor": {"*"},
    "wtf": {"*"},
    "lifecycle": {"get", "list", "nodes"},
    "control": {"list_controllers", "list_hardware_interfaces", "list_controller_types", "list_hardware_components",
                "view_controller_chains"},
    "daemon": {"status"},
    "multicast": {"*"},
    "component": {"list", "types"},
}
STREAMING = {("topic", "echo"), ("topic", "hz"), ("topic", "bw"), ("topic", "delay")}
SHELL_METACHARACTERS = set(";|&`$<>\n\r")


def classify(args: list[str]) -> str:
    """'read' or 'act' for a ros2 argument list (without the leading 'ros2')."""
    if not args:
        raise RoboticsError("give the ros2 arguments, e.g. ['topic', 'list']")
    for arg in args:
        if not isinstance(arg, str) or any(c in SHELL_METACHARACTERS for c in arg):
            raise RoboticsError("arguments are passed to ros2 directly: no shell operators")
    command = args[0]
    sub = args[1] if len(args) > 1 else ""
    allowed = READ_ONLY.get(command)
    if allowed is not None and ("*" in allowed or sub in allowed):
        return "read"
    return "act"


def prepare(args: list[str]) -> list[str]:
    """The arguments actually run: one sample for echo, one message for pub (never an endless stream)."""
    out = list(args)
    pair = (out[0], out[1] if len(out) > 1 else "")
    if pair == ("topic", "echo") and "--once" not in out:
        out.append("--once")
    if pair == ("topic", "pub") and not ({"--once", "-1"} & set(out)) and not ({"-t", "--times"} & set(out)):
        out.append("--once")
    return out


def _messages(args: list[str]) -> list[dict]:
    """Every argument of `topic pub` that is a YAML mapping. The message is not looked for by position: the values of
    options such as `-r 10` or `--qos-profile x` would shift it, and a misread message would escape the limits."""
    import yaml

    found = []
    for arg in args[2:]:
        if arg.startswith("-"):
            continue
        try:
            value = yaml.safe_load(arg)
        except yaml.YAMLError:
            continue
        if isinstance(value, dict):
            found.append(value)
    return found


def velocity_check(args: list[str], max_linear: float, max_angular: float) -> str:
    """'' when a published message carries no velocity above the limits, else the reason for refusing it."""
    if len(args) < 3 or args[:2] != ["topic", "pub"]:
        return ""
    if any(arg == "--yaml-file" or arg.startswith("--yaml-file=") for arg in args):
        return "a message read from a file cannot be checked against the speed limits: write the message inline"
    values: dict[str, float] = {}
    for message in _messages(args):
        # TwistStamped {twist: ...}, TwistWithCovariance(Stamped) {twist: {twist: ...}}
        while isinstance(message.get("twist"), dict):
            message = message["twist"]
        for part in ("linear", "angular"):
            block = message.get(part)
            if not isinstance(block, dict):
                continue
            for axis in ("x", "y", "z"):
                try:
                    value = abs(float(block.get(axis, 0) or 0))
                except (TypeError, ValueError):
                    return f"{part}.{axis} is not a number"
                if not math.isfinite(value):
                    return f"{part}.{axis} is not a finite number"
                key = f"{part}.{axis}"
                values[key] = max(values.get(key, 0.0), value)
    linear = max((v for k, v in values.items() if k.startswith("linear")), default=0.0)
    angular = max((v for k, v in values.items() if k.startswith("angular")), default=0.0)
    if linear > max_linear:
        return (f"linear speed {linear:g} m/s above the limit {max_linear:g} m/s (robotics.max_linear_speed): "
                "send a slower command")
    if angular > max_angular:
        return (f"angular speed {angular:g} rad/s above the limit {max_angular:g} rad/s "
                "(robotics.max_angular_speed): send a slower command")
    return ""
