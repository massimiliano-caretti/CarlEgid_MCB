"""
SKC-2: the Skill Creator's evaluation routes (engine/api/routes/knowledge/skill_evals.py) through the real engine,
under the response-contract guard, with a fake sub-agent and a fake grader (no model runs):

  - owner only: a network user gets 403 on every route; agent.skill_evals off answers 404;
  - the owner writes a case, starts the runs (one job at a time), follows the job, opens the iteration with the runs
    side by side, an output file (served as a download type, sandboxed), writes his note on a case;
  - the trigger queries are saved and measured on the real trigger (embeddings only), the description is applied
    through the skills editor (428 until confirmed), the .skill archive holds the folder at its root.
"""

from __future__ import annotations

import io
import time
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from engine.memory import agent_skills
from engine.memory.skill_evals import jobs, workspace
from tests.unit.agents.chat.test_workflow_examples import bag_of_words

SKILL = ("---\nname: csv-summary\ndescription: summarise CSV files of orders and flag odd rows\n---\n\n"
         "# CSV summary\n\nRead the CSV, sum the revenue, write summary.md.\n")
CASE = {"name": "sum-orders", "prompt": "Summarise orders.csv", "expected_outcome": "the total",
        "graders": [{"type": "file_exists", "path": "summary.md", "statement": "writes summary.md"},
                    {"statement": "states the total"}],
        "files": [{"name": "orders.csv", "text": "qty\n2\n"}]}


@pytest.fixture()
def apps(isolated_settings, tmp_path, monkeypatch):
    from engine.main import create_app

    home = tmp_path / "home"
    folder = home / ".claude" / "skills" / "csv-summary"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text(SKILL, encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        local.post("/api/auth/register", json={"username": "owner", "password": "secret1234-test-passphrase"})
        user = local.post("/api/auth/register", json={"username": "first", "password": "secret1234-test-passphrase"}).json()["token"]
        network = TestClient(app, client=("192.168.1.50", 50000))
        services = app.state.services
        chats = []

        async def embed(model, texts):
            return bag_of_words(texts)

        async def chat(model, messages, *args, **kwargs):
            chats.append(model)
            return {"content": '{"results": [{"index": 1, "passed": true, "evidence": "the total is 2"}]}'}

        async def no_models(*args, **kwargs):
            return []

        async def fake_execute(services_, spec):
            outputs = spec.run_dir / "outputs"
            outputs.mkdir(parents=True, exist_ok=True)
            if spec.skill is not None:
                (outputs / "summary.md").write_text("the total is 2")
                (outputs / "chart.png").write_bytes(b"\x89PNG\r\n")
            (spec.run_dir / "response.md").write_text("done")
            timing = {"total_duration_seconds": 1.0, "total_tokens": 10, "status": "finished"}
            workspace.write_json(spec.run_dir / "timing.json", timing)
            return {"response": "done", "inputs": [], "timing": timing}

        monkeypatch.setattr(services.ollama, "embed", embed)
        monkeypatch.setattr(services.ollama, "chat", chat)
        monkeypatch.setattr(services.models, "list_models", no_models)
        monkeypatch.setattr("engine.memory.skill_evals.executor.execute", fake_execute)
        services.agent_skill_library = agent_skills.AgentSkillLibrary(home=lambda: home, plugins=lambda: [])
        yield services, local, network, {"Authorization": f"Bearer {user}"}, str(folder / "SKILL.md"), chats
        _settle(local)


def _ok(response):
    assert response.status_code == 200, (response.request.url, response.status_code, response.text[:300])
    return response.json()


def _settle(client, seconds=10.0):
    deadline = time.monotonic() + seconds
    while jobs.running() and time.monotonic() < deadline:
        time.sleep(0.02)
    return client.get("/api/skill-evals/job").json()["job"]


def test_the_routes_are_the_owners_and_switch_off(apps):
    services, local, network, user, path, _ = apps
    for method, url in (("get", "/api/skill-evals/overview"), ("get", "/api/skill-evals/job"),
                        ("get", "/api/skill-evals/package"), ("get", "/api/skill-evals/file"),
                        ("post", "/api/skill-evals/runs"), ("put", "/api/skill-evals/case"),
                        ("post", "/api/skill-evals/triggers/measure"), ("post", "/api/skill-evals/improve/apply")):
        call = getattr(network, method)
        answer = call(url, params={"path": path}, headers=user) if method == "get" else \
            call(url, json={"path": path}, headers=user)
        assert answer.status_code == 403, (url, answer.status_code)
    services.settings.agent.skill_evals = False
    try:
        assert local.get("/api/skill-evals/overview", params={"path": path}).status_code == 404
    finally:
        services.settings.agent.skill_evals = True
    assert local.get("/api/skill-evals/overview", params={"path": "/nowhere/SKILL.md"}).status_code == 404


def test_the_owner_writes_a_case_runs_it_and_reviews_it(apps):
    services, local, _, _, path, chats = apps
    first = _ok(local.get("/api/skill-evals/overview", params={"path": path}))
    assert first["skill"]["name"] == "csv-summary" and first["cases"] == [] and first["iterations"] == []
    assert first["default_model"] == services.settings.ollama.default_model and first["settings"]["repetitions"] == 1
    assert local.post("/api/skill-evals/runs", json={"path": path}).status_code == 400          # no case yet
    case = _ok(local.put("/api/skill-evals/case", json={"path": path, "case": CASE}))["case"]
    assert case["name"] == "sum-orders"
    assert (Path(path).parent / "evals" / "sum-orders" / "prompt.md").is_file()
    job = _ok(local.post("/api/skill-evals/runs", json={"path": path, "model": "tool-model"}))["job"]
    assert job["kind"] == "runs" and job["total"] == 2
    ended = _settle(local)
    assert ended["state"] == "finished", ended
    assert set(chats) == {"tool-model"}                     # the grader defaults to the chosen model
    view = _ok(local.get("/api/skill-evals/iteration", params={"path": path, "number": 1}))
    assert view["configs"] == ["with_skill", "without_skill"]
    row = view["cases"][0]
    with_run, without_run = row["runs"]["with_skill"][0], row["runs"]["without_skill"][0]
    assert with_run["grading"]["summary"]["pass_rate"] == 1.0 and without_run["grading"]["summary"]["pass_rate"] == 0.5
    assert {f["name"] for f in with_run["files"]} == {"summary.md", "chart.png"}
    assert next(f for f in with_run["files"] if f["name"] == "summary.md")["preview"] == "the total is 2"
    assert view["benchmark"]["run_summary"]["delta"]["pass_rate"] == "+0.50" and "| Pass rate" in view["benchmark_md"]
    picture = local.get("/api/skill-evals/file", params={"path": path, "iteration": 1, "case": "sum-orders",
                                                        "config": "with_skill", "name": "chart.png"})
    assert picture.status_code == 200 and picture.headers["content-type"] == "image/png"
    assert picture.headers["content-security-policy"] == "sandbox"
    text = local.get("/api/skill-evals/file", params={"path": path, "iteration": 1, "case": "sum-orders",
                                                     "config": "with_skill", "name": "summary.md"})
    assert text.headers["content-type"] == "application/octet-stream"
    for name in ("../plan.json", "/etc/passwd"):
        assert local.get("/api/skill-evals/file", params={"path": path, "iteration": 1, "case": "sum-orders",
                                                          "config": "with_skill", "name": name}).status_code == 404
    notes = _ok(local.put("/api/skill-evals/feedback", json={"path": path, "iteration": 1, "case": "sum-orders",
                                                             "text": "flag the odd rows too"}))
    assert notes["feedback"] == {"sum-orders": "flag the odd rows too"}
    assert local.put("/api/skill-evals/feedback", json={"path": path, "iteration": 9, "case": "sum-orders",
                                                        "text": "x"}).status_code == 404
    again = _ok(local.get("/api/skill-evals/overview", params={"path": path}))
    assert again["iterations"][0]["pass_rates"] == {"with_skill": 1.0, "without_skill": 0.5}
    assert local.post("/api/skill-evals/case/remove", json={"path": path, "name": "sum-orders"}).status_code == 428
    assert _ok(local.post("/api/skill-evals/case/remove", json={"path": path, "name": "sum-orders",
                                                                "confirm": True}))["removed"] is True


def test_queries_measure_apply_and_package(apps):
    services, local, _, _, path, chats = apps
    queries = [{"query": "summarise the orders CSV", "should_trigger": True},
               {"query": "csv summary of orders", "should_trigger": True},
               {"query": "fill a PDF form", "should_trigger": False},
               {"query": "weather in Rome", "should_trigger": False}]
    assert local.post("/api/skill-evals/triggers/measure", json={"path": path}).status_code == 400
    assert _ok(local.put("/api/skill-evals/queries", json={"path": path, "queries": queries}))["queries"] == queries
    measured = _ok(local.post("/api/skill-evals/triggers/measure", json={"path": path}))
    assert measured["total"] == 4 and measured["description"].startswith("summarise CSV") and chats == []
    skill = _ok(local.get("/api/skill-evals/overview", params={"path": path}))["skill"]
    body = {"path": path, "description": "summarise <i>CSV</i> order files", "base_hash": skill["base_hash"]}
    assert local.post("/api/skill-evals/triggers/apply", json=body).status_code == 428
    applied = _ok(local.post("/api/skill-evals/triggers/apply", json={**body, "confirm": True}))
    assert applied["iteration"] == 1 and applied["skill"]["description"] == "summarise iCSV/i order files"
    archive = local.get("/api/skill-evals/package", params={"path": path})
    assert archive.status_code == 200 and "csv-summary.skill" in archive.headers["content-disposition"]
    assert zipfile.ZipFile(io.BytesIO(archive.content)).namelist() == ["csv-summary/SKILL.md"]
