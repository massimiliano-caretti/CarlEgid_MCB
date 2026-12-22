"""
How the desktop tools (engine/tools/desktop/control.py: mouse_click, keyboard_type, keyboard_key) drive the mouse and
the keyboard on each operating system, chosen at run time:

  xdotool    Linux, X11 (and XWayland windows): the reference, unchanged — always used on Linux unless the session
             is Wayland, xdotool is missing and ydotool is installed;
  ydotool    Linux, Wayland (needs its ydotoold daemon running; keys are sent as Linux input key codes);
  pyautogui  Windows and macOS, when the library is installed in CarlEgid's environment (optional, never installed by
             CarlEgid). macOS also needs the Accessibility permission for the program that runs CarlEgid (System
             Settings > Privacy & Security > Accessibility) and Screen Recording for take_screenshot.

The key combinations keep the xdotool syntax the tool description documents ("ctrl+s", "alt+Tab", "Return",
"super"); they are translated for the other backends. Screenshots use mss on every system (desktop_tools.py).
"""

from __future__ import annotations

import asyncio
import os
import shutil
import sys

from engine.core.platform.os_support import LINUX, MACOS, current_os
from engine.core.platform import spawn

XDOTOOL, YDOTOOL, PYAUTOGUI, NONE = "xdotool", "ydotool", "pyautogui", ""
TYPE_DELAY_MS = 20
PYAUTOGUI_TIMEOUT_S = 15.0

INSTALL_HINTS = {
    "linux": "sudo apt install xdotool (X11) or sudo apt install ydotool (Wayland; start ydotoold)",
    "windows": "pip install pyautogui (in CarlEgid's Python environment)",
    "macos": "pip install pyautogui (in CarlEgid's Python environment), then allow CarlEgid's terminal in System "
             "Settings > Privacy & Security > Accessibility",
}

# xdotool key names -> pyautogui key names (lower-case lookup); others pass through lower-cased
PYAUTOGUI_KEYS = {"return": "enter", "kp_enter": "enter", "escape": "esc", "super": "win", "super_l": "win",
                  "super_r": "win", "control": "ctrl", "control_l": "ctrl", "control_r": "ctrlright", "alt_l": "alt",
                  "alt_r": "altright", "shift_l": "shift", "shift_r": "shiftright", "prior": "pageup", "next": "pagedown",
                  "page_up": "pageup", "page_down": "pagedown", "backspace": "backspace", "delete": "delete",
                  "tab": "tab", "space": "space", "home": "home", "end": "end", "insert": "insert", "left": "left",
                  "right": "right", "up": "up", "down": "down", "print": "printscreen", "menu": "apps"}
# Linux input key codes (linux/input-event-codes.h) for ydotool
YDOTOOL_KEYS = {"esc": 1, "escape": 1, "backspace": 14, "tab": 15, "return": 28, "enter": 28, "kp_enter": 96,
                "ctrl": 29, "control": 29, "control_l": 29, "control_r": 97, "shift": 42, "shift_l": 42, "shift_r": 54,
                "alt": 56, "alt_l": 56, "alt_r": 100, "space": 57, "super": 125, "super_l": 125, "super_r": 126,
                "meta": 125, "win": 125, "home": 102, "up": 103, "prior": 104, "page_up": 104, "left": 105,
                "right": 106, "end": 107, "down": 108, "next": 109, "page_down": 109, "insert": 110, "delete": 111,
                "menu": 139, "print": 99, "minus": 12, "equal": 13, "comma": 51, "period": 52, "slash": 53,
                "semicolon": 39, "apostrophe": 40, "grave": 41, "backslash": 43, "bracketleft": 26,
                "bracketright": 27, "caps_lock": 58}
for _index, _letters in enumerate(("qwertyuiop", "asdfghjkl", "zxcvbnm")):
    for _offset, _letter in enumerate(_letters):
        YDOTOOL_KEYS[_letter] = (16, 30, 44)[_index] + _offset
for _digit in range(10):
    YDOTOOL_KEYS[str(_digit)] = 11 if _digit == 0 else 1 + _digit
for _number in range(1, 13):
    YDOTOOL_KEYS[f"f{_number}"] = 58 + _number if _number <= 10 else 76 + _number     # F11 = 87, F12 = 88
YDOTOOL_BUTTONS = {"1": "0xC0", "3": "0xC1", "2": "0xC2"}                                # press + release


def _pyautogui_available() -> bool:
    try:
        import importlib.util

        return importlib.util.find_spec("pyautogui") is not None
    except (ImportError, ValueError):
        return False


def desktop_backend() -> str:
    """The backend for this machine now ("" when none is available)."""
    system = current_os()
    if system == LINUX:
        wayland = bool(os.environ.get("WAYLAND_DISPLAY")) or os.environ.get("XDG_SESSION_TYPE") == "wayland"
        if wayland and not shutil.which("xdotool") and shutil.which("ydotool"):
            return YDOTOOL
        return XDOTOOL                  # as before (a missing xdotool gives its usual "not found" error)
    return PYAUTOGUI if _pyautogui_available() else NONE


def missing_text() -> str:
    system = current_os()
    text = f"No mouse / keyboard control is available on this computer: install it with {INSTALL_HINTS[system]}"
    if system == MACOS:
        text += ". macOS also asks for the Screen Recording permission for screenshots."
    return text


def ydotool_key_codes(keys: str) -> list[str] | None:
    """'ctrl+s' -> ['29:1', '31:1', '31:0', '29:0'] (press in order, release in reverse); None on an unknown key."""
    codes = []
    for name in [part.strip().lower() for part in keys.split("+") if part.strip()]:
        code = YDOTOOL_KEYS.get(name)
        if code is None:
            return None
        codes.append(code)
    if not codes:
        return None
    return [f"{code}:1" for code in codes] + [f"{code}:0" for code in reversed(codes)]


def pyautogui_keys(keys: str) -> list[str]:
    names = []
    for part in [part.strip() for part in keys.split("+") if part.strip()]:
        lowered = part.lower()
        name = PYAUTOGUI_KEYS.get(lowered, lowered)
        if name == "win" and current_os() == MACOS:
            name = "command"
        names.append(name)
    return names


async def _run(*argv: str, timeout_s: float) -> tuple[int, str]:
    from engine.tools.desktop import control as desktop_tools

    if argv[0] == XDOTOOL:
        return await desktop_tools.run_xdotool(*argv[1:], timeout_s=timeout_s)
    try:
        process = await spawn.start(*argv, stdout=asyncio.subprocess.PIPE,
                                    stderr=asyncio.subprocess.STDOUT)
    except FileNotFoundError:
        return 127, missing_text()
    try:
        output, _ = await asyncio.wait_for(process.communicate(), timeout=timeout_s)
    except BaseException as exc:                    # the time limit, or the turn stopped: never left running
        if process.returncode is None:
            process.kill()
            await asyncio.shield(process.wait())
        if isinstance(exc, asyncio.TimeoutError):
            return 124, f"{argv[0]} did not finish within {timeout_s:.0f}s: stopped"
        raise
    return process.returncode, output.decode(errors="replace")


async def _pyautogui(action, timeout_s: float = PYAUTOGUI_TIMEOUT_S) -> tuple[int, str]:
    def call() -> None:
        import pyautogui

        action(pyautogui)
    try:
        await asyncio.wait_for(asyncio.to_thread(call), timeout=timeout_s)
    except asyncio.TimeoutError:
        return 124, f"the desktop action did not finish within {timeout_s:.0f}s"
    except Exception as exc:                        # no display, permission denied (macOS Accessibility), fail-safe
        hint = " (macOS: allow CarlEgid in Privacy & Security > Accessibility)" if current_os() == MACOS else ""
        return 1, f"desktop control failed: {exc}{hint}"
    return 0, ""


def input_refusal() -> str:
    """Why no input may be sent now ("" = it may): a desktop stopped by its priority stop (DESK-03: only release
    events pass, until the owner resumes) or a trusted confirmation pending (DESK-CONFIRM: the agent's input is
    frozen), or the coding agent's side of a visual handoff (sides.py, DESK-16). The modules are looked up only when
    already loaded: with the desktop agent off this costs nothing."""
    package = sys.modules.get("engine.tools.desktop")
    sides = getattr(package, "sides", None)               # DESK-16: the coding agent's side never sends input
    if sides is not None and sides.input_refusal():
        return sides.input_refusal()
    stop = getattr(package, "stop", None)
    if stop is not None:
        refusal = stop.input_refusal()
        if refusal:
            return refusal
    confirm = getattr(package, "confirm", None)
    if confirm is not None and confirm.BROKER.frozen():
        return ("refused: a desktop confirmation is waiting for the owner; no input is sent until it is answered "
                "or expires")
    return ""


async def click(x: int, y: int, button: str, double: bool, timeout_s: float) -> tuple[int, str]:
    """button: "1" left, "2" middle, "3" right (xdotool numbering)."""
    refusal = input_refusal()
    if refusal:
        return 1, refusal
    backend = desktop_backend()
    repeat = "2" if double else "1"
    if backend == XDOTOOL:
        return await _run(XDOTOOL, "mousemove", str(x), str(y), "click", "--repeat", repeat, button,
                          timeout_s=timeout_s)
    if backend == YDOTOOL:
        code, output = await _run(YDOTOOL, "mousemove", "--absolute", "-x", str(x), "-y", str(y), timeout_s=timeout_s)
        if code != 0:
            return code, output
        return await _run(YDOTOOL, "click", "--repeat", repeat, YDOTOOL_BUTTONS.get(button, "0xC0"),
                          timeout_s=timeout_s)
    if backend == PYAUTOGUI:
        name = {"1": "left", "2": "middle", "3": "right"}.get(button, "left")
        return await _pyautogui(lambda gui: gui.click(x=x, y=y, clicks=int(repeat), button=name), timeout_s)
    return 1, missing_text()


def xdotool_segments(text: str) -> list[tuple[str, str]]:
    """The text as xdotool commands: [("type", run) | ("key", keys)]. Two characters `xdotool type` gets wrong (DESK-00
    baseline, tasks E3 E4 E8) go as keys: a newline (xdotool types it as the Linefeed key, which text fields ignore:
    the lines were joined) is the Return key; an upper-case letter that is not on the keyboard (À È Ì Ñ...: xdotool
    binds a spare key to it and the X server's case rules turn it lower-case) is shift + its Unicode key. A text with
    neither stays ONE `xdotool type`, as before."""
    segments: list[tuple[str, str]] = []
    run = []
    text = text.replace("\r\n", "\n").replace("\r", "\n")

    def flush() -> None:
        if run:
            segments.append(("type", "".join(run)))
            run.clear()
    for char in text:
        if char == "\n":
            flush()
            segments.append(("key", "Return"))
        elif not char.isascii() and char.isupper() and char.lower() != char:
            flush()
            segments.append(("key", f"shift+U{ord(char):04X}"))
        else:
            run.append(char)
    flush()
    return segments


async def type_text(text: str, timeout_s: float) -> tuple[int, str]:
    refusal = input_refusal()
    if refusal:
        return 1, refusal
    backend = desktop_backend()
    if backend == XDOTOOL:
        segments = xdotool_segments(text)
        if len(segments) <= 1 and (not segments or segments[0][0] == "type"):
            return await _run(XDOTOOL, "type", "--delay", str(TYPE_DELAY_MS), "--", text, timeout_s=timeout_s)
        deadline = asyncio.get_running_loop().time() + timeout_s
        for kind, value in segments:                # one program at a time: a stop kills the running one
            left = max(1.0, deadline - asyncio.get_running_loop().time())
            if kind == "type":
                code, output = await _run(XDOTOOL, "type", "--delay", str(TYPE_DELAY_MS), "--", value, timeout_s=left)
            else:
                code, output = await _run(XDOTOOL, "key", "--", value, timeout_s=left)
            if code != 0:
                return code, output
            refusal = input_refusal()               # stopped or frozen between two parts: nothing more is sent
            if refusal:
                return 1, refusal
        return 0, ""
    if backend == YDOTOOL:
        return await _run(YDOTOOL, "type", "--key-delay", str(TYPE_DELAY_MS), "--", text, timeout_s=timeout_s)
    if backend == PYAUTOGUI:
        return await _pyautogui(lambda gui: gui.write(text, interval=TYPE_DELAY_MS / 1000), timeout_s)
    return 1, missing_text()


async def press_keys(keys: str, timeout_s: float) -> tuple[int, str]:
    refusal = input_refusal()
    if refusal:
        return 1, refusal
    backend = desktop_backend()
    if backend == XDOTOOL:
        return await _run(XDOTOOL, "key", "--", keys, timeout_s=timeout_s)
    if backend == YDOTOOL:
        codes = ydotool_key_codes(keys)
        if codes is None:
            return 1, f"key combination not supported with ydotool: {keys}"
        return await _run(YDOTOOL, "key", *codes, timeout_s=timeout_s)
    if backend == PYAUTOGUI:
        names = pyautogui_keys(keys)
        return await _pyautogui(lambda gui: gui.hotkey(*names), timeout_s)
    return 1, missing_text()


# --------------------------------------------------------------------------- #
# The desktop helper (carlegid-deskd, deskd_route.py): while a desktop session of the desktop agent is active on this
# display and the helper is built, click / type_text / press_keys go through it; otherwise the functions above run
# unchanged. Nothing is imported unless the desktop agent's session module already is (off: zero cost).
# --------------------------------------------------------------------------- #

def _through_deskd(today):
    async def call(*args, **kwargs):
        if "engine.tools.desktop.session" in sys.modules:
            from engine.tools.desktop import deskd_route

            done = await deskd_route.dispatch(today.__name__, args, kwargs)
            if done is not None:
                return done
        return await today(*args, **kwargs)
    call.__name__, call.__doc__, call.__wrapped__ = today.__name__, today.__doc__, today
    return call


click, type_text, press_keys = _through_deskd(click), _through_deskd(type_text), _through_deskd(press_keys)
