"""
The four modes of the desktop agent, never an implicit escalation (DESK-04). Imported on use only (a desktop session,
the gate when a session asks it, the doctor), never at start-up.

  guide       explains and points: ZERO input to any program. The only step it runs is "point" (a target shown to
              the owner); every acting step is refused by the gate and never reaches an executor
  simulation  the full plan with its targets and the gate's verdict on each step shown: ZERO input. Steps are
              planned, identified and decided, never executed
  background  only the authorised programs (the session's scope), only through their accessibility actions and text
              (AT-SPI: an element's own action, its text inserted or set): the owner's pointer, keyboard focus and
              front window are never touched. A step that would need the pointer or the keyboard, or a control with no
              accessible action, ends with "not possible in background": it is NEVER switched to direct control
  direct      the real pointer and keyboard, with its own opt-in (desktop_agent.direct_control, off) and only where
              the owner taking the mouse back can be told from the agent's input: X11 with XInput2 today. On a native
              Wayland desktop it is refused (fail-closed, the owner's decision DESK-D2 is pending)

Background and direct are offered only where the platform's capability matrix confirms what they need (DESK-15,
platforms/): background the accessible input and the accessibility tree, direct the keyboard and the pointer. A
platform that cannot confirm them (not verified, absent, a probe that cannot run) offers guide and simulation only.

The mode is part of the session's scope (session.SessionScope.mode, default guide), shown at all times
(session.describe()), and checked by DESK-GATE on every step (gate.decide(..., mode=, via=)). A session never changes
its own mode: a different mode is a new session the owner opens.
"""

from __future__ import annotations

import os
from typing import Mapping

GUIDE, SIMULATION, BACKGROUND, DIRECT = "guide", "simulation", "background", "direct"
MODES = (GUIDE, SIMULATION, BACKGROUND, DIRECT)
VIA_ELEMENT, VIA_INPUT, VIA_NONE = "element", "input", "none"   # an accessibility action / pointer and keys / no input
ANY_APP = "*"         # a scope's programs: any (the chat's sessions; CarlEgid's own and the private ones still refused)
NO_INPUT_KINDS = {"point", "wait", "read"}                      # kinds that send nothing to any program
BACKGROUND_KINDS = {"click", "type"}                            # what an element's own action or text can do
LABELS = {GUIDE: "Guide: explains and points, sends nothing",
          SIMULATION: "Simulation: shows the plan and its targets, sends nothing",
          BACKGROUND: "Background: the authorised app only, through its accessibility; pointer and focus untouched",
          DIRECT: "Direct control: the real pointer and keyboard"}
NOT_IN_GUIDE = "guide mode sends no input to any program: the step is shown, never done"
NOT_IN_SIMULATION = "simulation mode sends no input: the step is planned and decided, never done"
NOT_IN_BACKGROUND = ("not possible in background: {why}. It is not switched to direct control; the owner may open a "
                     "direct-control session or do it himself")


def sends_input(kind: str) -> bool:
    return kind not in NO_INPUT_KINDS


def executes(mode: str) -> bool:
    """Whether steps of this mode ever reach an executor."""
    return mode in (BACKGROUND, DIRECT)


def refusal(mode: str, kind: str, via: str = VIA_INPUT, app: str = "", scope_apps=()) -> str:
    """Why this step may not run in this mode ("" = it may). Never suggests a switch of mode."""
    if mode not in MODES:
        return f"unknown desktop mode {mode!r}: refused"
    if not sends_input(kind):
        return ""
    if mode == GUIDE:
        return NOT_IN_GUIDE
    if mode == SIMULATION:
        return ""                                     # decided and shown; the session never executes it
    if mode == BACKGROUND:
        if via != VIA_ELEMENT:
            return NOT_IN_BACKGROUND.format(why="it needs the pointer or the keyboard")
        if kind not in BACKGROUND_KINDS:
            return NOT_IN_BACKGROUND.format(why=f"a {kind.replace('_', ' ')} has no accessibility action")
        names = {name.lower() for name in scope_apps}
        if not app or (ANY_APP not in names and app.lower() not in names):
            return NOT_IN_BACKGROUND.format(why=f"the program {app or '(unknown)'} is not one the owner authorised")
    return ""


def wayland(env: Mapping[str, str]) -> bool:
    return bool(env.get("WAYLAND_DISPLAY")) or env.get("XDG_SESSION_TYPE") == "wayland"


def takeover_detectable(env: Mapping[str, str] | None = None, xinput2=None) -> tuple[bool, str]:
    """(True, "") where the owner's own mouse and keys can be told from the agent's (X11 with XInput2), else why."""
    env = os.environ if env is None else env
    if wayland(env):
        return False, ("a Wayland desktop does not tell the owner's input from a program's (DESK-D2 pending): "
                       "guide, simulation and background only")
    if not env.get("DISPLAY"):
        return False, "no graphical session"
    if xinput2 is None:
        def xinput2() -> bool:
            from engine.tools.desktop import x11

            return x11.xinput2()
    try:
        return (True, "") if xinput2() else (False, "the X server has no XInput2 extension")
    except Exception as exc:                          # no libX11, a refused connection
        return False, f"X11 cannot be reached: {exc}"


def platform_refusal(mode: str, env: Mapping[str, str] | None = None) -> str:
    """Why this desktop's platform does not offer the mode ("" = it does): background needs the accessible input and
    the accessibility tree confirmed, direct the keyboard and the pointer (DESK-15, platforms/choose.py). A
    capability that is not verified, absent, or cannot be checked leaves guide and simulation only."""
    if mode not in (BACKGROUND, DIRECT):
        return ""
    from engine.tools.desktop.platforms import choose

    return choose.refusal(mode, env)


def direct_refusal(section, env: Mapping[str, str] | None = None, xinput2=None) -> str:
    """Why a direct-control session may not open here ("" = it may): its own opt-in, takeover detection, and the
    platform's confirmed keyboard and pointer."""
    if not getattr(section, "direct_control", False):
        return "direct control is off (desktop_agent.direct_control): guide, simulation and background only"
    ok, why = takeover_detectable(env, xinput2)
    if not ok:
        return f"direct control is not offered here: {why}"
    why = platform_refusal(DIRECT, env)
    return f"direct control is not offered here: {why}" if why else ""


def background_refusal(env: Mapping[str, str] | None = None) -> str:
    """Why a background session may not open here ("" = it may): the platform's confirmed accessibility."""
    why = platform_refusal(BACKGROUND, env)
    return f"background is not offered here: {why}" if why else ""
