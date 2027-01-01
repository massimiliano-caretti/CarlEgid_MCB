"""
Windows (DESK-15): UI Automation for the accessibility tree and the element actions, Windows Graphics Capture for
the screen and one window, SendInput (pyautogui, as backends.py today) for the keyboard and the pointer, user32 for
the windows and the focus. Built behind fakes (fakes.py) and NOT VERIFIED until DESK-LIVE-OS: whatever is found is
reported "not verified", so no acting mode beyond guide and simulation is ever offered on Windows, and the adapter's
reads and acts are refused before they reach the system. Imported only on Windows, or by the fakes.
"""

from __future__ import annotations

from engine.tools.desktop.platforms.matrix import (ACCESSIBLE, CAPTURE_SCREEN, CAPTURE_WINDOW, KEYBOARD, OVERLAY,
                                                   POINTER, TREE, WINDOW_FOCUS, WINDOW_LIST, NativeParts,
                                                   PlatformBackend, Probe)

WGC_BUILD = 18362                                     # Windows 10 1903: GraphicsCaptureSession
WGC_MODULES = ("winrt", "windows_capture")            # Python bindings of Windows.Graphics.Capture
UIA_MODULES = ("comtypes", "uiautomation")


class WindowsDesktop(NativeParts, PlatformBackend):
    id = "windows"
    label = "Windows"
    pending = "built behind fakes: not verified until DESK-LIVE-OS"

    def _any(self, names: tuple[str, ...]) -> bool:
        return any(self.host.module(name) for name in names)

    def probes(self) -> dict[str, Probe]:
        host = self.host

        def wgc() -> bool:
            return host.windows_build() >= WGC_BUILD and self._any(WGC_MODULES)

        def uia() -> bool:
            return self._any(UIA_MODULES)
        uia_fix = "pip install comtypes (UI Automation) in CarlEgid's environment"
        wgc_missing = f"Windows Graphics Capture needs Windows 10 build {WGC_BUILD} or later and its Python binding"
        return {
            CAPTURE_SCREEN: Probe(lambda: wgc() or host.module("mss"),
                                  "Windows Graphics Capture" if wgc() else "mss (GDI)", "neither WGC nor mss is here",
                                  "pip install mss"),
            CAPTURE_WINDOW: Probe(wgc, "Windows Graphics Capture: one window", wgc_missing, "pip install winrt"),
            KEYBOARD: Probe(lambda: host.module("pyautogui"), "SendInput through pyautogui",
                            "pyautogui is not installed", "pip install pyautogui"),
            POINTER: Probe(lambda: host.module("pyautogui"), "SendInput through pyautogui",
                           "pyautogui is not installed", "pip install pyautogui"),
            ACCESSIBLE: Probe(uia, "UI Automation: an element's Invoke and Value patterns", "no UI Automation binding",
                              uia_fix),
            TREE: Probe(uia, "UI Automation: the element tree", "no UI Automation binding", uia_fix),
            WINDOW_LIST: Probe(host.user32, "user32: EnumWindows", "user32 cannot be reached"),
            WINDOW_FOCUS: Probe(host.user32, "user32: GetForegroundWindow", "user32 cannot be reached"),
            OVERLAY: Probe(None, "a layered click-through window would allow it; CarlEgid has no overlay yet "
                                 "(DESK-05)", limit=True),
        }
