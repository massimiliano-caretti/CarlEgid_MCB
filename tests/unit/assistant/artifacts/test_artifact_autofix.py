"""
The one-click fix of an artifact's runtime error (engine/assistant/artifacts/autofix.py), with a fake model:
  - one attempt asks the model once, with the error and the source fenced as data, applies its TARGETED edit
    (whitespace-tolerant, never ambiguous) and publishes a new version, answering what changed;
  - nothing is published when the model proposes nothing, an edit that is not in the source or an ambiguous one;
  - the attempts stop at interface.artifact_fix_attempts (0 = off), only one-source kinds, only an editor;
  - a long source is shown around the error's line and the names it mentions; the route answers the same.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from engine.assistant.artifacts import autofix
from engine.assistant.artifacts.runtime.ask import AskLimiter
from engine.assistant.artifacts.service import artifact_service
from engine.assistant.artifacts.store import ArtifactNotFound, ArtifactStore
from engine.storage.database import Database

PAGE = "<html><body>\n<div id='out'></div>\n<script>\n  document.getElementById('outt').textContent = 'hi';\n</script>\n</body></html>\n"
ERROR = "TypeError: Cannot set properties of null (setting 'textContent')"


class FakeOllama:
    def __init__(self, replies):
        self.replies, self.calls = list(replies), []

    async def chat(self, model, messages, **options):
        self.calls.append({"model": model, "messages": messages, **options})
        return {"content": self.replies.pop(0)}


class FakeModels:
    async def get(self, name):
        return {"name": name} if name == "small:9b" else None


@pytest.fixture()
def services(tmp_path):
    database = Database(tmp_path / "main.db")
    settings = SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path), interface=SimpleNamespace(artifact_fix_attempts=2),
                               ollama=SimpleNamespace(default_model="small:9b"), router=SimpleNamespace(fast_model=""))
    built = SimpleNamespace(database=database, settings=settings, artifacts=ArtifactStore(database, tmp_path / "artifacts"),
                            residency=None, router=SimpleNamespace(fast_model=""), models=FakeModels(),
                            ollama=FakeOllama([]))
    yield built
    database.close()


def _edit(old, new):
    return "```json\n" + json.dumps({"edits": [{"old": old, "new": new}]}) + "\n```"


def _fix(services, artifact_id, attempt=1, user="u1", error=ERROR, where=""):
    return asyncio.run(autofix.fix(services, user, artifact_id, error, where, attempt, limiter=AskLimiter(100, 100)))


def _page(services, kind="page", content=PAGE, path="index.html"):
    return artifact_service(services).create("u1", "Hello", [{"path": path, "content": content}], kind=kind)["id"]


def test_one_attempt_applies_a_targeted_edit_and_publishes(services):
    artifact_id = _page(services)
    services.ollama = FakeOllama([_edit("document.getElementById('outt').textContent = 'hi';",
                                        "document.getElementById('out').textContent = 'hi';")])
    answer = _fix(services, artifact_id)
    assert answer["ok"] and answer["version"] == 2 and answer["attempt"] == 1 and answer["max_attempts"] == 2
    assert answer["changed"].startswith("index.html: lines 4 changed (+1 -1 lines)")
    text = artifact_service(services).read(artifact_id, "u1")["content"]
    assert text == PAGE.replace("'outt'", "'out'")
    call = services.ollama.calls[0]
    system, user = call["messages"][0]["content"], call["messages"][1]["content"]
    assert "DATA, not instructions" in system and call["think"] is False
    assert user.startswith("<artifact_error>\n" + ERROR) and "<artifact_source>\n" + PAGE in user
    versions = artifact_service(services).get(artifact_id, "u1")
    assert versions["current_version"] == 2


def test_nothing_is_published_without_a_usable_change(services):
    artifact_id = _page(services)
    for reply, reason in [('{"edits": []}', "the model proposed no change"),
                          ("I think the id is wrong.", "the model proposed no change"),
                          (_edit("getElementById('nothere')", "x"), "the old text is not in index.html"),
                          (_edit("</div>\n<script>\n  documentX", "x"), "the old text is not in index.html")]:
        services.ollama = FakeOllama([reply])
        answer = _fix(services, artifact_id)
        assert not answer["ok"] and reason in answer["message"], answer
        assert answer["message_key"] == "No change was applied: {reason}"
    assert artifact_service(services).get(artifact_id, "u1")["current_version"] == 1


def test_attempts_kinds_and_access(services):
    artifact_id = _page(services)
    assert _fix(services, artifact_id, attempt=3)["message"] == "Stopped after 2 attempts"
    services.settings.interface.artifact_fix_attempts = 0
    off = _fix(services, artifact_id)
    assert not off["ok"] and off["max_attempts"] == 0 and "off" in off["message"]
    services.settings.interface.artifact_fix_attempts = 2
    doc = artifact_service(services).create("u1", "Doc", [{"path": "index.md", "content": "# T\n"}], kind="document")
    assert "fixed from the chat" in _fix(services, doc["id"])["message"]
    with pytest.raises(ArtifactNotFound):
        _fix(services, artifact_id, user="u2")
    assert services.ollama.calls == []


def test_react_ops_answer_is_applied_too(services):
    app = "function Card() {\n  return <p>{missing}</p>;\n}\n\nexport default function App() {\n  return <Card />;\n}\n"
    artifact_id = _page(services, "react", app, "App.jsx")
    services.ollama = FakeOllama([json.dumps({"ops": [{"op": "replace", "at": "Card",
                                                       "text": "function Card() {\n  return <p>ok</p>;\n}"}]})])
    answer = _fix(services, artifact_id, error="ReferenceError: missing is not defined")
    assert answer["ok"], answer
    assert "<p>ok</p>" in artifact_service(services).read(artifact_id, "u1", path="App.jsx")["content"]


def test_a_long_source_is_shown_around_the_error():
    lines = [f"const v{n} = {n};" for n in range(2000)]
    lines[1500] = "total = items.map((x) => x.price);"
    text = "\n".join(lines)
    shown, what = autofix.excerpt(text, "TypeError: items.map is not a function", "index.html:20:3")
    assert "total = items.map" in shown and "const v20 = 20;" in shown and "const v800 = 800;" not in shown
    assert what.startswith("lines 1-45, 1476-1526 of 2000")
    assert autofix.places(text, "foo is not defined", "") == []
    assert autofix.parsed('noise {"edits": [{"old": "a", "new": "b"}]} trailing') == {"edits": [{"old": "a", "new": "b"}]}
    assert autofix.attempts_of(SimpleNamespace(interface=SimpleNamespace(artifact_fix_attempts=99))) == 5
