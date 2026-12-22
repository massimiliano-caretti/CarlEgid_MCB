"""
DESK-05's overlay routes (engine/api/routes/system/desktop_overlay.py): 404 while desktop_agent.enabled or .overlay is
off (nothing imported); the local owner reads the ink and the state (a long poll that answers at the next change),
clears one item or all, sets the execution speed (never the model), shows or hides the bar, stops the desktop agent
from the bar and tells which fence the interface honoured; from the network: no account 401, a user 403, even an
admin account 403 (the desktop is controlled from this computer only).
"""

from __future__ import annotations

import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from engine.api.errors import install_error_handlers
from engine.api.network_gate import NetworkGateMiddleware
from engine.api.routes.system import desktop_capture, desktop_overlay
from tests.unit.api.test_web_contracts_owner_devices import _client, _ok

PATH = "/api/system/desktop-agent/overlay"
LAN = ("192.168.1.50", 50001)
TOKENS = {"admin-token": {"id": "u1", "role": "admin"}, "user-token": {"id": "u2", "role": "user"}}
ROOT = Path(__file__).resolve().parents[5]


@pytest.fixture(autouse=True)
def clean():
    yield
    overlay = sys.modules.get("engine.tools.desktop.overlay")
    if overlay is not None:
        overlay.BOARD.__init__()


def _on(owner):
    section = owner.app.state.services.settings.desktop_agent
    section.enabled = True
    section.overlay = True
    return section


def test_off_by_default_nothing_answers_and_nothing_is_imported(isolated_settings):   # its env: the probe's too
    probe = """
import sys
from tests.unit.api.test_web_contracts_owner_devices import _client
with _client() as owner:
    codes = [owner.get("/api/system/desktop-agent/overlay").status_code,
             owner.delete("/api/system/desktop-agent/overlay/ink").status_code,
             owner.put("/api/system/desktop-agent/overlay/speed", json={"speed": "fast"}).status_code]
    owner.app.state.services.settings.desktop_agent.enabled = True
    codes.append(owner.get("/api/system/desktop-agent/overlay").status_code)
print(codes, [name for name in sys.modules if name.startswith("engine.tools.desktop.overlay")])
"""
    done = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, cwd=ROOT, timeout=120)
    assert done.returncode == 0, done.stderr[-2000:]
    assert done.stdout.strip().splitlines()[-1] == "[404, 404, 404, 404] []"


def test_the_owner_reads_clears_and_sets_the_speed(isolated_settings):
    from engine.tools.desktop import overlay

    with _client() as owner:
        _on(owner)
        state = _ok(owner.get(PATH))
        assert state["items"] == [] and state["status"]["speed"] == "balanced"
        assert state["speeds"] == ["deliberate", "balanced", "fast"]
        assert state["keys"] == {"clear": "ctrl+alt+k", "bar": "ctrl+alt+b"}
        ids = overlay.BOARD.put([{"kind": "pointer", "x": 10, "y": 20}, {"kind": "box", "x": 1, "y": 2, "w": 3, "h": 4},
                                 {"kind": "nonsense", "x": 0, "y": 0}])
        assert len(ids) == 2 and len(_ok(owner.get(PATH))["items"]) == 2
        assert [item["id"] for item in _ok(owner.delete(f"{PATH}/ink/{ids[0]}"))["items"]] == [ids[1]]
        assert owner.delete(f"{PATH}/ink/{ids[0]}").status_code == 404
        assert _ok(owner.delete(f"{PATH}/ink"))["items"] == []
        assert _ok(owner.put(f"{PATH}/speed", json={"speed": "deliberate"}))["status"]["speed"] == "deliberate"
        assert owner.put(f"{PATH}/speed", json={"speed": "reckless"}).status_code == 422
        assert _ok(owner.put(f"{PATH}/bar", json={"show": False}))["status"]["bar"] is False
        settings = owner.app.state.services.settings
        assert settings.desktop_agent.overlay_speed == "balanced"          # the speed is the session's, not a setting
        assert not hasattr(settings.desktop_agent, "overlay_model")       # and never the model's choice


def test_the_long_poll_answers_at_the_next_change(isolated_settings):
    from engine.tools.desktop import overlay

    with _client() as owner:
        _on(owner)
        version = _ok(owner.get(PATH))["version"]
        started = time.monotonic()
        quiet = _ok(owner.get(PATH, params={"since": version, "wait": 0.3}))
        assert quiet["version"] == version and time.monotonic() - started >= 0.25
        threading.Timer(0.2, lambda: overlay.BOARD.put([{"kind": "note", "x": 5, "y": 5, "text": "x"}])).start()
        started = time.monotonic()
        moved = _ok(owner.get(PATH, params={"since": version, "wait": 10, "lang": "it"}))
        assert moved["version"] > version and moved["items"][0]["kind"] == "note"
        assert time.monotonic() - started < 5
        assert overlay.BOARD.language == "it"


def test_the_interface_honours_the_fence_and_stop_clears(isolated_settings, monkeypatch):
    from engine.tools.desktop import overlay
    from engine.tools.desktop import stop as desktop_stop

    with _client() as owner:
        _on(owner)
        _ok(owner.put(f"{PATH}/view", json={"visible": True}))
        assert overlay._browser_shows()
        with overlay.BOARD.lock:
            overlay.BOARD.fence = 3
        assert _ok(owner.put(f"{PATH}/view", json={"visible": True, "fence": 3}))["fence"] == 3
        assert overlay.BOARD.browser["fence"] == 3
        tripped = []

        class Switch:
            def trip(self, source):
                tripped.append(source)
                overlay.stopped()

        monkeypatch.setattr(desktop_stop, "switch_for", lambda desktop: Switch())
        overlay.BOARD.put([{"kind": "pointer", "x": 1, "y": 1}])
        state = _ok(owner.post(f"{PATH}/stop"))
        assert tripped == ["button"] and state["items"] == []
        assert state["status"]["last"]["key"] == overlay.STOPPED


def test_switched_off_while_running_the_ink_goes(isolated_settings):
    from engine.tools.desktop import overlay

    with _client() as owner:
        section = _on(owner)
        _ok(owner.get(PATH))
        overlay.BOARD.put([{"kind": "pointer", "x": 1, "y": 1}])
        section.overlay = False
        assert owner.get(PATH).status_code == 404
        assert overlay.BOARD.items == []


def lan_app() -> FastAPI:
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(desktop_capture.router)
    app.include_router(desktop_overlay.router)
    app.add_middleware(NetworkGateMiddleware, interface_port=8781, lan_access=True)
    app.state.services = SimpleNamespace(users=SimpleNamespace(user_for_token=lambda token: TOKENS.get(token or "")),
                                         settings=SimpleNamespace(desktop_agent=SimpleNamespace(enabled=True,
                                                                                                overlay=True)))
    return app


@pytest.mark.parametrize("method, path, body", [
    ("get", PATH, None), ("delete", f"{PATH}/ink", None), ("delete", f"{PATH}/ink/i1", None),
    ("put", f"{PATH}/speed", {"speed": "fast"}), ("put", f"{PATH}/bar", {"show": True}),
    ("post", f"{PATH}/stop", None), ("put", f"{PATH}/view", {"visible": True})])
def test_only_the_local_owner(method, path, body):
    lan = TestClient(lan_app(), client=LAN)
    call = getattr(lan, method)
    kwargs = {"json": body} if body is not None else {}
    assert call(path, **kwargs).status_code == 401                                          # no account: the gate
    for token in ("user-token", "admin-token"):                                             # never from the network
        assert call(path, headers={"Authorization": f"Bearer {token}"}, **kwargs).status_code == 403
