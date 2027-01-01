"""
The trash routes (engine/api/routes/system/trash.py): list / restore / empty for the owner; a network user gets 403.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

LOCAL = ("127.0.0.1", 50000)
LAN = ("192.168.1.50", 50001)


@pytest.fixture()
def app(isolated_settings):
    from engine.main import create_app

    application = create_app()
    with TestClient(application, client=LOCAL):
        yield application


def test_trash_api_owner_only_round_trip(app, isolated_settings, tmp_path):
    from engine.storage.trash import Trash

    trash = Trash(isolated_settings.paths.data_dir / "trash")
    kept = tmp_path / "kept.txt"
    kept.write_text("approved delete")
    entry = trash.keep(kept, reason="approved delete")
    local, lan = TestClient(app, client=LOCAL), TestClient(app, client=LAN)
    listed = local.get("/api/trash").json()
    assert [e["original"] for e in listed["entries"]] == [str(kept)] and listed["days"] == 30

    token = lan.post("/api/auth/register", json={"username": "rete", "password": "segreta123-test-passphrase"}).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    assert lan.get("/api/trash", headers=headers).status_code == 403
    assert lan.post(f"/api/trash/{entry.id}/restore", headers=headers).status_code == 403
    assert lan.post("/api/trash/empty", headers=headers).status_code == 403

    assert local.post("/api/trash/missing/restore").status_code == 404
    restored = local.post(f"/api/trash/{entry.id}/restore")
    assert restored.status_code == 200 and kept.read_text() == "approved delete"
    assert local.get("/api/trash").json()["entries"] == []
    other = tmp_path / "other.txt"
    other.write_text("x")
    trash.keep(other)
    assert local.post("/api/trash/empty").json()["removed"] >= 1
