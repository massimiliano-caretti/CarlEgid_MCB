"""
UNS-5: the Synthetic data page's routes through the real engine (under the response-contract guard), with a fake model
(no server, no GPU): the catalogue of block kinds and recipes (the shipped examples among them), recipes saved as files
(replaced only with overwrite, deleted into the Trash), validation with every problem, a preview, a full run that asks
first (428) and then runs as a background job into a new dataset folder, stop / resume, and a network client refused.
"""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from engine.domains.science.mlresearch.data_builder import jobs
from tests.support.data_builder_fakes import FakeModels, recipe
from tests.unit.api.test_web_contracts_owner_devices import _client, _ok

BLOCKS = [{"id": "topic", "kind": "category", "values": ["rain", "sun", "snow"]},
          {"id": "q", "kind": "llm_text", "prompt": "Ask about {{ topic }}"},
          {"id": "a", "kind": "llm_text", "prompt": "Answer {{ q }}"}]


@pytest.fixture
def page(isolated_settings, monkeypatch):
    models = FakeModels()
    monkeypatch.setattr("engine.domains.science.mlresearch.data_builder.model_port.LocalModels", lambda services: models)
    with _client() as client:
        yield client
    jobs._live.clear()
    jobs._worker = None


def test_catalogue_recipes_and_the_trash(page):
    catalog = _ok(page.get("/api/data-builder/catalog"))
    assert {"seed", "llm_judge", "check_python", "check_js", "check_sql", "mcp"} <= {k["kind"] for k in catalog["kinds"]}
    assert {"correction_casebook", "sql_practice"} <= {r["name"] for r in catalog["recipes"] if r["example"]}
    example = _ok(page.get("/api/data-builder/recipes/correction_casebook", params={"example": True}))
    assert example["example"] and example["recipe"]["blocks"][0]["path"].endswith("correction_casebook.jsonl")
    body = {"recipe": recipe(BLOCKS, rows=4)}
    assert _ok(page.put("/api/data-builder/recipes/weather", json=body))["name"] == "weather"
    assert page.put("/api/data-builder/recipes/weather", json=body).status_code == 409
    assert _ok(page.put("/api/data-builder/recipes/weather", json={**body, "overwrite": True}))["name"] == "weather"
    assert page.put("/api/data-builder/recipes/../x", json=body).status_code in (400, 404)
    saved = _ok(page.get("/api/data-builder/recipes/weather"))
    assert saved["recipe"]["name"] == "weather" and "blocks:" in saved["text"]
    assert _ok(page.delete("/api/data-builder/recipes/weather"))["removed"] is True
    assert page.get("/api/data-builder/recipes/weather").status_code == 404
    trashed = _ok(page.get("/api/trash"))["entries"]
    assert any(entry.get("source") == "data_builder" for entry in trashed)


def test_validate_and_preview(page):
    bad = _ok(page.post("/api/data-builder/validate", json={"text": "name: x\nrows: 2\nblocks:\n  - {id: a, kind: llm_txt}\n"}))
    assert not bad["report"]["ok"] and bad["report"]["problems"][0]["code"] == "unknown_kind"
    good = _ok(page.post("/api/data-builder/validate", json={"recipe": recipe(BLOCKS, rows=4)}))
    assert good["report"]["ok"] and good["report"]["order"] == ["topic", "q", "a"]
    assert good["report"]["blocks"][1]["read_by"] == ["a"]
    shown = _ok(page.post("/api/data-builder/preview", json={"recipe": recipe(BLOCKS, rows=4), "rows": 2}))
    assert shown["status"] == "finished" and [row["i"] for row in shown["rows"]] == [0, 1]
    assert shown["rows"][0]["record"]["messages"][0]["role"] == "user" and shown["estimate"]["rows"] == 4
    assert page.post("/api/data-builder/preview", json={}).status_code == 400


def test_a_full_run_asks_first_then_runs_in_the_background(page):
    data = recipe(BLOCKS, rows=6, name="weather")
    asked = page.post("/api/data-builder/runs", json={"recipe": data})
    assert asked.status_code == 428 and "confirm first: 6 rows" in asked.json()["detail"]
    started = _ok(page.post("/api/data-builder/runs", json={"recipe": data, "confirm": True}))
    assert started["status"] == "queued"
    deadline = time.monotonic() + 30
    while True:
        state = _ok(page.get(f"/api/data-builder/runs/{started['id']}"))
        if state["status"] not in ("queued", "running", "waiting") or time.monotonic() > deadline:
            break
        time.sleep(0.05)
    assert state["status"] == "finished", state
    assert state["dataset"]["folder"] and state["progress"]["done"] == 6 and len(state["sample"]) == 5
    listed = _ok(page.get("/api/data-builder/runs"))
    assert listed["runs"][0]["id"] == started["id"] and listed["active"] is False
    assert page.post(f"/api/data-builder/runs/{started['id']}/resume", json={"confirm": True}).status_code == 409
    assert page.post(f"/api/data-builder/runs/{started['id']}/resume", json={}).status_code == 428
    assert page.get("/api/data-builder/runs/nope").status_code == 404


def test_a_network_client_is_refused(isolated_settings):
    from engine.main import create_app

    with TestClient(create_app(), client=("192.168.1.50", 50000)) as client:
        for method, path in (("get", "/api/data-builder/catalog"), ("post", "/api/data-builder/preview"),
                             ("post", "/api/data-builder/runs"), ("get", "/api/data-builder/runs")):
            assert getattr(client, method)(path).status_code in (401, 403)
