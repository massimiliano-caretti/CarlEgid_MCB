"""
The capability matrix of a desktop platform (DESK-15), the backend interface every platform implements, and the
modes a matrix offers. Pure: no probe runs here, only the backend's own checks, through measure().

States (one per capability, never assumed):

  real          a check ran here and passed, on a path verified live on this platform
  simulated     the same on a fake desktop (fakes.FakeHost): it acts on nothing real
  absent        not here: the check found nothing, or a platform limit / a part CarlEgid does not have
  not_verified  present but never verified live (Wayland portals waiting for the owner's consent, KDE, wlroots,
                Windows and macOS until DESK-LIVE-OS), or the check itself could not run

A backend never states a capability: it gives one Probe per capability (a check, what it looked at, how to fix it,
whether its path was verified live) and measure() decides. A capability is real only when its probe HAS a check, the
check returned true, the probe's path and the backend are verified live: no platform can claim what it cannot check.

Modes: guide and simulation send nothing and are always offered. Background needs the accessible input and the
accessibility tree confirmed (real, or simulated on a fake desktop); direct needs the keyboard and the pointer
confirmed (and, in modes.py, its own opt-in and takeover detection). Anything else: guide and simulation only.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Callable

REAL, SIMULATED, ABSENT, NOT_VERIFIED = "real", "simulated", "absent", "not_verified"
STATES = (REAL, SIMULATED, ABSENT, NOT_VERIFIED)
CONFIRMED = (REAL, SIMULATED)          # simulated comes only from a fake host: a simulation acts on nothing real

CAPTURE_SCREEN, CAPTURE_WINDOW = "capture.screen", "capture.window"
KEYBOARD, POINTER, ACCESSIBLE = "input.keyboard", "input.pointer", "input.accessible"
TREE, WINDOW_LIST, WINDOW_FOCUS, OVERLAY = "a11y.tree", "windows.list", "windows.focus", "overlay"
CAPABILITIES = {CAPTURE_SCREEN: "See the whole screen",
                CAPTURE_WINDOW: "See one chosen window",
                KEYBOARD: "Type with the keyboard",
                POINTER: "Move and click the mouse",
                ACCESSIBLE: "Act through the app's accessibility",
                TREE: "Read the apps' accessibility tree",
                WINDOW_LIST: "List the open windows",
                WINDOW_FOCUS: "Know the focused window",
                OVERLAY: "Ink over the apps, clicks passing through"}
INPUTS = (KEYBOARD, POINTER, ACCESSIBLE)
STATE_WORDS = {REAL: "works here", SIMULATED: "simulated", ABSENT: "not here", NOT_VERIFIED: "not verified"}

GUIDE, SIMULATION, BACKGROUND, DIRECT = "guide", "simulation", "background", "direct"     # as modes.py
SAFE_MODES = (GUIDE, SIMULATION)
MODE_NEEDS = {BACKGROUND: (ACCESSIBLE, TREE), DIRECT: (KEYBOARD, POINTER)}
MODE_NAMES = {GUIDE: "Guide", SIMULATION: "Simulation", BACKGROUND: "Background", DIRECT: "Direct control"}


class NotConfirmed(RuntimeError):
    """A backend was asked for a capability its matrix does not confirm: nothing was read or sent."""


@dataclass(frozen=True)
class Probe:
    check: Callable[[], object] | None = None   # None: nothing here can check it
    detail: str = ""                             # what was found (or, check None, why it is pending / absent)
    missing: str = ""                            # what lacks when the check fails
    fix: str = ""
    verified: bool = True                        # False: this path was never verified live (a consent, a later step)
    limit: bool = False                          # check None: a platform limit or a part not built (absent)


@dataclass(frozen=True)
class Capability:
    id: str
    state: str
    detail: str = ""
    fix: str = ""

    @property
    def title(self) -> str:
        return CAPABILITIES.get(self.id, self.id)


@dataclass(frozen=True)
class Matrix:
    platform: str
    label: str
    verified_live: bool
    simulated: bool
    capabilities: tuple[Capability, ...]

    def state(self, capability: str) -> str:
        return next((item.state for item in self.capabilities if item.id == capability), NOT_VERIFIED)

    def states(self) -> dict[str, str]:
        return {item.id: item.state for item in self.capabilities}

    def refusal(self, mode: str) -> str:
        return mode_refusal(self, mode)

    def offered(self) -> tuple[str, ...]:
        return SAFE_MODES + tuple(mode for mode in (BACKGROUND, DIRECT) if not mode_refusal(self, mode))

    def to_dict(self) -> dict:
        return {"platform": self.platform, "label": self.label, "verified_live": self.verified_live,
                "simulated": self.simulated, "offered": list(self.offered()),
                "capabilities": [{**asdict(item), "title": item.title} for item in self.capabilities]}


def mode_refusal(matrix: Matrix, mode: str) -> str:
    """Why this platform does not offer the mode ("" = it does, as far as the platform goes)."""
    missing = [(capability, matrix.state(capability)) for capability in MODE_NEEDS.get(mode, ())
               if matrix.state(capability) not in CONFIRMED]
    if not missing:
        return ""
    what = "; ".join(f"{CAPABILITIES[capability].lower()}: {STATE_WORDS[state]}" for capability, state in missing)
    return f"{matrix.label} has not confirmed what {MODE_NAMES[mode].lower()} needs ({what})"


def _judge(capability: str, probe: Probe | None, backend: "PlatformBackend") -> Capability:
    if probe is None:
        return Capability(capability, NOT_VERIFIED, "no probe on this platform")
    if probe.check is None:
        return Capability(capability, ABSENT if probe.limit else NOT_VERIFIED, probe.detail or probe.missing,
                          probe.fix)
    try:
        found = bool(probe.check())
    except Exception as exc:                          # a probe that cannot run confirms nothing
        return Capability(capability, NOT_VERIFIED, f"could not be checked here: {exc}", probe.fix)
    if not found:
        return Capability(capability, ABSENT, probe.missing or "not found here", probe.fix)
    if not backend.verified_live:
        return Capability(capability, NOT_VERIFIED, f"{probe.detail}; {backend.pending}".strip("; "))
    if not probe.verified:
        return Capability(capability, NOT_VERIFIED, probe.detail)
    return Capability(capability, SIMULATED if getattr(backend.host, "simulated", False) else REAL, probe.detail)


def measure(backend: "PlatformBackend") -> Matrix:
    """The backend's matrix: every capability judged from its probe, in the order of CAPABILITIES."""
    probes = backend.probes()
    return Matrix(backend.id, backend.label, backend.verified_live, bool(getattr(backend.host, "simulated", False)),
                  tuple(_judge(capability, probes.get(capability), backend) for capability in CAPABILITIES))


class PlatformBackend:
    """One platform's adapter. Subclasses give probes() and the parts they really have (the underscored methods);
    every public read or act first requires its capability confirmed in the matrix, so an adapter that is not
    verified can never read or send anything on a real desktop."""

    id = ""
    label = ""
    verified_live = False
    pending = ""                                      # why it is not verified live (shown with what was found)

    def __init__(self, host):
        self.host = host
        self._matrix: Matrix | None = None

    def probes(self) -> dict[str, Probe]:
        raise NotImplementedError

    def matrix(self) -> Matrix:
        if self._matrix is None:
            self._matrix = measure(self)
        return self._matrix

    def require(self, capability: str) -> None:
        state = self.matrix().state(capability)
        if state not in CONFIRMED:
            raise NotConfirmed(f"{CAPABILITIES[capability]}: {STATE_WORDS[state]} on {self.label}; nothing was done")

    def windows(self) -> list[dict]:
        self.require(WINDOW_LIST)
        return self._windows()

    def focused(self) -> dict | None:
        self.require(WINDOW_FOCUS)
        return self._focused()

    def _simulated(self) -> bool:
        return bool(getattr(self.host, "simulated", False))

    async def press_keys(self, keys: str, timeout_s: float = 15.0) -> tuple[int, str]:
        self.require(KEYBOARD)
        if self._simulated():                         # a fake desktop: recorded, nothing real is sent
            return self.host.record("press_keys", keys=keys)
        return await self._press_keys(keys, timeout_s)

    async def type_text(self, text: str, timeout_s: float = 15.0) -> tuple[int, str]:
        self.require(KEYBOARD)
        if self._simulated():
            return self.host.record("type_text", text=text)
        return await self._type_text(text, timeout_s)

    async def click(self, x: int, y: int, button: str = "1", double: bool = False,
                    timeout_s: float = 15.0) -> tuple[int, str]:
        self.require(POINTER)
        if self._simulated():
            return self.host.record("click", x=x, y=y, button=button, double=double)
        return await self._click(x, y, button, double, timeout_s)

    def capture_screen(self) -> bytes:
        self.require(CAPTURE_SCREEN)
        if self._simulated():
            return self.host.record("capture_screen")
        return self._capture_screen()

    # the parts a platform has; by default none (never reached: require() refuses first unless a probe confirmed it)
    def _missing(self, what: str):
        raise NotConfirmed(f"{what} is not built for {self.label}")

    def _windows(self) -> list[dict]:
        return self._missing("the window list")

    def _focused(self) -> dict | None:
        return self._missing("the focused window")

    async def _press_keys(self, keys: str, timeout_s: float) -> tuple[int, str]:
        return self._missing("keyboard input")

    async def _type_text(self, text: str, timeout_s: float) -> tuple[int, str]:
        return self._missing("keyboard input")

    async def _click(self, x: int, y: int, button: str, double: bool, timeout_s: float) -> tuple[int, str]:
        return self._missing("pointer input")

    def _capture_screen(self) -> bytes:
        return self._missing("screen capture")


class NativeParts:
    """Windows and macOS: the adapter's parts wired to the host's native primitives. A fake host answers them; the
    real host refuses them until DESK-LIVE-OS (and require() refuses first while the matrix says not verified)."""

    host: object

    def _windows(self) -> list[dict]:
        return self.host.native_windows()

    def _focused(self) -> dict | None:
        return self.host.native_focused()

    async def _press_keys(self, keys: str, timeout_s: float) -> tuple[int, str]:
        return self.host.native_input("keys", keys=keys)

    async def _type_text(self, text: str, timeout_s: float) -> tuple[int, str]:
        return self.host.native_input("text", text=text)

    async def _click(self, x: int, y: int, button: str, double: bool, timeout_s: float) -> tuple[int, str]:
        return self.host.native_input("click", x=x, y=y, button=button, double=double)

    def _capture_screen(self) -> bytes:
        return self.host.native_capture("screen")
