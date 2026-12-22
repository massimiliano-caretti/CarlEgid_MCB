"""
The desktop agent's platform backends, each with an honest status (DESK-15). Imported on use only (the doctor, the
chat's Desktop chip and its mode picker, a desktop session in background or direct mode), never at start-up; the
Windows and macOS adapters are imported only on those systems (or by their fakes in the tests).

  matrix.py    the capabilities, their four states (real / simulated / absent / not_verified), Probe, the backend
               interface, measure() (the ONLY place a state is decided: a capability is real only when a check ran
               here and passed on a path verified live) and the modes each matrix offers
  host.py      what a backend may look at on this computer (programs, modules, the X server's extensions, the
               accessibility bus, the portal files): read only, nothing started, installed or asked
  linux.py     Linux X11 (real, through today's code: xdotool, XInput2, XShm, AT-SPI) and "no graphical session"
  wayland.py   GNOME (ScreenCast / RemoteDesktop portals: the owner's consent, DESK-D1, never asked here), KDE (KWin
               ScreenShot2), wlroots (grim + ydotool), any other compositor: detection and adapters, not verified
  windows.py   UI Automation + Windows Graphics Capture: behind fakes, not verified until DESK-LIVE-OS
  macos.py     Accessibility + ScreenCaptureKit: behind fakes, not verified until DESK-LIVE-OS
  fakes.py     a fake host per platform with the capabilities it really has (the acceptance tests and the CLI)
  choose.py    this desktop's backend and matrix (cached briefly), the mode refusals the session enforces

    python -m engine.tools.desktop.platforms [--json] [--fakes]
"""
