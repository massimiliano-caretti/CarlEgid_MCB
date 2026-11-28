"""Review r10b: steering stores never lose the user's items, ComfyUI downloads never replace a file, URL policy ports."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from engine.integrations.browser.safety import UrlPolicy
from engine.assistant.style.behavior_profiles import BehaviorProfileStore
from engine.assistant.style.output_styles import OutputStyleStore
from engine.assistant.style.personas import PersonaStore


def test_damaged_profiles_file_is_kept_before_the_builtins_are_saved(tmp_path):
    path = tmp_path / "behavior_profiles.json"
    path.write_text('[{"id": "tutor", "label": "Tutor", "directives": "Be patient."', encoding="utf-8")   # cut short
    store = BehaviorProfileStore(path)
    assert (tmp_path / "behavior_profiles.json.unreadable").read_text(encoding="utf-8").startswith('[{"id": "tutor"')
    assert "tutor" not in {p.id for p in store.list()}
    assert json.loads(path.read_text(encoding="utf-8"))                  # rewritten with the built-ins, still JSON


def test_a_new_assistant_never_replaces_one_with_the_same_id(tmp_path):
    store = BehaviorProfileStore(tmp_path / "behavior_profiles.json")
    first = store.upsert("My bot", "", "Be brief.", {})
    second = store.upsert("my bot!", "", "Be kind.", {})
    assert (first.id, second.id) == ("my-bot", "my-bot-2")
    assert store.get("my-bot").directives == "Be brief."
    edited = store.upsert("My bot", "", "Be very brief.", {}, profile_id="my-bot")      # an edit keeps its id
    assert edited.id == "my-bot" and store.get("my-bot").directives == "Be very brief."
    with pytest.raises(ValueError):
        store.upsert("Precise", "", "", {})                                # built-in names still refused


def test_damaged_styles_and_personas_files_are_kept(tmp_path):
    styles = tmp_path / "output_styles.json"
    styles.write_text("[{broken", encoding="utf-8")
    store = OutputStyleStore(styles)
    store.upsert({"label": "Mine", "directives": "Short."}, None)
    assert (tmp_path / "output_styles.json.unreadable").read_text(encoding="utf-8") == "[{broken"
    personas = tmp_path / "personas.json"
    personas.write_text(json.dumps([{"id": "x"}, {"id": "y", "label": "Pirate"}]), encoding="utf-8")
    loaded = PersonaStore(personas)                                        # a persona without a label is skipped
    assert {p.id for p in loaded.list(None)} >= {"y"}


def test_comfyui_output_never_replaces_an_earlier_file(tmp_path, monkeypatch):
    from engine.integrations.comfyui import comfyui_client

    real_client = httpx.AsyncClient
    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=b"NEW"))
    monkeypatch.setattr(comfyui_client.httpx, "AsyncClient", lambda **kwargs: real_client(transport=transport))
    (tmp_path / "ComfyUI_00001_.png").write_bytes(b"EARLIER")
    client = comfyui_client.ComfyUIClient("http://comfy.invalid")
    path = asyncio.run(client.download_output({"filename": "ComfyUI_00001_.png"}, tmp_path))
    assert path.name == "ComfyUI_00001__2.png" and path.read_bytes() == b"NEW"
    assert (tmp_path / "ComfyUI_00001_.png").read_bytes() == b"EARLIER"


def test_comfyui_failed_download_leaves_no_partial_file(tmp_path, monkeypatch):
    from engine.integrations.comfyui import comfyui_client

    real_client = httpx.AsyncClient

    def handler(request):
        raise httpx.ReadError("connection lost")

    monkeypatch.setattr(comfyui_client.httpx, "AsyncClient",
                        lambda **kwargs: real_client(transport=httpx.MockTransport(handler)))
    client = comfyui_client.ComfyUIClient("http://comfy.invalid")
    with pytest.raises(httpx.ReadError):
        asyncio.run(client.download_output({"filename": "video.webp"}, tmp_path))
    assert list(tmp_path.iterdir()) == []


def test_url_with_an_impossible_port_is_refused_not_a_crash():
    policy = UrlPolicy(resolver=lambda host, port: asyncio.sleep(0, result=["93.184.216.34"]))
    assert asyncio.run(policy.check("http://example.com:99999/")) == "not a valid web address"
    assert asyncio.run(policy.check("http://example.com:8080/")) is None
