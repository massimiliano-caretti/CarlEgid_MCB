"""
UNS-14: the default sites of a research (engine/api/routes/chat/research.py) through the real engine under the
response-contract guard, and the chat route's check of the `research` field (a request without it is unchanged).
"""

from __future__ import annotations

from fastapi.testclient import TestClient

LOCAL, LAN = ("127.0.0.1", 50000), ("192.168.1.50", 50001)


def _ok(response):
    assert response.status_code == 200, (response.request.url, response.status_code, response.text[:300])
    return response.json()


def test_the_sites_are_saved_per_user_and_checked(isolated_settings):
    from engine.main import create_app

    application = create_app()
    with TestClient(application, client=LOCAL) as api:
        view = _ok(api.get("/api/research/sites"))
        assert view == {"allow": [], "block": [], "saved": False, "engine_allow": [], "engine_block": [],
                        "review_plan": False}
        saved = _ok(api.put("/api/research/sites", json={"allow": "https://www.Example.com/, *.docs.org",
                                                          "block": ["spam.example"]}))
        assert saved["allow"] == ["example.com", "*.docs.org"] and saved["block"] == ["spam.example"] and saved["saved"]
        assert _ok(api.get("/api/research/sites"))["allow"] == ["example.com", "*.docs.org"]
        refused = api.put("/api/research/sites", json={"allow": ["not a site?"], "block": []})
        assert refused.status_code == 400 and "not a site?" in refused.text
        assert _ok(api.get("/api/research/sites"))["block"] == ["spam.example"]        # nothing changed by a refusal


def test_a_guest_from_the_network_cannot_save(isolated_settings):
    from engine.main import create_app

    application = create_app()
    with TestClient(application, client=LAN) as api:
        response = api.put("/api/research/sites", json={"allow": [], "block": ["x.org"]})
        assert response.status_code in (401, 403)


def test_the_chat_route_refuses_a_research_field_it_does_not_understand(isolated_settings):
    from engine.main import create_app

    application = create_app()
    with TestClient(application, client=LOCAL) as api:
        for research in ({"step": "go"}, {"step": "run", "queries": []}, {"step": "plan", "block_sites": ["a b?"]}):
            response = api.post("/api/chat", json={"message": "Why?", "research": research})
            assert response.status_code == 400 and "Research plan not understood" in response.text
