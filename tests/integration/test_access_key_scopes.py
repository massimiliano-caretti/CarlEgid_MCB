"""
D14: API keys scoped to a project or a collection open only the "carlegid" agent inside their scope: the raw local
models through /v1 (chat completions, Messages, Responses) are refused with 403 and /v1/models lists only the agent.
no_tools and read_only keys keep the raw model access (and the settings key / keyless local clients are unchanged).
"""

from __future__ import annotations

from tests.unit.llm.catalogue.test_api_compat import app_client  # noqa: F401  (fixture: fake models, no Ollama)
from tests.unit.llm.catalogue.test_api_compat import LOCAL_MODEL, fake_agent, text_chunks
from tests.unit.security.auth.test_keys_api_keys import AGENT_BODY, bearer, new_key

RAW_MESSAGES = [{"role": "user", "content": "hi"}]


def _raw_requests(client, key):
    """Status codes of a raw local-model request on each /v1 protocol."""
    client.fake.scripts = [text_chunks("hi"), text_chunks("hi")]
    openai = client.post("/v1/chat/completions", json={"model": LOCAL_MODEL, "messages": RAW_MESSAGES},
                         headers=bearer(key)).status_code
    messages = client.post("/v1/messages", json={"model": LOCAL_MODEL, "max_tokens": 10, "messages": RAW_MESSAGES},
                           headers={"x-api-key": key}).status_code
    responses = client.post("/v1/responses", json={"model": LOCAL_MODEL, "input": "hi"}, headers=bearer(key)).status_code
    return openai, messages, responses


def _scoped_keys(client):
    services = client.app_ref.state.services
    project = client.post("/api/projects", json={"name": "Thesis"}).json()
    collection = services.knowledge.create_collection("Contracts", None)
    return {"project": new_key(client, scope="project", target=project["id"])["key"],
            "collection": new_key(client, scope="collection", target=collection["id"])["key"]}


def test_project_and_collection_keys_are_refused_on_the_raw_models(app_client, monkeypatch):
    fake_agent(app_client.app_ref, monkeypatch)
    for scope, key in _scoped_keys(app_client).items():
        assert _raw_requests(app_client, key) == (403, 403, 403), scope
        # The agent itself still answers within the scope
        assert app_client.post("/v1/chat/completions", json=AGENT_BODY, headers=bearer(key)).status_code == 200, scope
        listed = [m["id"] for m in app_client.get("/v1/models", headers=bearer(key)).json()["data"]]
        assert listed == ["carlegid"], scope
    assert app_client.fake.calls == []                          # nothing reached a local model


def test_no_tools_and_read_only_keys_keep_the_raw_models(app_client):
    for scope in ("no_tools", "read_only", "full"):
        key = new_key(app_client, scope=scope)["key"]
        _, messages, responses = _raw_requests(app_client, key)
        assert (messages, responses) == (200, 200), scope
        listed = [m["id"] for m in app_client.get("/v1/models", headers=bearer(key)).json()["data"]]
        assert LOCAL_MODEL in listed and "carlegid" in listed, scope


def test_keyless_local_client_unchanged(app_client):
    app_client.fake.scripts = [text_chunks("hi")]
    body = {"model": LOCAL_MODEL, "max_tokens": 10, "messages": RAW_MESSAGES}
    assert app_client.post("/v1/messages", json=body).status_code == 200
    assert LOCAL_MODEL in [m["id"] for m in app_client.get("/v1/models").json()["data"]]
