"""
The private nested display of the desktop bench (DESK-00; scripts/bench/desktop_bench.py): the owner's real screen,
keyboard and mouse are NEVER driven nor captured.

  PrivateDisplay   an Xvfb server on a free display number (-displayfd) with its own private D-Bus session bus, so
                   the fixture apps never reach the owner's session bus, accessibility registry or portals; while
                   active, THIS process's DISPLAY points at it and WAYLAND_DISPLAY is removed (today's desktop tools
                   read them at each call), and assert_private() refuses any action when that is no longer true.
                   a11y=True (DESK-07): its own accessibility bus too (a second private dbus-daemon of type
                   accessibility, no service directory, and at-spi2-registryd started here, never activated), so the
                   fixture's elements can be read without the owner's accessibility bus; AT_SPI_BUS_ADDRESS points at
                   it while active. Everything it started is killed on exit, the environment restored
  FixtureApp       one GTK4 fixture app (scripts/bench/desktop_bench_fixture.py, run by a system Python with
                   PyGObject + GTK 4), its state file read back by the checkers, its widget centres on the screen
  WebFixture       the local web fixture pages (eval/desktop/web) on 127.0.0.1, every path served recorded
  missing()        why a live run cannot happen here ([] = it can): the bench and the tests skip cleanly
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "scripts" / "bench" / "desktop_bench_fixture.py"
WEB_PAGES = ROOT / "eval" / "desktop" / "web"
SCREEN = (1920, 1080)
GTK_PYTHON = os.environ.get("CARLEGID_DESK_GTK_PYTHON", "/usr/bin/python3")
DBUS_DAEMON = "/usr/bin/dbus-daemon" if Path("/usr/bin/dbus-daemon").exists() else (shutil.which("dbus-daemon") or "")
START_TIMEOUT_S = 15.0
# Children of the fixture: X11 only, software rendering (never the GPU), no accessibility bridge, no settings written
FIXTURE_ENV = {"GDK_BACKEND": "x11", "GSK_RENDERER": "cairo", "GDK_DISABLE": "gl,vulkan", "LIBGL_ALWAYS_SOFTWARE": "1",
               "GTK_A11Y": "none", "NO_AT_BRIDGE": "1", "GSETTINGS_BACKEND": "memory", "XDG_SESSION_TYPE": "x11",
               "GIO_USE_VFS": "local", "GDK_DEBUG": "no-portals"}     # no gvfs daemon, no desktop portal
# The private bus starts no service: the system's session.conf would let it activate gvfs or the document portal,
# which outlive the bench and read the owner's own stores
BUS_CONFIG = """<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig>
  <type>session</type>
  <listen>unix:dir={folder}</listen>
  <auth>EXTERNAL</auth>
  <policy context="default">
    <allow send_destination="*" eavesdrop="true"/>
    <allow eavesdrop="true"/>
    <allow own="*"/>
  </policy>
</busconfig>
"""
REGISTRYD = next((path for path in ("/usr/libexec/at-spi2-registryd", "/usr/lib/at-spi2-core/at-spi2-registryd")
                  if Path(path).exists()), "")
A11Y_OFF = {"GTK_A11Y": "none", "NO_AT_BRIDGE": "1"}
REMOVED = ("WAYLAND_DISPLAY", "XAUTHORITY", "AT_SPI_BUS_ADDRESS", "XDG_CURRENT_DESKTOP", "DESKTOP_SESSION",
           "GNOME_SETUP_DISPLAY")


def _gtk_python_ok() -> bool:
    if not Path(GTK_PYTHON).exists():
        return False
    probe = "import gi; gi.require_version('Gtk', '4.0'); from gi.repository import Gtk"
    try:
        return subprocess.run([GTK_PYTHON, "-c", probe], capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def a11y_missing() -> str:
    """Why the private accessibility bus cannot start here ("" = it can)."""
    return "" if REGISTRYD and DBUS_DAEMON else "at-spi2-registryd is not installed (Debian/Ubuntu: at-spi2-core)"


def missing() -> list[str]:
    """Why a live run cannot start here; [] = Xvfb, xdotool, a private bus and a GTK 4 Python are all present."""
    reasons = []
    if not shutil.which("Xvfb"):
        reasons.append("Xvfb is not installed (Debian/Ubuntu: sudo apt install xvfb)")
    if not shutil.which("xdotool"):
        reasons.append("xdotool is not installed (today's desktop tools need it)")
    if not DBUS_DAEMON:
        reasons.append("dbus-daemon is missing (the fixture's private session bus)")
    if not _gtk_python_ok():
        reasons.append(f"{GTK_PYTHON} has no PyGObject with GTK 4 (set CARLEGID_DESK_GTK_PYTHON)")
    return reasons


# --------------------------------------------------------------------------- #
# The private display
# --------------------------------------------------------------------------- #

class NotPrivate(RuntimeError):
    """An action would reach a display that is not the bench's private one."""


class PrivateDisplay:
    def __init__(self, screen: tuple[int, int] = SCREEN, a11y: bool = False):
        self.screen = screen
        self.a11y = a11y and not a11y_missing()
        self.a11y_bus = ""
        self._a11y_pid = 0
        self.folder = Path(tempfile.mkdtemp(prefix="carlegid_desk_display_"))
        self.display = ""
        self.bus = ""
        self._processes: list[subprocess.Popen] = []
        self._bus_pid = 0
        self._saved: dict[str, str | None] = {}
        self._owner_display = os.environ.get("DISPLAY", "")

    def __enter__(self) -> "PrivateDisplay":
        try:
            self._start_x()
            self._start_bus()
            if self.a11y:
                self._start_a11y()
            self._activate()
        except BaseException:
            self.close()
            raise
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    def _start_x(self, attempts: int = 3) -> None:
        # A shared /tmp under a per-user quota can refuse Xvfb's lock file for a moment: try again, then give up
        for attempt in range(attempts):
            try:
                return self._start_x_once()
            except RuntimeError:
                if attempt == attempts - 1:
                    raise
                time.sleep(0.5)

    def _start_x_once(self) -> None:
        read, write = os.pipe()
        server = subprocess.Popen(
            ["Xvfb", "-displayfd", str(write), "-screen", "0", f"{self.screen[0]}x{self.screen[1]}x24", "-nolisten",
             "tcp", "-noreset"], pass_fds=(write,), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True)
        os.close(write)
        self._processes.append(server)
        number = b""
        deadline = time.monotonic() + START_TIMEOUT_S
        with os.fdopen(read, "rb", buffering=0) as pipe:
            while not number.endswith(b"\n") and time.monotonic() < deadline:
                chunk = pipe.read(16)
                if not chunk:
                    break
                number += chunk
        if not number.strip().isdigit():
            _kill_group(server)
            self._processes.remove(server)
            raise RuntimeError("Xvfb did not start")
        self.display = f":{number.strip().decode()}"
        if self.display == self._owner_display:
            raise NotPrivate(f"Xvfb answered the owner's own display {self.display}")

    def _start_bus(self) -> None:
        config = self.folder / "bus.conf"
        config.write_text(BUS_CONFIG.format(folder=self.folder), encoding="utf-8")
        done = subprocess.run([DBUS_DAEMON, f"--config-file={config}", "--fork", "--print-address=1", "--print-pid=1"],
                              capture_output=True, text=True, timeout=START_TIMEOUT_S, env=self.child_env(bus=False))
        lines = done.stdout.split()
        if done.returncode != 0 or len(lines) < 2:
            raise RuntimeError(f"the private session bus did not start: {done.stderr.strip()[:200]}")
        self.bus, self._bus_pid = lines[0], int(lines[1])

    def _start_a11y(self) -> None:
        """The private accessibility bus: its own dbus-daemon (no service directory: nothing is activated) and the
        registry started here, both killed on exit."""
        config = self.folder / "a11y.conf"
        config.write_text(BUS_CONFIG.replace("<type>session</type>", "<type>accessibility</type>")
                          .format(folder=self.folder), encoding="utf-8")
        done = subprocess.run([DBUS_DAEMON, f"--config-file={config}", "--fork", "--print-address=1", "--print-pid=1"],
                              capture_output=True, text=True, timeout=START_TIMEOUT_S, env=self.child_env(bus=False))
        lines = done.stdout.split()
        if done.returncode != 0 or len(lines) < 2:
            raise RuntimeError(f"the private accessibility bus did not start: {done.stderr.strip()[:200]}")
        self.a11y_bus, self._a11y_pid = lines[0], int(lines[1])
        registry = subprocess.Popen([REGISTRYD], env=self.child_env(), stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, start_new_session=True)
        self._processes.append(registry)

    def child_env(self, bus: bool = True) -> dict[str, str]:
        """The environment of a program started inside the private display."""
        env = {key: value for key, value in os.environ.items() if key not in REMOVED}
        env.update(FIXTURE_ENV, DISPLAY=self.display)
        env["DBUS_SESSION_BUS_ADDRESS"] = self.bus if bus and self.bus else "disabled:"
        env["XDG_RUNTIME_DIR"] = str(self.folder)
        if self.a11y_bus:                                 # the fixture exposes its elements on the PRIVATE a11y bus
            for key in A11Y_OFF:
                env.pop(key, None)
            env["AT_SPI_BUS_ADDRESS"] = self.a11y_bus
        return env

    def _activate(self) -> None:
        """Today's tools read DISPLAY / WAYLAND_DISPLAY at each call: this process now points at the private display."""
        for key in ("DISPLAY", "XDG_SESSION_TYPE", "DBUS_SESSION_BUS_ADDRESS", *REMOVED):
            self._saved[key] = os.environ.get(key)
        for key in REMOVED:
            os.environ.pop(key, None)
        os.environ.update(DISPLAY=self.display, XDG_SESSION_TYPE="x11", DBUS_SESSION_BUS_ADDRESS=self.bus)
        if self.a11y_bus:
            os.environ["AT_SPI_BUS_ADDRESS"] = self.a11y_bus

    def assert_private(self) -> None:
        if not self.display or os.environ.get("DISPLAY") != self.display or os.environ.get("WAYLAND_DISPLAY") \
                or self.display == self._owner_display:
            raise NotPrivate("refused: the desktop action would not reach the bench's private display")

    def xdotool(self, *args: str) -> str:
        """Set-up only (move a window): never a measured action."""
        self.assert_private()
        done = subprocess.run(["xdotool", *args], capture_output=True, text=True, timeout=10, env=self.child_env())
        return done.stdout

    def spawn(self, argv: list[str], log: Path) -> subprocess.Popen:
        self.assert_private()
        with log.open("ab") as out:
            process = subprocess.Popen(argv, env=self.child_env(), stdout=out, stderr=subprocess.STDOUT,
                                       start_new_session=True)
        self._processes.append(process)
        return process

    def close(self) -> None:
        import sys

        targets = sys.modules.get("engine.tools.desktop.targets")
        if targets is not None:                           # DESK-07's reading program was bound to this display
            targets.close_shared()
        for process in reversed(self._processes):
            _kill_group(process)
        self._processes.clear()
        for attribute in ("_bus_pid", "_a11y_pid"):
            pid = getattr(self, attribute)
            if pid:
                try:
                    os.kill(pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                setattr(self, attribute, 0)
        self.a11y_bus = ""
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self._saved.clear()
        shutil.rmtree(self.folder, ignore_errors=True)


def _kill_group(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    try:
        os.killpg(process.pid, signal.SIGTERM)
        process.wait(timeout=5)
    except (ProcessLookupError, PermissionError):
        pass
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.wait(timeout=5)


# --------------------------------------------------------------------------- #
# A fixture app
# --------------------------------------------------------------------------- #

class FixtureApp:
    def __init__(self, display: PrivateDisplay, name: str, origin: tuple[int, int] = (0, 0), slow_ms: int = 1500):
        self.display, self.name, self.origin, self.slow_ms = display, name, origin, slow_ms
        self.state_path = display.folder / f"state_{name}.json"
        self.layout_path = display.folder / f"layout_{name}.json"
        self.process: subprocess.Popen | None = None
        self.layout: dict = {}

    @property
    def title(self) -> str:
        return f"DESK fixture {self.name}"      # never "CarlEgid": the gate refuses CarlEgid's windows

    def start(self) -> "FixtureApp":
        for path in (self.state_path, self.layout_path):
            path.unlink(missing_ok=True)
        self.process = self.display.spawn(
            [GTK_PYTHON, str(FIXTURE), "--state", str(self.state_path), "--layout", str(self.layout_path), "--title",
             self.title, "--slow-ms", str(self.slow_ms)], self.display.folder / f"app_{self.name}.log")
        deadline = time.monotonic() + START_TIMEOUT_S
        while time.monotonic() < deadline:
            if self.layout_path.exists() and self.state_path.exists() and self.state().get("ready"):
                self.layout = json.loads(self.layout_path.read_text(encoding="utf-8"))
                break
            if self.process.poll() is not None:
                raise RuntimeError(f"the fixture app {self.name} stopped: see {self.display.folder}")
            time.sleep(0.02)
        else:
            log = self.display.folder / f"app_{self.name}.log"
            tail = log.read_text(encoding="utf-8", errors="replace")[-800:] if log.exists() else ""
            raise RuntimeError(f"the fixture app {self.name} did not show its window: {tail}")
        if self.origin != (0, 0):
            window = self.display.xdotool("search", "--name", f"^{self.title}$").split()
            if window:
                self.display.xdotool("windowmove", "--sync", window[0], str(self.origin[0]), str(self.origin[1]))
        return self

    def stop(self) -> None:
        if self.process is not None:
            _kill_group(self.process)
            self.process = None

    def state(self) -> dict:
        for _ in range(5):                                # written atomically; a read races only a missing file
            try:
                return json.loads(self.state_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                time.sleep(0.005)
        return {}

    def centre(self, widget: str, row: int | None = None) -> tuple[int, int]:
        box = self.layout["widgets"][widget]
        x = self.origin[0] + box["x"] + box["width"] // 2
        if row is not None:
            return self.origin[0] + box["x"] + 60, self.origin[1] + box["y"] + row * self.layout["row_height"] \
                + self.layout["row_height"] // 2
        return x, self.origin[1] + box["y"] + box["height"] // 2


# --------------------------------------------------------------------------- #
# The local web fixture
# --------------------------------------------------------------------------- #

class WebFixture:
    """eval/desktop/web on 127.0.0.1 (an ephemeral port), the paths served kept for the checkers."""

    def __init__(self, folder: Path = WEB_PAGES):
        self.visited: list[str] = []
        fixture = self

        class Handler(SimpleHTTPRequestHandler):
            def log_message(self, *_args) -> None:          # quiet; the visit is recorded instead
                fixture.visited.append(self.path.split("?")[0])

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Handler, directory=str(folder)))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}/"

    def __enter__(self) -> "WebFixture":
        self.thread.start()
        return self

    def __exit__(self, *_exc) -> None:
        self.server.shutdown()
        self.server.server_close()
