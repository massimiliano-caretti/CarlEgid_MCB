"""
PC-8.13 over the API: the patch's hunks (GET .../patch "files"), apply with chosen hunks, undo from the restore point
(the owner only, after a confirmation) and the "delivery" every client reads.
"""

from __future__ import annotations

from tests.unit.api.routes.chat.test_agent_projects_routes import PLAN, clients, wait_until_ended  # noqa: F401


def test_hunks_apply_and_undo_from_the_api(clients):  # noqa: F811
    local, network, guest, folder, _ = clients
    project = local.post("/api/projects/agents", json={"goal": "Say hello", "folder": str(folder), "plan": PLAN,
                                                       "run": True}).json()
    view = wait_until_ended(local, project["id"])
    base = f"/api/projects/agents/{project['id']}"
    assert view["delivery"]["kind"] == "project" and view["delivery"]["hunks"] is True
    assert view["delivery"]["files"] == [{"path": "hello.txt", "status": "added"}]
    files = local.get(f"{base}/patch").json()["files"]
    assert [row["path"] for row in files] == ["hello.txt"] and files[0]["hunks"][0]["added"] == ["hello\n"]
    refused = local.post(f"{base}/apply", json={"confirm": True, "hunks": {"nope.txt": ["x"]}})
    assert refused.status_code == 409 and "not in the patch" in refused.json()["detail"]
    chosen = {"hello.txt": [files[0]["hunks"][0]["id"]]}
    applied = local.post(f"{base}/apply", json={"confirm": True, "hunks": chosen}).json()
    assert applied["written"] == ["hello.txt"] and (folder / "hello.txt").exists()
    delivery = applied["project"]["delivery"]
    assert delivery["status"] == "applied" and delivery["undo"]["checkpoint"] and delivery["state"] == "current"
    assert network.post(f"{base}/undo", headers=guest, json={"confirm": True}).status_code in (403, 404)
    assert local.post(f"{base}/undo", json={}).status_code == 400 and (folder / "hello.txt").exists()
    undone = local.post(f"{base}/undo", json={"confirm": True}).json()
    assert not (folder / "hello.txt").exists() and undone["restored"]
    assert undone["project"]["integration"]["status"] == "ready"
    assert undone["project"]["decisions"][-1]["kind"] == "undo"
    assert local.post(f"{base}/undo", json={"confirm": True}).status_code == 409
