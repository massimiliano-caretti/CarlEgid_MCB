"""
UNS-13 follow-up: the owner's chat template on an Ollama model (engine/llm/catalogue/ollama_template_copies.py) with
a fake Ollama (httpx.MockTransport: no server, nothing downloaded):

  - no record (the default): every model is asked for by its own name, /api/ps untouched;
  - a template version makes one copy through /api/create {model, from, template} (no Modelfile), asked for in place
    of the base while that version is active, named back to the base in /api/ps, hidden from the model list;
  - the same version again makes nothing; a new version or back to default makes the previous copy old, deleted only
    through remove (an old copy of that base: never the base, never a name CarlEgid did not make);
  - a name already taken in Ollama by another model is never overwritten; an Ollama error leaves the base in use;
  - Go and Jinja templates told apart: a Go template is never given to llama-server.
"""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from engine.llm.backends.ollama_client import OllamaClient
from engine.llm.catalogue.model_overrides import CHAT_TEMPLATE, ModelOverrides, template_dialect
from engine.llm.catalogue.ollama_template_copies import CopyError, TemplateCopies, copy_name, is_copy

BASE = "qwen3.5:9b"
GO = "{{ if .System }}<|im_start|>system\n{{ .System }}<|im_end|>{{ end }}{{ .Prompt }}"


class FakeOllama:
    """The /api/show, /api/create, /api/delete, /api/chat, /api/ps of an Ollama with some models."""

    def __init__(self, *models: str, fail_create: str = ""):
        self.models = {name: {} for name in models}
        self.calls: list[tuple[str, dict]] = []
        self.fail_create = fail_create

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content or b"{}")
        self.calls.append((f"{request.method} {request.url.path}", body))
        path = request.url.path
        if path == "/api/show":
            found = body["model"] in self.models
            return httpx.Response(200 if found else 404, json=self.models.get(body["model"]) or {"error": "not found"})
        if path == "/api/create":
            if self.fail_create:
                return httpx.Response(500, json={"error": self.fail_create})
            self.models[body["model"]] = {"template": body["template"], "from": body["from"]}
            return httpx.Response(200, json={"status": "success"})
        if path == "/api/delete":
            return httpx.Response(200 if self.models.pop(body["model"], None) is not None else 404)
        if path == "/api/ps":
            return httpx.Response(200, json={"models": [{"name": f"{copy_name(BASE, 1)}:latest", "size": 1, "size_vram": 1}]})
        if path == "/api/chat":
            return httpx.Response(200, json={"model": body["model"], "message": {"role": "assistant", "content": "ok"},
                                             "done": True})
        return httpx.Response(404)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)

    def writes(self) -> list[tuple[str, dict]]:
        return [call for call in self.calls if not call[0].endswith("/api/show")]


def store(tmp_path, fake):
    overrides = ModelOverrides(tmp_path)
    return overrides, TemplateCopies(tmp_path, overrides, "http://ollama", transport=fake.transport())


def run(coroutine):
    return asyncio.run(coroutine)


def test_names_and_the_two_template_syntaxes():
    assert copy_name("qwen3.5:9b", 2) == "qwen3.5-9b-carlegid-tpl-2"
    assert copy_name("hf.co/Org/Model:Q4_K_M", 1) == "hf.co-org-model-q4_k_m-carlegid-tpl-1"
    assert copy_name("llama3:latest", 3) == "llama3-carlegid-tpl-3"
    assert is_copy("qwen3.5-9b-carlegid-tpl-2:latest") and is_copy("x-carlegid-tpl-10") and not is_copy("qwen3.5:9b")
    assert template_dialect(GO) == "go" and template_dialect("{{- range .Messages }}{{ end }}") == "go"
    assert template_dialect("{% for m in messages %}{{ m.content }}{% endfor %}") == "jinja"
    assert template_dialect("plain words") == ""


def test_without_a_record_every_model_is_itself(tmp_path):
    fake = FakeOllama(BASE)
    _, copies = store(tmp_path, fake)
    assert copies.wire(BASE) == BASE and copies.view(BASE) == {"active": None, "old": []}
    entries = [{"name": BASE, "size": 1}]
    assert copies.as_base(entries) is entries and fake.calls == []


def test_a_version_makes_one_copy_used_in_place_of_the_base(tmp_path):
    fake = FakeOllama(BASE)
    overrides, copies = store(tmp_path, fake)
    version = overrides.save(BASE, CHAT_TEMPLATE, GO)
    result = run(copies.sync(BASE, version, GO))
    name = copy_name(BASE, 1)
    assert result == {"copy": name, "replaced": None, "created": True, "error": ""}
    assert fake.writes() == [("POST /api/create", {"model": name, "from": BASE, "template": GO, "stream": False})]
    assert BASE in fake.models and fake.models[name] == {"template": GO, "from": BASE}      # the base untouched
    assert copies.wire(BASE) == name and copies.wire("other:1b") == "other:1b"
    assert copies.as_base([{"name": f"{name}:latest", "model": f"{name}:latest"}]) == [{"name": BASE, "model": BASE}]
    fake.calls.clear()
    assert run(copies.sync(BASE, version, GO))["created"] is False and fake.writes() == []    # the same version: nothing
    overrides.restore(BASE, CHAT_TEMPLATE, None)
    assert copies.wire(BASE) == BASE                    # back to default: the base at once, even before the sync


def test_a_new_version_or_back_to_default_makes_the_copy_old_and_only_remove_deletes_it(tmp_path):
    fake = FakeOllama(BASE)
    overrides, copies = store(tmp_path, fake)
    run(copies.sync(BASE, overrides.save(BASE, CHAT_TEMPLATE, GO), GO))
    second = GO + "\n"
    result = run(copies.sync(BASE, overrides.save(BASE, CHAT_TEMPLATE, second), second))
    first, newer = copy_name(BASE, 1), copy_name(BASE, 2)
    assert result["copy"] == newer and result["replaced"] == first and first in fake.models   # kept until the yes
    assert copies.view(BASE) == {"active": newer, "old": [first]} and copies.wire(BASE) == newer
    for refused in (BASE, newer, "llama3:8b", "someone-carlegid-tpl-1"):
        with pytest.raises(CopyError):
            run(copies.remove(BASE, refused))
    assert BASE in fake.models and newer in fake.models
    run(copies.remove(BASE, first))
    assert first not in fake.models and copies.view(BASE)["old"] == []
    overrides.restore(BASE, CHAT_TEMPLATE, None)
    cleared = run(copies.sync(BASE, None, ""))
    assert cleared == {"copy": None, "replaced": newer, "created": False, "error": ""}
    assert copies.wire(BASE) == BASE and copies.view(BASE) == {"active": None, "old": [newer]}
    overrides.restore(BASE, CHAT_TEMPLATE, 2)                 # the same version again: its old copy is used again
    fake.calls.clear()
    assert run(copies.sync(BASE, 2, second))["created"] is False and fake.writes() == []
    assert copies.view(BASE) == {"active": newer, "old": []}
    assert [call for call in fake.calls if "delete" in call[0]] == []


def test_a_name_taken_by_another_model_or_an_ollama_error_leaves_the_base(tmp_path):
    taken = copy_name(BASE, 1)
    fake = FakeOllama(BASE, taken)
    overrides, copies = store(tmp_path, fake)
    result = run(copies.sync(BASE, overrides.save(BASE, CHAT_TEMPLATE, GO), GO))
    assert result["copy"] is None and "already exists" in result["error"] and copies.wire(BASE) == BASE
    assert fake.writes() == [] and fake.models[taken] == {}                                   # never overwritten
    broken = FakeOllama(BASE, fail_create="disk full")
    overrides, copies = store(tmp_path / "b", broken)
    result = run(copies.sync(BASE, overrides.save(BASE, CHAT_TEMPLATE, GO), GO))
    assert result["copy"] is None and "disk full" in result["error"] and copies.wire(BASE) == BASE


def test_the_client_asks_for_the_copy_and_names_it_back(tmp_path):
    fake = FakeOllama(BASE)
    overrides, copies = store(tmp_path, fake)
    run(copies.sync(BASE, overrides.save(BASE, CHAT_TEMPLATE, GO), GO))
    client = OllamaClient("http://ollama")
    client.context_guard = False

    async def scenario():
        client._http = httpx.AsyncClient(transport=fake.transport())
        client._http_loop = asyncio.get_running_loop()
        plain = client._chat_payload(BASE, [{"role": "user", "content": "hi"}], None, None, {}, stream=False)["model"]
        client.template_copies = copies
        wired = client._chat_payload(BASE, [{"role": "user", "content": "hi"}], None, None, {}, stream=False)["model"]
        other = client._chat_payload("other:1b", [], None, None, {}, stream=False)["model"]
        loaded = await client.loaded_models(max_age=0)
        await client.unload_model(BASE)
        await client._http.aclose()
        return plain, wired, other, loaded

    plain, wired, other, loaded = run(scenario())
    assert plain == BASE and wired == copy_name(BASE, 1) and other == "other:1b"
    assert loaded[0]["name"] == BASE                                   # /api/ps knows the base
    assert ("POST /api/generate", {"model": copy_name(BASE, 1), "keep_alive": 0}) in fake.calls


def test_a_go_template_never_reaches_llama_server(tmp_path):
    overrides = ModelOverrides(tmp_path)
    overrides.save(BASE, CHAT_TEMPLATE, GO)
    assert overrides.template_file(BASE) == "" and overrides.active_version(BASE, CHAT_TEMPLATE) == 1
    overrides.save(BASE, CHAT_TEMPLATE, "{% for m in messages %}{{ m.content }}{% endfor %}")
    assert overrides.template_file(BASE).endswith(".jinja") and overrides.active_version(BASE, CHAT_TEMPLATE) == 2


def test_the_model_list_hides_the_copies(tmp_path):
    from engine.llm.catalogue.model_registry import ModelRegistry

    class Client:
        async def list_models(self):
            return [{"name": f"{BASE}"}, {"name": f"{copy_name(BASE, 1)}:latest"}]

        async def show_model(self, name):
            return {"capabilities": ["completion"], "model_info": {}, "details": {}}

    registry = ModelRegistry(Client(), tmp_path / "models")
    names = [info.name for info in run(registry.refresh())]
    assert names == [BASE]
