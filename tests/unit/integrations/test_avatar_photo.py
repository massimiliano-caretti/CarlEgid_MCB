"""
The owner's person as her animated photograph (engine/integrations/avatar_photo.py): her face from her own state (named
emotion and intensity, else core affect), bounded, neutral when asleep or off; off by default; the avatar app not running
changes nothing (no exception); owner-only routes.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

from engine.integrations import avatar_photo


def _status(name="", intensity=0.0, valence=0.0, on=True, asleep=False):
    return {"on": on, "clock": {"asleep": asleep},
            "mind": {"affect": {"valence": valence, "emotion": {"name": name, "intensity": intensity}}}}


def test_her_named_emotion_is_her_face_in_proportion():
    assert avatar_photo.weights(_status("joy", 0.5)) == {"happy": 0.5}
    assert avatar_photo.weights(_status("dejection", 0.388)) == {"sad": 0.31}
    strong = avatar_photo.weights(_status("sadness", 1.0))
    assert strong == {"sad": avatar_photo.MAX_WEIGHT}                       # never more than her state, capped
    faint = avatar_photo.weights(_status("fear", 0.05))
    assert faint["fear"] == round(0.8 * avatar_photo.MIN_SHOWN, 3)          # still visible
    assert set(avatar_photo.weights(_status("frustration", 0.6))) == {"angry", "sad"}


def test_without_a_category_core_affect_alone_and_neutral_when_asleep_or_off():
    assert avatar_photo.weights(_status("", 0.0, valence=0.4)) == {"happy": 0.4}
    assert avatar_photo.weights(_status("", 0.0, valence=-0.3)) == {"sad": 0.3}
    assert avatar_photo.weights(_status("", 0.0, valence=0.05)) == {"neutral": 1.0}
    assert avatar_photo.weights(_status("calm", 0.4, valence=0.3)) == {"neutral": 1.0}   # calm: her resting face
    assert avatar_photo.weights(_status("joy", 0.9, asleep=True)) == {"neutral": 1.0}
    assert avatar_photo.weights(_status("joy", 0.9, on=False)) == {"neutral": 1.0}


def test_off_by_default_and_an_absent_avatar_app_is_not_an_error(monkeypatch):
    import httpx

    def refused(request):
        raise httpx.ConnectError("refused", request=request)
    monkeypatch.setattr(avatar_photo, "make_client", lambda kind, timeout: httpx.AsyncClient(
        transport=httpx.MockTransport(refused)))
    settings = SimpleNamespace(integrations={})
    assert avatar_photo.options(settings)["enabled"] is False
    view = avatar_photo.view(settings, False)
    assert view["embed_url"] == "http://127.0.0.1:8786/embed" and view["reachable"] is False   # CarlEgid's own
    closed = SimpleNamespace(integrations={"avatar_photo": {"enabled": True, "url": "http://127.0.0.1:9"}})
    assert asyncio.run(avatar_photo.send(closed, "blend_expressions", {"weights": {}})) is None
    assert asyncio.run(avatar_photo.reachable(closed)) is False


def test_the_routes_are_the_owners_only():
    from engine.api.routes.integrations import avatar_photo as routes

    names = {getattr(dep.dependency, "__name__", "") for dep in routes.router.dependencies}
    assert "require_owner" in names
    assert {route.path for route in routes.router.routes} == {
        "/api/avatar-photo", "/api/avatar-photo/expression", "/api/avatar-photo/speech", "/api/avatar-photo/mode",
        "/api/avatar-photo/gaze", "/api/avatar-photo/look"}


def test_her_own_faces_and_her_body_tired_or_feverish():
    assert set(avatar_photo.FACES) == {"fear", "tenderness", "tired", "fever", "social_smile", "thoughtful"}
    assert avatar_photo.weights(_status("fear", 0.5)) == {"fear": 0.4, "surprise": 0.1}
    tired = {**_status("joy", 0.5), "clock": {"asleep": False, "alertness": 0.2}}
    assert avatar_photo.weights(tired) == {"happy": 0.5, "tired": 0.4}
    feverish = {**_status("", 0.0), "body": {"needs": {"cooling": 0.8}}}
    assert avatar_photo.weights(feverish) == {"fever": 0.6}                    # a fever, never "heat"
    groggy = {**_status(""), "clock": {"asleep": False, "groggy": True}}
    assert avatar_photo.weights(groggy) == {"tired": 0.6}


def test_the_mouth_follows_her_levels_else_talks_and_stops_with_her_voice(monkeypatch):
    calls = []

    async def send(settings, operation, arguments):
        calls.append((operation, arguments))
        return {"ok": True}
    monkeypatch.setattr(avatar_photo, "send", send)
    settings = SimpleNamespace(integrations={"avatar_photo": {"enabled": True}})
    assert asyncio.run(avatar_photo.lip_sync(settings, True, [0.2, 1.4, -1], delay=20))
    assert calls[-1] == ("lip_sync", {"levels": [0.2, 1.0, 0.0], "rate": 100, "delay": 10.0})
    assert asyncio.run(avatar_photo.lip_sync(settings, True, None))
    assert calls[-1] == ("set_talking", {"active": True})
    asyncio.run(avatar_photo.lip_sync(settings, False))
    assert [name for name, _ in calls[-2:]] == ["stop_speaking", "set_talking"]


def test_the_photograph_by_default_kept_after_another_client_chose_3d(monkeypatch):
    from engine.api.routes.integrations import avatar_photo as routes
    calls = []

    async def send(settings, operation, arguments):
        calls.append((operation, arguments))
        return {"ok": True}
    monkeypatch.setattr(avatar_photo, "send", send)
    monkeypatch.setattr(avatar_photo, "_chosen", {})
    services = SimpleNamespace(settings=SimpleNamespace(integrations={"avatar_photo": {"enabled": True}}))
    reply = asyncio.run(routes.avatar_photo_expression(services=services))
    assert reply["sent"] and ("set_mode", {"mode": "2d"}) in calls
    assert calls.index(("set_mode", {"mode": "2d"})) < [name for name, _ in calls].index("blend_expressions")


def test_the_buttons_choose_photo_or_3d_head_and_a_missing_head_leaves_the_photo(monkeypatch):
    calls, head = [], {"exists": True}

    async def send(settings, operation, arguments):
        calls.append((operation, arguments))
        if arguments.get("mode") == "3d" and not head["exists"]:
            return {"ok": False, "error": {"code": "unavailable"}}
        return {"ok": True, "data": {"mode": arguments.get("mode"), "has_3d": head["exists"]}}
    monkeypatch.setattr(avatar_photo, "send", send)
    monkeypatch.setattr(avatar_photo, "_chosen", {})
    settings = SimpleNamespace(integrations={"avatar_photo": {"enabled": True}})
    assert avatar_photo.mode(settings) == "2d" and avatar_photo.view(settings, True)["mode"] == "2d"
    assert asyncio.run(avatar_photo.choose(settings, "3d")) == {"mode": "3d", "ok": True}
    asyncio.run(avatar_photo.keep_mode(settings))
    assert calls[-1] == ("set_mode", {"mode": "3d"})
    assert asyncio.run(avatar_photo.choose(settings, "neural")) == {"mode": "3d", "ok": False}
    head["exists"] = False                                    # the 3D head removed: back to her photograph
    asyncio.run(avatar_photo.keep_mode(settings))
    assert calls[-1] == ("set_mode", {"mode": "2d"}) and avatar_photo.mode(settings) == "2d"
    assert asyncio.run(avatar_photo.choose(settings, "3d")) == {"mode": "2d", "ok": False}


def test_she_looks_ahead_by_default_or_follows_the_pointer_or_the_speakers_face(monkeypatch):
    calls = []

    async def send(settings, operation, arguments):
        calls.append((operation, arguments))
        return {"ok": True}
    monkeypatch.setattr(avatar_photo, "send", send)
    monkeypatch.setattr(avatar_photo, "_chosen", {})
    settings = SimpleNamespace(integrations={"avatar_photo": {"enabled": True}})
    assert avatar_photo.view(settings, True)["gaze"] == "ahead"
    assert asyncio.run(avatar_photo.gaze(settings, "face")) == {"gaze": "face", "ok": True}
    assert calls[-2:] == [("stop_eye_contact", {}), ("start_eye_contact", {"source": "camera"})]
    asyncio.run(avatar_photo.gaze(settings, "face", active=False))            # the window closed: webcam released
    assert ("stop_eye_contact", {}) in calls[-2:] and avatar_photo.gaze_choice(settings) == "face"
    assert asyncio.run(avatar_photo.gaze(settings, "pointer"))["gaze"] == "pointer"
    assert calls[-2:] == [("stop_eye_contact", {}), ("look_at", {"x": 0.0, "y": 0.0})]
    assert asyncio.run(avatar_photo.look(settings, -3, 0.25))
    assert calls[-1] == ("look_at", {"x": -1.0, "y": 0.25})
    assert asyncio.run(avatar_photo.gaze(settings, "elsewhere"))["ok"] is False


def test_with_more_webcams_the_chosen_one_follows_the_speaker(monkeypatch, tmp_path):
    for number, index, name in ((0, "0", "HD Webcam: HD Webcam"), (1, "1", "HD Webcam: HD Webcam"),
                                (2, "0", "Logitech Webcam C925e"), (3, "1", "Logitech Webcam C925e")):
        node = tmp_path / f"video{number}"
        node.mkdir()
        (node / "index").write_text(index + "\n")
        (node / "name").write_text(name + "\n")
    found = avatar_photo.webcams(tmp_path)
    assert found == [{"device": 0, "name": "HD Webcam"}, {"device": 2, "name": "Logitech Webcam C925e"}]
    assert avatar_photo.webcams(tmp_path / "absent") == []
    calls = []

    async def send(settings, operation, arguments):
        calls.append((operation, arguments))
        return {"ok": True}
    monkeypatch.setattr(avatar_photo, "send", send)
    monkeypatch.setattr(avatar_photo, "webcams", lambda root=None: found)
    monkeypatch.setattr(avatar_photo, "_chosen", {})
    settings = SimpleNamespace(integrations={"avatar_photo": {"enabled": True}})
    asyncio.run(avatar_photo.gaze(settings, "face", device=2))
    assert calls[-1] == ("start_eye_contact", {"source": "camera", "device": 2})
    asyncio.run(avatar_photo.gaze(settings, "face", device=7))                  # not a webcam here: the default
    assert calls[-1] == ("start_eye_contact", {"source": "camera"})


def test_her_photograph_is_loaded_only_when_another_is_shown(monkeypatch, tmp_path):
    photo = tmp_path / "main_profile.png"
    photo.write_bytes(b"png")
    calls, shown = [], {"source": "sample"}

    async def send(settings, operation, arguments, timeout=avatar_photo.TIMEOUT_S):
        calls.append(operation)
        if operation == "load_image":
            shown["source"] = arguments["source"]
        return {"ok": True, "data": {"image": dict(shown)}}
    monkeypatch.setattr(avatar_photo, "send", send)
    monkeypatch.setattr(avatar_photo, "_photo_checked", {})
    settings = SimpleNamespace(integrations={"avatar_photo": {"enabled": True, "photo": str(photo)}})
    assert asyncio.run(avatar_photo.keep_photo(settings, force=True))
    assert calls == ["get_state", "load_image"] and shown["source"] == str(photo.resolve())
    assert asyncio.run(avatar_photo.keep_photo(settings, force=True))        # already hers: nothing loaded again
    assert calls[2:] == ["get_state"]
    assert asyncio.run(avatar_photo.keep_photo(settings))                     # checked moments ago: not even asked
    assert calls[3:] == []
    unset = SimpleNamespace(integrations={"avatar_photo": {"enabled": True}})
    assert not asyncio.run(avatar_photo.keep_photo(unset))                    # no photo set: the avatar app's own portrait
    missing = SimpleNamespace(integrations={"avatar_photo": {"enabled": True, "photo": str(tmp_path / "no.png")}})
    assert not asyncio.run(avatar_photo.keep_photo(missing)) and calls[3:] == []
