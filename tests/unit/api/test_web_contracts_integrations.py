"""
The integrations routes typed by AR-13 wave 4 that the other tests do not reach (calendar
deletes and contacts, MCP-W): called through the real engine under the response-contract guard
(tests/support/response_contract_guard.py), so a model that would change an answer, or an answer its model rejects,
fails the test at teardown.
"""

from __future__ import annotations

from fastapi.testclient import TestClient


def _ok(response):
    assert response.status_code == 200, (response.request.url, response.status_code, response.text[:300])
    return response.json()


def _client():
    from engine.main import create_app

    return TestClient(create_app(), client=("127.0.0.1", 50000))        # the owner, from this computer


def test_calendar_deletes_and_contacts_answer_unchanged(isolated_settings):
    with _client() as client:
        calendar = client.app.state.services.calendar
        event = calendar.add_event(None, "Dentist", "2099-01-02 10:00", sync_external=False)
        contact = calendar.add_contact(None, "Ada Lovelace", email="ada@example.org")
        found = _ok(client.get("/api/contacts", params={"q": "Ada"}))
        assert [item["id"] for item in found] == [contact["id"]]
        assert _ok(client.delete(f"/api/contacts/{contact['id']}")) == {"deleted": True}
        assert _ok(client.delete(f"/api/contacts/{contact['id']}")) == {"deleted": False}
        assert _ok(client.delete(f"/api/calendar/events/{event['id']}")) == {"deleted": True}


def test_mcp_web_routes_answer_unchanged(isolated_settings, monkeypatch):
    from engine.integrations import mcp_bridge, mcp_catalog, mcp_registry, mcp_web
    from engine.integrations.mcp_registry import Candidate

    server = Candidate(name="io.github.example/weather", title="Weather", description="Forecasts",
                       remotes=[{"type": "streamable-http", "url": "https://weather.example.com/mcp", "headers": []}], free=True)

    async def search(settings, query, limit=8):
        return [server]

    async def get(settings, name):
        return server if name == server.name else None

    async def diagnose(name, config, oauth=None, options=None):
        return {"name": name, "ok": True, "transport": config["transport"], "steps": [], "server": None, "tools": [],
                "stderr": "", "error": None, "total_ms": 12, "env_file": False}

    monkeypatch.setattr(mcp_web, "enabled", lambda settings: True)
    monkeypatch.setattr(mcp_registry, "search", search)
    monkeypatch.setattr(mcp_registry, "get", get)
    monkeypatch.setattr(mcp_bridge, "diagnose_server", diagnose)
    monkeypatch.setattr(mcp_catalog, "static_problem", lambda url: "")      # no name lookup offline
    with _client() as client:
        found = _ok(client.get("/api/mcp-web/search", params={"q": "weather"}))["servers"]
        assert found[0]["name"] == server.name and "plan" in found[0]
        plan = _ok(client.get("/api/mcp-web/plan", params={"server": server.name}))
        assert plan["server"] == server.name and plan["how"] == "remote"
        assert client.get("/api/mcp-web/plan", params={"server": "missing"}).status_code == 404
        tested = _ok(client.post("/api/mcp-web/test", json={"url": "https://weather.example.com/mcp"}))
        assert tested["ok"] is True and tested["total_ms"] == 12
        async def no_start(*args):                                          # the bridge would connect
            return None

        monkeypatch.setattr(client.app.state.services.mcp, "reload", no_start)
        servers = _ok(client.post("/api/mcp-web/add", json={"name": "weather", "url": "https://weather.example.com/mcp"}))
        assert isinstance(servers, list)
        assert client.app.state.services.mcp_config.merged_with({})["weather"]["source"] == "mcp_web"
