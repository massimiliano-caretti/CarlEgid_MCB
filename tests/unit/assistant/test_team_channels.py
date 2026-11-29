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
    owner = client.post("/api/auth/register", json={"username": "boss", "password": "password123"}).json()
    anna = client.post("/api/auth/register", json={"username": "anna", "password": "password123"}).json()
    marco = client.post("/api/auth/register", json={"username": "marco", "password": "password123"}).json()
    return [{"Authorization": f"Bearer {account['token']}"} | {"id": account["user"]["id"]}
            for account in (owner, anna, marco)]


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
        owner, anna, marco = _accounts(client)
        made = client.post("/api/team-channels", json={"name": "#release", "members": [anna["id"], "nobody"]},
                           headers=_headers(owner))
        assert made.status_code == 200, made.text
        channel = made.json()
        assert channel["name"] == "release" and channel["members"] == [anna["id"]]        # unknown ids dropped
        assert client.post("/api/team-channels", json={"name": "Release"}, headers=_headers(owner)).status_code == 400
        assert client.post("/api/team-channels", json={"name": "x"}, headers=_headers(anna)).status_code == 403
        assert [c["name"] for c in client.get("/api/team-channels", headers=_headers(anna)).json()["channels"]] == ["release"]
        assert client.get("/api/team-channels", headers=_headers(marco)).json()["channels"] == []
        base = f"/api/team-channels/{channel['id']}/messages"
        assert client.get(base, headers=_headers(marco)).status_code == 403              # not a member
        first = client.post(base, json={"text": "When do we ship?"}, headers=_headers(anna)).json()
        reply = client.post(base, json={"text": "Ask @carlegid", "thread": first["id"]}, headers=_headers(owner)).json()
        assert reply["parent_id"] == first["id"] and reply["answering"]
        nested = client.post(base, json={"text": "ok", "thread": reply["id"]}, headers=_headers(anna)).json()
        assert nested["parent_id"] == first["id"]                                        # the same thread
        client.portal.call(team_channels.settled)                                         # the queued answer
        thread = client.get(f"{base}?thread={first['id']}", headers=_headers(anna)).json()["messages"]
        texts = [(m["author"], m["text"]) for m in thread]
        assert texts[:2] == [("anna", "When do we ship?"), ("boss", "Ask @carlegid")] and ("anna", "ok") in texts
        assert ("CarlEgid", "Tuesday at 10.") in texts and any(m["assistant"] for m in thread)
        model, messages = asked[0]
        assert messages[0]["role"] == "system" and "#release" in messages[0]["content"]
        assert messages[1] == {"role": "user", "content": "anna: When do we ship?"}
        top = client.get(base, headers=_headers(anna)).json()["messages"]
        assert len(top) == 1 and top[0]["replies"] == 3
        later = client.post(base, json={"text": "second"}, headers=_headers(anna)).json()
        assert [m["text"] for m in client.get(f"{base}?after={first['id']}", headers=_headers(anna)).json()["messages"]] == ["second"]
        assert later["author"] == "anna"
        tasks = services.scheduler.tasks
        client.post(base, json={"text": "@marco @nobody look"}, headers=_headers(anna))
        assert tasks.notifications(marco["id"]) == []                                      # not a member: no notice
        client.put(f"/api/team-channels/{channel['id']}", json={"members": [anna["id"], marco["id"]]},
                   headers=_headers(owner))
        client.post(base, json={"text": "@Marco look"}, headers=_headers(anna))
        notices = tasks.notifications(marco["id"])
        assert len(notices) == 1 and "anna mentioned you in #release" in notices[0]["title"]
        assert any("CarlEgid answered in #release" in n["title"] for n in tasks.notifications(owner["id"]))
        client.put(f"/api/team-channels/{channel['id']}", json={"archived": True}, headers=_headers(owner))
        assert client.post(base, json={"text": "late"}, headers=_headers(anna)).status_code == 400
        assert client.delete(f"/api/team-channels/{channel['id']}", headers=_headers(owner)).json() == {"removed": True}
        assert client.get(base, headers=_headers(owner)).status_code == 404


def test_the_answer_uses_the_mentioning_accounts_model(monkeypatch):
    from types import SimpleNamespace

    from engine.security.auth import user_groups

    settings = SimpleNamespace(router=SimpleNamespace(fast_model="big:70b"), ollama=SimpleNamespace(default_model="d"))
    services = SimpleNamespace(settings=settings)
    monkeypatch.setattr(user_groups, "model_gate", lambda _s, user_id, model: "small:1b" if user_id == "anna" else model)
    assert team_channels.model_for(services, "anna") == "small:1b"
    assert team_channels.model_for(services, None) == "big:70b"
    assert team_channels.MENTION.search("thanks @CarlEgid!") and not team_channels.MENTION.search("mail@carlegid.org")
