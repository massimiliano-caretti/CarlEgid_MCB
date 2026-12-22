"""
A fake desktop per platform (DESK-15): a FakeHost answers every question a backend may ask (programs, modules, the X
server's extensions, the accessibility reader, the portal files, the Windows build, the macOS version and grants)
and records what an adapter would send, so nothing real is read or touched. Each preset carries the capabilities that
fake desktop really has: the acceptance tests check the reported matrix against them, platform by platform.

A fake host is "simulated": a capability its checks confirm on a verified platform is reported "simulated", never
"real"; Windows, macOS, KDE and wlroots stay "not verified" whatever their fake offers.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from engine.tools.desktop.platforms.matrix import ABSENT, CAPABILITIES, NOT_VERIFIED, OVERLAY, SIMULATED

X11_ALL = frozenset({"XInputExtension", "XTEST", "MIT-SHM", "DAMAGE", "SHAPE"})
WINDOWS = [{"app": "gedit", "title": "Untitled Document 1", "pid": 4242, "active": True},
           {"app": "nautilus", "title": "Home", "pid": 4343, "active": False}]


@dataclass
class FakeHost:
    system: str = "linux"
    env: dict = field(default_factory=dict)
    programs: frozenset = frozenset()
    modules: frozenset = frozenset()
    x11: frozenset | None = None
    reader: str = ""
    helper: bool = False
    portals: dict = field(default_factory=dict)        # portal backend name -> its interfaces
    ydotool_daemon: bool = False
    build: int = 0
    version: tuple = ()
    grants: dict = field(default_factory=dict)
    user32_here: bool = False
    window_list: list = field(default_factory=lambda: [dict(item) for item in WINDOWS])
    outputs: dict = field(default_factory=dict)        # argv[0] -> what the program prints
    sent: list = field(default_factory=list)
    simulated = True

    def which(self, name: str) -> bool:
        return name in self.programs

    def module(self, name: str) -> bool:
        return name in self.modules

    def exists(self, path: str) -> bool:
        return False

    def x11_extensions(self) -> frozenset | None:
        return self.x11

    def atspi(self) -> str:
        return self.reader

    def deskd(self) -> bool:
        return self.helper

    def portal_interfaces(self, portals: tuple[str, ...]) -> frozenset:
        return frozenset().union(*(self.portals.get(name, frozenset()) for name in portals))

    def ydotoold(self) -> bool:
        return self.ydotool_daemon

    def run(self, argv: list[str]) -> tuple[int, str]:
        self.sent.append(("run", {"argv": list(argv)}))
        return (0, self.outputs[argv[0]]) if argv and argv[0] in self.outputs else (127, "")

    def atspi_windows(self) -> list[dict]:
        return [dict(item) for item in self.window_list]

    def x11_windows(self) -> list[dict]:
        return [dict(item) for item in self.window_list]

    def x11_focused(self) -> dict | None:
        return next((dict(item) for item in self.window_list if item.get("active")), None)

    def windows_build(self) -> int:
        return self.build

    def user32(self) -> bool:
        return self.user32_here

    def macos_version(self) -> tuple:
        return self.version

    def permission(self, name: str) -> bool | None:
        return self.grants.get(name)

    def native_windows(self) -> list[dict]:
        return [dict(item) for item in self.window_list]

    def native_focused(self) -> dict | None:
        return self.x11_focused()

    def native_input(self, kind: str, **arguments) -> tuple[int, str]:
        self.sent.append((kind, arguments))
        return 0, ""

    def native_capture(self, what: str) -> bytes:
        self.sent.append(("capture", {"what": what}))
        return b"\x89PNG fake"

    def record(self, name: str, **arguments):
        self.sent.append((name, arguments))
        return b"\x89PNG fake" if name == "capture_screen" else (0, "")


@dataclass(frozen=True)
class FakePlatform:
    name: str
    make: Callable[[], FakeHost]
    capabilities: dict                                 # what this fake desktop has: the matrix it must report


def _states(default: str, **overrides: str) -> dict:
    """Every capability in `default` but the named ones (a11y__tree = a11y.tree); the overlay is absent everywhere:
    CarlEgid has none yet (DESK-05)."""
    states = {capability: default for capability in CAPABILITIES}
    states.update({key.replace("__", "."): value for key, value in overrides.items()})
    states[OVERLAY] = ABSENT
    return states


def _linux_x11() -> FakeHost:
    return FakeHost(env={"DISPLAY": ":fake", "XDG_SESSION_TYPE": "x11", "XDG_CURRENT_DESKTOP": "XFCE"},
                    programs=frozenset({"xdotool"}), modules=frozenset({"mss"}), x11=X11_ALL,
                    reader="the fake reader", helper=True)


def _gnome() -> FakeHost:
    return FakeHost(env={"WAYLAND_DISPLAY": "wayland-0", "XDG_SESSION_TYPE": "wayland", "DISPLAY": ":0",
                         "XDG_CURRENT_DESKTOP": "ubuntu:GNOME"},
                    programs=frozenset({"xdotool", "gst-inspect-1.0"}), modules=frozenset({"dbus_fast", "mss"}),
                    reader="the fake reader",
                    portals={"gnome": frozenset({"ScreenCast", "RemoteDesktop", "Screenshot"})})


def _kde() -> FakeHost:
    return FakeHost(env={"WAYLAND_DISPLAY": "wayland-0", "XDG_SESSION_TYPE": "wayland", "XDG_CURRENT_DESKTOP": "KDE"},
                    programs=frozenset({"kwin_wayland", "ydotool"}), ydotool_daemon=True, reader="the fake reader",
                    portals={"kde": frozenset({"ScreenCast", "RemoteDesktop"})})


def _sway() -> FakeHost:
    return FakeHost(env={"WAYLAND_DISPLAY": "wayland-1", "XDG_SESSION_TYPE": "wayland", "XDG_CURRENT_DESKTOP": "sway",
                         "SWAYSOCK": "/run/user/1000/sway-ipc.sock"},
                    programs=frozenset({"grim", "swaymsg", "ydotool"}), ydotool_daemon=True,
                    outputs={"swaymsg": '{"type": "root", "nodes": [{"type": "output", "nodes": [{"type": "con", '
                                        '"pid": 7, "app_id": "foot", "name": "~", "focused": true}]}]}'})


def _windows() -> FakeHost:
    return FakeHost(system="windows", env={}, build=22631, user32_here=True,
                    modules=frozenset({"winrt", "comtypes", "pyautogui", "mss"}))


def _macos() -> FakeHost:
    return FakeHost(system="macos", env={}, version=(14, 5),
                    modules=frozenset({"ScreenCaptureKit", "ApplicationServices", "Quartz", "AppKit", "pyautogui"}),
                    grants={"accessibility": True, "screen_recording": False})


def _no_desktop() -> FakeHost:
    return FakeHost(env={})


PLATFORMS = {
    "linux-x11": FakePlatform("linux-x11", _linux_x11, _states(SIMULATED)),
    "gnome-wayland": FakePlatform("gnome-wayland", _gnome, _states(
        NOT_VERIFIED, a11y__tree=SIMULATED, input__accessible=SIMULATED, windows__list=SIMULATED,
        windows__focus=SIMULATED)),
    "kde-wayland": FakePlatform("kde-wayland", _kde, _states(NOT_VERIFIED)),
    "wlroots-wayland": FakePlatform("wlroots-wayland", _sway, _states(NOT_VERIFIED, a11y__tree=ABSENT,
                                                                       input__accessible=ABSENT)),
    "windows": FakePlatform("windows", _windows, _states(NOT_VERIFIED)),
    "macos": FakePlatform("macos", _macos, _states(NOT_VERIFIED, capture__screen=ABSENT, capture__window=ABSENT)),
    "linux-none": FakePlatform("linux-none", _no_desktop, _states(ABSENT)),
}
