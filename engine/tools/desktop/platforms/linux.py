"""
Linux X11 (DESK-15): the platform the desktop agent was verified on, through today's code (backends.py: xdotool;
carlegid-deskd: XTest, MIT-SHM, DAMAGE; x11.py / x11_screen.py: the windows and the focus; XInput2 for takeover;
the AT-SPI reader). Every capability is checked here, never assumed. And "no graphical session": nothing at all.
"""

from __future__ import annotations

from engine.tools.desktop.platforms.matrix import (ACCESSIBLE, CAPTURE_SCREEN, CAPTURE_WINDOW, KEYBOARD, OVERLAY,
                                                   POINTER, TREE, WINDOW_FOCUS, WINDOW_LIST, PlatformBackend, Probe)

ATSPI_FIX = "sudo apt install gir1.2-atspi-2.0 at-spi2-core python3-gi (the system's Python is enough)"


def atspi_probes(host, *, verified: bool = True, note: str = "") -> dict[str, Probe]:
    """The accessibility tree and the accessible input: the AT-SPI reader (the engine's Python or this computer's)."""
    where = host.atspi()
    suffix = f" ({note})" if note else ""
    return {
        TREE: Probe(lambda: bool(host.atspi()), f"AT-SPI: roles, labels, states and boxes, through {where}{suffix}",
                    "no AT-SPI binding on this computer", ATSPI_FIX, verified),
        ACCESSIBLE: Probe(lambda: bool(host.atspi()),
                          f"AT-SPI: an element's own action and text, through {where}{suffix}",
                          "no AT-SPI binding on this computer", ATSPI_FIX, verified),
    }


class LinuxX11(PlatformBackend):
    id = "linux-x11"
    label = "Linux X11"
    verified_live = True

    def probes(self) -> dict[str, Probe]:
        host = self.host
        extensions = host.x11_extensions() or frozenset()
        reachable = lambda: host.x11_extensions() is not None                          # noqa: E731
        helper = host.deskd()
        grab = "carlegid-deskd (MIT-SHM)" if helper and "MIT-SHM" in extensions else "mss (XGetImage)"
        sender = "carlegid-deskd (XTest)" if helper else "xdotool (XTest)"
        no_x = "the X server cannot be reached (DISPLAY)"

        def can_grab() -> bool:
            return reachable() and (host.module("mss") or helper)

        def can_send() -> bool:
            return reachable() and "XTEST" in (host.x11_extensions() or ()) and (host.which("xdotool") or helper)
        takeover = "; your own input told apart by XInput2" if "XInputExtension" in extensions else ""
        return {
            CAPTURE_SCREEN: Probe(can_grab, f"X11: {grab}", f"{no_x}, or neither mss nor the helper is here",
                                  "pip install mss in CarlEgid's environment, or python scripts/install/build_deskd.py"),
            CAPTURE_WINDOW: Probe(can_grab, f"X11: the window's rectangle through {grab}",
                                  f"{no_x}, or neither mss nor the helper is here", "see capture.screen"),
            KEYBOARD: Probe(can_send, f"X11: {sender}{takeover}", f"{no_x}, no XTEST, or no xdotool / helper",
                            "sudo apt install xdotool"),
            POINTER: Probe(can_send, f"X11: {sender}{takeover}", f"{no_x}, no XTEST, or no xdotool / helper",
                           "sudo apt install xdotool"),
            WINDOW_LIST: Probe(reachable, "X11: the top-level windows, their program, title and box", no_x),
            WINDOW_FOCUS: Probe(reachable, "X11: the active window (_NET_ACTIVE_WINDOW)", no_x),
            OVERLAY: Probe(None, "X11 would allow it (SHAPE); CarlEgid has no overlay yet (DESK-05)", limit=True),
            **atspi_probes(host),
        }

    # today's code, unchanged (reached only when the matrix confirms the capability on a real host)
    def _windows(self) -> list[dict]:
        return self.host.x11_windows()

    def _focused(self) -> dict | None:
        return self.host.x11_focused()

    async def _press_keys(self, keys: str, timeout_s: float) -> tuple[int, str]:
        from engine.tools.desktop import backends

        return await backends.press_keys(keys, timeout_s)

    async def _type_text(self, text: str, timeout_s: float) -> tuple[int, str]:
        from engine.tools.desktop import backends

        return await backends.type_text(text, timeout_s)

    async def _click(self, x: int, y: int, button: str, double: bool, timeout_s: float) -> tuple[int, str]:
        from engine.tools.desktop import backends

        return await backends.click(x, y, button, double, timeout_s)

    def _capture_screen(self) -> bytes:
        import mss
        import mss.tools

        with mss.mss() as grabber:
            shot = grabber.grab(grabber.monitors[0])
            return mss.tools.to_png(shot.rgb, shot.size)


class NoDesktop(PlatformBackend):
    """Linux without a graphical session (no DISPLAY, no WAYLAND_DISPLAY): nothing to see or act on."""

    id = "linux-none"
    label = "no graphical session"
    verified_live = True

    def probes(self) -> dict[str, Probe]:
        why = "no graphical session (neither DISPLAY nor WAYLAND_DISPLAY): start CarlEgid from the desktop"
        return {capability: Probe(None, why, limit=True)
                for capability in (CAPTURE_SCREEN, CAPTURE_WINDOW, KEYBOARD, POINTER, ACCESSIBLE, TREE, WINDOW_LIST,
                                   WINDOW_FOCUS, OVERLAY)}
