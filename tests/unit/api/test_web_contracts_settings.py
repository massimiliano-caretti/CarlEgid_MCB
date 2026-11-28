"""
The routes typed by AR-13 wave 3 that the other tests do not reach (canvas, answer variants and branches, follow-up
suggestions, saved prompt versions, recipes started in the background, imported and reproduced runs, model refresh /
import, the MCP catalog and connectors, the tool list, signed-in devices, the channels' configuration and pairing):
called through the real engine under the response-contract guard (tests/support/response_contract_guard.py), so a
model that would change an answer, or an answer its model rejects, fails the test at teardown.
"""

from __future__ import annotations

from fastapi.testclient import TestClient


def _ok(response):
    assert response.status_code == 200, (response.request.url, response.status_code, response.text[:300])
    return response.json()


def _client():
    from engine.main import create_app

    return TestClient(create_app(), client=("127.0.0.1", 50000))        # the owner, from this computer


def test_canvas_routes_answer_unchanged(isolated_settings, monkeypatch):
    from engine.api.routes.files import canvas as routes_canvas

    async def rewritten(services, document, start, end, instruction):     # the model's rewrite, offline
        return document["content"].upper()

    monkeypatch.setattr(routes_canvas, "transform_selection", rewritten)
    with _client() as client:
        chat = _ok(client.post("/api/conversations", json={}))["id"]
        document = client.app.state.services.canvas.create(chat, None, "Notes", "first draft")
        assert _ok(client.get(f"/api/canvas/conversation/{chat}"))[0]["id"] == document["id"]
        assert _ok(client.get(f"/api/canvas/{document['id']}"))["content"] == "first draft"
        assert _ok(client.put(f"/api/canvas/{document['id']}", json={"content": "second"}))["version"] == 2
        assert _ok(client.get(f"/api/canvas/{document['id']}/versions/1"))["content"] == "first draft"
        assert _ok(client.post(f"/api/canvas/{document['id']}/versions/1/restore"))["content"] == "first draft"
        changed = _ok(client.post(f"/api/canvas/{document['id']}/transform", json={"instruction": "shout"}))
        assert changed["content"] == "FIRST DRAFT" and changed["versions"][0]["author"] == "assistant"


def test_variants_branches_and_suggestions_answer_unchanged(isolated_settings, monkeypatch):
    import engine.agents.chat.followups as followups

    async def suggestions(services, conversation_id):
        return ["And tomorrow?"]

    monkeypatch.setattr(followups, "suggest_followups", suggestions)
    with _client() as client:
        services = client.app.state.services
        chat = _ok(client.post("/api/conversations", json={}))["id"]
        question = services.conversations.add_message(chat, "user", "weather?")
        services.conversations.add_message(chat, "assistant", "Sunny.")
        assert _ok(client.get(f"/api/conversations/{chat}/variants/{question['id']}")) == \
            {"total": 1, "current": 1, "indexes": []}
        assert _ok(client.post(f"/api/conversations/{chat}/variants/{question['id']}", json={"position": 1}))["total"] == 1
        assert _ok(client.post(f"/api/conversations/{chat}/branches/{question['id']}", json={"position": 1})) == \
            {"changed": False}
        assert _ok(client.post(f"/api/conversations/{chat}/suggestions")) == {"suggestions": ["And tomorrow?"]}


def test_prompt_versions_and_recipe_start_answer_unchanged(isolated_settings, monkeypatch):
    with _client() as client:
        prompt = _ok(client.post("/api/prompts", json={"name": "greet", "text": "Hello {{name}}"}))
        _ok(client.put(f"/api/prompts/{prompt['id']}", json={"name": "greet", "text": "Hi {{name}}"}))
        restored = _ok(client.post(f"/api/prompts/{prompt['id']}/restore", json={"version": 1}))
        assert restored["text"] == "Hello {{name}}" and restored["version"] == 3
        started = []
        monkeypatch.setattr(client.app.state.services.scheduler, "start_background_job",
                            lambda title, kind, user_id, work: started.append(title))      # nothing runs
        chat = _ok(client.post("/api/recipes/start", json={"recipe": "title: Daily\nprompt: say hi\n"}))
        assert chat["conversation_id"] and started == ["Daily"]


def test_imported_and_reproduced_runs_answer_unchanged(isolated_settings):
    with _client() as client:
        services = client.app.state.services
        chat = _ok(client.post("/api/conversations", json={}))["id"]
        services.conversations.add_message(chat, "user", "hello")
        services.conversations.add_message(chat, "assistant", "hi")
        run_id = services.task_store.begin_run(chat, None, request_text="Refactor the parser", options={})
        imported = _ok(client.post("/api/runs/import", json={"state": services.task_store.export_state(run_id)}))
        assert imported["conversation_id"] != chat and imported["run_id"]
        derived = _ok(client.get(f"/api/runs/{chat}"))["runs"][-1]["id"]
        reproduced = _ok(client.post(f"/api/runs/{chat}/run/{derived}/reproduce", json={}))
        assert reproduced["conversation_id"] != chat and isinstance(reproduced["warnings"], list)


def test_model_refresh_and_import_answer_unchanged(isolated_settings, monkeypatch):
    from engine.llm.catalogue.model_registry import ModelInfo

    model = ModelInfo(name="tiny:1b", capabilities=["completion", "tools"], context_length=4096)

    async def refreshed():
        return [model, ModelInfo(name="nomic-embed-text")]

    async def imported(name):
        return model

    with _client() as client:
        registry = client.app.state.services.models
        monkeypatch.setattr(registry, "refresh", refreshed)
        monkeypatch.setattr(registry, "import_gguf", imported)
        assert [entry["name"] for entry in _ok(client.post("/api/models/refresh"))] == ["tiny:1b"]
        assert _ok(client.post("/api/models/import", json={"name": "tiny"}))["tools"] is True


def test_mcp_catalog_connectors_and_tools_answer_unchanged(isolated_settings):
    with _client() as client:
        services = client.app.state.services
        catalog = _ok(client.get("/api/mcp/catalog"))
        assert catalog and {"id", "available"} <= set(catalog[0])
        services.mcp_config.add("demo", {"enabled": False, "template": catalog[0]["id"], "values": {}})
        assert "demo" in {server["name"] for server in _ok(client.get("/api/mcp/servers"))}
        assert "demo" not in {server["name"] for server in _ok(client.delete("/api/mcp/servers/demo"))}
        tools = _ok(client.get("/api/tools"))
        assert tools and tools[0]["policy"] in ("ask", "auto")


def test_signed_in_devices_answer_unchanged(isolated_settings):
    with _client() as client:
        token = _ok(client.post("/api/auth/register", json={"username": "owner", "password": "secret1234"}))["token"]
        headers = {"Authorization": f"Bearer {token}"}
        device = _ok(client.get("/api/auth/sessions", headers=headers))[0]
        assert device["current"] is True
        assert _ok(client.delete(f"/api/auth/sessions/{device['id']}", headers=headers)) == {"revoked": True}


def test_channel_configuration_and_pairing_answer_unchanged(isolated_settings):
    from tests.unit.integrations.channels.test_channels import DISCORD_TOKEN, FakeDiscord, FakeRunner, _discord

    with _client() as client:
        services = client.app.state.services
        _ok(client.get("/api/channels"))                                       # the engine's channel manager
        channel, _ = _discord(services, FakeDiscord(), FakeRunner(), [])

        async def no_polling():
            return None

        channel.start = no_polling
        services.channels.replace(channel)
        assert _ok(client.put("/api/channels/discord/config", json={"secret": DISCORD_TOKEN}))["account_name"] == \
            "carlegid_bot"
        assert "-" in _ok(client.post("/api/channels/discord/pair"))["code"]
        state = channel.load_state()
        state.peer_id = "1001"                                                 # as if the owner sent the code
        channel.save_state(state)
        chat = _ok(client.post("/api/conversations", json={}))["id"]
        assert _ok(client.put("/api/channels/discord/binding", json={"conversation_id": chat}))["conversation_id"] == chat
        assert _ok(client.delete("/api/channels/discord/pair"))["paired"] is False
        assert _ok(client.delete("/api/channels/discord/config"))["name"] == "discord"


def test_a_save_of_a_document_deleted_meanwhile_is_a_404(isolated_settings, monkeypatch):
    """A typed route never turns the old 200 + null of a concurrent delete into a 500: the canvas says 404."""
    with _client() as client:
        chat = client.post("/api/conversations", json={}).json()["id"]
        canvas = client.app.state.services.canvas
        document = canvas.create(chat, None, "Notes", "first draft")
        monkeypatch.setattr(canvas, "save", lambda *args, **kwargs: None)       # deleted between the check and the save
        answer = client.put(f"/api/canvas/{document['id']}", json={"content": "second"})
        assert answer.status_code == 404
