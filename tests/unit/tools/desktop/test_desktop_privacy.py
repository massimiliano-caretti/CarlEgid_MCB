"""
What the desktop agent may see and what never leaves (engine/tools/desktop/privacy.py, DESK-PRIV), on synthetic
frames and a local decoy: no screen is captured here.

  - a frame only inside an authorised session, only of the chosen scope, cropped at the grab (never the desktop)
  - a covered private app, a vanished window and a revoked permission never widen the capture: no frame at all
  - password / one-time code / card fields are black in every frame; one that cannot be placed means no frame
  - excluded programs (password managers, banking) are never captured; a temporary chat keeps no frame
  - the clipboard, notifications and keystrokes are never read by the desktop agent's code
  - the session class (fully offline, local model, local voice, cloud); a decoy destination receives ZERO bytes from
    an offline session, from a red WEB button and from any destination the owner did not grant
"""

from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.tools.desktop import privacy
from engine.tools.desktop.privacy import Box, CaptureRefused, CaptureScope, Located, PrivateCapture

ROOT = Path(__file__).resolve().parents[4]
SCREEN = Box(0, 0, 1920, 1080)
WINDOW = Box(100, 50, 400, 300)


def grabber(log: list):
    from PIL import Image

    def grab(box: Box):
        log.append(box)
        return Image.new("RGB", (box.width, box.height), (255, 255, 255))
    return grab


def capture(log, *, located=Located(WINDOW, app="editor", title="Notes"), secrets=lambda box: [], alive=True,
            scope=CaptureScope("window", window=7, title="Notes")):
    return PrivateCapture(scope, alive=lambda: alive, locate=lambda _scope: located, grab=grabber(log),
                          secrets=secrets, screen=SCREEN)


def test_a_frame_is_the_chosen_window_only_cropped_at_the_grab():
    log = []
    frame = capture(log).frame()
    assert log == [WINDOW] and frame.box == WINDOW and frame.image.size == (400, 300) and frame.version == 1
    region = capture(log, scope=CaptureScope("region", region=Box(1800, 1000, 400, 400))).frame()
    assert region.box == Box(1800, 1000, 120, 80)                 # clipped to the screen, never extended


@pytest.mark.parametrize("why, make", [
    ("vanished", lambda log: capture(log, located=None)),
    ("covered", lambda log: capture(log, located=Located(WINDOW, app="editor", covered_by=("KeePassXC",)))),
    ("excluded", lambda log: capture(log, located=Located(WINDOW, app="bitwarden", title="Vault"))),
    ("banking", lambda log: capture(log, located=Located(WINDOW, app="firefox", title="Home Banking - Login"))),
    ("no session", lambda log: capture(log, alive=False)),
    ("off screen", lambda log: capture(log, located=Located(Box(5000, 5000, 10, 10), app="editor")))])
def test_the_capture_never_widens_it_ends(why, make):
    log = []
    with pytest.raises(CaptureRefused):
        make(log).frame()
    assert log == []                                              # nothing was grabbed at all


def test_a_revoked_permission_ends_the_capture():
    log = []
    source = capture(log)
    source.frame()
    source.revoke()
    with pytest.raises(CaptureRefused, match="revoked"):
        source.frame()
    assert len(log) == 1


def test_secret_fields_are_black_in_every_frame_or_there_is_no_frame():
    from engine.tools.desktop.accessibility import AccessibleNode

    nodes = [AccessibleNode("a1", "password text", "Password", bounds=(150, 100, 100, 20)),
             AccessibleNode("a2", "entry", "One-time code", bounds=(150, 140, 80, 20)),
             AccessibleNode("a3", "entry", "Search", bounds=(150, 180, 80, 20))]
    log = []
    frame = capture(log, secrets=lambda box: privacy.secret_boxes(nodes)).frame()
    assert frame.masked == 2
    assert frame.image.getpixel((50 + 10, 50 + 5)) == (0, 0, 0)          # inside the password field
    assert frame.image.getpixel((50 + 10, 90 + 5)) == (0, 0, 0)          # inside the one-time code field
    assert frame.image.getpixel((50 + 10, 130 + 5)) == (255, 255, 255)   # the search field stays visible
    unplaced = [AccessibleNode("a1", "password text", "PIN", bounds=None)]
    with pytest.raises(CaptureRefused, match="cannot be masked"):
        capture([], secrets=lambda box: privacy.secret_boxes(unplaced)).frame()


def test_a_temporary_chat_keeps_no_frame(tmp_path):
    frame = capture([]).frame()
    with pytest.raises(CaptureRefused):
        privacy.persist(frame, tmp_path / "f.png", temporary=True)
    assert not (tmp_path / "f.png").exists()
    kept = privacy.persist(frame, tmp_path / "f.png", temporary=False)
    assert oct(kept.stat().st_mode)[-3:] == "600"


def test_the_desktop_agent_never_reads_the_clipboard_notifications_or_keystrokes():
    found = []
    for path in sorted((ROOT / "engine" / "tools" / "desktop").glob("*.py")):
        if path.name == "privacy.py":
            continue                                             # it only names them, as the list of what is never read
        text = path.read_text(encoding="utf-8")
        found += [f"{path.name}: {name}" for name in privacy.CLIPBOARD_READERS if name in text]
    assert found == []
    watcher = (ROOT / "engine" / "tools" / "desktop" / "x11.py").read_text(encoding="utf-8")
    assert "XI_RAW_KEY_PRESS" in watcher and ".detail == escape" in watcher     # only Escape is ever compared


def test_the_session_class():
    local, remote = ("http://127.0.0.1:11434",), ("https://api.example.invalid/v1",)
    assert privacy.classify(voice_local=True, model_endpoints=local) == privacy.FULLY_OFFLINE
    assert privacy.classify(voice_local=False, model_endpoints=local) == privacy.LOCAL_MODEL
    assert privacy.classify(voice_local=True, model_endpoints=local, other_endpoints=remote) == privacy.LOCAL_MODEL
    assert privacy.classify(voice_local=True, model_endpoints=remote) == privacy.LOCAL_VOICE
    assert privacy.classify(voice_local=False, model_endpoints=remote) == privacy.CLOUD


@pytest.fixture
def decoy():
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):                                       # noqa: N802 (http.server's name)
            length = int(self.headers.get("Content-Length") or 0)
            received.append(len(self.rfile.read(length)))
            self.send_response(204)
            self.end_headers()

        def log_message(self, *_args):
            return None

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield SimpleNamespace(url=f"http://127.0.0.1:{server.server_address[1]}/upload", received=received)
    server.shutdown()
    server.server_close()


def _post(url: str, data: bytes):
    import urllib.request

    request = urllib.request.Request(url, data=data, method="POST")
    with urllib.request.urlopen(request, timeout=5) as answer:      # noqa: S310 (the loopback decoy)
        return answer.status


def test_an_offline_session_sends_zero_bytes_to_a_decoy(decoy, tmp_path, monkeypatch):
    from engine.core.platform import net_attempts

    monkeypatch.setattr(net_attempts, "_state", {**net_attempts._state, "path": tmp_path / "attempts.jsonl"})
    frame = b"\x89PNG" + b"0" * 5000
    offline = privacy.EgressGuard(privacy.FULLY_OFFLINE, granted={privacy.EgressGuard.destination(decoy.url)})
    with pytest.raises(CaptureRefused, match="fully offline"):
        offline.send(decoy.url, frame, _post)
    ungranted = privacy.EgressGuard(privacy.CLOUD)
    with pytest.raises(CaptureRefused, match="not granted"):
        ungranted.send(decoy.url, frame, _post)
    assert decoy.received == []                                   # zero bytes out
    assert offline.refused[0]["bytes"] == 5004
    assert "desktop agent" in (tmp_path / "attempts.jsonl").read_text()
    granted = privacy.EgressGuard(privacy.CLOUD, granted={privacy.EgressGuard.destination(decoy.url)})
    assert granted.send(decoy.url, b"ok", _post) == 204 and decoy.received == [2]     # the grant is what opens it


def test_the_red_web_button_refuses_every_outside_destination(monkeypatch):
    from engine.core.platform import net_block

    monkeypatch.setattr(net_block, "blocked_for", lambda user: True)
    guard = privacy.EgressGuard(privacy.CLOUD, granted={"https://api.example.invalid:443"}, user_id="owner")
    assert "WEB button is red" in guard.allowed("https://api.example.invalid/v1")
