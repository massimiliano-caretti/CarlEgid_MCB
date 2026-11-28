"""
The owner's maintenance and device routes typed by AR-13 wave 4 that the other tests do not reach with a 200 (CarlEgid's
gender, the trash, the client configurations and their check, the release of idle components, the packages' item list
and review, Web Push, camera settings, security cameras, Home Assistant, the speech model download and voice
commands): called through the real engine under the response-contract guard (tests/support/response_contract_guard.py),
so a model that would change an answer, or an answer its model rejects, fails the test at teardown.
"""

from __future__ import annotations

import io
import zipfile

import httpx
from fastapi.testclient import TestClient


def _ok(response):
    assert response.status_code == 200, (response.request.url, response.status_code, response.text[:300])
    return response.json()


def _client():
    from engine.main import create_app

    return TestClient(create_app(), client=("127.0.0.1", 50000))        # the owner, from this computer


def test_gender_and_trash_answer_unchanged(isolated_settings):
    with _client() as client:
        view = _ok(client.get("/api/assistant/gender"))
        assert view["chosen"] is False and "machine" in view["choices"]
        assert _ok(client.put("/api/assistant/gender", json={"gender": "machine"})) == \
            {**view, "gender": "machine", "chosen": True}
        assert _ok(client.get("/api/trash"))["entries"] == []
        assert _ok(client.post("/api/trash/empty")) == {"removed": 0}


def test_client_configs_probe_and_release_answer_unchanged(isolated_settings, monkeypatch):
    from engine.api.routes.system import health as routes_health

    def models(request):
        return httpx.Response(200, json={"data": [{"id": "carlegid"}]})

    monkeypatch.setattr(routes_health, "PROBE_TRANSPORT", httpx.MockTransport(models))
    with _client() as client:
        configs = _ok(client.get("/api/system/client-configs"))
        assert configs["clients"] and configs["revealed"] is False
        probe = _ok(client.post("/api/system/client-configs/test", json={"model": "carlegid"}))
        assert probe["ok"] is True and probe["status"] == 200
        assert all({"name", "freed"} <= set(item) for item in _ok(client.post("/api/system/release"))["released"])


def test_package_items_and_review_answer_unchanged(isolated_settings):
    with _client() as client:
        _ok(client.post("/api/prompts", json={"name": "greet", "text": "Hello {{name}}"}))
        assert any(item["name"] == "greet" for item in _ok(client.get("/api/packages/items"))["prompt"])
        exported = client.post("/api/packages/export", json={"name": "kit", "items": [{"kind": "prompt", "name": "greet"}]})
        assert exported.status_code == 200 and zipfile.is_zipfile(io.BytesIO(exported.content))
        review = _ok(client.post("/api/packages/inspect", files={"file": ("kit.carlegid.zip", exported.content)}))
        assert review["review_id"] and review["items"][0]["conflict"] is True


def test_push_routes_answer_unchanged(isolated_settings, monkeypatch):
    subscription = {"endpoint": "https://push.example.com/device-1", "keys": {"p256dh": "key", "auth": "secret"}}
    with _client() as client:
        push = client.app.state.services.push
        key = _ok(client.get("/api/push/key"))
        assert isinstance(key["available"], bool)
        assert _ok(client.post("/api/push/subscribe", json={"subscription": subscription})) == {"ok": True, "devices": 1}

        async def delivered(user_id, title, body, conversation_id=None):           # no push service is contacted
            return 1

        monkeypatch.setattr(push, "send", delivered)
        assert _ok(client.post("/api/push/test")) == {"delivered": 1}
        assert _ok(client.post("/api/push/unsubscribe", json={"endpoint": subscription["endpoint"]})) == {"ok": True}


def test_camera_settings_cameras_and_home_assistant_answer_unchanged(isolated_settings):
    with _client() as client:
        settings = _ok(client.get("/api/camera/settings"))
        assert isinstance(settings["frame_max_px"], int) and isinstance(settings["highlight_boxes"], bool)
        assert _ok(client.get("/api/cameras"))["cameras"] == []
        state = _ok(client.get("/api/homeassistant"))
        assert state["token_set"] is False and state["local"] is None
        saved = _ok(client.put("/api/homeassistant", json={"url": "http://127.0.0.1:8123", "verify_tls": False}))
        assert saved["url"].startswith("http://127.0.0.1") and saved["local"] is True
        assert _ok(client.put("/api/homeassistant/token", json={"token": "a" * 40}))["token_set"] is True
        assert _ok(client.delete("/api/homeassistant/token"))["url"] == saved["url"]


def test_speech_model_download_and_override_answer_unchanged(isolated_settings, monkeypatch):
    with _client() as client:
        services = client.app.state.services
        monkeypatch.setattr(services.stt, "fast_model_on_disk", lambda: True)          # nothing is downloaded
        assert _ok(client.post("/api/speech/model/download")) == {"ok": True, "downloaded": False}
        chat = _ok(client.post("/api/conversations", json={}))["id"]
        slower = _ok(client.post("/api/speech/override", json={"conversation_id": chat, "command": "slower"}))
        assert slower["speech_override"]["speed"] < 1
        assert _ok(client.post("/api/speech/override", json={"conversation_id": chat, "command": "reset"})) == \
            {"speech_override": {}}


def test_home_safety_state_arming_and_test_alert_answer_unchanged(isolated_settings):
    from engine.assistant.home_safety import monitor

    monitor.forget()
    with _client() as client:
        state = _ok(client.get("/api/home-safety"))
        assert state["enabled"] is False and state["armed"] is False and state["last"] == []
        assert client.put("/api/home-safety/armed", json={"armed": True}).status_code == 409       # off: refused
        assert client.post("/api/home-safety/test-alert").status_code == 409
        client.app.state.services.settings.home_safety.enabled = True
        armed = _ok(client.put("/api/home-safety/armed", json={"armed": True}))
        assert armed["armed"] is True and armed["last"][0]["decision"] == "armed"
        alert = _ok(client.post("/api/home-safety/test-alert"))
        assert alert["status"] == "not_configured" and alert["sent"] == [] and alert["message_key"]
        assert _ok(client.put("/api/home-safety/armed", json={"armed": False}))["armed"] is False
