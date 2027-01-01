"""
FEAT-18: shared team channels with threads and @CarlEgid mentions (engine/assistant/team_channels.py, the routes of
engine/api/routes/chat/team_channels.py). The owner creates a channel and chooses its members; a member reads and
writes it, anyone else gets 403 (and does not see it in the list); a reply goes to its thread (a reply to a reply
too); ?after returns only the later messages; a mention of @CarlEgid has the Entity answer in the thread with the
model the mentioning account may use (its groups' limit), from the thread as the context; an archived channel takes
no message; a deleted account leaves its channels.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from engine.assistant import team_channels


def _accounts(client):
    owner = client.post("/api/auth/register", json={"username": "boss", "password": "password123-test-passphrase"}).json()
    member1 = client.post("/api/auth/register", json={"username": "member1", "password": "password123-test-passphrase"}).json()
    member2 = client.post("/api/auth/register", json={"username": "member2", "password": "password123-test-passphrase"}).json()
    return [{"Authorization": f"Bearer {account['token']}"} | {"id": account["user"]["id"]}
            for account in (owner, member1, member2)]


def _headers(account):
    return {key: value for key, value in account.items() if key != "id"}


def test_members_write_threads_and_carlegid_answers(isolated_settings, monkeypatch):
    from engine.main import create_app

    asked = []

    async def chat(model, messages, *args, **kwargs):
        asked.append((model, messages))
        return {"content": "Tuesday at 10."}

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        services = client.app.state.services
        monkeypatch.setattr(services.ollama, "chat", chat)
        owner, member1, member2 = _accounts(client)
        made = client.post("/api/team-channels", json={"name": "#release", "members": [member1["id"], "nobody"]},
                           headers=_headers(owner))
        assert made.status_code == 200, made.text
        channel = made.json()
        assert channel["name"] == "release" and channel["members"] == [member1["id"]]        # unknown ids dropped
        assert client.post("/api/team-channels", json={"name": "Release"}, headers=_headers(owner)).status_code == 400
        assert client.post("/api/team-channels", json={"name": "x"}, headers=_headers(member1)).status_code == 403
        assert [c["name"] for c in client.get("/api/team-channels", headers=_headers(member1)).json()["channels"]] == ["release"]
        assert client.get("/api/team-channels", headers=_headers(member2)).json()["channels"] == []
        base = f"/api/team-channels/{channel['id']}/messages"
        assert client.get(base, headers=_headers(member2)).status_code == 403              # not a member
        first = client.post(base, json={"text": "When do we ship?"}, headers=_headers(member1)).json()
        reply = client.post(base, json={"text": "Ask @carlegid", "thread": first["id"]}, headers=_headers(owner)).json()
        assert reply["parent_id"] == first["id"] and reply["answering"]
        nested = client.post(base, json={"text": "ok", "thread": reply["id"]}, headers=_headers(member1)).json()
        assert nested["parent_id"] == first["id"]                                        # the same thread
        client.portal.call(team_channels.settled)                                         # the queued answer
        thread = client.get(f"{base}?thread={first['id']}", headers=_headers(member1)).json()["messages"]
        texts = [(m["author"], m["text"]) for m in thread]
        assert texts[:2] == [("member1", "When do we ship?"), ("boss", "Ask @carlegid")] and ("member1", "ok") in texts
        assert ("CarlEgid", "Tuesday at 10.") in texts and any(m["assistant"] for m in thread)
        model, messages = asked[0]
        assert messages[0]["role"] == "system" and "#release" in messages[0]["content"]
        assert messages[1] == {"role": "user", "content": "member1: When do we ship?"}
        top = client.get(base, headers=_headers(member1)).json()["messages"]
        assert len(top) == 1 and top[0]["replies"] == 3
        later = client.post(base, json={"text": "second"}, headers=_headers(member1)).json()
        assert [m["text"] for m in client.get(f"{base}?after={first['id']}", headers=_headers(member1)).json()["messages"]] == ["second"]
        assert later["author"] == "member1"
        tasks = services.scheduler.tasks
        client.post(base, json={"text": "@member2 @nobody look"}, headers=_headers(member1))
        assert tasks.notifications(member2["id"]) == []                                      # not a member: no notice
        client.put(f"/api/team-channels/{channel['id']}", json={"members": [member1["id"], member2["id"]]},
                   headers=_headers(owner))
        client.post(base, json={"text": "@Member2 look"}, headers=_headers(member1))
        notices = tasks.notifications(member2["id"])
        assert len(notices) == 1 and "member1 mentioned you in #release" in notices[0]["title"]
        assert any("CarlEgid answered in #release" in n["title"] for n in tasks.notifications(owner["id"]))
        client.put(f"/api/team-channels/{channel['id']}", json={"archived": True}, headers=_headers(owner))
        assert client.post(base, json={"text": "late"}, headers=_headers(member1)).status_code == 400
        assert client.delete(f"/api/team-channels/{channel['id']}", headers=_headers(owner)).json() == {"removed": True}
        assert client.get(base, headers=_headers(owner)).status_code == 404


def test_the_answer_uses_the_mentioning_accounts_model(monkeypatch):
    from types import SimpleNamespace

    from engine.security.auth import user_groups

    settings = SimpleNamespace(router=SimpleNamespace(fast_model="big:70b"), ollama=SimpleNamespace(default_model="d"))
    services = SimpleNamespace(settings=settings)
    monkeypatch.setattr(user_groups, "model_gate", lambda _s, user_id, model: "small:1b" if user_id == "member1" else model)
    assert team_channels.model_for(services, "member1") == "small:1b"
    assert team_channels.model_for(services, None) == "big:70b"
    assert team_channels.MENTION.search("thanks @CarlEgid!") and not team_channels.MENTION.search("mail@carlegid.org")


def test_files_in_a_channel_for_its_members_only(isolated_settings, monkeypatch):
    """A member attaches files to a message (or a reply); members read them, anyone else gets 403 before a byte is
    read or written; an archived channel takes no file but its files stay readable; too many or too large files are
    refused and nothing stays on disk; deleting the channel removes its files."""
    from pathlib import Path

    from engine.main import create_app

    asked = []

    async def chat(model, messages, *args, **kwargs):
        asked.append(messages)
        return {"content": "Seen."}

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        services = client.app.state.services
        monkeypatch.setattr(services.ollama, "chat", chat)
        owner, member1, member2 = _accounts(client)
        channel = client.post("/api/team-channels", json={"name": "files", "members": [member1["id"]]},
                              headers=_headers(owner)).json()
        base = f"/api/team-channels/{channel['id']}"
        folder = Path(services.settings.paths.data_dir) / team_channels.FOLDER / channel["id"]
        sent = client.post(f"{base}/messages/files", data={"text": "the plan @CarlEgid"}, headers=_headers(member1),
                           files=[("files", ("plan v1.txt", b"step one", "text/plain")),
                                  ("files", ("shot.png", b"\x89PNG fake", "image/png"))])
        assert sent.status_code == 200, sent.text
        message = sent.json()
        assert [(f["name"], f["kind"], f["size"]) for f in message["files"]] == [("plan v1.txt", "text", 8),
                                                                                  ("shot.png", "image", 9)]
        only_files = client.post(f"{base}/messages/files", data={"thread": message["id"]}, headers=_headers(owner),
                                 files=[("files", ("../../evil.sh", b"echo", "text/x-sh"))]).json()
        assert only_files["parent_id"] == message["id"] and only_files["text"] == ""
        assert only_files["files"][0]["name"] == "evil.sh"                                 # a safe name, in its folder
        assert sorted(path.name for path in folder.iterdir()) == ["evil.sh", "plan v1.txt", "shot.png"]
        listed = client.get(f"{base}/messages", headers=_headers(member1)).json()["messages"]
        assert [f["name"] for f in listed[0]["files"]] == ["plan v1.txt", "shot.png"]
        thread = client.get(f"{base}/messages?thread={message['id']}", headers=_headers(member1)).json()["messages"]
        assert [f["name"] for m in thread for f in m["files"]] == ["plan v1.txt", "shot.png", "evil.sh"]
        url = message["files"][0]["url"]
        got = client.get(url, headers=_headers(member1))
        assert got.status_code == 200 and got.content == b"step one" and "attachment" in got.headers["content-disposition"]
        assert "inline" in client.get(f"{message['files'][1]['url']}?inline=1", headers=_headers(owner)).headers[
            "content-disposition"]
        assert client.get(url, headers=_headers(member2)).status_code == 403                    # not a member
        assert client.get(f"{base}/files/nothing", headers=_headers(member1)).status_code == 404
        refused = client.post(f"{base}/messages/files", data={"text": "x"}, headers=_headers(member2),
                              files=[("files", ("a.txt", b"a", "text/plain"))])
        assert refused.status_code == 403
        too_many = client.post(f"{base}/messages/files", headers=_headers(member1),
                               files=[("files", (f"{n}.txt", b"a", "text/plain")) for n in range(6)])
        assert too_many.status_code == 400
        monkeypatch.setattr(team_channels, "MAX_FILE_BYTES", 4)
        assert client.post(f"{base}/messages/files", headers=_headers(member1),
                           files=[("files", ("big.txt", b"12345", "text/plain"))]).status_code == 413
        assert client.post(f"{base}/messages/files", data={"thread": "nothing"}, headers=_headers(member1),
                           files=[("files", ("ok.txt", b"1", "text/plain"))]).status_code == 404   # no such thread
        assert len(list(folder.iterdir())) == 3                                                    # nothing left behind
        client.portal.call(team_channels.settled)
        assert "[attached: plan v1.txt, shot.png]" in asked[0][-1]["content"]                     # CarlEgid sees names
        client.put(base, json={"archived": True}, headers=_headers(owner))
        assert client.post(f"{base}/messages/files", headers=_headers(member1),
                           files=[("files", ("late.txt", b"1", "text/plain"))]).status_code == 400
        assert client.get(url, headers=_headers(member1)).status_code == 200                      # still readable
        assert client.delete(base, headers=_headers(owner)).json() == {"removed": True}
        assert not folder.exists()
