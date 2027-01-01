"""
The platform backends and their capability matrix (engine/tools/desktop/platforms/, DESK-15), the blocking
acceptance:

  - per platform fake (Linux X11, GNOME / KDE / wlroots Wayland, Windows, macOS, no graphical session) the reported
    matrix equals the capabilities that fake desktop has, and a fake missing a part reports that part absent;
  - no platform claims a capability it cannot check: a probe with no check, a check that cannot run, a path never
    verified live, and every capability of KDE, wlroots, another compositor, Windows and macOS (whatever their host
    offers) are never "real" or "simulated"; a host with nothing confirms nothing;
  - a not-verified input capability means the modes that act through it are not offered: the keyboard and the pointer
    for Diretta, the accessible input for In background; with every input not verified only Guida and Simulazione;
  - the adapters behind fakes never read or send anything they are not confirmed for; the Windows and macOS adapters
    are never imported on Linux, and no probe calls a portal (no consent dialog can appear).
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import subprocess
import sys
from pathlib import Path

import pytest

from engine.tools.desktop.platforms import choose, fakes, host as real_host
from engine.tools.desktop.platforms.matrix import (ABSENT, ACCESSIBLE, BACKGROUND, CAPABILITIES, CONFIRMED, DIRECT,
                                                   GUIDE, INPUTS, KEYBOARD, NOT_VERIFIED, POINTER, REAL, SIMULATED,
                                                   SIMULATION, TREE, Capability, Matrix, NotConfirmed,
                                                   PlatformBackend, Probe, measure)

ROOT = Path(__file__).resolve().parents[5]
UNVERIFIED = ("kde-wayland", "wlroots-wayland", "windows", "macos")


def matrix_of(host) -> Matrix:
    return choose.backend_for(host).matrix()


def variant(name: str, **changes) -> fakes.FakeHost:
    return dataclasses.replace(fakes.PLATFORMS[name].make(), **changes)


class EverythingHost(fakes.FakeHost):
    """A host where every check passes: what an unverified platform reports when its fake has it all."""

    def which(self, name: str) -> bool:
        return True

    def module(self, name: str) -> bool:
        return True

    def x11_extensions(self):
        return fakes.X11_ALL

    def atspi(self) -> str:
        return "everywhere"

    def deskd(self) -> bool:
        return True

    def portal_interfaces(self, portals):
        return frozenset({"ScreenCast", "RemoteDesktop", "Screenshot"})

    def ydotoold(self) -> bool:
        return True

    def windows_build(self) -> int:
        return 99999

    def user32(self) -> bool:
        return True

    def macos_version(self):
        return (99, 0)

    def permission(self, name: str):
        return True


class NothingHost(EverythingHost):
    """The same platform with nothing installed, granted or reachable."""

    def which(self, name: str) -> bool:
        return False

    def module(self, name: str) -> bool:
        return False

    def x11_extensions(self):
        return None

    def atspi(self) -> str:
        return ""

    def deskd(self) -> bool:
        return False

    def portal_interfaces(self, portals):
        return frozenset()

    def ydotoold(self) -> bool:
        return False

    def windows_build(self) -> int:
        return 0

    def user32(self) -> bool:
        return False

    def macos_version(self):
        return ()

    def permission(self, name: str):
        return False


def like(name: str, cls):
    template = fakes.PLATFORMS[name].make()
    return cls(system=template.system, env=dict(template.env))


# --------------------------------------------------------------------------- #
# The matrix equals each fake's capabilities
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("name", sorted(fakes.PLATFORMS))
def test_each_platform_fake_reports_exactly_the_capabilities_it_has(name):
    platform = fakes.PLATFORMS[name]
    backend = choose.backend_for(platform.make())
    assert backend.id == name                                        # detected as its own platform
    matrix = backend.matrix()
    assert matrix.states() == platform.capabilities
    assert [item.id for item in matrix.capabilities] == list(CAPABILITIES)
    assert all(item.detail for item in matrix.capabilities)          # every state says why, in plain words
    assert matrix.simulated is True and REAL not in matrix.states().values()   # a fake is never "real"


@pytest.mark.parametrize("name, changes, expected", [
    ("linux-x11", {"programs": frozenset(), "helper": False}, {KEYBOARD: ABSENT, POINTER: ABSENT}),
    ("linux-x11", {"x11": frozenset({"MIT-SHM"})}, {KEYBOARD: ABSENT, POINTER: ABSENT}),   # no XTEST
    ("linux-x11", {"modules": frozenset(), "helper": False},
     {"capture.screen": ABSENT, "capture.window": ABSENT}),
    ("linux-x11", {"x11": None}, {"capture.screen": ABSENT, "capture.window": ABSENT, KEYBOARD: ABSENT,
                                  POINTER: ABSENT, "windows.list": ABSENT, "windows.focus": ABSENT}),
    ("linux-x11", {"reader": ""}, {ACCESSIBLE: ABSENT, TREE: ABSENT}),
    ("gnome-wayland", {"modules": frozenset()}, {"capture.screen": ABSENT, "capture.window": ABSENT}),
    ("gnome-wayland", {"portals": {}, "programs": frozenset({"gst-inspect-1.0"})},
     {"capture.screen": ABSENT, "capture.window": ABSENT, KEYBOARD: ABSENT, POINTER: ABSENT}),
    ("gnome-wayland", {"reader": ""}, {ACCESSIBLE: ABSENT, TREE: ABSENT, "windows.list": ABSENT,
                                       "windows.focus": ABSENT}),
    ("kde-wayland", {"programs": frozenset(), "ydotool_daemon": False, "portals": {}},
     {"capture.screen": ABSENT, "capture.window": ABSENT, KEYBOARD: ABSENT, POINTER: ABSENT}),
    ("wlroots-wayland", {"ydotool_daemon": False}, {KEYBOARD: ABSENT, POINTER: ABSENT}),
    ("windows", {"build": 17763, "modules": frozenset({"comtypes", "pyautogui"})},
     {"capture.screen": ABSENT, "capture.window": ABSENT}),
    ("windows", {"modules": frozenset({"winrt", "pyautogui"})}, {ACCESSIBLE: ABSENT, TREE: ABSENT}),
    ("macos", {"grants": {"accessibility": False, "screen_recording": True}},
     {"capture.screen": NOT_VERIFIED, "capture.window": NOT_VERIFIED, KEYBOARD: ABSENT, POINTER: ABSENT,
      ACCESSIBLE: ABSENT, TREE: ABSENT}),
])
def test_a_fake_missing_a_part_reports_that_part_absent(name, changes, expected):
    states = matrix_of(variant(name, **changes)).states()
    assert states == {**fakes.PLATFORMS[name].capabilities, **expected}


# --------------------------------------------------------------------------- #
# No platform claims what it cannot check
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("name", sorted(fakes.PLATFORMS))
def test_no_capability_is_confirmed_without_a_check_that_passed(name):
    backend = choose.backend_for(fakes.PLATFORMS[name].make())
    probes = backend.probes()
    for item in backend.matrix().capabilities:
        if item.state in CONFIRMED:
            assert probes[item.id].check is not None and probes[item.id].check(), item.id
            assert probes[item.id].verified and backend.verified_live, item.id
    nothing = choose.backend_for(like(name, NothingHost)).matrix()
    assert not set(nothing.states().values()) & set(CONFIRMED)          # a host with nothing confirms nothing
    assert nothing.offered() == (GUIDE, SIMULATION)


@pytest.mark.parametrize("name", UNVERIFIED)
def test_an_unverified_platform_never_claims_anything_even_with_everything_installed(name):
    matrix = choose.backend_for(like(name, EverythingHost)).matrix()
    assert matrix.verified_live is False
    assert set(matrix.states().values()) <= {NOT_VERIFIED, ABSENT}
    assert matrix.offered() == (GUIDE, SIMULATION)
    assert all("not verified" in item.detail or "DESK-LIVE-OS" in item.detail or item.state == ABSENT
               for item in matrix.capabilities)


def test_gnome_portals_stay_not_verified_until_the_owner_consents():
    """GNOME's screen and input go through portals that need the owner's consent (DESK-D1): even with everything
    installed they are "not verified"; only the accessibility parts, verified on the owner's session, are confirmed."""
    states = choose.backend_for(like("gnome-wayland", EverythingHost)).matrix().states()
    assert {key: states[key] for key in ("capture.screen", "capture.window", KEYBOARD, POINTER)} == \
        dict.fromkeys(("capture.screen", "capture.window", KEYBOARD, POINTER), NOT_VERIFIED)
    assert states[ACCESSIBLE] == states[TREE] == SIMULATED and states["overlay"] == ABSENT


class Dishonest(PlatformBackend):
    id, label, verified_live = "dishonest", "a dishonest platform", True

    def probes(self):
        claims = (Probe(None, "claims the screen without looking"),                # no check at all
                  Probe(lambda: 1 / 0, "a check that cannot run"),                # raises
                  Probe(lambda: True, "a path never verified live", verified=False),
                  Probe(lambda: True, "a real check that passed"))
        return dict(zip(CAPABILITIES, claims))                                     # the others: no probe


def test_a_platform_claiming_a_capability_it_cannot_check_is_refused():
    matrix = measure(Dishonest(fakes.FakeHost(env={"DISPLAY": ":1"})))
    states = matrix.states()
    assert states["capture.screen"] == NOT_VERIFIED                          # no check: never confirmed
    assert states["capture.window"] == NOT_VERIFIED
    assert "could not be checked" in matrix.capabilities[1].detail
    assert states[KEYBOARD] == NOT_VERIFIED                                  # not verified live
    assert states[POINTER] == SIMULATED                                      # the only honest claim (a fake host)
    assert all(states[name] == NOT_VERIFIED for name in list(CAPABILITIES)[4:])   # no probe: never confirmed


# --------------------------------------------------------------------------- #
# The modes a matrix offers (enforced by the session, the picker and the tools)
# --------------------------------------------------------------------------- #

def with_state(matrix: Matrix, capability: str, state: str) -> Matrix:
    return dataclasses.replace(matrix, capabilities=tuple(
        Capability(item.id, state, item.detail) if item.id == capability else item for item in matrix.capabilities))


@pytest.mark.parametrize("state", [NOT_VERIFIED, ABSENT])
@pytest.mark.parametrize("capability, refused", [(KEYBOARD, DIRECT), (POINTER, DIRECT), (ACCESSIBLE, BACKGROUND),
                                                 (TREE, BACKGROUND)])
def test_an_unconfirmed_capability_removes_the_mode_that_needs_it(capability, refused, state):
    full = matrix_of(fakes.PLATFORMS["linux-x11"].make())
    assert full.offered() == (GUIDE, SIMULATION, BACKGROUND, DIRECT)
    matrix = with_state(full, capability, state)
    assert refused not in matrix.offered() and GUIDE in matrix.offered() and SIMULATION in matrix.offered()
    assert CAPABILITIES[capability].lower() in matrix.refusal(refused)


def test_not_verified_inputs_mean_neither_direct_nor_background():
    matrix = matrix_of(fakes.PLATFORMS["linux-x11"].make())
    for capability in INPUTS:
        matrix = with_state(matrix, capability, NOT_VERIFIED)
    assert matrix.offered() == (GUIDE, SIMULATION)
    for name in UNVERIFIED:
        assert matrix_of(fakes.PLATFORMS[name].make()).offered() == (GUIDE, SIMULATION), name


def test_the_session_the_picker_and_the_tools_enforce_the_matrix(tmp_path, monkeypatch):
    from engine.tools.desktop import chat_desktop, chat_mode, modes
    from engine.tools.desktop import session as desk
    from types import SimpleNamespace

    monkeypatch.setattr(modes, "takeover_detectable", lambda env=None, xinput2=None: (True, ""))
    section = SimpleNamespace(enabled=True, session_minutes=5, claim_wait_s=0, direct_control=True, watchdog_s=0,
                              double_escape=False, confirm_seconds=30)
    settings = SimpleNamespace(desktop_agent=section, paths=SimpleNamespace(data_dir=tmp_path))
    chat = "chat-desk15"
    desk.set_chat(chat, True)

    def scope(mode):
        return desk.SessionScope(frozenset({modes.ANY_APP}), frozenset({"click", "type"}), 5, mode=mode)
    monkeypatch.setattr(chat_desktop, "refusal", lambda _tool, _context: "")   # the owner's own turn
    context = SimpleNamespace(conversation_id=chat, services=SimpleNamespace(settings=settings))
    try:
        assert chat_mode.set_mode(chat, BACKGROUND, section)["mode"] == BACKGROUND   # picked on a confirmed desktop
        with fakes_installed("windows"):
            plan = chat_desktop.permission_plan("mouse_click", {"x": 1, "y": 1}, context, None)
            assert plan is not None and plan.skip is True                  # nothing will be sent: no dialog
            assert "Windows has not confirmed" in modes.background_refusal()
            assert "keyboard" in modes.direct_refusal(section, {"DISPLAY": ":1"})
            for mode in (BACKGROUND, DIRECT):
                with pytest.raises(desk.SessionRefused):
                    asyncio.run(desk.open_session(settings, desk.Requester(desk.LOCAL_OWNER, chat), scope(mode)))
                with pytest.raises(desk.SessionRefused):
                    chat_mode.set_mode(chat, mode, section)
            for mode in (GUIDE, SIMULATION):
                session = asyncio.run(desk.open_session(settings, desk.Requester(desk.LOCAL_OWNER, chat), scope(mode)))
                session.end(reason="test")
            state = chat_mode.chat_state(chat, section)
            assert (state["background"], state["direct"]) == ("platform", "platform")
            assert state["platform"]["offered"] == ["guide", "simulation"]
        with fakes_installed("gnome-wayland"):                             # the owner's desktop: as before
            assert modes.background_refusal() == ""
            assert chat_mode.set_mode(chat, BACKGROUND, section)["mode"] == BACKGROUND
            assert "keyboard" in chat_mode.chat_state(chat, section)["direct_why"]
    finally:
        desk.stop_all("test end")
        desk._LEASES.clear()
        chat_mode.forget_all()


class fakes_installed:
    def __init__(self, name: str):
        self.name, self.previous = name, None

    def __enter__(self):
        self.previous = choose.HOST
        choose.install(fakes.PLATFORMS[self.name].make())

    def __exit__(self, *_):
        choose.install(self.previous)


# --------------------------------------------------------------------------- #
# The adapters behind fakes
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("name", UNVERIFIED)
def test_an_unverified_adapter_reads_and_sends_nothing(name):
    host = fakes.PLATFORMS[name].make()
    backend = choose.backend_for(host)
    for call in (backend.windows, backend.focused, backend.capture_screen,
                 lambda: asyncio.run(backend.press_keys("ctrl+s")), lambda: asyncio.run(backend.type_text("hi")),
                 lambda: asyncio.run(backend.click(1, 2))):
        with pytest.raises(NotConfirmed):
            call()
    assert [item for item in host.sent if item[0] != "run"] == []


@pytest.mark.parametrize("name", ["windows", "macos"])
def test_the_windows_and_macos_adapters_are_wired_to_their_host(name):
    """Built behind fakes: the parts reach the host's primitives (the fake answers; the real host refuses until
    DESK-LIVE-OS)."""
    host = fakes.PLATFORMS[name].make()
    backend = choose.backend_for(host)
    assert backend._windows()[0]["app"] == "gedit" and backend._focused()["title"] == "Untitled Document 1"
    assert asyncio.run(backend._press_keys("ctrl+s", 1)) == (0, "") and backend._capture_screen().startswith(b"\x89PNG")
    assert host.sent == [("keys", {"keys": "ctrl+s"}), ("capture", {"what": "screen"})]
    real = real_host.RealHost(env={}, system=name)
    for call in (real.native_windows, real.native_focused, lambda: real.native_input("keys", keys="a"),
                 lambda: real.native_capture("screen")):
        with pytest.raises(NotConfirmed, match="DESK-LIVE-OS"):
            call()


def test_a_simulated_x11_desktop_records_instead_of_sending(monkeypatch):
    from engine.tools.desktop import backends

    async def never(*_args, **_kwargs):
        raise AssertionError("a fake desktop never reaches the real input")
    for name in ("press_keys", "type_text", "click"):
        monkeypatch.setattr(backends, name, never)
    host = fakes.PLATFORMS["linux-x11"].make()
    backend = choose.backend_for(host)
    assert asyncio.run(backend.press_keys("ctrl+s")) == (0, "") and asyncio.run(backend.click(3, 4)) == (0, "")
    assert backend.windows()[0]["app"] == "gedit" and backend.focused()["pid"] == 4242
    assert backend.capture_screen() == b"\x89PNG fake"
    assert [item[0] for item in host.sent] == ["press_keys", "click", "capture_screen"]


def test_sway_windows_come_from_swaymsg():
    host = fakes.PLATFORMS["wlroots-wayland"].make()
    backend = choose.backend_for(host)
    assert backend.label == "sway on Wayland"
    assert backend._windows() == [{"app": "foot", "title": "~", "pid": 7, "active": True}]
    assert host.sent == [("run", {"argv": ["swaymsg", "-t", "get_tree", "-r"]})]


# --------------------------------------------------------------------------- #
# The real host: read only, cached, Windows and macOS never imported on Linux, no portal called
# --------------------------------------------------------------------------- #

def test_the_portal_files_are_read_never_the_portal(tmp_path, monkeypatch):
    portals = tmp_path / "portals"
    portals.mkdir()
    (portals / "gnome.portal").write_text("[portal]\nDBusName=org.freedesktop.impl.portal.desktop.gnome\n"
                                          "Interfaces=org.freedesktop.impl.portal.ScreenCast;"
                                          "org.freedesktop.impl.portal.RemoteDesktop;\nUseIn=gnome\n")
    service = tmp_path / "org.freedesktop.portal.Desktop.service"
    monkeypatch.setattr(real_host, "PORTALS_DIR", portals)
    monkeypatch.setattr(real_host, "PORTAL_SERVICE", service)
    assert real_host.RealHost(env={}).portal_interfaces(("gnome",)) == frozenset()     # no portal service
    service.write_text("[D-BUS Service]\n")
    assert real_host.RealHost(env={}).portal_interfaces(("gnome",)) == {"ScreenCast", "RemoteDesktop"}
    assert real_host.RealHost(env={}).portal_interfaces(("kde",)) == frozenset()


def test_the_matrix_is_measured_once_per_desktop_for_a_while(monkeypatch):
    calls = []

    class Counting(fakes.FakeHost):
        def atspi(self) -> str:
            calls.append(1)
            return "reader"
    with fakes_installed("linux-x11"):
        choose.install(Counting(env={"DISPLAY": ":1"}, reader="reader"))
        first = choose.current()
        assert choose.current() is first and choose.current(fresh=True) is not first
    assert calls and len(calls) <= 6


def test_on_linux_the_windows_and_macos_adapters_are_never_imported_and_no_portal_is_called():
    script = ("import json, sys; from engine.tools.desktop.platforms import choose; "
              "m = choose.current({'WAYLAND_DISPLAY': 'wayland-0', 'XDG_CURRENT_DESKTOP': 'GNOME'}); "
              "n = choose.current({}); "
              "print(json.dumps([m.platform, n.platform, sorted(k for k in sys.modules if k in ("
              "'engine.tools.desktop.platforms.windows', 'engine.tools.desktop.platforms.macos', 'dbus_fast', "
              "'engine.tools.desktop.screen_portal'))]))")
    done = subprocess.run([sys.executable, "-c", script], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    platform, none, imported = json.loads(done.stdout.strip().splitlines()[-1])
    assert (platform, none, imported) == ("gnome-wayland", "linux-none", [])


def test_the_doctor_row_says_it_in_numbers_only_while_the_agent_is_on():
    from types import SimpleNamespace

    from engine.maintenance.doctor_capabilities import desktop_platform_check

    off = SimpleNamespace(settings=SimpleNamespace(desktop_agent=SimpleNamespace(enabled=False)))
    on = SimpleNamespace(settings=SimpleNamespace(desktop_agent=SimpleNamespace(enabled=True)))
    assert desktop_platform_check(off) is None
    with fakes_installed("gnome-wayland"):
        row = desktop_platform_check(on)
    assert row["id"] == "desktop_platform" and row["status"] == "info"
    assert row["detail"] == ("GNOME on Wayland: 4 capabilities work, 4 not verified, 1 not here; 3 of 4 modes offered")
    with fakes_installed("linux-x11"):
        assert desktop_platform_check(on)["status"] == "ok"
