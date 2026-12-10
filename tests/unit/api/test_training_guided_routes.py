"""
PC-5.4: the guided path's data routes (engine/api/routes/system/training_guided.py) through the real engine under
the response-contract guard, with small files only (no model, no GPU): the facts, the importer's dry run with its
problem codes, a prepared NEW folder from a picked file and from a dropped upload, the sample read that lets it
train; refusals are 400 with the reason; a network client is refused everywhere.
"""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from tests.unit.api.test_web_contracts_owner_devices import _client, _ok


def _rows(count: int) -> str:
    return "".join(json.dumps({"messages": [{"role": "user", "content": f"q {i} words"},
                                            {"role": "assistant", "content": f"a {i} words"}]}) + "\n"
                   for i in range(count))


def test_check_prepare_and_read_the_sample_of_a_picked_file(isolated_settings, tmp_path):
    raw = tmp_path / "mine.jsonl"
    raw.write_text(_rows(30), encoding="utf-8")
    with _client() as client:
        facts = _ok(client.get("/api/training/guided/dataset", params={"path": str(raw)}))
        assert facts == {"path": str(raw), "name": "mine.jsonl", "exists": True, "kind": "file", "ready": False}
        assert _ok(client.get("/api/training/guided/dataset"))["exists"] is False
        checked = _ok(client.post("/api/training/guided/dataset/check", json={"path": str(raw)}))
        assert [p["code"] for p in checked["problems"]] == ["not_ready", "few_rows"]
        assert checked["rows"]["kept"] == 30 and checked["format"]["detected"] == "messages"
        made = _ok(client.post("/api/training/guided/dataset/prepare", json={"source": str(raw), "name": "mine"}))
        folder = made["folder"]
        assert made["facts"]["ready"] is True and made["facts"]["sample_read"] is False
        again = _ok(client.post("/api/training/guided/dataset/check", json={"path": folder}))
        assert "sample_unread" in [p["code"] for p in again["problems"]]
        read = _ok(client.post("/api/training/guided/dataset/sample-read", json={"path": folder}))
        assert read["facts"]["sample_read"] is True and len(read["sha256"]) == 64
        missing = client.post("/api/training/guided/dataset/check", json={"path": str(tmp_path / "none")})
        assert missing.status_code == 400 and "no such file" in missing.json()["detail"]
        refused = client.post("/api/training/guided/dataset/sample-read", json={"path": str(tmp_path)})
        assert refused.status_code == 400 and "not a training folder" in refused.json()["detail"]


def test_a_dropped_file_is_imported_into_a_new_folder(isolated_settings):
    with _client() as client:
        made = _ok(client.post("/api/training/guided/dataset/upload", data={"name": "dropped set"},
                               files={"file": ("chats.jsonl", _rows(12).encode(), "application/x-ndjson")}))
        assert "dropped_set-" in made["folder"] and made["summary"]["kept"] == 12 and made["facts"]["ready"] is True
        wrong = client.post("/api/training/guided/dataset/upload", files={"file": ("weights.bin", b"\0", "x/y")})
        assert wrong.status_code == 400 and "not a dataset" in wrong.json()["detail"]


def test_a_network_client_is_refused(isolated_settings):
    from engine.main import create_app

    with TestClient(create_app(), client=("192.168.1.40", 50000)) as network:
        assert network.get("/api/training/guided/dataset", params={"path": "/x"}).status_code in (401, 403)
        for path in ("check", "sample-read"):
            assert network.post(f"/api/training/guided/dataset/{path}", json={"path": "/x"}).status_code in (401, 403)
        assert network.post("/api/training/guided/dataset/prepare", json={"source": "/x"}).status_code in (401, 403)
        upload = network.post("/api/training/guided/dataset/upload", files={"file": ("a.jsonl", b"{}", "x/y")})
        assert upload.status_code in (401, 403)
