"""
UNS-20: each user's look of the interface (engine/storage/user_appearance.py) and its routes
(engine/api/routes/system/appearance.py) through the real engine under the response-contract guard: the choices are
kept per user with only known values, the welcome flag is kept apart, the user's own wallpaper is checked by its bytes
and a replaced or removed picture goes to the Trash (never deleted), a guest from the network keeps nothing, and the
interface's list of choices is the engine's.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from engine.storage import user_appearance

ROOT = Path(__file__).resolve().parents[3]
LOCAL, LAN = ("127.0.0.1", 50000), ("192.168.1.50", 50001)
PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 40
WEBP = b"RIFF\x10\0\0\0WEBPVP8 " + b"\0" * 40


def _ok(response):
    assert response.status_code == 200, (response.request.url, response.status_code, response.text[:300])
    return response.json()


def test_only_known_choices_are_kept_per_user(tmp_path):
    settings = SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path))
    assert user_appearance.load(settings, "u1") is None
    record = user_appearance.save(settings, "u1", {"theme": "dark", "accent": "ocean", "font": "<script>", "x": "y",
                                                   "textSize": 3, "wallpaper": "dunes"})
    assert record["appearance"] == {"theme": "dark", "accent": "ocean", "wallpaper": "dunes"} and not record["welcomed"]
    user_appearance.save(settings, "u1", welcomed=True)              # the flag alone keeps the choices
    assert user_appearance.load(settings, "u1")["appearance"]["accent"] == "ocean"
    assert user_appearance.load(settings, "u1")["welcomed"] is True
    assert user_appearance.load(settings, "u2") is None                # another user: nothing of the first
    assert user_appearance.record_file(settings, "../../etc").parent == tmp_path / "appearance"
    (tmp_path / "appearance" / "u3.json").write_text("{broken", encoding="utf-8")
    assert user_appearance.load(settings, "u3") is None


def test_the_picture_is_checked_by_its_bytes_and_the_old_one_goes_to_the_trash(tmp_path):
    settings = SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path), safety=None)
    for bad in (b"<svg onload=alert(1)>", b"GIF8", b""):
        try:
            user_appearance.save_picture(settings, "u1", bad)
            raise AssertionError("accepted")
        except ValueError:
            pass
    assert user_appearance.picture_kind(b"\xff\xd8\xff\xe0") == "jpg" and user_appearance.picture_kind(b"GIF89a..") == "gif"
    assert user_appearance.save_picture(settings, "u1", PNG) == "png"
    first = user_appearance.picture_version(settings, "u1")
    assert user_appearance.save_picture(settings, "u1", WEBP) == "webp"
    path, media = user_appearance.picture(settings, "u1")
    assert media == "image/webp" and path.read_bytes() == WEBP and user_appearance.picture_version(settings, "u1") != first
    assert not (tmp_path / "appearance" / "pictures" / "u1.png").exists()
    kept = [json.loads(p.read_text()) for p in (tmp_path / "trash").rglob("entry.json")]
    assert [entry["reason"] for entry in kept] == ["wallpaper replaced"]
    assert user_appearance.remove_picture(settings, "u1") and user_appearance.picture(settings, "u1") is None
    assert len(list((tmp_path / "trash").rglob("entry.json"))) == 2 and not user_appearance.remove_picture(settings, "u1")


def test_the_routes_keep_the_look_and_the_picture_per_user(isolated_settings):
    from engine.main import create_app

    with TestClient(create_app(), client=LOCAL) as api:
        view = _ok(api.get("/api/appearance"))
        assert view == {"appearance": None, "updated_at": None, "welcomed": False, "picture": None, "can_save": True}
        saved = _ok(api.put("/api/appearance", json={"appearance": {"theme": "light", "contrast": "more", "bad": "x"}}))
        assert saved["appearance"] == {"theme": "light", "contrast": "more"} and saved["updated_at"]
        assert _ok(api.put("/api/appearance", json={"welcomed": True}))["appearance"]["contrast"] == "more"
        assert api.get("/api/appearance/picture").status_code == 404
        refused = api.put("/api/appearance/picture", files={"picture": ("x.png", b"<svg/>", "image/png")})
        assert refused.status_code == 400 and "Not a picture" in refused.text
        big = api.put("/api/appearance/picture", files={"picture": ("x.png", PNG + b"\0" * user_appearance.MAX_PICTURE_BYTES)})
        assert big.status_code == 413
        stored = _ok(api.put("/api/appearance/picture", files={"picture": ("me.png", PNG, "image/png")}))
        assert stored["picture"] and stored["welcomed"]
        image = api.get("/api/appearance/picture")
        assert image.status_code == 200 and image.content == PNG and image.headers["content-type"] == "image/png"
        assert "no-cache" in image.headers["cache-control"]
        assert _ok(api.delete("/api/appearance/picture"))["picture"] is None


def test_a_guest_from_the_network_keeps_nothing(isolated_settings):
    from engine.main import create_app

    with TestClient(create_app(), client=LAN) as api:
        assert api.put("/api/appearance", json={"appearance": {"theme": "dark"}}).status_code in (401, 403)
        assert api.put("/api/appearance/picture", files={"picture": ("me.png", PNG)}).status_code in (401, 403)
        view = api.get("/api/appearance")
        assert view.status_code in (401, 403) or view.json()["can_save"] is False


def test_the_interface_offers_exactly_the_engine_choices():
    source = (ROOT / "interface" / "js" / "state" / "appearance.js").read_text(encoding="utf-8")
    block = source[source.index("export const CHOICES"):]
    block = block[:block.index("};")]
    found = {key: tuple(re.findall(r'"([a-z]+)"', values)) for key, values in re.findall(r"(\w+): \[([^\]]*)\]", block)}
    assert found == user_appearance.CHOICES
