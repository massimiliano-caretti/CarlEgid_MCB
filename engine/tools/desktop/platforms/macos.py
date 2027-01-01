"""
macOS (DESK-15): the Accessibility API (AXUIElement) for the tree and the element actions, ScreenCaptureKit for the
screen and one window, CGEvent / pyautogui for the keyboard and the pointer, Quartz and AppKit for the windows and the
focus. The two grants are read, never asked: Accessibility (AXIsProcessTrusted) and Screen Recording
(CGPreflightScreenCaptureAccess); a grant that cannot be read confirms nothing. Built behind fakes and NOT VERIFIED
until DESK-LIVE-OS: no acting mode beyond guide and simulation is offered on macOS. Imported only on macOS, or by
the fakes.
"""

from __future__ import annotations

from engine.tools.desktop.platforms.matrix import (ACCESSIBLE, CAPTURE_SCREEN, CAPTURE_WINDOW, KEYBOARD, OVERLAY,
                                                   POINTER, TREE, WINDOW_FOCUS, WINDOW_LIST, NativeParts,
                                                   PlatformBackend, Probe)

SCK_VERSION = (12, 3)                                 # ScreenCaptureKit
GRANT_FIX = {"accessibility": "System Settings > Privacy & Security > Accessibility: allow the program that runs "
                              "CarlEgid",
             "screen_recording": "System Settings > Privacy & Security > Screen Recording: allow the program that "
                                 "runs CarlEgid"}


class MacDesktop(NativeParts, PlatformBackend):
    id = "macos"
    label = "macOS"
    pending = "built behind fakes: not verified until DESK-LIVE-OS"

    def _granted(self, name: str) -> bool:
        granted = self.host.permission(name)
        if granted is None:
            raise RuntimeError(f"the {name.replace('_', ' ')} grant cannot be read")
        return granted

    def probes(self) -> dict[str, Probe]:
        host = self.host

        def sck() -> bool:
            return tuple(host.macos_version()) >= SCK_VERSION and host.module("ScreenCaptureKit") \
                and self._granted("screen_recording")

        def ax() -> bool:
            return host.module("ApplicationServices") and self._granted("accessibility")

        def events() -> bool:
            return (host.module("pyautogui") or host.module("Quartz")) and self._granted("accessibility")
        sck_missing = "ScreenCaptureKit needs macOS 12.3 or later, pyobjc-framework-ScreenCaptureKit and the grant"
        ax_missing = "pyobjc's ApplicationServices or the Accessibility grant is missing"
        return {
            CAPTURE_SCREEN: Probe(sck, "ScreenCaptureKit: the display", sck_missing, GRANT_FIX["screen_recording"]),
            CAPTURE_WINDOW: Probe(sck, "ScreenCaptureKit: one window", sck_missing, GRANT_FIX["screen_recording"]),
            KEYBOARD: Probe(events, "CGEvent keyboard events", "no event binding or no Accessibility grant",
                            GRANT_FIX["accessibility"]),
            POINTER: Probe(events, "CGEvent pointer events", "no event binding or no Accessibility grant",
                           GRANT_FIX["accessibility"]),
            ACCESSIBLE: Probe(ax, "AXUIElement: an element's AXPress and AXValue", ax_missing,
                              GRANT_FIX["accessibility"]),
            TREE: Probe(ax, "AXUIElement: the element tree", ax_missing, GRANT_FIX["accessibility"]),
            WINDOW_LIST: Probe(lambda: host.module("Quartz"), "Quartz: CGWindowListCopyWindowInfo",
                               "pyobjc's Quartz is missing", "pip install pyobjc-framework-Quartz"),
            WINDOW_FOCUS: Probe(lambda: host.module("AppKit"), "AppKit: the frontmost application",
                                "pyobjc's AppKit is missing", "pip install pyobjc-framework-Cocoa"),
            OVERLAY: Probe(None, "a click-through window (ignoresMouseEvents) would allow it; CarlEgid has no overlay "
                                 "yet (DESK-05)", limit=True),
        }
