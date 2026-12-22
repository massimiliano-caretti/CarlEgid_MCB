"""
DESK-D1: the overlay drawn by CarlEgid's own GNOME Shell extension (engine/tools/desktop/overlay_gnome.py,
overlay_window.ensure, integrations/gnome-shell/carlegid-overlay@carlegid, scripts/install/install_gnome_overlay.py),
with a FAKE extension on a real Unix socket: no GNOME needed. The backend choice and the fallback to the interface's
ink (never worse than before), the message format, the hide's acknowledgement, the bar's Stop, every refusal (a
folder or socket open to others, a link, another user, a process that is not gnome-shell, another protocol: nothing
sent to it); the extension's own message checks run with node; its source never reads the screen, sends input or
reaches the network; the install script's zip and commands with a fake runner.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.tools.desktop import overlay, overlay_gnome, overlay_window

ROOT = Path(__file__).resolve().parents[4]
EXTENSION = ROOT / "integrations" / "gnome-shell" / overlay_gnome.UUID
ME = Path(f"/proc/{os.getpid()}/comm").read_text(encoding="utf-8").strip()      # the fake "shell" is this process


class FakeShell:
    """The extension's side of the socket: answers the hello, acknowledges, records every line, sends events."""

    def __init__(self, runtime: Path, proto: int = 1, uuid: str = overlay_gnome.UUID, folder_mode: int = 0o700,
                 socket_mode: int = 0o600):
        self.folder = runtime / overlay_gnome.SOCKET_DIR
        self.folder.mkdir(mode=0o700)
        self.path = self.folder / overlay_gnome.SOCKET_NAME
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(str(self.path))
        self.server.listen(2)
        os.chmod(self.path, socket_mode)
        os.chmod(self.folder, folder_mode)
        self.proto, self.uuid = proto, uuid
        self.lines: list[dict] = []
        self.conn: socket.socket | None = None
        self.seen = threading.Event()
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        try:
            conn, _ = self.server.accept()
        except OSError:
            return
        self.conn = conn
        for raw in conn.makefile("rb"):
            message = json.loads(raw)
            self.lines.append(message)
            self.seen.set()
            if message["op"] == "hello":
                self.send({"ready": 1, "proto": self.proto, "uuid": self.uuid, "version": 1})
            elif message["op"] == "quit":
                break
            else:
                self.send({"ack": message["seq"], "op": message["op"]})

    def send(self, message: dict) -> None:
        self.conn.sendall((json.dumps(message) + "\n").encode())

    def ops(self) -> list[str]:
        return [line["op"] for line in self.lines]

    def wait_for(self, count: int, timeout: float = 2.0) -> None:
        deadline = time.monotonic() + timeout
        while len(self.lines) < count and time.monotonic() < deadline:
            time.sleep(0.005)

    def close(self) -> None:
        for item in (self.conn, self.server):
            if item is not None:
                item.close()


@pytest.fixture()
def runtime():
    folder = Path(tempfile.mkdtemp(prefix="ce-ov-"))     # short: a Unix socket's path is at most 107 bytes
    os.chmod(folder, 0o700)
    yield folder
    shutil.rmtree(folder, ignore_errors=True)


@pytest.fixture(autouse=True)
def clean():
    overlay.BOARD.__init__()
    yield
    overlay.shutdown()
    overlay.BOARD.__init__()


def gnome_env(runtime: Path, **extra) -> dict:
    return {"WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0", "XDG_CURRENT_DESKTOP": "ubuntu:GNOME",
            "XDG_RUNTIME_DIR": str(runtime), **extra}


def section(mode: str = "auto"):
    return SimpleNamespace(overlay_window=mode, overlay_keys="", overlay_tray=False)


# --------------------------------------------------------------------------- #
# The choice
# --------------------------------------------------------------------------- #

def test_the_extension_is_tried_only_on_gnome_where_its_socket_is(runtime):
    env = gnome_env(runtime)
    assert "not running" in overlay_gnome.where(section(), env) and "install_gnome_overlay.py" in \
        overlay_gnome.where(section(), env)
    shell = FakeShell(runtime)
    try:
        assert overlay_gnome.where(section(), env) == ""
        assert overlay_gnome.where(section(), {**env, "WAYLAND_DISPLAY": "", "XDG_SESSION_TYPE": "x11"}) \
            .startswith("not a Wayland session")                       # X11: the proven X11 window stays the choice
        assert overlay_gnome.where(section("gnome"), {**env, "WAYLAND_DISPLAY": "", "XDG_SESSION_TYPE": "x11"}) == ""
        assert overlay_gnome.where(section(), {**env, "XDG_CURRENT_DESKTOP": "KDE"}).startswith("not a GNOME")
        assert "interface" in overlay_gnome.where(section("interface"), env)
        assert "xwayland" in overlay_gnome.where(section("xwayland"), env)
        assert "no XDG_RUNTIME_DIR" in overlay_gnome.where(section(), {**env, "XDG_RUNTIME_DIR": ""})
        assert overlay_window.where(section("gnome"), env)                # "gnome": never the X11 window
    finally:
        shell.close()


def test_ensure_draws_through_the_extension_when_it_answers(runtime, monkeypatch):
    monkeypatch.setattr(overlay_gnome, "SHELL_PROCESS", ME)
    shell = FakeShell(runtime)
    try:
        overlay_window.ensure(SimpleNamespace(desktop_agent=section()), overlay.BOARD, env=gnome_env(runtime),
                              wait=True)
        link = overlay.BOARD.window
        assert isinstance(link, overlay_gnome.Link) and link.ready and link.kind == "gnome"
        assert overlay.BOARD.x11_why == ""
        assert overlay.BOARD.snapshot()["x11"] is True                  # the interface: "drawn on your screen"
        assert overlay.ink_windows() == frozenset()                     # the shell's actors: never an X target
        overlay.BOARD.language = "en"
        overlay.BOARD.put([{"kind": "pointer", "x": 420, "y": 310, "label": {"key": overlay.CLICK,
                                                                            "params": {"name": "Send"}}}])
        shell.wait_for(3)
        draw = [line for line in shell.lines if line["op"] == "draw"][-1]
        assert set(draw) == {"op", "seq", "items", "bar"}
        assert draw["items"] == [{"kind": "pointer", "x": 420, "y": 310, "label": "Click “Send”"}]   # no id, no auto
        assert set(draw["bar"]) == {"show", "lines", "labels"} and set(draw["bar"]["labels"]) == {"clear", "stop"}
    finally:
        overlay.shutdown()
        shell.close()


def test_without_the_extension_the_interface_draws_the_ink_as_before(runtime, monkeypatch):
    settings = SimpleNamespace(desktop_agent=section())
    overlay_window.ensure(settings, overlay.BOARD, env=gnome_env(runtime), wait=True)
    assert overlay.BOARD.window is None
    assert "Wayland" in overlay.BOARD.x11_why and "not running" in overlay.BOARD.x11_why
    shell = FakeShell(runtime, proto=2)                                  # an extension of another version
    monkeypatch.setattr(overlay_gnome, "SHELL_PROCESS", ME)
    try:
        overlay_window.ensure(settings, overlay.BOARD, env=gnome_env(runtime), wait=True)
        assert overlay.BOARD.window is None and "another protocol" in overlay.BOARD.x11_why
    finally:
        shell.close()

    def never(*_args, **_kwargs):
        raise AssertionError("the extension is not tried on X11 with auto")
    monkeypatch.setattr(overlay_gnome, "start", never)
    overlay_window.ensure(settings, overlay.BOARD, env={"XDG_CURRENT_DESKTOP": "GNOME", "XDG_RUNTIME_DIR": str(runtime)},
                          wait=True)
    assert overlay.BOARD.x11_why.startswith("no X display here; not a Wayland session")


# --------------------------------------------------------------------------- #
# The link
# --------------------------------------------------------------------------- #

def test_the_link_hides_before_a_grab_and_reports_the_owners_stop(runtime):
    shell = FakeShell(runtime)
    events: list[str] = []
    link, why = overlay_gnome.Link.connect(shell.path, events.append, process=ME)
    try:
        assert why == "" and link.ready and shell.ops() == ["hello"]
        assert shell.lines[0] == {"op": "hello", "proto": 1, "seq": 1}
        overlay.BOARD.window = link
        overlay.BOARD.put([{"kind": "box", "x": 1, "y": 2, "w": 30, "h": 40}])
        assert link.shows()
        grabbed = overlay.fenced_sync(lambda: list(shell.ops()))         # the hide acknowledged BEFORE the grab
        assert grabbed[-1] == "hide"
        shell.wait_for(4)
        assert shell.ops()[-1] == "show" and link.hide_ms
        shell.send({"event": "clear", "name": "clear"})
        deadline = time.monotonic() + 2
        while not events and time.monotonic() < deadline:
            time.sleep(0.005)
        assert events == ["clear"]
        overlay.window_event(events[0])                                  # what overlay_window gives it
        assert overlay.BOARD.items == []
        before = len(shell.lines)
        overlay.BOARD.put([{"kind": "circle", "x": 5, "y": 5, "r": 9}])
        overlay.stopped()                                                # a stop: an empty draw at once
        shell.wait_for(before + 2)
        assert shell.lines[-1]["op"] == "draw" and shell.lines[-1]["items"] == []
    finally:
        link.close()
        shell.close()
    assert not link.alive()


@pytest.mark.parametrize("case", ["folder_open", "socket_open", "link", "other_process", "other_user", "proto"])
def test_every_refusal_sends_nothing(runtime, monkeypatch, case):
    shell = FakeShell(runtime, folder_mode=0o755 if case == "folder_open" else 0o700,
                      socket_mode=0o666 if case == "socket_open" else 0o600, proto=2 if case == "proto" else 1)
    path = shell.path
    if case == "link":
        path = runtime / "elsewhere"
        path.mkdir(mode=0o700)
        (path / overlay_gnome.SOCKET_NAME).symlink_to(shell.path)
        path = path / overlay_gnome.SOCKET_NAME
    if case == "other_user":
        monkeypatch.setattr(overlay_gnome, "_credentials", lambda _conn: (os.getpid(), os.getuid() + 1, 0))
    try:
        link, why = overlay_gnome.Link.connect(path, lambda _name: None, process="gnome-shell" if case ==
                                               "other_process" else ME, timeout=0.5)
        assert link is None and why
        expected = {"folder_open": "private folder", "socket_open": "private socket", "link": "private socket",
                    "other_process": "not gnome-shell", "other_user": "another user",
                    "proto": "another protocol"}[case]
        assert expected in why
        time.sleep(0.05)
        assert shell.ops() == (["hello"] if case == "proto" else [])    # refused before anything was sent
    finally:
        shell.close()


# --------------------------------------------------------------------------- #
# The extension's own source
# --------------------------------------------------------------------------- #

def test_the_extension_checks_every_line_it_receives(tmp_path):
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed: the extension's message checks are not run here")
    script = tmp_path / "check.mjs"
    script.write_text(f"""
import {{parse, cleanItems, MAX_ITEMS, PROTO}} from {json.dumps((EXTENSION / 'protocol.js').as_uri())};
const many = Array.from({{length: 40}}, (_, i) => ({{kind: 'box', x: i, y: 0, w: 5, h: 5}}));
const out = {{
  proto: PROTO,
  draw: parse(JSON.stringify({{op: 'draw', seq: 3, items: [
      {{kind: 'pointer', x: 1e9, y: 'NaN', label: 'Click\\u0007 “Send”', id: 'i1', auto: true}},
      {{kind: 'script', x: 1}}, null, {{kind: 'circle', x: 5, y: 5, r: -4}}],
    bar: {{show: true, lines: ['Guide', 7, 'x'.repeat(500)], labels: {{clear: 'Pulisci'}}}}}})),
  bad: [parse('{{'), parse('[]'), parse(JSON.stringify({{op: 'exec', seq: 1}})), parse('x'.repeat(300000))],
  hide: parse(JSON.stringify({{op: 'hide', seq: -2}})),
  capped: cleanItems(many).length, max: MAX_ITEMS,
}};
console.log(JSON.stringify(out));
""", encoding="utf-8")
    done = subprocess.run([node, str(script)], capture_output=True, text=True, timeout=60, check=True)
    out = json.loads(done.stdout)
    assert out["proto"] == overlay_gnome.PROTO
    pointer, circle = out["draw"]["items"]
    assert pointer["x"] == 20000 and pointer["y"] == 0 and pointer["label"] == "Click  “Send”"
    assert "id" not in pointer and "auto" not in pointer and circle["r"] == 0
    assert out["draw"]["bar"]["lines"] == ["Guide", "x" * 200] and out["draw"]["bar"]["labels"] == \
        {"clear": "Pulisci", "stop": "Stop"}
    assert out["bad"] == [None, None, None, None] and out["hide"] == {"op": "hide", "seq": 0}
    assert out["capped"] == out["max"] == overlay.MAX_ITEMS


def test_the_extension_only_draws():
    metadata = json.loads((EXTENSION / "metadata.json").read_text(encoding="utf-8"))
    assert metadata["uuid"] == overlay_gnome.UUID and "50" in metadata["shell-version"]
    assert "session-modes" not in metadata                           # user mode only: off on the lock screen
    source = "\n".join((EXTENSION / name).read_text(encoding="utf-8") for name in ("extension.js", "protocol.js"))
    for never in ("Soup", "Gio.Subprocess", "GLib.spawn", "SocketClient", "NetworkMonitor", "Shell.Screenshot",
                  "screenshot", "VirtualInputDevice", "create_virtual_device", "notify_key", "notify_button",
                  "Gio.DBus", "Meta.Window", "get_window_actors", "fetch(", "eval(", "Function("):
        assert never not in source, never
    assert source.count("reactive: true") == 1                       # the bar only (its Clear and Stop)
    assert "affectsInputRegion: false" in source and "get_unix_user()" in source
    assert "0o600" in source and "0o700" in source


# --------------------------------------------------------------------------- #
# The install script
# --------------------------------------------------------------------------- #

def _installer():
    from scripts.install import install_gnome_overlay

    return install_gnome_overlay


def test_the_install_script_builds_the_zip_and_installs_for_this_user(tmp_path):
    script = _installer()
    archive = script.build_zip(tmp_path / "x.zip")
    with zipfile.ZipFile(archive) as opened:
        assert sorted(opened.namelist()) == sorted(script.FILES)
    calls: list[list[str]] = []

    def runner(command):
        calls.append(command)
        code = 1 if command[:2] == ["gnome-extensions", "enable"] else 0     # not loaded yet: the next login
        out = "['ubuntu-dock@ubuntu.com']" if command[-1] == "enabled-extensions" else "false"
        return subprocess.CompletedProcess(command, code, out, "Extension does not exist")
    said: list[str] = []
    assert script.install(runner, said.append) == 0
    assert calls[0][:3] == ["gnome-extensions", "install", "--force"] and calls[0][3].endswith(".zip")
    assert ["gnome-extensions", "enable", script.UUID] in calls
    assert ["gsettings", "set", "org.gnome.shell", "enabled-extensions",
            f"['ubuntu-dock@ubuntu.com', '{script.UUID}']"] in calls
    assert any("log out" in line for line in said)
    calls.clear()
    assert script.uninstall(runner, said.append) == 0
    assert calls[:2] == [["gnome-extensions", "disable", script.UUID], ["gnome-extensions", "uninstall", script.UUID]]


def test_the_install_script_refuses_root(monkeypatch, capsys):
    script = _installer()
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    assert script.main([]) == 2 and "never with sudo" in capsys.readouterr().out
