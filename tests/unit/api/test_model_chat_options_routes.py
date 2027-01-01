"""
UNS-13: the model panel's chat options routes (engine/api/routes/system/model_chat_options.py) through the real engine
under the response-contract guard: owner only (403 from the network), the overrides' save / version / back to default
/ make active cycle (nothing deleted), the model's own template and where an override applies, the family defaults
view; an Ollama model's chat template in a local copy (a fake Ollama: made on save, replaced by a new version, the
old copy deleted only through its own route, none for a RENDERER model or a Jinja template); and the wire of a
preserved reasoning (llama-server's reasoning_content, never sent to a remote API).
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from engine.llm.backends.llamacpp.openai_bridge import openai_payload
from engine.llm.backends.openai_compatible.wire import request_payload
from engine.llm.catalogue.model_registry import ModelInfo

LOCAL, LAN = ("127.0.0.1", 50000), ("192.168.1.50", 50001)
OWN_TEMPLATE = "{{ .System }} {{ .Prompt }}"


def _ok(response):
    assert response.status_code == 200, (response.request.url, response.status_code, response.text[:300])
    return response.json()


def test_the_chat_options_cycle_for_the_owner(isolated_settings):
    from engine.main import create_app

    application = create_app()
    with TestClient(application, client=LOCAL) as api:
        services = application.state.services
        info = ModelInfo(name="m-chat", quantization="Q4_K_M", fine_tuned="adapter", sampling_defaults={"top_k": 20})

        async def get(name):
            return info if name == "m-chat" else None

        async def show(name):
            return {"template": OWN_TEMPLATE, "modelfile": "FROM x\nADAPTER ./a.gguf\n"}

        services.models.get = get
        services.ollama.show_model = show
        assert api.get("/api/models/chat-options?name=missing").status_code == 404
        view = _ok(api.get("/api/models/chat-options?name=m-chat"))
        assert view["quantization"] == "Q4_K_M" and view["fine_tuned"] == "adapter"
        assert view["default_template"] == OWN_TEMPLATE and view["template_applies"] == "ollama"
        assert view["overrides"]["system_prompt"] == {"active": None, "text": "", "versions": []}
        assert view["family_sampling"]["enabled"] is False and view["family_sampling"]["model_own"] == {"top_k": 20}

        body = {"model": "m-chat", "kind": "system_prompt"}
        assert _ok(api.put("/api/models/chat-options", json={**body, "text": "Be brief."}))["active"] == 1
        assert _ok(api.put("/api/models/chat-options", json={**body, "text": "Be very brief."}))["active"] == 2
        assert api.put("/api/models/chat-options", json={**body, "text": "  "}).status_code == 400
        assert api.put("/api/models/chat-options", json={**body, "kind": "modelfile", "text": "x"}).status_code == 422
        assert _ok(api.post("/api/models/chat-options/restore", json={**body, "version": None}))["active"] is None
        assert _ok(api.get("/api/models/chat-options/version?name=m-chat&kind=system_prompt&version=1"))["text"] == "Be brief."
        assert api.get("/api/models/chat-options/version?name=m-chat&kind=system_prompt&version=7").status_code == 404
        assert api.post("/api/models/chat-options/restore", json={**body, "version": 7}).status_code == 404
        assert _ok(api.post("/api/models/chat-options/restore", json={**body, "version": 1}))["active"] == 1
        overrides = _ok(api.get("/api/models/chat-options?name=m-chat"))["overrides"]["system_prompt"]
        assert overrides["text"] == "Be brief." and [v["version"] for v in overrides["versions"]] == [2, 1]

        async def show_rendered(name):
            return {"template": "{{ .Prompt }}", "modelfile": "FROM x\nRENDERER qwen3.5\n"}

        services.ollama.show_model = show_rendered
        assert _ok(api.get("/api/models/chat-options?name=m-chat"))["template_applies"] == "renderer"


def test_an_ollama_models_template_lives_in_a_copy(isolated_settings):
    from engine.llm.catalogue.ollama_template_copies import copies_for, copy_name
    from engine.main import create_app
    from tests.unit.llm.catalogue.test_ollama_template_copies import GO, FakeOllama

    application = create_app()
    fake = FakeOllama("m-chat")
    with TestClient(application, client=LOCAL) as api:
        services = application.state.services
        copies_for(services.settings)._transport = fake.transport()
        info = ModelInfo(name="m-chat")
        shown = {"modelfile": "FROM x\n"}

        async def get(name):
            return info if name == "m-chat" else None

        async def show(name):
            return {"template": OWN_TEMPLATE, **shown}

        services.models.get = get
        services.ollama.show_model = show
        body = {"model": "m-chat", "kind": "chat_template"}
        first = _ok(api.put("/api/models/chat-options", json={**body, "text": GO}))
        assert first["template_copy"] == {"copy": copy_name("m-chat", 1), "replaced": None, "created": True, "error": ""}
        assert services.ollama._wire("m-chat") == copy_name("m-chat", 1)
        second = _ok(api.put("/api/models/chat-options", json={**body, "text": GO + " "}))["template_copy"]
        assert second["copy"] == copy_name("m-chat", 2) and second["replaced"] == copy_name("m-chat", 1)
        view = _ok(api.get("/api/models/chat-options?name=m-chat"))
        assert view["template_copy"] == {"active": copy_name("m-chat", 2), "old": [copy_name("m-chat", 1)]}
        remove = "/api/models/chat-options/copy/remove"
        assert api.post(remove, json={"model": "m-chat", "name": "m-chat"}).status_code == 400          # never the base
        assert api.post(remove, json={"model": "m-chat", "name": copy_name("m-chat", 2)}).status_code == 400   # in use
        assert _ok(api.post(remove, json={"model": "m-chat", "name": copy_name("m-chat", 1)}))["name"] == copy_name("m-chat", 1)
        assert "m-chat" in fake.models and copy_name("m-chat", 1) not in fake.models
        cleared = _ok(api.post("/api/models/chat-options/restore", json={**body, "version": None}))["template_copy"]
        assert cleared["replaced"] == copy_name("m-chat", 2) and services.ollama._wire("m-chat") == "m-chat"
        jinja = _ok(api.put("/api/models/chat-options", json={**body, "text": "{% for m in messages %}{% endfor %}"}))
        assert jinja["template_copy"]["copy"] is None and "Jinja" in jinja["template_copy"]["error"]
        shown["modelfile"] = "FROM x\nRENDERER qwen3.5\n"
        rendered = _ok(api.put("/api/models/chat-options", json={**body, "text": GO + "  "}))
        assert rendered["template_copy"]["copy"] is None and "RENDERER" in rendered["template_copy"]["error"]
        system = _ok(api.put("/api/models/chat-options", json={"model": "m-chat", "kind": "system_prompt", "text": "Hi"}))
        assert system["template_copy"] is None
        created = [body["model"] for call, body in fake.calls if call == "POST /api/create"]
        assert created == [copy_name("m-chat", 1), copy_name("m-chat", 2)]


def test_every_chat_options_route_is_the_owners(isolated_settings):
    from engine.main import create_app

    with TestClient(create_app(), client=LAN) as api:
        assert api.get("/api/models/chat-options?name=m").status_code in (401, 403)
        assert api.put("/api/models/chat-options", json={"model": "m", "kind": "system_prompt", "text": "x"}).status_code in (401, 403)
        assert api.post("/api/models/chat-options/restore", json={"model": "m", "kind": "system_prompt"}).status_code in (401, 403)
        assert api.post("/api/models/chat-options/copy/remove", json={"model": "m", "name": "m-carlegid-tpl-1"}).status_code in (401, 403)


def test_a_preserved_reasoning_reaches_llama_server_and_never_a_remote_api():
    messages = [{"role": "user", "content": "Hi"},
                {"role": "assistant", "content": "Hello!", "thinking": "Greet back."},
                {"role": "user", "content": "And now?"}]
    local = openai_payload("m", messages, None, True, None, stream=False)
    assert local["messages"][1]["reasoning_content"] == "Greet back."
    assert local["chat_template_kwargs"] == {"enable_thinking": True, "preserve_thinking": True}
    plain = openai_payload("m", [m for m in messages if "thinking" not in m] + [{"role": "assistant", "content": "x"}],
                           None, True, None, stream=False)
    assert plain["chat_template_kwargs"] == {"enable_thinking": True}        # nothing preserved: as before
    assert all("reasoning_content" not in m for m in plain["messages"])
    remote = request_payload("m", messages, None, None, stream=False)
    assert all("reasoning_content" not in m for m in remote["messages"]) and "chat_template_kwargs" not in remote
