"""
MCP plan block D, the per-agent evaluation (engine/agents/custom/agent_eval.py, the routes of
engine/api/routes/integrations/agents.py): a custom agent works on the tasks of data/agent_evals/<agent>.jsonl with
a scripted model (no Ollama) and every answer is scored by the shared checks (engine/core/answer_checks.py): the
right answer 1, the wrong one 0, a JSON answer with its keys 1; the mean and each task's status are kept in a result
file and listed newest first; a bad line or a missing set is refused by name; the routes are the owner's.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from engine.agents.custom import agent_eval
from engine.agents.custom.definition import SOURCE_ASSISTANT, parse_agent_file
from tests.unit.agents.chat.test_turn_characterisation import MODEL, offline, text

AGENT = "---\nname: arithmetic\ndescription: answers sums\ntools: []\n---\nAnswer with the number only."


def _set(services, rows):
    folder = agent_eval._folder(services.settings)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "arithmetic.jsonl").write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")


def test_the_tasks_are_scored_and_kept(services, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    definition = parse_agent_file(AGENT, source=SOURCE_ASSISTANT)
    monkeypatch.setattr(agent_eval, "_definition", lambda _services, _agent: definition)
    _set(services, [{"task": "2+2?", "checks": [{"kind": "answer", "expected": "4"}], "name": "sum"},
                    {"task": "3+3?", "checks": {"kind": "answer", "expected": "6"}},
                    {"task": "a JSON with a and b", "checks": [{"kind": "json", "required": ["a", "b"]}]}])
    offline(services, [[text("Answer: 4")], [text("Answer: 7")], [text('{"a": 1, "b": 2}')]])
    services.settings.ollama.default_model = MODEL                           # the agent runs on the scripted model
    result = asyncio.run(agent_eval.run(services, "arithmetic", None))
    assert [row["score"] for row in result["tasks"]] == [1.0, 0.0, 1.0] and result["mean"] == 0.667
    assert result["tasks"][0]["name"] == "sum" and result["tasks"][1]["name"] == "task 2"
    history = agent_eval.history(services.settings, "arithmetic")
    assert len(history) == 1 and history[0]["mean"] == 0.667 and "report" not in history[0]["tasks"][0]


def test_bad_sets_are_refused_by_name(services):
    with pytest.raises(ValueError, match="no evaluation set"):
        agent_eval.load_set(services.settings, "arithmetic")
    _set(services, [{"task": "x", "checks": [{"kind": "regex", "pattern": "("}]}])
    with pytest.raises(ValueError, match="line 1: regex"):
        agent_eval.load_set(services.settings, "arithmetic")
    with pytest.raises(ValueError, match="an agent name"):
        agent_eval.load_set(services.settings, "../etc")


def test_the_routes_are_the_owners(isolated_settings):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        client.post("/api/auth/register", json={"username": "boss", "password": "password123-test-passphrase"})
        user = client.post("/api/auth/register", json={"username": "anna", "password": "password123-test-passphrase"}).json()
        headers = {"Authorization": f"Bearer {user['token']}"}
        assert client.post("/api/agents/arithmetic/eval", headers=headers).status_code == 403
        assert client.get("/api/agents/arithmetic/evals", headers=headers).status_code == 403
        missing = client.post("/api/agents/arithmetic/eval")                     # this computer: the owner
        assert missing.status_code == 400 and "no evaluation set" in missing.json()["detail"]
        assert client.get("/api/agents/arithmetic/evals").json() == {"evaluations": []}
        assert client.get("/api/agents/eval/unknown").status_code == 404
