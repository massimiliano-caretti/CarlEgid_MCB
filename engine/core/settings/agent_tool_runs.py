"""
Settings of how the tool calls of one model answer run (engine/agents/loop/parallel_calls.py): how many at a time and
whether file edits may run together; which calls of a resumed turn count as repeats of done ones. A base class of
AgentSettings (agent.py), read as `settings.agent.<name>`.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class ToolRunSettings:
    # parallel_tools: the calls of one answer that may run together do so, at most this many at a time; <= 1 = one
    # after the other. Read-only calls without a permission dialog always may; with parallel_writes also the file
    # edits of DIFFERENT files without a dialog (same file, unknown target, commands, dialogs: one at a time, in the
    # model's order). Results, events and transcript always keep the model's order. false = only an answer made
    # entirely of such read-only calls runs together (the behaviour before 2026-11-06)
    parallel_tools: int = 4
    parallel_writes: bool = True
    # The old name of parallel_tools (before 2026-11-06), still read: when set it is the limit
    parallel_read_only_tools: int | None = None
    # resume_equivalent_actions: a turn resumed after a crash or a shutdown also recognises a side effect done before
    # the interruption when the model spells it differently ("./app.py" for "app.py", git_push without the branch it
    # pushed): the call asks with the "already done" warning instead of running again (engine/agents/runs/task_store
    # action_key; tests/integration/robustness/test_resume_side_effects.py). False = exact repeats only, as before
    resume_equivalent_actions: bool = True

    def parallel_limit(self) -> int:
        """The concurrency limit: the old setting's value when one is set, else parallel_tools."""
        value = self.parallel_tools if self.parallel_read_only_tools is None else self.parallel_read_only_tools
        try:
            return int(value or 0)
        except (TypeError, ValueError):
            return 0


@dataclass
class DesktopAppSettings:
    # desktop_app_capture (A63-17): take_screenshot(action="capture", app=...) attaches ONE window the user names, alone
    # (its picture where a program captures that window by itself, never a region or the whole screen) with the text
    # its program exposes through AT-SPI, fenced as another program's untrusted data (engine/tools/desktop/
    # app_capture.py). Linux only; macOS / Windows say "not verified on this system". False = refused, as before
    desktop_app_capture: bool = False
    # desktop_background_input: the refs of a captured window act in the background through the element's own
    # AT-SPI action or text (background_input.py); a click or a typing that would need the pointer or the focus is
    # refused. The existing approvals apply. Needs desktop_app_capture. False = the refs are for reading only
    desktop_background_input: bool = False


@dataclass
class DesktopAgentSettings:
    """The real-time desktop agent (DESK; engine/tools/desktop/session.py, gate.py), the section `desktop_agent`.
    Kept in this module so its switch adds no module to the start-up: off, nothing of the agent is imported, started,
    listening or captured, and the chat's top bar shows no Desktop chip."""

    enabled: bool = False                    # the desktop agent: the chat's Desktop chip, a desktop session per chat (only the local owner); false = none of it exists
    session_minutes: int = 30                # a desktop session ends by itself after this long (the owner may choose less)
    claim_wait_s: float = 0.0                # a second request for the same desktop waits this long for the first to end, then is refused (0 = refused at once)
    confirm_seconds: float = 60.0            # DESK-CONFIRM: a desktop confirmation card expires unanswered after this long (silence cancels)
    watchdog_s: float = 10.0                 # DESK-03: a session whose engine heartbeat stops this long gets the priority stop (0 = no watchdog)
    double_escape: bool = True               # DESK-03: Escape twice within a second stops a session (X11 / XWayland; only Escape is compared)
    # DESK-GATE on TODAY's tools (mouse_click, keyboard_type, keyboard_key): every path through the desktop gate and its
    # trusted confirmation (engine/tools/desktop/gated.py). Off: the tools exactly as before. On: a pixel click on an
    # element that cannot be identified, Enter, a newline typed into a field that may submit, close / grant / send /
    # delete targets ask the owner's explicit confirmation every time; CarlEgid's own windows are refused
    gate_existing_tools: bool = False
    # DESK-04's direct control (the real pointer and keyboard in a desktop session): its own opt-in, and only where the
    # owner's own input can be told from the agent's (X11 with XInput2; never on a native Wayland desktop, DESK-D2).
    # Off: sessions run in guide, simulation or background only
    direct_control: bool = False
