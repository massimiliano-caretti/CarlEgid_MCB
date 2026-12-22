"""
What a platform backend may look at on this computer (DESK-15): the real host. Read only: presence checks of
programs, modules and files, the X server's extension list, where the accessibility reader runs, the portal files
of the desktop. Nothing is started for long, installed or downloaded, no portal is called (so no consent dialog ever
appears), no permission is asked (macOS: the "preflight" calls only read the current grant).

fakes.FakeHost answers the same questions for a fake desktop of each platform (the tests, the CLI's --fakes).
"""

from __future__ import annotations

import ctypes
import ctypes.util
import importlib.util
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Mapping

from engine.core.platform.os_support import MACOS, WINDOWS, current_os
from engine.tools.desktop.platforms.matrix import NotConfirmed

PORTALS_DIR = Path("/usr/share/xdg-desktop-portal/portals")
PORTAL_SERVICE = Path("/usr/share/dbus-1/services/org.freedesktop.portal.Desktop.service")
RUN_TIMEOUT_S = 5.0
X_EXTENSIONS = ("XInputExtension", "XTEST", "MIT-SHM", "DAMAGE", "SHAPE")
LIVE_OS = "not verified until DESK-LIVE-OS: CarlEgid never acts through it before"


def _x11_extensions(display: str) -> frozenset[str] | None:
    """The X server's extensions among X_EXTENSIONS, None when it cannot be reached (one short connection)."""
    if not display:
        return None
    try:
        from engine.tools.desktop import x11

        lib = x11._x11()
    except Exception:                                  # no libX11
        return None
    connection = lib.XOpenDisplay(display.encode())
    if not connection:
        return None
    try:
        found = set()
        for name in X_EXTENSIONS:
            opcode, event, error = ctypes.c_int(), ctypes.c_int(), ctypes.c_int()
            if lib.XQueryExtension(connection, name.encode(), ctypes.byref(opcode), ctypes.byref(event),
                                   ctypes.byref(error)):
                found.add(name)
        return frozenset(found)
    finally:
        lib.XCloseDisplay(connection)


class RealHost:
    simulated = False

    def __init__(self, env: Mapping[str, str] | None = None, system: str | None = None):
        self.env = dict(os.environ if env is None else env)
        self.system = system or current_os()
        self._cache: dict = {}

    def _once(self, key, compute):
        if key not in self._cache:
            self._cache[key] = compute()
        return self._cache[key]

    # ---- presence
    def which(self, name: str) -> bool:
        return shutil.which(name) is not None

    def module(self, name: str) -> bool:
        try:
            return importlib.util.find_spec(name) is not None
        except (ImportError, ValueError):
            return False

    def exists(self, path: str) -> bool:
        return bool(path) and Path(path).exists()

    # ---- Linux
    def x11_extensions(self) -> frozenset[str] | None:
        return self._once("x11", lambda: _x11_extensions(self.env.get("DISPLAY", "")))

    def atspi(self) -> str:
        """Where the AT-SPI reader runs ("" = none): the engine's Python or this computer's (probed once)."""
        def where() -> str:
            from engine.tools.desktop.target_reading import ReaderClient

            return ReaderClient().where()
        return self._once("atspi", where)

    def deskd(self) -> bool:
        from engine.tools.desktop.deskd_client import binary_path

        return self._once("deskd", lambda: binary_path() is not None)

    def portal_interfaces(self, portals: tuple[str, ...]) -> frozenset[str]:
        """The interfaces (ScreenCast, RemoteDesktop, Screenshot...) the named portal backends declare, read from
        their .portal files; empty without the portal service. No D-Bus call: nothing is asked of anyone."""
        def read() -> frozenset[str]:
            if not PORTAL_SERVICE.exists():
                return frozenset()
            found: set[str] = set()
            for name in portals:
                try:
                    text = (PORTALS_DIR / f"{name}.portal").read_text(encoding="utf-8")
                except OSError:
                    continue
                for line in text.splitlines():
                    if line.startswith("Interfaces="):
                        found |= {item.rsplit(".", 1)[-1] for item in line.split("=", 1)[1].split(";") if item}
            return frozenset(found)
        return self._once(("portal", portals), read)

    def ydotoold(self) -> bool:
        runtime = self.env.get("XDG_RUNTIME_DIR", "")
        return any(self.exists(path) for path in (self.env.get("YDOTOOL_SOCKET", ""),
                                                  f"{runtime}/.ydotool_socket" if runtime else "",
                                                  "/tmp/.ydotool_socket"))

    def run(self, argv: list[str]) -> tuple[int, str]:
        try:
            done = subprocess.run(argv, capture_output=True, text=True, timeout=RUN_TIMEOUT_S)
        except (OSError, subprocess.SubprocessError) as exc:
            return 127, str(exc)
        return done.returncode, done.stdout

    def atspi_windows(self) -> list[dict]:
        from engine.tools.desktop.target_reading import ReaderClient

        answer = ReaderClient().call({"op": "windows"})
        return list(answer.get("windows") or []) if isinstance(answer, dict) else []

    def x11_windows(self) -> list[dict]:
        from engine.tools.desktop import x11_screen

        return [{"id": item.window, "app": item.app, "title": item.title, "pid": item.pid,
                 "box": [item.x, item.y, item.width, item.height]} for item in x11_screen.top_levels()]

    def x11_focused(self) -> dict | None:
        from engine.tools.desktop import x11

        item = x11.focused_window()
        return None if item is None else {"id": item.window, "app": item.app, "title": item.title, "pid": item.pid}

    # ---- Windows and macOS: presence and the current grants only
    def windows_build(self) -> int:
        if self.system != WINDOWS:
            return 0
        return int(getattr(sys.getwindowsversion(), "build", 0))   # type: ignore[attr-defined]

    def user32(self) -> bool:
        return self.system == WINDOWS and hasattr(ctypes, "windll")

    def macos_version(self) -> tuple[int, ...]:
        if self.system != MACOS:
            return ()
        try:
            return tuple(int(part) for part in platform.mac_ver()[0].split(".") if part.isdigit())
        except ValueError:
            return ()

    def permission(self, name: str) -> bool | None:
        """macOS: the CURRENT grant of "accessibility" (AXIsProcessTrusted) or "screen_recording"
        (CGPreflightScreenCaptureAccess); neither shows a prompt. None = cannot be read here."""
        if self.system != MACOS:
            return None
        try:
            if name == "accessibility":
                library = ctypes.cdll.LoadLibrary(ctypes.util.find_library("ApplicationServices") or "")
                library.AXIsProcessTrusted.restype = ctypes.c_bool
                return bool(library.AXIsProcessTrusted())
            if name == "screen_recording":
                library = ctypes.cdll.LoadLibrary(ctypes.util.find_library("CoreGraphics") or "")
                library.CGPreflightScreenCaptureAccess.restype = ctypes.c_bool
                return bool(library.CGPreflightScreenCaptureAccess())
        except (OSError, AttributeError):
            return None
        return None

    def native_windows(self) -> list[dict]:
        raise NotConfirmed(f"the window list of {self.system}: {LIVE_OS}")

    def native_focused(self) -> dict | None:
        raise NotConfirmed(f"the focused window of {self.system}: {LIVE_OS}")

    def native_input(self, kind: str, **arguments) -> tuple[int, str]:
        raise NotConfirmed(f"input on {self.system}: {LIVE_OS}")

    def native_capture(self, what: str) -> bytes:
        raise NotConfirmed(f"capture on {self.system}: {LIVE_OS}")
