"""RG-9, first slice: the interface mods' store and the theme kind (engine/assistant/interface_mods/)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from engine.assistant.interface_mods import store, theme

GREEN = """/* a green high-contrast theme */
:root {
  --bg-app: #000000; --bg-sidebar: #000000; --bg-elevated: #0a0a0a; --bg-input: #0a0a0a; --bg-user-bubble: #101010;
  --text: #39ff14; --text-soft: #39ff14; --text-muted: #2ecc40; --accent: #39ff14; --on-accent: #000000;
}"""
MANIFEST = {"name": "green-contrast", "kind": "theme", "version": "1.0", "title": "Green, high contrast"}


def _settings(tmp_path, on=True):
    return SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path), interface=SimpleNamespace(mods=on))


def test_allowed_tokens_are_the_interface_ones_without_the_chat_bar():
    allowed = theme.allowed_tokens()
    assert {"--bg-app", "--text", "--accent", "--radius-md"} <= allowed
    assert not [name for name in allowed if name.startswith("--cmp-")]


@pytest.mark.parametrize("css, reason", [
    ("body { color: red }", "only :root"),
    (":root { --bg-app: url(https://x.test/a.png) }", "plain value"),
    (":root { --bg-app: url(a.png) }", "url\\(\\) is not allowed"),
    ("@import 'x.css'; :root { --text: #fff }", "at-rules"),
    (":root { --text: expression(alert(1)) }", "not allowed"),
    (":root { --cmp-box: #000 }", "not one of"),
    (":root { --made-up: #000 }", "not one of"),
    (":root { color: #000 }", "not a custom property"),
    (":root { --text: #fff } .composer { --text: #000 }", "only :root"),
    ("", "no token"),
])
def test_anything_but_existing_tokens_is_refused(css, reason):
    with pytest.raises(ValueError, match=reason):
        theme.parse(css)


def test_contrast_of_text_on_surfaces():
    assert theme.contrast_ratio("#000", "#fff") == pytest.approx(21.0)
    assert theme.contrast_problems(theme.parse(GREEN)) == []
    problems = theme.contrast_problems({"--text": "#777777", "--bg-app": "#808080"})
    assert problems and "--text on --bg-app" in problems[0]
    assert "contrast can be checked" in theme.contrast_problems({"--text": "var(--accent)"})[0]


def test_save_enable_one_theme_at_a_time_disable_remove(tmp_path, monkeypatch):
    settings = _settings(tmp_path)
    saved = store.save(settings, "u1", MANIFEST, GREEN)
    assert saved["tokens"]["--text"] == "#39ff14" and saved["enabled"] is False
    assert (tmp_path / "u1" / "mods" / "green-contrast" / "theme.css").read_text().startswith(":root {")
    store.save(settings, "u1", {**MANIFEST, "name": "other"}, ":root { --radius-md: 4px }")
    store.set_enabled(settings, "u1", "green-contrast", True)
    assert store.enabled_theme(settings, "u1")["--bg-app"] == "#000000"
    store.set_enabled(settings, "u1", "other", True)
    assert [mod["name"] for mod in store.listing(settings, "u1") if mod["enabled"]] == ["other"]
    assert store.enabled_theme(settings, "u2") is None                       # each account its own
    store.set_enabled(settings, "u1", "other", False)
    assert store.enabled_theme(settings, "u1") is None
    kept = []
    monkeypatch.setattr("engine.storage.trash.Trash.for_services",
                        classmethod(lambda cls, services: SimpleNamespace(keep=lambda path, **kw: kept.append(path) or True)))
    store.remove(settings, "u1", "other")
    assert kept == [tmp_path / "u1" / "mods" / "other"]
    with pytest.raises(KeyError):
        store.set_enabled(settings, "u1", "../etc", True)


@pytest.mark.parametrize("manifest", [{**MANIFEST, "kind": "widget"}, {**MANIFEST, "name": "Bad Name"},
                                      {**MANIFEST, "version": "x"}, "not an object"])
def test_bad_manifests_are_refused(tmp_path, manifest):
    with pytest.raises(ValueError):
        store.save(_settings(tmp_path), None, manifest, GREEN)


def test_low_contrast_theme_is_refused(tmp_path):
    with pytest.raises(ValueError, match="contrast"):
        store.save(_settings(tmp_path), None, MANIFEST, ":root { --text: #202020 }")


def test_routes_off_by_default_then_end_to_end(isolated_settings):
    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        assert client.get("/api/interface-mods").json()["on"] is False
        assert client.put("/api/interface-mods", json={"manifest": MANIFEST, "css": GREEN}).status_code == 409
        assert client.get("/api/config").json().get("mods") is False
        isolated_settings.interface.mods = True
        view = client.put("/api/interface-mods", json={"manifest": MANIFEST, "css": GREEN}).json()
        assert [mod["name"] for mod in view["mods"]] == ["green-contrast"] and view["theme"] is None
        assert "--bg-app" in view["tokens"]
        bad = client.put("/api/interface-mods", json={"manifest": MANIFEST, "css": "body{}"})
        assert bad.status_code == 400
        assert client.post("/api/interface-mods/green-contrast/enable").json()["theme"]["--text"] == "#39ff14"
        assert client.post("/api/interface-mods/green-contrast/disable").json()["theme"] is None
        assert client.post("/api/interface-mods/missing/enable").status_code == 404
