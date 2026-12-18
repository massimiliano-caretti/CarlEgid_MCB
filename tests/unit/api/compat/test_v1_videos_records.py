"""
Proposal item 08: the records of the OpenAI Videos API (/v1/videos): the list's pages, delete (the files stay),
cancellation, remix, each account's own videos, the keys and scopes, a restart. The fakes are those of
test_v1_videos.py (no ComfyUI, GPU or ffmpeg runs).
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from fastapi.testclient import TestClient

from tests.unit.api.compat.test_v1_videos import (LAN, OBJECT_FIELDS, PROMPT, comfy, create,  # noqa: F401 - fixture
                                                  openai_error, png_bytes, wait_done, wait_running)
from tests.unit.llm.catalogue.test_api_compat import app_client  # noqa: F401 - fixture


# --------------------------------------------------------------------------- #
# List, delete, remix
# --------------------------------------------------------------------------- #

def test_the_list_pages_with_after_limit_and_order(app_client, comfy):
    ids = [create(app_client)["id"] for _ in range(3)]
    for video_id in ids:
        wait_done(app_client, video_id)
    first = app_client.get("/v1/videos", params={"limit": 2}).json()
    assert first["object"] == "list" and [item["id"] for item in first["data"]] == ids[::-1][:2]
    assert first["has_more"] is True and first["first_id"] == ids[2] and first["last_id"] == ids[1]
    rest = app_client.get("/v1/videos", params={"limit": 2, "after": first["last_id"]}).json()
    assert [item["id"] for item in rest["data"]] == [ids[0]] and rest["has_more"] is False
    ascending = app_client.get("/v1/videos", params={"order": "asc"}).json()
    assert [item["id"] for item in ascending["data"]] == ids and all(set(i) == OBJECT_FIELDS for i in ascending["data"])
    empty = app_client.get("/v1/videos", params={"after": ids[0]}).json()
    assert empty["data"] == [] and empty["first_id"] is None and empty["has_more"] is False


def test_delete_forgets_the_video_and_keeps_its_files(app_client, comfy):
    from engine.api.compat import video_store

    video = wait_done(app_client, create(app_client)["id"])
    record = video_store.store_for(app_client.app_ref.state.services.settings).records[video["id"]]
    files = [Path(path) for path in record["files"].values()]
    assert len(files) == 3 and all(path.is_file() for path in files)
    assert app_client.delete(f"/v1/videos/{video['id']}").json() == {"id": video["id"], "object": "video.deleted",
                                                                     "deleted": True}
    openai_error(app_client.get(f"/v1/videos/{video['id']}"), 404, code="video_not_found")
    openai_error(app_client.get(f"/v1/videos/{video['id']}/content"), 404)
    openai_error(app_client.delete(f"/v1/videos/{video['id']}"), 404)
    assert app_client.get("/v1/videos").json()["data"] == []
    assert all(path.is_file() for path in files)                     # never removed from disk


def test_delete_of_a_running_video_cancels_its_generation(app_client, comfy):
    comfy.hold = True
    video = create(app_client)
    wait_running(app_client, comfy)
    assert app_client.delete(f"/v1/videos/{video['id']}").json()["deleted"] is True
    deadline = time.monotonic() + 5
    while not comfy.cancelled:
        assert time.monotonic() < deadline, "the generation was not stopped"
        time.sleep(0.01)
    from engine.api.compat.video_jobs import jobs

    while jobs().running("_guest"):                                   # the task ends just after the cancellation
        assert time.monotonic() < deadline, "the job still counts as running"
        time.sleep(0.01)
    assert app_client.get("/v1/videos").json()["data"] == []
    assert not list(comfy.folder.iterdir())                         # it never finished


def test_remix_makes_a_new_video_from_the_same_settings(app_client, comfy):
    source = wait_done(app_client, create(app_client, seconds="8", size="720x1280")["id"])
    answer = app_client.post(f"/v1/videos/{source['id']}/remix", json={"prompt": "the same, at night"})
    assert answer.status_code == 200, answer.text
    remix = answer.json()
    assert remix["remixed_from_video_id"] == source["id"] and remix["id"] != source["id"]
    assert (remix["size"], remix["seconds"]) == (source["size"], source["seconds"]) == ("480x832", "8")
    wait_done(app_client, remix["id"])
    run = comfy.runs[-1]
    assert run["start_image"].name.endswith("_thumbnail.webp")       # the source's first frame starts the remix
    assert "the same, at night" in json.dumps(run["workflow"])
    openai_error(app_client.post(f"/v1/videos/{source['id']}/remix", json={}), 400, "prompt")
    picture = png_bytes()
    with_reference = app_client.post("/v1/videos", data={"prompt": "x"},
                                     files={"input_reference": ("r.png", picture, "image/png")}).json()
    wait_done(app_client, with_reference["id"])
    wait_done(app_client, app_client.post(f"/v1/videos/{with_reference['id']}/remix", json={"prompt": "y"}).json()["id"])
    assert comfy.runs[-1]["start_image"].name.endswith("_reference.png")


# --------------------------------------------------------------------------- #
# Accounts, keys, restart
# --------------------------------------------------------------------------- #

def network_key(app_client, name: str = "lan_video") -> tuple[TestClient, dict]:
    from tests.unit.security.auth.test_keys_api_keys import bearer

    lan = TestClient(app_client.app_ref, client=LAN)
    lan.portal = app_client.portal                  # the engine's event loop: the background generations run there
    token = lan.post("/api/auth/register", json={"username": name, "password": "segreta123-test-passphrase"}).json()["token"]
    created = lan.post("/api/api-keys", json={"name": "k", "scope": "full"}, headers={"Authorization": f"Bearer {token}"})
    assert created.status_code == 200, created.text
    return lan, bearer(created.json()["key"])


def test_each_account_sees_only_its_own_videos(app_client, comfy):
    mine = wait_done(app_client, create(app_client)["id"])
    lan, key = network_key(app_client)
    theirs = wait_done(lan, create(lan, headers=key)["id"], headers=key)
    assert [item["id"] for item in app_client.get("/v1/videos").json()["data"]] == [mine["id"]]
    assert [item["id"] for item in lan.get("/v1/videos", headers=key).json()["data"]] == [theirs["id"]]
    for client, headers, other in ((app_client, {}, theirs), (lan, key, mine)):
        openai_error(client.get(f"/v1/videos/{other['id']}", headers=headers), 404)
        openai_error(client.get(f"/v1/videos/{other['id']}/content", headers=headers), 404)
        openai_error(client.post(f"/v1/videos/{other['id']}/remix", json={"prompt": "x"}, headers=headers), 404)
        openai_error(client.delete(f"/v1/videos/{other['id']}", headers=headers), 404)
        openai_error(client.get("/v1/videos", params={"after": other["id"]}, headers=headers), 400, "after")
    assert app_client.get(f"/v1/videos/{mine['id']}").status_code == 200       # nothing was deleted


def test_a_network_user_gets_one_video_at_a_time(app_client, comfy):
    lan, key = network_key(app_client, "lan_busy")
    comfy.hold = True
    first = create(lan, headers=key)
    busy = lan.post("/v1/videos", json={"prompt": "x"}, headers=key)
    assert openai_error(busy, 429, code="rate_limit_exceeded") and busy.headers["retry-after"] == "5"
    create(app_client)                                                        # the owner has no such limit
    comfy.release.set()
    wait_done(lan, first["id"], headers=key)
    assert create(lan, headers=key)["status"] == "queued"


def test_keys_and_scopes_follow_the_v1_rules(app_client, comfy):
    from tests.unit.llm.catalogue.test_api_compat import set_api_key
    from tests.unit.security.auth.test_keys_api_keys import bearer, new_key

    project = app_client.post("/api/projects", json={"name": "Thesis"}).json()
    scoped = bearer(new_key(app_client, scope="project", target=project["id"])["key"])
    some_id = "video_" + "0" * 32
    calls = (("post", "/v1/videos", {"json": {"prompt": "x"}}), ("get", "/v1/videos", {}),
             ("get", f"/v1/videos/{some_id}", {}), ("get", f"/v1/videos/{some_id}/content", {}),
             ("delete", f"/v1/videos/{some_id}", {}), ("post", f"/v1/videos/{some_id}/remix", {"json": {"prompt": "x"}}))
    for method, path, kwargs in calls:
        openai_error(getattr(app_client, method)(path, headers=scoped, **kwargs), 403, code="permission_denied")
    set_api_key(app_client.app_ref, "s3cret")
    try:
        for method, path, kwargs in calls:
            body = openai_error(getattr(app_client, method)(path, **kwargs), 401, code="invalid_api_key")
            assert body["type"] == "authentication_error"
        assert app_client.get("/v1/videos", headers={"Authorization": "Bearer s3cret"}).status_code == 200
    finally:
        set_api_key(app_client.app_ref, "")
    assert comfy.runs == []


def test_the_list_survives_a_restart_and_an_unfinished_video_is_failed(app_client, comfy, monkeypatch):
    from engine.api.compat import video_store

    settings = app_client.app_ref.state.services.settings
    done = wait_done(app_client, create(app_client)["id"])
    path = video_store.store_for(settings).path
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert PROMPT not in path.read_text(encoding="utf-8")                     # the prompt is never kept
    unfinished = {**saved["videos"][0], "id": "video_" + "1" * 32, "status": "in_progress", "progress": 40,
                  "completed_at": None, "files": {}, "seq": 99}
    path.write_text(json.dumps({"videos": saved["videos"] + [unfinished]}), encoding="utf-8")
    monkeypatch.setattr(video_store, "_STORES", {})                           # a new run of the engine
    listed = app_client.get("/v1/videos").json()["data"]
    assert [item["id"] for item in listed] == [unfinished["id"], done["id"]]
    assert listed[0]["status"] == "failed" and listed[0]["error"]["code"] == "interrupted"
    assert app_client.get(f"/v1/videos/{done['id']}/content").status_code == 200
    on_disk = {item["id"]: item for item in json.loads(path.read_text(encoding="utf-8"))["videos"]}
    assert on_disk[unfinished["id"]]["status"] == "failed"                     # written back at once
    path.write_text("{broken", encoding="utf-8")
    monkeypatch.setattr(video_store, "_STORES", {})
    assert app_client.get("/v1/videos").json()["data"] == []
    assert path.with_name("videos.json.unreadable").read_text(encoding="utf-8") == "{broken"   # kept aside
