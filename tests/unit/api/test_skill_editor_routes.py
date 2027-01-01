"""
UNS-15: the skills editor's routes (engine/api/routes/knowledge/skill_editor.py) through the real engine, under the
response-contract guard:

  - a network user opens, checks, saves, lists the versions of, restores and tests only HIS OWN learned skills (another
    user's answers 404), and never reaches a SKILL.md of the owner's disk (403 everywhere);
  - the owner lists the skill folders, opens one, sees the model's view (SKILL_GUARD), and a save answers 428 until he
    confirms it, 409 when the file changed since he opened it;
  - the test answers whether a sample request selects the skill, with the turn's own search.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from engine.memory import agent_skills
from tests.unit.agents.chat.test_workflow_examples import bag_of_words

SKILL = "---\nname: pdf-forms\ndescription: fill PDF forms with pypdf\n---\n\n# Filling PDF forms\n\nRun the script.\n"


@pytest.fixture()
def apps(isolated_settings, tmp_path, monkeypatch):
    from engine.main import create_app

    home = tmp_path / "home"
    folder = home / ".claude" / "skills" / "pdf-forms"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text(SKILL, encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        local.post("/api/auth/register", json={"username": "owner", "password": "secret1234-test-passphrase"})
        first = local.post("/api/auth/register", json={"username": "first", "password": "secret1234-test-passphrase"}).json()["token"]
        second = local.post("/api/auth/register", json={"username": "second", "password": "secret1234-test-passphrase"}).json()["token"]
        network = TestClient(app, client=("192.168.1.50", 50000))

        async def embed(model, texts):
            return bag_of_words(texts)

        services = app.state.services
        monkeypatch.setattr(services.ollama, "embed", embed)
        services.agent_skill_library = agent_skills.AgentSkillLibrary(home=lambda: home, plugins=lambda: [])
        yield (services, local, network, {"Authorization": f"Bearer {first}"}, {"Authorization": f"Bearer {second}"},
               str(folder / "SKILL.md"))


def _ok(response):
    assert response.status_code == 200, (response.request.url, response.status_code, response.text[:300])
    return response.json()


def test_the_routes_name_the_kinds_as_the_editor_does():
    from engine.api.routes.knowledge import skill_editor as routes
    from engine.memory.skill_editor import versions

    assert (routes.KIND_LEARNED, routes.KIND_FILE) == (versions.KIND_LEARNED, versions.KIND_FILE)


def test_a_network_user_edits_only_his_own_learned_skills(apps):
    services, local, network, first, second, path = apps
    user_id = _ok(network.get("/api/auth/me", headers=first))["user"]["id"]
    skill = asyncio.run(services.skills.save("monthly report", "builds the monthly report", "print('report')", user_id,
                                             deduplicate=False))
    ref = {"kind": "learned", "id": skill["id"]}
    draft = _ok(network.get("/api/skill-editor/skill", params=ref, headers=first))
    assert draft["name"] == "monthly_report" and draft["editable"] and not draft["in_place"]
    checked = _ok(network.post("/api/skill-editor/check", json={**ref, **draft, "trigger": "end of month"}, headers=first))
    assert checked["errors"] == [] and "### Best match: monthly_report" in checked["section"]
    assert "end of month" not in checked["section"]
    saved = _ok(network.put("/api/skill-editor/skill", json={**ref, **draft, "description": "the monthly report as PDF",
                                                             "base_hash": draft["base_hash"]}, headers=first))
    assert saved["description"] == "the monthly report as PDF"
    versions = _ok(network.get("/api/skill-editor/versions", params=ref, headers=first))["versions"]
    assert [v["description"] for v in versions] == ["builds the monthly report"]
    restored = _ok(network.post("/api/skill-editor/restore", json={**ref, "version_id": versions[0]["id"]}, headers=first))
    assert restored["description"] == "builds the monthly report"
    tested = _ok(network.post("/api/skill-editor/test", json={**ref, "query": "build the monthly report"}, headers=first))
    assert tested["selected"] and services.skills.get(skill["id"])["use_count"] == 0
    assert _ok(network.get("/api/skills", headers=first))[0]["trigger"] == ""
    # another user: as if it did not exist
    assert network.get("/api/skill-editor/skill", params=ref, headers=second).status_code == 404
    assert network.put("/api/skill-editor/skill", json={**ref, **draft}, headers=second).status_code == 404
    assert network.get("/api/skill-editor/versions", params=ref, headers=second).status_code == 404
    assert network.post("/api/skill-editor/restore", json={**ref, "version_id": versions[0]["id"]},
                        headers=second).status_code == 404
    assert network.post("/api/skill-editor/test", json={**ref, "query": "report"}, headers=second).status_code == 404


def test_a_network_user_never_reaches_the_owners_skill_files(apps):
    _, _, network, first, _, path = apps
    ref = {"kind": "file", "path": path}
    calls = [network.get("/api/skill-editor/folders", headers=first),
             network.get("/api/skill-editor/skill", params=ref, headers=first),
             network.post("/api/skill-editor/check", json={**ref, "name": "x", "description": "y"}, headers=first),
             network.put("/api/skill-editor/skill", json={**ref, "name": "x", "description": "y", "confirm": True},
                         headers=first),
             network.get("/api/skill-editor/versions", params=ref, headers=first),
             network.post("/api/skill-editor/test", json={**ref, "query": "pdf"}, headers=first)]
    assert [call.status_code for call in calls] == [403] * len(calls)
    assert all("fill PDF forms" not in call.text for call in calls)
    assert Path(path).read_text(encoding="utf-8") == SKILL


def test_the_owner_edits_a_skill_file_in_place_only_after_confirming(apps):
    _, local, _, _, _, path = apps
    folders = _ok(local.get("/api/skill-editor/folders"))
    assert folders["enabled"] and [(s["name"], s["source"], s["editable"]) for s in folders["skills"]] == \
        [("pdf-forms", "home", True)]
    ref = {"kind": "file", "path": path}
    draft = _ok(local.get("/api/skill-editor/skill", params=ref))
    assert draft["in_place"] and draft["body"] == "# Filling PDF forms\n\nRun the script."
    checked = _ok(local.post("/api/skill-editor/check", json={**ref, **draft}))
    assert agent_skills.SKILL_GUARD in checked["block"] and checked["tokens"] > 0
    body = {**ref, **draft, "trigger": "a tax form to fill"}
    asked = local.put("/api/skill-editor/skill", json=body)
    assert asked.status_code == 428 and Path(path).read_text(encoding="utf-8") == SKILL
    Path(path).write_text(SKILL + "\nAdded on disk.\n", encoding="utf-8")       # changed meanwhile
    assert local.put("/api/skill-editor/skill", json={**body, "confirm": True}).status_code == 409
    draft = _ok(local.get("/api/skill-editor/skill", params=ref))
    saved = _ok(local.put("/api/skill-editor/skill", json={**ref, **draft, "trigger": "a tax form to fill",
                                                           "confirm": True}))
    assert saved["trigger"] == "a tax form to fill" and "Added on disk." in Path(path).read_text(encoding="utf-8")
    versions = _ok(local.get("/api/skill-editor/versions", params=ref))["versions"]
    assert versions[0]["text"] == SKILL + "\nAdded on disk.\n"
    tested = _ok(local.post("/api/skill-editor/test", json={**ref, "query": "fill PDF forms with pypdf"}))
    assert tested["selected"] and any(item["target"] for item in tested["candidates"])
    assert local.post("/api/skill-editor/test", json={**ref, "query": "  "}).status_code == 400
    assert local.get("/api/skill-editor/skill", params={"kind": "other"}).status_code == 400
