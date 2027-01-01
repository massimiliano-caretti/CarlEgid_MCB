"""
Settings > Updates' routes (engine/api/routes/system/updates.py): the status without network, the check, and the
update refused when GitHub moved since the owner's check or something blocks it; accepted, it takes the safety
backup first and starts the helper for exactly the checked commit. The owner's only: another device without a
session is refused. No git, no network, no helper: the check, the backup and the spawn are fakes.
"""

from __future__ import annotations

from types import SimpleNamespace


def test_the_update_routes(isolated_settings, monkeypatch):
    from fastapi.testclient import TestClient

    from engine.app import update_apply, updates
    from engine.main import create_app

    answer = {"state": "available", "can_update": True, "remote_head": "abc123", "remote_version": "G:001.0002",
              "blockers": [], "error": None}
    checks, spawned = [], []
    monkeypatch.setattr(updates, "inspect", lambda root=None, fetch=True: checks.append(fetch) or dict(answer))
    monkeypatch.setattr(update_apply, "_spawn", lambda data_dir, target, version, *back: spawned.append((target, version, *back)) or 0)

    def never(*args, **kwargs):
        raise AssertionError("no helper may start from a test")
    monkeypatch.setattr(update_apply, "subprocess", SimpleNamespace(Popen=never, DEVNULL=-3, STDOUT=-2))
    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        status = client.get("/api/system/updates").json()
        assert status["check"] == {} and status["apply"] == {"state": ""} and status["version"] and checks == []
        # the repository ships the owner's release key (G:001.0759): no "not checked" note
        assert status["signature_note"] is None
        assert client.post("/api/system/updates/check").json()["state"] == "available" and checks == [True]
        assert client.get("/api/system/updates").json()["check"]["remote_head"] == "abc123"

        moved = client.post("/api/system/updates/apply", json={"target": "older"})
        assert moved.status_code == 409 and "GitHub has changed" in moved.json()["detail"] and spawned == []
        answer.update(can_update=False, blockers=[{"text": "Files of CarlEgid changed on this computer: app.py."}])
        blocked = client.post("/api/system/updates/apply", json={"target": "abc123"})
        assert blocked.status_code == 409 and "app.py" in blocked.json()["detail"] and spawned == []

        answer.update(can_update=True, blockers=[])
        backups = []
        monkeypatch.setattr(app.state.services.backups, "create_backup", lambda: backups.append(1) or {"name": "b.zip"})
        started = client.post("/api/system/updates/apply", json={"target": "abc123"}).json()
        assert started["state"] == "waiting" and started["backup"] == "b.zip" and backups == [1]
        assert spawned == [("abc123", "G:001.0002")]
        assert client.post("/api/system/updates/apply", json={"target": "abc123"}).json()["state"] == "waiting"
        assert spawned == [("abc123", "G:001.0002")]                      # one at a time

        # going back: only to the commit the page was told, by the same steps and with its own safety backup
        update_apply._write(app.state.services.settings.paths.data_dir, state="done", target="abc123", previous="old1")
        way = {"target": "old1", "version": "G:001.0001", "migrated": True}
        monkeypatch.setattr(update_apply, "way_back", lambda data_dir: way)
        assert client.get("/api/system/updates").json()["back"] == way
        assert client.post("/api/system/updates/back", json={"target": "another"}).status_code == 409
        assert client.post("/api/system/updates/back", json={"target": "old1"}).status_code == 409     # data migrated
        way["migrated"] = False
        assert spawned == [("abc123", "G:001.0002")] and backups == [1]
        returning = client.post("/api/system/updates/back", json={"target": "old1"}).json()
        assert returning["state"] == "waiting" and returning["back"] and returning["backup"] == "b.zip"
        assert spawned[-1] == ("old1", "G:001.0001", True) and backups == [1, 1]
    with TestClient(app, client=("192.168.1.50", 50000)) as other:
        assert other.get("/api/system/updates").status_code in (401, 403)
        assert other.post("/api/system/updates/back", json={"target": "old1"}).status_code in (401, 403)
