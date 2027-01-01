"""
SKC-1: the Skill Creator's routes (engine/api/routes/knowledge/skill_creator.py) through the real engine, under the
response-contract guard: the owner's only (403 for a network user, nothing written); locations and template; the live
check of a draft; create (409 when taken); import of a local archive (dry run first, then written; collisions refused
unless renamed); export of a folder as the standard archive that imports back identical; the folders list carries
each skill's verdict against the standard.
"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from engine.memory import agent_skills

DESCRIPTION = "Builds the weekly sales report from the CSV exports. Use when the user asks for the weekly report."


@pytest.fixture()
def apps(isolated_settings, tmp_path, monkeypatch):
    from engine.main import create_app

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        local.post("/api/auth/register", json={"username": "owner", "password": "secret1234-test-passphrase"})
        token = local.post("/api/auth/register", json={"username": "lan", "password": "secret1234-test-passphrase"}).json()["token"]
        network = TestClient(app, client=("192.168.1.50", 50000))
        app.state.services.agent_skill_library = agent_skills.AgentSkillLibrary(home=lambda: home, plugins=lambda: [])
        yield local, network, {"Authorization": f"Bearer {token}"}, home


def _ok(response):
    assert response.status_code == 200, (response.request.url, response.status_code, response.text[:300])
    return response.json()


def test_a_network_user_reaches_none_of_it(apps, tmp_path):
    _, network, lan, home = apps
    draft = {"name": "weekly-report", "description": DESCRIPTION, "body": "Do it."}
    calls = [network.get("/api/skill-editor/locations", headers=lan),
             network.post("/api/skill-editor/draft", json=draft, headers=lan),
             network.post("/api/skill-editor/create", json=draft, headers=lan),
             network.post("/api/skill-editor/import", json={"path": str(tmp_path), "dry_run": False}, headers=lan),
             network.get("/api/skill-editor/export", params={"path": "/x/SKILL.md"}, headers=lan)]
    assert [call.status_code for call in calls] == [403] * len(calls)
    assert not (home / ".agents").exists()


def test_create_check_export_and_import_back(apps, tmp_path):
    local, _, _, home = apps
    found = _ok(local.get("/api/skill-editor/locations"))
    assert [item["id"] for item in found["locations"]] == ["home_agents", "home_claude"]
    assert found["locations"][0]["default"] and "## Instructions" in found["template"]
    draft = {"name": "Weekly Report", "description": DESCRIPTION, "body": found["template"],
             "files": {"references/columns.md": "# Columns\n"}}
    checked = _ok(local.post("/api/skill-editor/draft", json=draft))
    assert checked["errors"] and checked["suggested_name"] == "weekly-report"
    draft["name"] = "weekly-report"
    checked = _ok(local.post("/api/skill-editor/draft", json=draft))
    assert checked["errors"] == [] and checked["path"] == str(home / ".agents" / "skills" / "weekly-report")
    assert agent_skills.SKILL_GUARD in checked["block"] and checked["text"].startswith("---\nname: weekly-report\n")
    created = _ok(local.post("/api/skill-editor/create", json=draft))
    assert Path(created["path"]).is_file() and [f["path"] for f in created["files"]] == ["SKILL.md",
                                                                                     "references/columns.md"]
    assert local.post("/api/skill-editor/create", json=draft).status_code == 409
    folders = _ok(local.get("/api/skill-editor/folders"))["skills"]
    assert [(row["name"], row["spec"]["standard"]) for row in folders] == [("weekly-report", True)]
    exported = local.get("/api/skill-editor/export", params={"path": created["path"], "format": "skill"})
    assert exported.status_code == 200 and 'filename="weekly-report.skill"' in exported.headers["content-disposition"]
    names = sorted(zipfile.ZipFile(io.BytesIO(exported.content)).namelist())
    assert names == ["weekly-report/SKILL.md", "weekly-report/references/columns.md"]
    archive = tmp_path / "weekly-report.skill"
    archive.write_bytes(exported.content)
    request = {"path": str(archive), "location": "home_claude"}
    preview = _ok(local.post("/api/skill-editor/import", json=request))
    assert not preview["imported"] and preview["errors"] == [] and not preview["exists"]
    assert any(item["key"].startswith("Another skill folder is named") for item in preview["warnings"])
    imported = _ok(local.post("/api/skill-editor/import", json={**request, "dry_run": False}))
    copy = Path(imported["path"]).parent
    assert copy == home / ".claude" / "skills" / "weekly-report"
    original = Path(created["folder"])
    assert {p.relative_to(copy).as_posix(): p.read_bytes() for p in copy.rglob("*") if p.is_file()} == \
        {p.relative_to(original).as_posix(): p.read_bytes() for p in original.rglob("*") if p.is_file()}
    taken = local.post("/api/skill-editor/import", json={**request, "dry_run": False})
    assert taken.status_code == 409
    renamed = _ok(local.post("/api/skill-editor/import", json={**request, "dry_run": False, "name": "weekly-sales"}))
    assert Path(renamed["path"]).read_text(encoding="utf-8").startswith("---\nname: weekly-sales\n")
    assert local.post("/api/skill-editor/import", json={"path": str(tmp_path / "none.zip")}).status_code == 404
    assert local.get("/api/skill-editor/export", params={"path": "/nowhere/SKILL.md"}).status_code == 404
    assert local.get("/api/skill-editor/export", params={"path": created["path"], "format": "tar"}).status_code == 400
