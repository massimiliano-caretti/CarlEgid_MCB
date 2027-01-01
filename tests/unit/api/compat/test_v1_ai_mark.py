"""
LC-1 on the network side: the /v1 answers keep the "AI-generated" mark (images: written AFTER the JPEG / WEBP
encoding, which drops all metadata; speech: the WAV / MP3), the owner's switch (Settings > Generated media,
/api/media/ai-mark: owner only) leaves only his own answers unmarked, and a network user's are always marked.
"""

from __future__ import annotations

import base64
import io

import pytest
from fastapi.testclient import TestClient

from engine.storage.ai_mark_formats import DIGITAL_SOURCE_TYPE
from tests.unit.api.compat.test_v1_endpoints import FakeTts, comfy_runs  # noqa: F401 - fixture
from tests.unit.llm.catalogue.test_api_compat import app_client  # noqa: F401 - fixture

Image = pytest.importorskip("PIL.Image")
MARK = DIGITAL_SOURCE_TYPE.encode()


def _picture(body: dict) -> bytes:
    return base64.b64decode(body["data"][0]["b64_json"])


def _lan_key(app) -> dict:
    from tests.unit.security.auth.test_keys_api_keys import bearer

    lan = TestClient(app, client=("192.168.1.50", 50001))
    token = lan.post("/api/auth/register", json={"username": "lan_mark", "password": "segreta123-test-passphrase"}).json()["token"]
    created = lan.post("/api/api-keys", json={"name": "k", "scope": "full"},
                       headers={"Authorization": f"Bearer {token}"})
    assert created.status_code == 200, created.text
    return bearer(created.json()["key"])


@pytest.mark.parametrize("output_format", ["png", "jpeg", "webp"])
def test_v1_images_keep_the_mark_after_their_encoding(app_client, comfy_runs, output_format):
    body = app_client.post("/v1/images/generations", json={"prompt": "a fox", "response_format": "b64_json",
                                                           "output_format": output_format}).json()
    picture = _picture(body)
    assert MARK in picture
    with Image.open(io.BytesIO(picture)) as image:
        assert image.format.lower() == output_format and image.size == (1, 1)


def test_the_switch_is_the_owners_and_never_covers_a_network_user(app_client, comfy_runs, monkeypatch):
    from engine.app.launch import config_file
    from engine.core.settings.config_files import local_config_path

    app = app_client.app_ref
    settings = app.state.services.settings
    assert app_client.get("/api/media/ai-mark").json() == {"on": True}
    lan = TestClient(app, client=("192.168.1.50", 50001))
    key = _lan_key(app)
    assert lan.put("/api/media/ai-mark", json={"on": False}, headers=key).status_code in (401, 403)
    try:
        assert app_client.put("/api/media/ai-mark", json={"on": False}).json() == {"on": False}
        assert settings.media.ai_mark is False
        assert "ai_mark: false" in local_config_path(config_file()).read_text(encoding="utf-8")
        mine = app_client.post("/v1/images/generations", json={"prompt": "x", "response_format": "b64_json",
                                                               "output_format": "jpeg"}).json()
        assert MARK not in _picture(mine)                          # the owner's personal use
        theirs = lan.post("/v1/images/generations", json={"prompt": "x", "response_format": "b64_json",
                                                          "output_format": "jpeg"}, headers=key)
        assert theirs.status_code == 200, theirs.text
        assert MARK in _picture(theirs.json())                     # a network user's: always
        monkeypatch.setattr(app.state.services, "tts", FakeTts())
        spoken = lan.post("/v1/audio/speech", json={"model": "tts-1", "input": "abc", "voice": "x",
                                                    "response_format": "wav"}, headers=key)
        assert spoken.status_code == 200 and MARK in spoken.content
        own = app_client.post("/v1/audio/speech", json={"model": "tts-1", "input": "abc", "voice": "x",
                                                        "response_format": "wav"})
        assert own.status_code == 200 and MARK not in own.content
    finally:
        app_client.put("/api/media/ai-mark", json={"on": True})
    assert settings.media.ai_mark is True
    spoken = app_client.post("/v1/audio/speech", json={"model": "tts-1", "input": "abc", "voice": "x",
                                                       "response_format": "wav"})
    assert MARK in spoken.content
