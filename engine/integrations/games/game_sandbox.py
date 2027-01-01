"""
The command line of one game run: Godot on the scratch copy, in bubblewrap when it works.

In the sandbox (bubblewrap, as the other helpers of engine/: answer_checks, the headless browser):
  - the system read-only; HOME, /tmp and /run hidden (empty: no host socket, bus, keyring, X or Wayland display);
  - writable ONLY the project copy (Godot's user:// data and caches go inside it: HOME points there);
  - readable the Godot install (it lives in HOME, hidden otherwise);
  - every namespace unshared: no network at all (the bridge talks over stdin / stdout), its own PIDs, killed with
    CarlEgid (--die-with-parent), a minimal /dev (no GPU device: frames use software OpenGL);
  - an empty environment but the few variables the run needs (no secret, no DISPLAY of the owner's desktop).
Resource limits on top (prlimit, where present): CPU seconds, file size, open files.
Frames: a private Xvfb display started INSIDE the sandbox (its own /tmp/.X11-unix), Mesa's software renderer forced.

Without bubblewrap a run is refused unless games.allow_unsandboxed: then the limits only, the loopback TCP bridge
with the run's token, the same empty environment.

    bubblewrap_usable() -> bool
    game_command(godot, copy, ...) -> argv
    game_environment(copy, token, seed, limits, ...) -> env
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from engine.integrations.games.protocol import Limits

SCREEN = "320x240"
MESA_VENDOR = Path("/usr/share/glvnd/egl_vendor.d/50_mesa.json")
FILE_LIMIT_BYTES = 512 * 1024 * 1024
BASE_PATH = "/usr/local/bin:/usr/bin:/bin"


def bubblewrap_usable() -> bool:
    """bubblewrap is installed and can create namespaces here (the sandbox's own probe, cached)."""
    from engine.sandbox.core import bwrap_works

    return bool(shutil.which("bwrap")) and bwrap_works()


def godot_arguments(copy: Path, fps: int, frames: bool) -> list[str]:
    """Godot's options: the copy, lockstep time (--fixed-fps: no real-time sync), no audio device; headless unless
    frames are wanted (then X11 + OpenGL on the private display, a small window)."""
    display = ["--display-driver", "x11", "--rendering-driver", "opengl3", "--resolution", SCREEN] if frames \
        else ["--headless"]
    return [*display, "--audio-driver", "Dummy", "--path", str(copy), "--fixed-fps", str(fps), "--disable-vsync"]


def limits_prefix(cpu_seconds: int) -> list[str]:
    prlimit = shutil.which("prlimit")
    if not prlimit:
        return []
    return [prlimit, f"--cpu={max(10, int(cpu_seconds))}", f"--fsize={FILE_LIMIT_BYTES}", "--nofile=1024"]


def xvfb_prefix() -> list[str]:
    """A private virtual display for the run (never the owner's desktop): xvfb-run picks a free display number."""
    xvfb_run = shutil.which("xvfb-run")
    if not xvfb_run:
        raise RuntimeError("frames need Xvfb (xvfb-run): not installed")
    return [xvfb_run, "-a", "-s", f"-screen 0 {SCREEN}x24 -nolisten tcp"]


def bwrap_prefix(godot: str, copy: Path, frames: bool) -> list[str]:
    home = os.path.realpath(os.path.expanduser("~"))
    install = os.path.dirname(os.path.realpath(godot))
    copy_path = os.path.realpath(copy)
    prefix = [shutil.which("bwrap") or "bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc",
              "--tmpfs", "/tmp", "--tmpfs", "/run"]
    if frames:
        prefix += ["--perms", "1777", "--dir", "/tmp/.X11-unix"]       # Xvfb, not root, cannot create it itself
    if home not in ("/", "/tmp"):
        prefix += ["--tmpfs", home]
    prefix += ["--ro-bind", install, install, "--bind", copy_path, copy_path,
               "--unshare-all", "--die-with-parent", "--new-session", "--chdir", copy_path]
    return prefix


def game_command(godot: str, copy: Path, *, fps: int, frames: bool, sandboxed: bool, cpu_seconds: int,
                 extra: list[str] | None = None) -> list[str]:
    """The argv of one run (extra: more Godot options, e.g. --import for the first import pass)."""
    program = os.path.realpath(godot)
    command = [*limits_prefix(cpu_seconds), *(xvfb_prefix() if frames else []), program,
               *godot_arguments(copy, fps, frames), *(extra or [])]
    return [*bwrap_prefix(godot, copy, frames), *command] if sandboxed else command


def game_environment(copy: Path, *, token: str, seed: int, limits: Limits, frames: bool, transport: str) -> dict:
    """The run's whole environment (nothing inherited: no secret, no session bus, no desktop display)."""
    home = Path(copy) / ".carlegid_home"
    home.mkdir(exist_ok=True)
    env = {"PATH": BASE_PATH, "HOME": str(home), "XDG_DATA_HOME": str(home / "data"),
           "XDG_CONFIG_HOME": str(home / "config"), "XDG_CACHE_HOME": str(home / "cache"), "LANG": "C.UTF-8",
           "CARLEGID_BRIDGE_TOKEN": token, "CARLEGID_BRIDGE_SEED": str(int(seed)),
           "CARLEGID_BRIDGE_LIMITS": limits.as_json(), "CARLEGID_BRIDGE_TRANSPORT": transport,
           "CARLEGID_BRIDGE_FRAMES": "1" if frames else "0"}
    if frames:                       # software OpenGL only: the GPU is never used
        env.update({"LIBGL_ALWAYS_SOFTWARE": "1", "__GLX_VENDOR_LIBRARY_NAME": "mesa"})
        if MESA_VENDOR.is_file():
            env["__EGL_VENDOR_LIBRARY_FILENAMES"] = str(MESA_VENDOR)
    return env
