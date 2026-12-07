"""
CarlEgid's own animated face (engine/integrations/avatar_faces.py): always the Entity's face on its avatar instance
(its photograph, else the configured one; its 3D head loaded read-only); its expression from the cue of its words;
the settings' defaults.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.integrations import avatar_faces, avatar_instance, avatar_photo


def _settings(tmp_path: Path, **avatar) -> SimpleNamespace:
    return SimpleNamespace(integrations={"avatar_photo": {"enabled": True, **avatar}},
                           paths=SimpleNamespace(data_dir=tmp_path / "data"))


@pytest.fixture()
def faces(tmp_path, monkeypatch):
    """A configured photo and CarlEgid's, a fake avatar app recording every operation, a fresh state."""
    configured, carlegid = tmp_path / "configured.png", tmp_path / "carlegid.png"
    configured.write_bytes(b"png")
    carlegid.write_bytes(b"png")
    calls = []

    async def send(settings, operation, arguments, timeout=avatar_photo.TIMEOUT_S):
        calls.append((operation, arguments))
        return {"ok": True, "data": {"has_3d": True}}

    async def keep_photo(settings, force=False, path=None):
        calls.append(("keep_photo", {"path": str(path), "force": force}))
        return True
    monkeypatch.setattr(avatar_photo, "send", send)
    monkeypatch.setattr(avatar_photo, "keep_photo", keep_photo)
    monkeypatch.setattr(avatar_faces, "_state", {"head": False, "starts": -1, "photo": None})
    monkeypatch.setattr(avatar_faces, "_cue", {})
    monkeypatch.setattr(avatar_instance.INSTANCE, "starts", 1)
    settings = _settings(tmp_path, photo=str(configured), carlegid_photo=str(carlegid))
    return SimpleNamespace(settings=settings, calls=calls, configured=configured.resolve(), carlegid=carlegid.resolve(),
                           storage=tmp_path / "data" / "avatar_photo" / "heads")


def test_always_the_entitys_face_its_photograph_else_the_configured_one(faces, tmp_path):
    assert avatar_faces.who(faces.settings, True) == avatar_faces.who() == avatar_faces.CarlEgid == "carlegid"
    assert avatar_faces.photo(faces.settings) == faces.carlegid
    missing = _settings(tmp_path, photo=str(faces.configured), carlegid_photo=str(tmp_path / "regenerating.png"))
    assert avatar_faces.carlegid_photo(missing) is None and avatar_faces.photo(missing) == faces.configured
    assert avatar_faces.who(missing, False) == avatar_faces.CarlEgid
    assert avatar_faces.photo(_settings(tmp_path, carlegid_photo="")) is None       # the avatar app's own portrait


def test_the_settings_defaults():
    from engine.core.settings.integration_sections import AvatarPhotoSection
    from engine.core.settings.voice import SpeechSettings

    assert avatar_photo.DEFAULTS["carlegid_photo"] == "~/facce di CarlEgid/1_frontale.png"
    assert AvatarPhotoSection().carlegid_photo == avatar_photo.DEFAULTS["carlegid_photo"]
    assert AvatarPhotoSection().carlegid_head_3d == avatar_photo.DEFAULTS["carlegid_head_3d"] == ""
    assert (SpeechSettings().carlegid_voice, SpeechSettings().carlegid_voice_fallback) == ("nicola", "riccardo")
    yaml = (Path(__file__).resolve().parents[3] / "config" / "settings.yaml").read_text(encoding="utf-8")
    assert "carlegid_photo:" in yaml and "carlegid_head_3d:" in yaml and "carlegid_voice: nicola" in yaml


def test_his_photograph_loaded_forced_once_then_checked(faces):
    holds = asyncio.run(avatar_faces.keep_face(faces.settings))
    assert faces.calls == [("keep_photo", {"path": str(faces.carlegid), "force": True})]
    assert holds is False                                    # no head of his: the photograph, 3D button off
    asyncio.run(avatar_faces.keep_face(faces.settings))
    assert faces.calls[-1] == ("keep_photo", {"path": str(faces.carlegid), "force": False})   # the same face
    asyncio.run(avatar_faces.keep_face(faces.settings, force=True))
    assert faces.calls[-1] == ("keep_photo", {"path": str(faces.carlegid), "force": True})
    assert all(name != "load_avatar_3d" for name, _ in faces.calls)


def test_his_3d_head_loaded_read_only_once_and_again_after_a_restart(faces):
    faces.storage.mkdir(parents=True)
    his = faces.storage / avatar_faces.HEAD_FILE
    his.write_bytes(b"npz")
    assert asyncio.run(avatar_faces.keep_face(faces.settings)) is True
    assert ("load_avatar_3d", {"path": str(his.resolve())}) in faces.calls
    count = len(faces.calls)
    assert asyncio.run(avatar_faces.keep_face(faces.settings)) is True
    assert not any(name == "load_avatar_3d" for name, _ in faces.calls[count:])   # already his: nothing loaded
    avatar_instance.INSTANCE.starts += 1                     # the avatar app restarted: his head loaded again
    asyncio.run(avatar_faces.keep_face(faces.settings))
    assert faces.calls[-1] == ("load_avatar_3d", {"path": str(his.resolve())})
    assert ("keep_photo", {"path": str(faces.carlegid), "force": True}) in faces.calls[count:]


def test_an_explicit_head_setting_wins(faces, tmp_path):
    head = tmp_path / "his.npz"
    head.write_bytes(b"npz")
    settings = _settings(tmp_path, photo=str(faces.configured), carlegid_photo=str(faces.carlegid),
                         carlegid_head_3d=str(head))
    assert avatar_faces.head_file(settings) == head.resolve()
    assert avatar_faces.head_file(_settings(tmp_path)) is None                          # none built here
    elsewhere = _settings(tmp_path, url="http://127.0.0.1:9", carlegid_photo=str(faces.carlegid))
    assert avatar_faces.head_file(elsewhere) is None                                     # not CarlEgid's instance


def test_his_face_follows_the_cue_of_his_words_then_rests():
    avatar_faces._cue.clear()
    assert avatar_faces.weights() == {"neutral": 1.0}
    avatar_faces.cue("happy", now=100.0)
    assert avatar_faces.weights(now=101.0) == {"happy": 0.5}
    assert avatar_faces.weights(now=100.0 + avatar_faces.CUE_HOLD_S + 1) == {"neutral": 1.0}
    avatar_faces.cue("thoughtful", now=200.0)
    avatar_faces.cue("furious", now=201.0)                   # not a cue: ignored
    assert avatar_faces.weights(now=202.0) == {"thoughtful": 0.7}
    assert set(avatar_photo.FACES) == {"thoughtful"}         # its own expression, defined on the avatar
    avatar_faces._cue.clear()


def test_the_expression_route_shows_the_entitys_face(faces, monkeypatch):
    from engine.api.routes.integrations import avatar_photo as routes

    monkeypatch.setattr(avatar_photo, "_chosen", {"mode": "3d"})
    services = SimpleNamespace(settings=faces.settings)
    reply = asyncio.run(routes.avatar_photo_expression(routes.ExpressionBody(cue="surprised"), services=services))
    assert reply == {"weights": {"surprise": 0.45}, "sent": True}
    assert ("keep_photo", {"path": str(faces.carlegid), "force": True}) in faces.calls
    assert ("set_mode", {"mode": "2d"}) in faces.calls        # CarlEgid's photograph: no head of its own yet


def test_the_view_is_always_the_entitys_face(faces, monkeypatch):
    from engine.api.routes.integrations import avatar_photo as routes

    async def reachable(settings):
        return True
    monkeypatch.setattr(avatar_photo, "reachable", reachable)
    monkeypatch.setattr(avatar_photo, "_chosen", {})
    services = SimpleNamespace(settings=faces.settings)
    view = asyncio.run(routes.avatar_photo_view(services=services))
    assert view["who"] == "carlegid" and view["has_3d"] is False
