"""
Linux Wayland, per compositor (DESK-15): detection and adapters. Wayland gives no program another program's pixels
or input without the compositor's own way in, so:

  GNOME      the accessibility parts (AT-SPI) work as on X11 and were verified on the owner's GNOME session; the
             screen through the ScreenCast portal and the input through the RemoteDesktop portal need the owner's
             consent in GNOME's own dialog (decision DESK-D1, pending): reported "not verified", the dialog is never
             shown by a probe; no click-through layer for other programs (absent)
  KDE        KWin's ScreenShot2 (or the KDE ScreenCast portal), the RemoteDesktop portal or ydotool: not verified
  wlroots    sway, Hyprland, river, Wayfire, labwc: grim for the pixels, ydotool (with ydotoold) for the input,
             swaymsg / hyprctl for the windows: not verified
  other      any other compositor: only what can be named, not verified

Only GNOME's verified parts can be real; everything else stays "not verified" until a live check (DESK-LIVE-OS).
"""

from __future__ import annotations

import json

from engine.tools.desktop.platforms.linux import atspi_probes
from engine.tools.desktop.platforms.matrix import (CAPTURE_SCREEN, CAPTURE_WINDOW, KEYBOARD, OVERLAY, POINTER,
                                                   WINDOW_FOCUS, WINDOW_LIST, PlatformBackend, Probe)

WLROOTS = ("sway", "hyprland", "river", "wayfire", "labwc")
NO_OVERLAY = "CarlEgid has no overlay yet (DESK-05)"
LIVE = "not verified live on this compositor (DESK-LIVE-OS)"
YDOTOOL_FIX = "sudo apt install ydotool, then start ydotoold (it reaches every window: the gate decides every step)"


def _ydotool(host) -> bool:
    return host.which("ydotool") and host.ydotoold()


def _input_probe(host, portals: tuple[str, ...], consent: str) -> Probe:
    """Keyboard or pointer on Wayland: the RemoteDesktop portal, ydotool, or xdotool on XWayland windows; never
    verified here (the portal needs the owner's consent, ydotool was never checked live on a compositor)."""
    paths = []
    if "RemoteDesktop" in host.portal_interfaces(portals):
        paths.append(f"the RemoteDesktop portal is here ({consent})")
    if _ydotool(host):
        paths.append("ydotool with ydotoold (not checked live here)")
    if host.env.get("DISPLAY") and host.which("xdotool"):
        paths.append("xdotool reaches XWayland windows only")
    return Probe(lambda: bool(paths), "; ".join(paths), "no RemoteDesktop portal, no ydotool, no xdotool",
                 YDOTOOL_FIX, verified=False)


class GnomeWayland(PlatformBackend):
    id = "gnome-wayland"
    label = "GNOME on Wayland"
    verified_live = True                              # its AT-SPI parts; the portal parts are verified=False

    def probes(self) -> dict[str, Probe]:
        host = self.host
        consent = "it needs your consent in GNOME's own dialog, never asked until you decide (DESK-D1)"
        xwayland = "; through X11 only XWayland windows show, native ones are black" if host.env.get("DISPLAY") else ""

        def screencast() -> bool:
            return ("ScreenCast" in host.portal_interfaces(("gnome",)) and host.module("dbus_fast")
                    and host.which("gst-inspect-1.0"))
        missing = "no ScreenCast portal here, or dbus_fast / GStreamer is missing"
        fix = "sudo apt install xdg-desktop-portal-gnome gstreamer1.0-pipewire gstreamer1.0-tools"
        atspi_note = "only the programs that expose accessibility"
        return {
            CAPTURE_SCREEN: Probe(screencast, f"the ScreenCast portal (PipeWire) is here; {consent}{xwayland}",
                                  missing, fix, verified=False),
            CAPTURE_WINDOW: Probe(screencast, f"one window through the ScreenCast portal's own choice; {consent}",
                                  missing, fix, verified=False),
            KEYBOARD: _input_probe(host, ("gnome",), "CarlEgid's use of it is not built and needs your consent: "
                                                     "DESK-D1 / DESK-D2"),
            POINTER: _input_probe(host, ("gnome",), "CarlEgid's use of it is not built and needs your consent: "
                                                    "DESK-D1 / DESK-D2"),
            WINDOW_LIST: Probe(lambda: bool(host.atspi()), f"AT-SPI: the programs' windows ({atspi_note})",
                               "no AT-SPI binding on this computer"),
            WINDOW_FOCUS: Probe(lambda: bool(host.atspi()), f"AT-SPI: the active window ({atspi_note})",
                                "no AT-SPI binding on this computer"),
            OVERLAY: Probe(None, "GNOME has no click-through layer for other programs: a GNOME Shell extension, or "
                                 "the ink inside CarlEgid's window, is the owner's decision (DESK-D1)", limit=True),
            **atspi_probes(host),
        }

    def _windows(self) -> list[dict]:
        return [{"app": item.get("app", ""), "title": item.get("title", ""), "pid": item.get("pid"),
                 "active": bool(item.get("active"))} for item in self.host.atspi_windows()]

    def _focused(self) -> dict | None:
        return next((item for item in self._windows() if item["active"]), None)


class KdeWayland(PlatformBackend):
    id = "kde-wayland"
    label = "KDE Plasma on Wayland"
    pending = LIVE

    def probes(self) -> dict[str, Probe]:
        host = self.host

        def screenshot() -> bool:
            return host.which("kwin_wayland") or "ScreenCast" in host.portal_interfaces(("kde",))
        detail = "KWin's ScreenShot2 (only for programs KWin authorises) or the KDE ScreenCast portal"
        return {
            CAPTURE_SCREEN: Probe(screenshot, detail, "neither KWin nor the KDE portal is here"),
            CAPTURE_WINDOW: Probe(screenshot, f"{detail}: one window", "neither KWin nor the KDE portal is here"),
            KEYBOARD: _input_probe(host, ("kde",), "it asks your consent in KDE's own dialog"),
            POINTER: _input_probe(host, ("kde",), "it asks your consent in KDE's own dialog"),
            WINDOW_LIST: Probe(lambda: bool(host.atspi()), "AT-SPI: the programs' windows",
                               "no AT-SPI binding on this computer"),
            WINDOW_FOCUS: Probe(lambda: bool(host.atspi()), "AT-SPI: the active window",
                                "no AT-SPI binding on this computer"),
            OVERLAY: Probe(None, NO_OVERLAY, limit=True),
            **atspi_probes(host),
        }


def wlroots_name(env) -> str:
    """sway / hyprland / river / wayfire / labwc ("" = not a wlroots compositor CarlEgid knows)."""
    if env.get("SWAYSOCK"):
        return "sway"
    if env.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return "hyprland"
    names = [part.strip().lower() for part in str(env.get("XDG_CURRENT_DESKTOP", "")).split(":")]
    return next((name for name in names if name in WLROOTS), "")


class WlrootsWayland(PlatformBackend):
    id = "wlroots-wayland"
    label = "a wlroots compositor on Wayland"
    pending = LIVE

    def __init__(self, host):
        super().__init__(host)
        self.label = f"{wlroots_name(host.env) or 'a wlroots compositor'} on Wayland"

    def _tree(self) -> list[str]:
        name = wlroots_name(self.host.env)
        if name == "sway" and self.host.which("swaymsg"):
            return ["swaymsg", "-t", "get_tree", "-r"]
        if name == "hyprland" and self.host.which("hyprctl"):
            return ["hyprctl", "clients", "-j"]
        return []

    def probes(self) -> dict[str, Probe]:
        host = self.host
        tree = " ".join(self._tree()[:1])
        return {
            CAPTURE_SCREEN: Probe(lambda: host.which("grim"), "grim (wlr-screencopy)", "grim is not installed",
                                  "sudo apt install grim"),
            CAPTURE_WINDOW: Probe(lambda: host.which("grim") and bool(self._tree()),
                                  f"grim on the window's rectangle from {tree}",
                                  "grim, or swaymsg / hyprctl, is missing", "sudo apt install grim"),
            KEYBOARD: Probe(lambda: _ydotool(host), "ydotool with ydotoold", "ydotool or ydotoold is missing",
                            YDOTOOL_FIX),
            POINTER: Probe(lambda: _ydotool(host), "ydotool with ydotoold", "ydotool or ydotoold is missing",
                           YDOTOOL_FIX),
            WINDOW_LIST: Probe(lambda: bool(self._tree()), f"{tree}: the windows", "swaymsg / hyprctl is missing"),
            WINDOW_FOCUS: Probe(lambda: bool(self._tree()), f"{tree}: the focused window",
                                "swaymsg / hyprctl is missing"),
            OVERLAY: Probe(None, f"layer-shell would allow it; {NO_OVERLAY}", limit=True),
            **atspi_probes(host),
        }

    def _windows(self) -> list[dict]:
        argv = self._tree()
        code, out = self.host.run(argv) if argv else (1, "")
        if code != 0:
            return []
        data = json.loads(out or "null")
        if isinstance(data, list):                    # hyprctl clients -j
            return [{"app": item.get("class", ""), "title": item.get("title", ""), "pid": item.get("pid"),
                     "active": bool(item.get("focusHistoryID") == 0)} for item in data]
        found: list[dict] = []

        def walk(node: dict) -> None:                 # swaymsg get_tree: the leaves with a program
            if node.get("pid") and node.get("type") in ("con", "floating_con"):
                found.append({"app": node.get("app_id") or (node.get("window_properties") or {}).get("class", ""),
                              "title": node.get("name") or "", "pid": node.get("pid"),
                              "active": bool(node.get("focused"))})
            for child in (node.get("nodes") or []) + (node.get("floating_nodes") or []):
                walk(child)
        walk(data or {})
        return found

    def _focused(self) -> dict | None:
        return next((item for item in self._windows() if item["active"]), None)


class OtherWayland(PlatformBackend):
    id = "other-wayland"
    label = "an unknown Wayland compositor"
    pending = LIVE

    def probes(self) -> dict[str, Probe]:
        host = self.host
        nothing = "this compositor's own way in is not known to CarlEgid"
        return {
            CAPTURE_SCREEN: Probe(lambda: "ScreenCast" in host.portal_interfaces(("gtk", "wlr")),
                                  "a ScreenCast portal", nothing),
            CAPTURE_WINDOW: Probe(None, nothing, limit=True),
            KEYBOARD: Probe(lambda: _ydotool(host), "ydotool with ydotoold", "ydotool or ydotoold is missing",
                            YDOTOOL_FIX),
            POINTER: Probe(lambda: _ydotool(host), "ydotool with ydotoold", "ydotool or ydotoold is missing",
                           YDOTOOL_FIX),
            WINDOW_LIST: Probe(lambda: bool(host.atspi()), "AT-SPI: the programs' windows", "no AT-SPI binding"),
            WINDOW_FOCUS: Probe(lambda: bool(host.atspi()), "AT-SPI: the active window", "no AT-SPI binding"),
            OVERLAY: Probe(None, NO_OVERLAY, limit=True),
            **atspi_probes(host),
        }
