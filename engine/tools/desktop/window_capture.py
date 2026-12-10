"""
Capture of the FRONTMOST window (not the whole screen) for take_screenshot(window=true), chosen at run time from the
programs this machine has (never installed by CarlEgid):

  X11       xdotool getactivewindow, then ImageMagick `import -window <id>` or `maim -i <id>`
  sway      swaymsg -t get_tree (the focused node's rectangle), then grim -g "x,y wxh"
  Hyprland  hyprctl activewindow -j, then grim -g
  GNOME     gnome-screenshot -w -f (X11, and the GNOME versions that still allow it under Wayland)

Other Wayland desktops, Windows and macOS: no frontmost-window capture from the engine; the message says what to
install, or to use the web interface's "Capture a window" (the browser's own window picker). Every program runs as an
argv (never a shell) with a timeout. The capture only happens on the owner's explicit action: the take_screenshot
call is permission-gated (agent.permissions.take_screenshot: ask) and the web button is a click.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Awaitable, Callable, Mapping

from engine.core.platform.os_support import LINUX, current_os
from engine.core.platform import spawn

X11_IMPORT, X11_MAIM, SWAY, HYPRLAND, GNOME = "xdotool+import", "xdotool+maim", "sway+grim", "hyprland+grim", "gnome-screenshot"
RUN_TIMEOUT_S = 15.0
INSTALL_HINT = ("X11: install xdotool and ImageMagick (import) or maim; sway / Hyprland: install grim. In the web "
                "interface, Camera and screen > Capture a window lets the browser ask which window to attach.")

Runner = Callable[[list[str]], Awaitable[tuple[int, str]]]


@dataclass
class CaptureOutcome:
    ok: bool
    backend: str = ""
    error: str = ""


# --------------------------------------------------------------------------- #
# Detection
# --------------------------------------------------------------------------- #

def _wayland(env: Mapping[str, str]) -> bool:
    return bool(env.get("WAYLAND_DISPLAY")) or env.get("XDG_SESSION_TYPE") == "wayland"


def detect(env: Mapping[str, str] | None = None, which: Callable[[str], str | None] = shutil.which,
           system: str | None = None) -> list[str]:
    """The window-capture backends usable here, best first ([] = none)."""
    env = os.environ if env is None else env
    if (system or current_os()) != LINUX:
        return []
    found: list[str] = []
    if _wayland(env):
        if env.get("SWAYSOCK") and which("swaymsg") and which("grim"):
            found.append(SWAY)
        if env.get("HYPRLAND_INSTANCE_SIGNATURE") and which("hyprctl") and which("grim"):
            found.append(HYPRLAND)
    elif env.get("DISPLAY") and which("xdotool"):
        if which("import"):
            found.append(X11_IMPORT)
        if which("maim"):
            found.append(X11_MAIM)
    if which("gnome-screenshot") and (env.get("DISPLAY") or "gnome" in env.get("XDG_CURRENT_DESKTOP", "").lower()):
        found.append(GNOME)
    return found


# --------------------------------------------------------------------------- #
# Running the programs
# --------------------------------------------------------------------------- #

async def run_program(argv: list[str]) -> tuple[int, str]:
    """(exit code, stdout + stderr) of one program, stopped after RUN_TIMEOUT_S."""
    from engine.core.platform.processes import terminate_process_group

    try:
        process = await spawn.start(*argv, stdout=asyncio.subprocess.PIPE,
                                    stderr=asyncio.subprocess.STDOUT, start_new_session=True)
    except OSError as exc:
        return 127, f"{argv[0]}: {exc}"
    try:
        output, _ = await asyncio.wait_for(process.communicate(), timeout=RUN_TIMEOUT_S)
    except asyncio.TimeoutError:
        await terminate_process_group(process)
        return 124, f"{argv[0]} did not finish within {RUN_TIMEOUT_S:.0f}s: stopped"
    return int(process.returncode or 0), output.decode(errors="replace")


def _focused_rect(node: dict) -> dict | None:
    """The rectangle of the focused window in a sway tree."""
    if node.get("focused") and node.get("type") in ("con", "floating_con"):
        return node.get("rect")
    for child in [*(node.get("nodes") or []), *(node.get("floating_nodes") or [])]:
        rect = _focused_rect(child)
        if rect:
            return rect
    return None


def _geometry(x, y, width, height) -> str:
    return f"{int(x)},{int(y)} {int(width)}x{int(height)}"


async def _capture_with(backend: str, target: Path, run: Runner) -> str:
    """"" when the window was saved at target, else the reason."""
    if backend in (X11_IMPORT, X11_MAIM):
        code, out = await run(["xdotool", "getactivewindow"])
        window = out.strip().splitlines()[0] if code == 0 and out.strip() else ""
        if not window.isdigit():
            return f"no active window ({out.strip()[:200] or code})"
        argv = ["import", "-window", window, str(target)] if backend == X11_IMPORT else ["maim", "-i", window, str(target)]
    elif backend == SWAY:
        code, out = await run(["swaymsg", "-t", "get_tree"])
        try:
            rect = _focused_rect(json.loads(out)) if code == 0 else None
        except ValueError:
            rect = None
        if not rect:
            return "sway reports no focused window"
        argv = ["grim", "-g", _geometry(rect["x"], rect["y"], rect["width"], rect["height"]), str(target)]
    elif backend == HYPRLAND:
        code, out = await run(["hyprctl", "activewindow", "-j"])
        try:
            active = json.loads(out) if code == 0 else {}
            argv = ["grim", "-g", _geometry(*active["at"], *active["size"]), str(target)]
        except (ValueError, KeyError, TypeError):
            return "Hyprland reports no active window"
    else:
        argv = ["gnome-screenshot", "-w", "-f", str(target)]
    code, out = await run(argv)
    if code != 0 or not target.exists() or target.stat().st_size == 0:
        return f"{argv[0]} failed ({code}): {out.strip()[:300]}"
    return ""


async def capture_active_window(target: Path, *, backends: list[str] | None = None,
                                run: Runner = run_program) -> CaptureOutcome:
    """Saves the frontmost window as a PNG at target with the first backend that works."""
    target.parent.mkdir(parents=True, exist_ok=True)
    errors = []
    for backend in detect() if backends is None else backends:
        problem = await _capture_with(backend, target, run)
        if not problem:
            return CaptureOutcome(True, backend)
        errors.append(f"{backend}: {problem}")
    reason = "; ".join(errors) if errors else "no window-capture program for this desktop"
    return CaptureOutcome(False, error=f"{reason}. {INSTALL_HINT}")
