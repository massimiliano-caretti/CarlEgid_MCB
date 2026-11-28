"""
Post-processors: the same toolpath written in the dialect of the user's controller.

A toolpath is a list of operations: ("comment", text), ("tool", number, name), ("spindle", rpm), ("laser", power),
("rapid", x, y, z), ("feed", x, y, z, f), ("dwell", seconds), ("stop", text). Coordinates are millimetres, absolute.

  grbl       GRBL 1.1 (and FluidNC, grblHAL): no tool changer, so a tool change is M5 + M0 (pause) with a comment
             asking the user to change the tool and re-zero Z; spindle M3 S; laser mode M4 (dynamic power) S
  fluidnc    as grbl (FluidNC accepts M6 only with a configured tool changer: the safe pause is kept)
  linuxcnc   T<n> M6 tool change (tool-length offset G43 left to the user's tool table), M2 at the end
  mach3      Mach3 / Mach4: % wrapped, T<n> M6, M30 at the end
  marlin     Marlin laser (a printer with a laser module): M3 / M5 with S 0-255 power, G0 / G1 moves
Drilling is always written as plain G0 / G1 pecks (portable to every controller, no canned cycle state).
"""

from __future__ import annotations

from engine.domains.engineering.fabrication import FabricationError

POSTS = ("grbl", "fluidnc", "linuxcnc", "mach3", "marlin")
LASER_S_MAX = {"grbl": 1000, "fluidnc": 1000, "linuxcnc": 100, "mach3": 100, "marlin": 255}


def _n(value: float) -> str:
    text = f"{value:.4f}".rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def write(operations: list[tuple], post: str = "grbl", title: str = "CarlEgid toolpath", laser: bool = False,
          safe_z: float = 5.0) -> str:
    if post not in POSTS:
        raise FabricationError(f"post-processor must be one of {', '.join(POSTS)}")
    comment = (lambda text: f"; {text}") if post == "marlin" else (lambda text: f"({text.replace('(', '[').replace(')', ']')})")
    out: list[str] = []
    if post == "mach3":
        out.append("%")
    out.append(comment(title))
    out.append(comment("check the toolpath preview and the zero (X0 Y0 at the origin, Z0 at the TOP of the stock) "
                       "before running"))
    out.append("G21 G90 G94 G17" + (" G40 G49 G80" if post in ("linuxcnc", "mach3") else ""))
    spindle_on = False
    s_max = LASER_S_MAX[post]
    current_feed = None
    for op in operations:
        kind = op[0]
        if kind == "comment":
            out.append(comment(op[1]))
        elif kind == "tool":
            number, name = op[1], op[2]
            if spindle_on:
                out.append("M5")
                spindle_on = False
            if post in ("grbl", "fluidnc"):
                out.append(f"G0 Z{_n(safe_z)}")
                out.append(comment(f"TOOL CHANGE: insert T{number} {name}, re-zero Z on the stock top, then resume"))
                out.append("M0")
            elif post in ("linuxcnc", "mach3"):
                out.append(f"T{number} M6 " + comment(name))
            else:
                out.append(comment(f"tool {name}"))
        elif kind == "spindle":
            rpm = float(op[1])
            if laser:
                raise FabricationError("a laser job sets power, not a spindle speed")
            out.append(f"M3 S{int(round(rpm))}")
            out.append("G4 P2" if post in ("grbl", "fluidnc", "linuxcnc", "mach3") else "G4 P2000")
            spindle_on = True
        elif kind == "laser":
            fraction = max(0.0, min(1.0, float(op[1])))
            power = int(round(fraction * s_max))
            if post == "marlin":
                out.append(f"M3 S{power}")
            else:
                out.append(f"M4 S{power}")
            spindle_on = True
        elif kind == "laser_off":
            out.append("M5")
            spindle_on = False
        elif kind == "rapid":
            x, y, z = op[1:4]
            parts = ["G0"] + [f"{axis}{_n(v)}" for axis, v in zip("XYZ", (x, y, z)) if v is not None]
            out.append(" ".join(parts))
        elif kind == "feed":
            x, y, z, f = op[1:5]
            parts = ["G1"] + [f"{axis}{_n(v)}" for axis, v in zip("XYZ", (x, y, z)) if v is not None]
            if f != current_feed:
                parts.append(f"F{_n(f)}")
                current_feed = f
            out.append(" ".join(parts))
        elif kind == "dwell":
            seconds = float(op[1])
            out.append(f"G4 P{_n(seconds * 1000)}" if post == "marlin" else f"G4 P{_n(seconds)}")
        elif kind == "stop":
            out.append(comment(op[1]))
            out.append("M0")
        else:
            raise FabricationError(f"unknown toolpath operation {kind}")
    if spindle_on:
        out.append("M5")
    if not laser:
        out.append(f"G0 Z{_n(safe_z)}")
    if post in ("linuxcnc",):
        out.append("M2")
    elif post == "mach3":
        out.append("M30")
        out.append("%")
    elif post in ("grbl", "fluidnc"):
        out.append("M30")
    return "\n".join(out) + "\n"
