"""
This desktop's platform backend and its capability matrix (DESK-15), and the refusals the desktop session enforces
from it (modes.py asks here; session.open_session, the mode picker and the tools refuse what the matrix does not
confirm). Imported on use only.

  backend_for(host)   the platform: Windows, macOS, or on Linux GNOME / KDE / wlroots / another Wayland compositor,
                      X11, or no graphical session (the Windows and macOS adapters are imported only there)
  current(env)        the matrix of this desktop (the real host; HOST when a fake desktop is installed), kept
                      TTL_S seconds per desktop so the chip and every session do not probe again
  refusal(mode, env)  why the platform does not offer background / direct ("" = it does)
"""

from __future__ import annotations

import threading
import time
from typing import Mapping

from engine.core.platform.os_support import MACOS, WINDOWS
from engine.tools.desktop.platforms.matrix import MODE_NEEDS, Matrix, PlatformBackend

HOST = None             # None: this computer (host.RealHost); a fakes.FakeHost is its own desktop (the env is ignored)
TTL_S = 30.0
ENV_KEYS = ("DISPLAY", "WAYLAND_DISPLAY", "XDG_SESSION_TYPE", "XDG_CURRENT_DESKTOP", "DESKTOP_SESSION", "SWAYSOCK",
            "HYPRLAND_INSTANCE_SIGNATURE", "XDG_RUNTIME_DIR", "YDOTOOL_SOCKET")
_CACHE: dict[tuple, tuple[float, Matrix]] = {}
_LOCK = threading.Lock()


def backend_for(host) -> PlatformBackend:
    if host.system == WINDOWS:
        from engine.tools.desktop.platforms.windows import WindowsDesktop

        return WindowsDesktop(host)
    if host.system == MACOS:
        from engine.tools.desktop.platforms.macos import MacDesktop

        return MacDesktop(host)
    from engine.tools.desktop.platforms import linux, wayland

    env = host.env
    if env.get("WAYLAND_DISPLAY") or env.get("XDG_SESSION_TYPE") == "wayland":
        desktop = f"{env.get('XDG_CURRENT_DESKTOP', '')}:{env.get('DESKTOP_SESSION', '')}".lower()
        if "gnome" in desktop:
            return wayland.GnomeWayland(host)
        if "kde" in desktop or "plasma" in desktop:
            return wayland.KdeWayland(host)
        if wayland.wlroots_name(env):
            return wayland.WlrootsWayland(host)
        return wayland.OtherWayland(host)
    if env.get("DISPLAY"):
        return linux.LinuxX11(host)
    return linux.NoDesktop(host)


def _host(env: Mapping[str, str] | None):
    if HOST is not None:
        return HOST
    from engine.tools.desktop.platforms.host import RealHost

    return RealHost(env)


def current(env: Mapping[str, str] | None = None, *, fresh: bool = False) -> Matrix:
    """This desktop's matrix: measured at most once every TTL_S seconds per desktop (fresh: now)."""
    host = _host(env)
    key = (id(host),) if HOST is not None else tuple(host.env.get(name, "") for name in ENV_KEYS)
    now = time.monotonic()
    with _LOCK:
        cached = _CACHE.get(key)
        if cached is not None and not fresh and now - cached[0] < TTL_S:
            return cached[1]
    matrix = backend_for(host).matrix()
    with _LOCK:
        _CACHE[key] = (now, matrix)
    return matrix


def refusal(mode: str, env: Mapping[str, str] | None = None) -> str:
    """Why this desktop's platform does not offer the mode ("" = it does; guide and simulation always are)."""
    if mode not in MODE_NEEDS:
        return ""
    return current(env).refusal(mode)


def install(host) -> None:
    """A fake desktop (fakes.FakeHost) for every later question, or None for this computer again."""
    global HOST
    HOST = host
    forget()


def forget() -> None:
    with _LOCK:
        _CACHE.clear()
