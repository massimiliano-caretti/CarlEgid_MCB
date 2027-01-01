"""
The live checks (engine/api/routes/system/live_checks.py, engine/maintenance/live_checks.py, config/live_checks.yaml)
through the real engine: the owner reads the items, the needs and his answers; an answer is stored with its time and
CarlEgid's version in one atomic write (a failed write keeps the old file, an unreadable file is kept aside); the
export says the failures first; a network user is kept out. The data file is checked too: every route leads to a
place that exists in the interface, every quoted label is an interface string, both languages are there, and no
personal data (no /home path, no e-mail address) is in it.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.unit.api.test_artifact_routes import LAN, _register
from tests.unit.api.test_web_contracts_owner_devices import _client, _ok

ROOT = Path(__file__).resolve().parents[3]
DATA_FILE = ROOT / "config" / "live_checks.yaml"
JS = ROOT / "interface" / "js" / "components"


def _catalog() -> dict:
    from engine.maintenance import live_checks

    return live_checks.catalog()


def _answers_file(settings) -> Path:
    return settings.paths.data_dir / "live_checks" / "answers.json"


# ------------------------------------------------------------------------------------------------- the routes

def test_owner_reads_answers_and_exports(isolated_settings):
    with _client() as client:
        view = _ok(client.get("/api/live-checks"))
        assert view["version"] and view["answers"] == {}
        assert len(view["items"]) == len(_catalog()["items"]) and {area["id"] for area in view["areas"]} >= {"chat"}
        need = view["needs"]["chat_model"]
        assert need["detect"] == "ollama" and need["label"]["en"] and need["available"] in (True, False)
        assert need["reason"] == ("" if need["available"] else "Ollama does not answer")
        assert view["needs"]["internet"]["available"] is None                 # only shown, never checked

        first, second = view["items"][0]["id"], view["items"][1]["id"]
        saved = _ok(client.put(f"/api/live-checks/{first}", json={"state": "fails", "note": "  the button did nothing "}))
        assert saved["id"] == first and saved["state"] == "fails" and saved["note"] == "the button did nothing"
        assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", saved["at"]) and saved["version"] == view["version"]
        _ok(client.put(f"/api/live-checks/{second}", json={"state": "works"}))
        stored = json.loads(_answers_file(isolated_settings).read_text(encoding="utf-8"))
        assert stored["format"] == 1 and set(stored["answers"]) == {first, second}
        assert [p.name for p in _answers_file(isolated_settings).parent.iterdir()] == ["answers.json"]   # no temp left
        assert _ok(client.get("/api/live-checks"))["answers"][first]["note"] == "the button did nothing"

        markdown = client.get("/api/live-checks/export")
        assert markdown.status_code == 200 and markdown.headers["content-type"].startswith("text/markdown")
        assert 'filename="carlegid-live-checks.md"' in markdown.headers["content-disposition"]
        text = markdown.text
        assert text.startswith("# CarlEgid live checks") and "2 of " in text
        assert text.index("## Does not work (1)") < text.index("## Works (1)") < text.index("## To do")
        assert f"- **{first}** " in text and "  > the button did nothing" in text

        exported = client.get("/api/live-checks/export", params={"format": "json"})
        assert 'filename="carlegid-live-checks.json"' in exported.headers["content-disposition"]
        report = exported.json()
        assert report["counts"] == {"works": 1, "fails": 1, "skip": 0, "todo": len(view["items"]) - 2}
        row = next(row for row in report["items"] if row["id"] == first)
        assert row["state"] == "fails" and row["version"] == view["version"] and row["area_title"]

        cleared = _ok(client.put(f"/api/live-checks/{first}", json={"state": ""}))
        assert cleared["id"] == first and cleared["state"] == "" and not cleared.get("note")
        assert first not in _ok(client.get("/api/live-checks"))["answers"]
        noted = _ok(client.put(f"/api/live-checks/{first}", json={"state": "", "note": "not tried: no microphone"}))
        assert noted["state"] == "" and noted["note"] == "not tried: no microphone"     # a note alone is kept


def test_bad_requests(isolated_settings):
    with _client() as client:
        assert client.put("/api/live-checks/NOT-AN-ID", json={"state": "works"}).status_code == 404
        item = _catalog()["items"][0]["id"]
        assert client.put(f"/api/live-checks/{item}", json={"state": "maybe"}).status_code == 422
        assert client.put(f"/api/live-checks/{item}", json={"state": "works", "note": "x" * 5000}).status_code == 422
        assert client.get("/api/live-checks/export", params={"format": "pdf"}).status_code == 422
        assert not _answers_file(isolated_settings).exists()


def test_network_users_are_kept_out(isolated_settings):
    with _client() as client:
        _register(client, "first")                         # the first account is the owner's (admin)
        headers = _register(client, "visitor")
        lan = TestClient(client.app, client=LAN)
        item = _catalog()["items"][0]["id"]
        assert lan.get("/api/live-checks").status_code in (401, 403)
        assert lan.get("/api/live-checks", headers=headers).status_code == 403
        assert lan.put(f"/api/live-checks/{item}", json={"state": "works"}, headers=headers).status_code == 403
        assert lan.get("/api/live-checks/export", headers=headers).status_code == 403
        assert not _answers_file(isolated_settings).exists()


# ------------------------------------------------------------------------------------------------- the store

def test_a_failed_write_keeps_the_old_answers(tmp_path, monkeypatch):
    from engine.maintenance import live_checks

    live_checks.save_answer(tmp_path, "UNS-1", "works", "", "1.0")
    before = live_checks.answers_path(tmp_path).read_bytes()

    def broken(path, data):
        raise OSError("disk full")

    monkeypatch.setattr(live_checks, "atomic_write", broken)
    with pytest.raises(OSError):
        live_checks.save_answer(tmp_path, "UNS-5", "fails", "note", "1.0")
    assert live_checks.answers_path(tmp_path).read_bytes() == before
    with pytest.raises(ValueError):
        live_checks.save_answer(tmp_path, "UNS-1", "perhaps", "", "1.0")


def test_an_unreadable_file_is_kept_aside(tmp_path):
    from engine.maintenance import live_checks

    path = live_checks.answers_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text("{ broken", encoding="utf-8")
    assert live_checks.read_answers(tmp_path) == {}
    aside = [p for p in path.parent.iterdir() if p.name.startswith("answers.json.unreadable-")]
    assert len(aside) == 1 and aside[0].read_text(encoding="utf-8") == "{ broken"
    live_checks.save_answer(tmp_path, "UNS-1", "skip", "", "1.0")
    assert live_checks.read_answers(tmp_path)["UNS-1"]["state"] == "skip"


def test_needs_state_says_what_is_missing_and_why():
    from engine.maintenance import live_checks

    data = {"needs": {"a": {"detect": "ollama"}, "b": {"detect": "comfyui"}, "c": {"detect": "feature:training"},
                      "d": {"detect": "gpu"}, "e": {"detect": "container"}, "f": {"detect": "audioinput"}, "g": {}}}
    state = live_checks.needs_state(data, probes={"ollama": True, "comfyui": None}, features={"memory"}, gpu=False,
                                    container=True)
    assert state["a"] == {"available": True, "reason": "", "detect": "ollama"}
    assert state["b"]["available"] is False and state["b"]["reason"] == "ComfyUI does not answer"
    assert state["c"]["available"] is False and state["c"]["reason"] == "This feature is off in this profile"
    assert state["d"]["available"] is False and "nvidia-smi" in state["d"]["reason"]
    assert state["e"]["available"] is True
    assert state["f"]["available"] is None and state["g"]["available"] is None     # the browser / nobody checks these


# ------------------------------------------------------------------------------------------------- the data file

def test_every_item_is_complete_in_english_and_italian():
    data = _catalog()
    areas = {area["id"] for area in data["areas"]}
    ids = [item["id"] for item in data["items"]]
    assert len(ids) == len(set(ids)) and len(ids) >= 50
    for area in data["areas"]:
        assert area["title"]["en"] and area["title"]["it"]
    for name, need in data["needs"].items():
        assert need["label"]["en"] and need["label"]["it"], name
        detect = need.get("detect", "")
        assert detect in ("", "ollama", "comfyui", "gpu", "container", "audioinput", "videoinput") \
            or detect.startswith("feature:"), name
    for item in data["items"]:
        assert re.fullmatch(r"[A-Z][A-Z0-9-]*[0-9A-Z](\.[a-z0-9]+)?", item["id"]), item["id"]
        assert item["area"] in areas and set(item.get("needs") or []) <= set(data["needs"]), item["id"]
        for field in ("title", "expected"):
            assert item[field]["en"].strip() and item[field]["it"].strip(), (item["id"], field)
        assert item["steps"]["en"] and len(item["steps"]["en"]) == len(item["steps"]["it"]), item["id"]
    used = {area for area in (item["area"] for item in data["items"])}
    assert used == areas                                    # no empty area


def test_every_feature_need_names_a_real_feature():
    from engine.core.features import FEATURES

    for name, need in _catalog()["needs"].items():
        detect = need.get("detect", "")
        if detect.startswith("feature:"):
            assert detect.split(":", 1)[1] in FEATURES, name


def test_every_route_leads_to_a_place_that_exists():
    index = (ROOT / "interface" / "index.html").read_text(encoding="utf-8")
    view = (JS / "live_checks_view.js").read_text(encoding="utf-8")
    shell = (JS / "app_shell.js").read_text(encoding="utf-8")
    sources = "\n".join(path.read_text(encoding="utf-8") for path in (ROOT / "interface" / "js").rglob("*.js"))
    entries = dict(re.findall(r'"(#/[a-z/-]+)": "([a-z-]+)"', view.split("export const ENTRIES", 1)[1].split("};")[0]))
    hashes = set(re.findall(r'hash: "(#/[a-z-]+)"', shell))
    hashes |= {f"#/media-studio/{tab}" for tab in re.findall(r'\["open-media-[a-z]+", "([a-z]+)"\]', shell)}
    hashes |= {"#/artifacts"} if "#/artifacts" in (JS / "artifacts_sidebar.js").read_text(encoding="utf-8") else set()
    keys = set(json.loads((ROOT / "interface" / "i18n" / "keys.json").read_text(encoding="utf-8")))
    startup = json.loads((ROOT / "interface" / "i18n" / "it.json").read_text(encoding="utf-8"))
    pairs = re.findall(r'(?:"([^"]+)"|(\w+)): "([a-z_]+)"', view.split("SETTINGS_CATALOGS = {", 1)[1].split("}")[0])
    page_catalogs = {quoted or bare: catalog for quoted, bare, catalog in pairs}
    assert "export const SETTINGS_CATALOGS = {" in view       # the table is still declared (it may be empty)
    for item in _catalog()["items"]:
        route = item["route"]
        if route.startswith("#/"):
            assert route in entries and route in hashes, (item["id"], route)
            assert f'id="{entries[route]}"' in index, (item["id"], entries[route])
        elif route.startswith("settings:"):
            text = route[len("settings:"):]
            assert text in keys and f'"{text}"' in sources, (item["id"], text)     # a Settings heading, translated
            catalog = startup if text not in page_catalogs else json.loads(
                (ROOT / "interface" / "i18n" / "pages" / page_catalogs[text] / "it.json").read_text(encoding="utf-8"))
            assert text in catalog, (item["id"], text)        # the search box finds it in Italian too
        elif route.startswith("click:#"):
            name = route[len("click:#"):]
            assert f'id="{name}"' in index or f"#{name}\"" in sources or f"#{name}'" in sources, (item["id"], route)
        else:
            pytest.fail(f"{item['id']}: unknown route {route}")


def test_quoted_labels_are_interface_strings():
    keys = set(json.loads((ROOT / "interface" / "i18n" / "keys.json").read_text(encoding="utf-8")))
    for item in _catalog()["items"]:
        for step in item["steps"]["en"]:
            for label in re.findall(r"“([^”]+)”", step):
                assert label in keys or label.startswith("/"), (item["id"], label)


def test_no_personal_data_in_the_data_file():
    text = DATA_FILE.read_text(encoding="utf-8")
    assert "/home/" not in text and "~/" not in text and "/Users/" not in text and "C:\\" not in text
    assert not re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", text)
    assert "TODO_LIST" not in text
