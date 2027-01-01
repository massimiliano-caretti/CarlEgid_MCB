"""RG-9, third slice: the status-line segment kind of the interface mods (engine/assistant/interface_mods/status.py)."""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from engine.assistant.interface_mods import status, store

SEGMENT = {"name": "context", "kind": "status", "version": "1.0", "title": "Model and context",
           "template": "{model} · {context} · {time}"}
STATUS_JS = Path(__file__).resolve().parents[3] / "interface" / "js" / "components" / "interface_mods_status.js"


def _settings(tmp_path, on=True):
    return SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path), interface=SimpleNamespace(mods=on))


def test_the_fixed_values_are_the_same_in_the_engine_and_the_interface():
    source = STATUS_JS.read_text(encoding="utf-8")
    listed = re.search(r"export const VALUES = \[([^\]]*)\]", source).group(1)
    assert tuple(re.findall(r'"([a-z]+)"', listed)) == status.VALUES
    assert f"export const MAX_TEMPLATE = {status.MAX_TEMPLATE};" in source
    assert f"export const MAX_SEGMENTS = {store.MAX_STATUS};" in source


@pytest.mark.parametrize("template, reason", [
    ("", "needs its template"),
    (None, "needs its template"),
    ("{model} " + "x" * status.MAX_TEMPLATE, "longer than"),
    ("{model}\n{time}", "one line"),
    ("{model}\t{time}", "one line"),
    ("<b>{model}</b>", "no < or >"),
    ("<script>alert(1)</script>", "no < or >"),
    ("{user} {model}", "unknown value {user}"),
    ("{process.env} {model}", "a { or }"),
    ("${model}", None),                                   # "$" is plain text: the value is still {model}
    ("{{model}}", "a { or }"),
    ("{model", "a { or }"),
    ("model }", "a { or }"),
    ("just text", "at least one value"),
])
def test_bad_templates_are_refused(tmp_path, template, reason):
    manifest = {**SEGMENT, "template": template}
    if reason is None:
        assert store.save(_settings(tmp_path), None, manifest)["template"] == template
        return
    with pytest.raises(ValueError, match=re.escape(reason)):
        store.save(_settings(tmp_path), None, manifest)


def test_every_value_is_accepted_and_the_template_is_kept_as_written(tmp_path):
    template = " | ".join("{" + value + "}" for value in status.VALUES)
    assert len(template) <= status.MAX_TEMPLATE
    saved = store.save(_settings(tmp_path), "u1", {**SEGMENT, "template": f"  {template}  "})
    assert saved["template"] == template and saved["kind"] == "status" and saved["enabled"] is False
    listed = store.listing(_settings(tmp_path), "u1")
    assert listed[0]["template"] == template and "command" not in listed[0]


def test_at_most_three_segments_are_enabled_and_each_one_is_removed_to_the_trash(tmp_path, monkeypatch):
    settings = _settings(tmp_path)
    for index in range(store.MAX_STATUS + 1):
        store.save(settings, "u1", {**SEGMENT, "name": f"s{index}"})
    for index in range(store.MAX_STATUS):
        assert store.set_enabled(settings, "u1", f"s{index}", True)["enabled"] is True
    with pytest.raises(ValueError, match="at most 3 status segments"):
        store.set_enabled(settings, "u1", f"s{store.MAX_STATUS}", True)
    store.set_enabled(settings, "u1", "s0", False)
    assert store.set_enabled(settings, "u1", f"s{store.MAX_STATUS}", True)["enabled"] is True
    kept = []

    class Trash:
        @staticmethod
        def for_services(services):
            return Trash()

        def keep(self, path, reason, source):
            kept.append((path.name, source))
            return path

    monkeypatch.setattr("engine.storage.trash.Trash", Trash)
    store.remove(settings, "u1", "s1")
    assert kept == [("s1", "interface mods")]
    with pytest.raises(ValueError, match="kind status"):
        store.save(settings, "u1", {"name": "s2", "kind": "command", "version": "1", "command": "s-two",
                                    "template": "Hello {date}"})


def test_routes_end_to_end(isolated_settings):
    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        assert client.put("/api/interface-mods", json={"manifest": SEGMENT}).status_code == 409   # off
        isolated_settings.interface.mods = True
        view = client.put("/api/interface-mods", json={"manifest": SEGMENT}).json()
        assert [(mod["kind"], mod["template"]) for mod in view["mods"]] == [("status", SEGMENT["template"])]
        bad = client.put("/api/interface-mods", json={"manifest": {**SEGMENT, "template": "<i>{model}</i>"}})
        assert bad.status_code == 400 and "no < or >" in bad.json()["detail"]
        assert client.post("/api/interface-mods/context/enable").json()["mods"][0]["enabled"] is True
        assert client.post("/api/interface-mods/context/disable").json()["mods"][0]["enabled"] is False
        assert client.get("/api/interface-mods/context/data/todos").status_code == 403         # not a panel
        assert client.delete("/api/interface-mods/context").json()["mods"] == []
