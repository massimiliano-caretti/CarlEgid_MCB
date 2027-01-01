"""
bench/models/conversation_ab.py against a stub engine and a stub Ollama (httpx.MockTransport): the Entity's messages,
the checks, the long chat, the live-chat yield, the unload rule, the dry run and the engine of a staging copy.
"""

from __future__ import annotations

import json
import re

import httpx

from bench.latency import whole_request_bench
from bench.models import conversation_ab as ab


class StubEngine:
    """Records every request; answers the chat with `answer` (in Italian unless told otherwise)."""

    def __init__(self, answer: str = "Ciao, sono CarlEgid: ti aiuto con il codice, i documenti e le domande di ogni "
                                     "giorno, quando vuoi tu."):
        self.answer, self.requests, self.deleted, self.created = answer, [], [], 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path == "/api/health":
            return httpx.Response(200, json={"status": "ok"})
        if path == "/api/conversations" and request.method == "POST":
            self.created += 1
            return httpx.Response(200, json={"id": f"c{self.created}"})
        if path.endswith("/context"):
            long_chat = any(len(json.loads(r.content or b"{}").get("message", "")) > 10_000
                            for r in self.requests if r.url.path == "/api/chat")
            return httpx.Response(200, json={"available": True, "total": 31_500 if long_chat else 6_000,
                                             "num_ctx": 32_768})
        if request.method == "DELETE":
            self.deleted.append(path.rsplit("/", 1)[-1])
            return httpx.Response(200, json={"deleted": True})
        if path == "/api/chat":
            events = [{"type": "message_start", "message_id": "m", "model": "x"},
                      {"type": "token", "text": self.answer}, {"type": "done"}]
            body = "".join(f"data: {json.dumps(e)}\n\n" for e in events)
            return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})
        return httpx.Response(404, json={})


class StubOllama:
    def __init__(self, installed=("qwen3.5:9b", "qwen3.5:4b"), loaded=("qwen3.5:4b",)):
        self.installed, self.loaded, self.unloaded = list(installed), list(loaded), []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": m} for m in self.installed]})
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": [{"name": m} for m in self.loaded]})
        if request.url.path == "/api/generate":
            self.unloaded.append(json.loads(request.content)["model"])
            return httpx.Response(200, json={})
        return httpx.Response(404, json={})


def clients(engine: StubEngine, ollama: StubOllama) -> tuple[httpx.Client, httpx.Client]:
    return httpx.Client(transport=httpx.MockTransport(engine)), httpx.Client(transport=httpx.MockTransport(ollama))


def test_the_messages_speak_to_the_entity_with_no_gender_and_no_personal_life():
    personal = re.compile(r"\bsei stat[ao]\b|\bsogn|\bdonna\b|\buomo\b|\bgenere\b|\bti senti\b|tempo libero", re.I)
    assert ab.MESSAGES and not any(personal.search(m) for m in [*ab.MESSAGES, ab.LONG_QUESTION, ab.LONG_FOLLOW_UP])
    assert ab.SELF_QUESTION in ab.MESSAGES and "carlegid" in ab.SELF_QUESTION.lower()
    source = (whole_request_bench.ROOT / "bench" / "models" / "conversation_ab.py").read_text(encoding="utf-8")
    assert "gender_agreement" not in source and "masculine" not in source


def test_a_run_checks_language_and_entity_measures_the_long_prompt_and_deletes_its_chats():
    engine, ollama = StubEngine(), StubOllama()
    client, models = clients(engine, ollama)
    document = "Clients of the program.\n" * 600
    row = ab.run("qwen3.5:9b", client, models, "http://stub", document, yield_to=())
    assert len(row["short"]) == len(ab.MESSAGES) and len(row["long"]) == 2
    assert row["wrong_language"] == 0 and row["empty"] == 0 and row["errors"] == 0 and row["names_entity"]
    assert row["long_prompt_tokens"] == 31_500 and row["long"][0]["num_ctx"] == 32_768
    assert "pasted document" in row["long"][0]["asked"] and row["long"][1]["asked"] == ab.LONG_FOLLOW_UP
    sent = [json.loads(r.content) for r in engine.requests if r.url.path == "/api/chat"]
    assert all(b["think"] is False and b["freeze_memory"] and not b["self_note"] and not b["computer_access"]
               for b in sent)
    assert document in sent[len(ab.MESSAGES)]["message"]
    assert sorted(engine.deleted) == ["c1", "c2"]                    # both temporary chats removed
    assert ollama.unloaded == ["qwen3.5:9b"]                         # it was not loaded before: given back


def test_an_english_answer_is_flagged_and_a_model_the_live_app_holds_stays_loaded():
    engine = StubEngine("Hello, I am an assistant and I can help you with code, documents and many other things.")
    ollama = StubOllama()
    client, models = clients(engine, ollama)
    row = ab.run("qwen3.5:4b", client, models, "http://stub", "", yield_to=())
    assert row["wrong_language"] >= 3 and row["long"] == [] and not row["names_entity"]
    assert ollama.unloaded == [] and row["unloaded"] is False


def test_every_turn_waits_while_the_live_app_has_a_chat_running():
    calls, slept = iter([["live-chat"], ["live-chat"], []]), []
    waited = whole_request_bench.wait_live_idle(("http://live",), poll_s=15, chats=lambda bases: next(calls, []),
                                                sleep=slept.append, say=lambda *a, **k: None)
    assert waited == 30 and slept == [15, 15]
    assert whole_request_bench.wait_live_idle((), chats=lambda bases: ["never asked"]) == 0


def test_a_bench_never_goes_on_while_the_owner_chats():
    slept = []
    try:
        whole_request_bench.wait_live_idle(("http://live",), poll_s=15, max_wait_s=30, chats=lambda bases: ["c"],
                                           sleep=slept.append, say=lambda *a, **k: None)
    except whole_request_bench.LiveChatStillRunning:
        pass
    else:
        raise AssertionError("the bench went on while a live chat was running")
    assert slept == [15, 15]


def test_a_refused_turn_is_recorded_and_the_run_goes_on():
    engine, ollama = StubEngine(), StubOllama()

    def busy(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/chat":
            engine.requests.append(request)
            return httpx.Response(409, json={"detail": "busy"})
        return engine(request)

    client = httpx.Client(transport=httpx.MockTransport(busy))
    models = httpx.Client(transport=httpx.MockTransport(ollama))
    row = ab.run("qwen3.5:9b", client, models, "http://stub", "", yield_to=())
    assert row["errors"] == len(ab.MESSAGES) and all("409" in a["error"] for a in row["short"])
    assert engine.deleted == ["c1"] and ollama.unloaded == ["qwen3.5:9b"]


def test_dry_run_and_missing_models(capsys):
    engine, ollama = StubEngine(), StubOllama()
    client, models = clients(engine, ollama)
    code = ab.main(["--engine", "http://stub", "--no-yield", "--dry-run", "--long-tokens", "2000", "qwen3.5:9b",
                    "qwen3-vl:8b"], client=client, ollama=models)
    out = capsys.readouterr()
    plan = json.loads(out.out)
    assert code == 0 and plan["models"] == ["qwen3.5:9b"] and "qwen3-vl:8b" in out.err
    assert 1500 <= plan["document_tokens_estimate"] <= 2000 and plan["long_turns"] == 2
    assert not any(r.url.path == "/api/chat" for r in engine.requests) and engine.deleted == ["c1"]
    assert ab.main(["--engine", "http://stub", "--no-yield", "--dry-run", "qwen3-vl:8b"],
                   client=client, ollama=models) == 2


def test_the_engine_of_a_staging_copy_comes_from_its_settings(tmp_path):
    settings = tmp_path / "settings.yaml"
    settings.write_text("server:\n  engine_host: 127.0.0.1\n  engine_port: 8783\n  lan_access: false\n", encoding="utf-8")
    assert whole_request_bench.engine_from_environment({"CARLEGID_CONFIG": str(settings)}) == "http://127.0.0.1:8783"
    assert whole_request_bench.engine_from_environment({"CARLEGID_ENGINE_URL": "http://127.0.0.1:8783/"}) == \
        "http://127.0.0.1:8783"
    assert whole_request_bench.engine_from_environment({}) == whole_request_bench.DEFAULT_ENGINE
