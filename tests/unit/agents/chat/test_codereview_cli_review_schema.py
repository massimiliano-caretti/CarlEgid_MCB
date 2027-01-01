"""
CLI for scripts and git hooks (integrations/cli/carlegid_cli):

  - `carlegid review [--base REF] [--branch REF] [--pr N] [--focus ...] [--json]`: the review panel route
    (POST /api/editor/review-diff, always with a target so findings are re-checked), findings on stdout, exit 3 only
    on CONFIRMED high findings, 1 on errors or when no reviewer answered;
  - `--image FILE` (ask / run): uploaded to the chat (multipart /api/files/upload), sent as attachment_ids;
  - `--output-schema FILE` (ask / run): after the turn POST /api/chat/{chat}/structured-output; only the JSON on
    stdout, exit 1 when it does not validate;
  - engine side (engine/agents/chat/structured_output.py and the route): one call with the schema as Ollama `format`,
    the JSON repair, validation and one retry with the errors; per-user access, busy chat refused.
"""

from __future__ import annotations

import asyncio
import io
import json
import re

import pytest
from fastapi.testclient import TestClient

from engine.agents.chat import structured_output as so
from tests.unit.app.test_cli import FakeEngine, FakeHandler, app, client_module, run_cli  # noqa: F401
from tests.unit.integrations.test_vscode_extension import api  # noqa: F401  (fixture)

SCHEMA = {"type": "object", "properties": {"answer": {"type": "integer"}, "unit": {"type": "string"}},
          "required": ["answer"], "additionalProperties": False}
LAN = ("192.168.1.50", 50001)


# --------------------------------------------------------------------------- #
# Engine: structured output
# --------------------------------------------------------------------------- #

class FakeOllama:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    async def chat(self, model, messages, tools=None, think=None, options=None, *, format=None):
        self.calls.append({"model": model, "messages": messages, "format": format, "think": think})
        return {"content": self.replies.pop(0)}


def test_structure_answer_repairs_validates_and_retries():
    ollama = FakeOllama(["```json\n{'answer': 42, 'unit': 'cm',}\n```"])
    result = asyncio.run(so.structure_answer(ollama, "m", "The answer is 42 cm.", SCHEMA))
    assert result == {"ok": True, "data": {"answer": 42, "unit": "cm"}, "errors": [], "model": "m", "attempts": 1}
    assert ollama.calls[0]["format"] == SCHEMA and ollama.calls[0]["think"] is False
    assert "The answer is 42 cm." in ollama.calls[0]["messages"][1]["content"]

    retry = FakeOllama(['{"answer": "forty-two"}', '{"answer": 42}'])
    result = asyncio.run(so.structure_answer(retry, "m", "42", SCHEMA))
    assert result["ok"] and result["attempts"] == 2
    assert "did not follow the schema" in retry.calls[1]["messages"][1]["content"]

    bad = FakeOllama(["not json at all", '{"answer": 1, "extra": true}'])
    result = asyncio.run(so.structure_answer(bad, "m", "x", SCHEMA))
    assert result["ok"] is False and result["errors"] and result["data"] == {"answer": 1, "extra": True}


def test_schema_checks_and_basic_validation(monkeypatch):
    with pytest.raises(so.StructuredOutputError):
        so.check_schema([])
    with pytest.raises(so.StructuredOutputError):
        so.check_schema({"type": "object", "properties": {"x": {"type": "not-a-type"}}})
    with pytest.raises(so.StructuredOutputError):
        so.check_schema({"description": "x" * (so.MAX_SCHEMA_CHARS + 10)})
    # without jsonschema: the basic subset
    errors = so._basic_errors({"answer": "x", "extra": 1}, SCHEMA)
    assert any("answer" in e for e in errors) and any("not allowed" in e for e in errors)
    assert so._basic_errors({"answer": 3}, SCHEMA) == []
    assert so._basic_errors([1, "a"], {"type": "array", "items": {"type": "integer"}}) == ["$[1]: expected integer"]
    assert so._basic_errors(True, {"type": "integer"}) == ["$: expected integer"]
    assert so.latest_answer([{"role": "assistant", "content": "a"}, {"role": "user", "content": "q"},
                             {"role": "assistant", "content": " "}])["content"] == "a"


def test_structured_output_route(api):
    services = api.services
    services.chat_topics = None          # its periodic job asks the same model: the calls counted here are the route's
    chat = services.conversations.create_conversation(model="auto")
    assert api.post(f"/api/chat/{chat['id']}/structured-output", json={"output_schema": SCHEMA}).status_code == 404
    services.conversations.add_message(chat["id"], "user", "how much?")
    services.conversations.add_message(chat["id"], "assistant", "It is 42 cm.", model="qwen-test:4b")
    fake = FakeOllama(['{"answer": 42, "unit": "cm"}'])
    services.ollama.chat = fake.chat
    response = api.post(f"/api/chat/{chat['id']}/structured-output", json={"output_schema": SCHEMA})
    assert response.status_code == 200, response.text
    assert response.json()["data"] == {"answer": 42, "unit": "cm"}
    assert fake.calls[0]["model"] == "qwen-test:4b"                    # the model that wrote the answer: no swap
    assert api.post(f"/api/chat/{chat['id']}/structured-output",
                    json={"output_schema": {"type": "bogus"}}).status_code == 400
    original = api.runner.is_busy
    api.runner.is_busy = lambda conversation_id: True
    try:
        assert api.post(f"/api/chat/{chat['id']}/structured-output", json={"output_schema": SCHEMA}).status_code == 409
    finally:
        api.runner.is_busy = original
    # another user (from the network) cannot read this chat's answer
    lan = TestClient(api.app, client=LAN)
    token = lan.post("/api/auth/register", json={"username": "rete", "password": "segreta123-test-passphrase"}).json()["token"]
    other = lan.post(f"/api/chat/{chat['id']}/structured-output", json={"output_schema": SCHEMA},
                     headers={"Authorization": f"Bearer {token}"})
    assert other.status_code == 404 and len(fake.calls) == 1


# --------------------------------------------------------------------------- #
# CLI against a fake engine
# --------------------------------------------------------------------------- #

class ExtraHandler(FakeHandler):
    def _body(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        if raw and self.headers.get("Content-Type", "").startswith("multipart/form-data"):
            name = re.search(rb'filename="([^"]+)"', raw).group(1).decode()
            conversation = re.search(rb'name="conversation_id"\r\n\r\n([^\r]+)\r\n', raw).group(1).decode()
            return {"multipart": True, "filename": name, "conversation_id": conversation, "size": len(raw)}
        return json.loads(raw) if raw else None

    def do_POST(self):
        engine = self.server
        if self.path == "/api/files/upload":
            body = self._record()
            self._json({"id": f"f-{body['filename']}", "name": body["filename"]})
        elif self.path.endswith("/structured-output"):
            body = self._record()
            self._json(engine.structured)
        elif self.path == "/api/editor/review-diff":
            self._record()
            self._json(engine.review_result, engine.review_status)
        else:
            super().do_POST()


@pytest.fixture()
def engine2(tmp_path, monkeypatch):
    import threading

    monkeypatch.setattr(client_module, "CLI_CONFIG", tmp_path / "cli.json")
    monkeypatch.delenv("CARLEGID_TOKEN", raising=False)
    server = FakeEngine()
    server.RequestHandlerClass = ExtraHandler
    server.structured = {"ok": True, "data": {"answer": 42}, "errors": [], "model": "m", "attempts": 1}
    server.review_result, server.review_status = {}, 200
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()


def test_image_and_output_schema(engine2, tmp_path):
    image = tmp_path / "photo.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\nfake")
    schema = tmp_path / "schema.json"
    schema.write_text(json.dumps(SCHEMA), encoding="utf-8")
    code, out, err = run_cli(engine2, "ask", "--image", str(image), "--output-schema", str(schema), "what is it?")
    assert code == 0, err
    assert json.loads(out) == {"answer": 42}                               # only the JSON on stdout
    [upload] = engine2.bodies("POST", "/api/files/upload")
    assert upload["filename"] == "photo.png" and upload["conversation_id"] == "c-new-1"
    [chat] = engine2.bodies("POST", "/api/chat")
    assert chat["attachment_ids"] == ["f-photo.png"] and chat["message"] == "what is it?"
    assert engine2.bodies("POST", "/api/chat/c-new-1/structured-output") == [{"output_schema": SCHEMA}]

    # --json: the events, then one structured_output line
    code, out, _ = run_cli(engine2, "ask", "--json", "--output-schema", str(schema), "again")
    lines = [json.loads(line) for line in out.splitlines()]
    assert code == 0 and lines[-1]["type"] == "structured_output" and lines[-1]["data"] == {"answer": 42}

    # an answer that does not validate: nothing on stdout, the errors on stderr, exit 1
    engine2.structured = {"ok": False, "data": {"answer": "x"}, "errors": ["$.answer: 'x' is not of type 'integer'"]}
    code, out, err = run_cli(engine2, "ask", "--output-schema", str(schema), "again")
    assert code == 1 and out == "" and "is not of type 'integer'" in err

    # without the options: the request is as before
    before = len(engine2.bodies("POST", "/api/chat"))
    code, out, _ = run_cli(engine2, "ask", "plain")
    assert code == 0 and out == "The **answer** is `42`.\n"
    assert "attachment_ids" not in engine2.bodies("POST", "/api/chat")[before]
    assert len(engine2.bodies("POST", "/api/files/upload")) == 1


def test_image_and_schema_errors(engine2, tmp_path):
    code, _, err = run_cli(engine2, "ask", "--image", str(tmp_path / "missing.png"), "x")
    assert code == 1 and "file not found" in err
    bad = tmp_path / "bad.json"
    bad.write_text("{nope", encoding="utf-8")
    code, _, err = run_cli(engine2, "ask", "--output-schema", str(bad), "x")
    assert code == 1 and "not valid JSON" in err
    assert engine2.bodies("POST", "/api/chat") == []                       # nothing sent
    with pytest.raises(SystemExit):
        app.main(["run", "--recipe", "r.yaml", "--image", "a.png", "--engine", engine2.url],
                 stdin=io.StringIO(""), stdout=io.StringIO(), stderr=io.StringIO(), prompter=None)


def finding(severity, verification, message="m", file="", line=None):
    return {"severity": severity, "verification": verification, "message": message, "file": file, "line": line,
            "reviewers": ["correctness"], "category": "correctness", "evidence": ""}


def test_review_command(engine2, tmp_path, monkeypatch):
    project = tmp_path / "repo"
    project.mkdir()
    monkeypatch.chdir(project)
    engine2.review_result = {"ran": True, "root": str(project), "model": "m", "seconds": 3.0,
                             "target": {"label": "uncommitted changes"},
                             "reviewers": [{"name": "correctness", "error": ""}],
                             "findings": [finding("high", "", "maybe a bug", str(project / "a.py"), 3),
                                          finding("medium", "confirmed", "real one", str(project / "b.py"), 7)],
                             "dismissed": [finding("high", "unverified")]}
    code, out, err = run_cli(engine2, "review")
    assert code == 0, err                                    # no CONFIRMED high finding
    assert out.splitlines() == ["[high] a.py:3 maybe a bug (correctness; not checked)",
                                "[medium] b.py:7 real one (correctness; confirmed)"]
    assert "1 finding(s) dismissed" in err and "2 finding(s), 0 confirmed high" in err
    body = engine2.bodies("POST", "/api/editor/review-diff")[-1]
    assert body == {"path": str(project), "target": "working_tree", "ref": None, "base": None, "reviewers": None}

    engine2.review_result["findings"].append(finding("high", "confirmed", "division by zero", str(project / "c.py"), 1))
    code, out, _ = run_cli(engine2, "review", "--base", "origin/main", "--focus", "correctness,security", "--focus", "Simplification")
    assert code == 3 and "[high] c.py:1 division by zero (correctness; confirmed)" in out
    body = engine2.bodies("POST", "/api/editor/review-diff")[-1]
    assert (body["target"], body["ref"], body["base"]) == ("branch", "HEAD", "origin/main")
    assert body["reviewers"] == ["correctness", "security", "simplification"]

    code, out, _ = run_cli(engine2, "review", "--pr", "12", "--json")
    assert code == 3 and json.loads(out)["findings"][-1]["message"] == "division by zero"
    assert engine2.bodies("POST", "/api/editor/review-diff")[-1]["target"] == "pr"

    # every reviewer failed: an error, not a clean pass
    engine2.review_result = {"ran": True, "findings": [], "reviewers": [{"name": "correctness", "error": "model down"}],
                             "error": "correctness: model down"}
    assert run_cli(engine2, "review")[0] == 1
    engine2.review_result, engine2.review_status = {"detail": "The project is not a git repository"}, 400
    code, _, err = run_cli(engine2, "review")
    assert code == 1 and "not a git repository" in err
    code, _, err = run_cli(engine2, "review", "--project", str(tmp_path / "nope"))
    assert code == 1 and "folder not found" in err
