"""
I12 routes and access rules (engine/api/routes/integrations/agents.py):

  - /api/agents: the owner sees assistants + agent files (home, and the project of one of THEIR chats); a network user
    sees only the assistants and never an agent file of the owner's disk (list and export);
  - /api/agents/import is owner-only and keeps a "no tools" agent as no tools (never "all tools");
  - /api/prompts: personal; another user can never read, change, restore or delete them;
  - an assistant's document collection is used on its turns only when the user may search it.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

AGENT = "---\nname: home-helper\ndescription: from the home folder\ntools: [Read]\n---\nSecret home instructions.\n"


@pytest.fixture()
def apps(isolated_settings, tmp_path, monkeypatch):
    from engine.main import create_app

    home = tmp_path / "home"
    (home / ".claude" / "agents").mkdir(parents=True)
    (home / ".claude" / "agents" / "home-helper.md").write_text(AGENT, encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        local.post("/api/auth/register", json={"username": "owner", "password": "secret1234-test-passphrase"})
        token = local.post("/api/auth/register", json={"username": "mario", "password": "secret1234-test-passphrase"}).json()["token"]
        other = local.post("/api/auth/register", json={"username": "luigi", "password": "secret1234-test-passphrase"}).json()["token"]
        network = TestClient(app, client=("192.168.1.50", 50000))
        yield local, network, {"Authorization": f"Bearer {token}"}, {"Authorization": f"Bearer {other}"}


def test_owner_sees_agent_files_network_user_only_assistants(apps):
    local, network, mario, _ = apps
    assert local.post("/api/profiles", json={"label": "Tutor", "directives": "Be patient.", "tools": ["web"]}).status_code == 200
    owner_view = local.get("/api/agents").json()
    assert {a["name"] for a in owner_view["agents"]} == {"tutor", "home-helper"}
    network_view = network.get("/api/agents", headers=mario)
    assert network_view.status_code == 200
    assert [a["name"] for a in network_view.json()["agents"]] == ["tutor"]
    # the built-in specialists Agents-L's idle menu lists: only real ones, only while the agents are on
    from engine.agents.specialists.specialists import SPECIALISTS
    built_in = owner_view["built_in"]
    assert set(built_in) <= set(SPECIALISTS) and (bool(built_in) == owner_view["enabled"])
    assert "Secret home instructions" not in network_view.text
    assert network.get("/api/agents/home-helper/export", headers=mario).status_code == 404
    exported = local.get("/api/agents/home-helper/export")
    assert exported.status_code == 200 and "Secret home instructions." in exported.text
    assert "attachment" in exported.headers["content-disposition"]
    tutor = network.get("/api/agents/tutor/export", headers=mario)
    assert tutor.status_code == 200 and tutor.text.startswith("---\nname: tutor\n")


def test_domain_agents_of_the_at_menu_follow_availability_and_permissions(apps):
    """Audit 2026-10-14: the "@" menu lists the built-in domain agents too; a network user only the ones opened to
    them, a disabled agent nobody."""
    from engine.domains.framework import registry

    local, network, mario, _ = apps
    owner = {a["name"]: a for a in local.get("/api/agents").json()["domain_agents"]}
    assert set(owner) == registry.domain_names()
    physics = registry.get("physics")
    assert owner["physics"] == {"name": "physics", "label": physics.label, "owner_only": physics.owner_only,
                                "description": registry.menu_description(physics)}
    assert all(0 < len(a["description"]) <= registry.MENU_DESCRIPTION_CHARS for a in owner.values())
    shown = {a["name"] for a in network.get("/api/agents", headers=mario).json()["domain_agents"]}
    hidden = {a.name for a in registry.all_agents() if a.owner_only}
    assert "teacher" in shown and not (shown & hidden - {"teacher"})
    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=["physics"]))
    assert "physics" not in {a["name"] for a in registry.menu_entries(settings, restricted=False)}
    settings.agent.domain_agents = False
    assert registry.menu_entries(settings, restricted=False) == []


def test_project_agents_only_from_the_callers_own_chat(apps, tmp_path):
    local, network, mario, _ = apps
    project = tmp_path / "proj"
    (project / ".agents" / "agents").mkdir(parents=True)
    (project / ".agents" / "agents" / "proj-agent.md").write_text("---\nname: proj-agent\n---\nx", encoding="utf-8")
    chat = local.post("/api/conversations", json={}).json()
    local.patch(f"/api/conversations/{chat['id']}", json={"code_folder": str(project)})
    assert "proj-agent" in {a["name"] for a in local.get(f"/api/agents?conversation_id={chat['id']}").json()["agents"]}
    response = network.get(f"/api/agents?conversation_id={chat['id']}", headers=mario)
    assert response.status_code == 200 and "proj-agent" not in response.text      # network: never files


def test_import_is_owner_only_and_keeps_no_tools_as_no_tools(apps):
    local, network, mario, _ = apps
    text = "---\nname: notebook-only\ntools: [NotebookEdit]\nverification: thorough\n---\nOnly notebooks."
    assert network.post("/api/agents/import", json={"text": text}, headers=mario).status_code == 403
    created = local.post("/api/agents/import", json={"text": text})
    assert created.status_code == 200, created.text
    assistant = created.json()["assistant"]
    assert assistant["tools"] == ["none"] and assistant["verification"] == "thorough"
    assert "tool 'NotebookEdit'" in created.json()["ignored"]
    assert local.post("/api/agents/import", json={"text": text}).status_code == 409          # no silent overwrite
    assert local.post("/api/agents/import", json={"text": "not an agent"}).status_code == 400
    assert local.post("/api/agents/import", json={"text": "---\nname: balanced\n---\nx", "overwrite": True}).status_code == 409


def test_saved_prompts_are_personal(apps):
    local, network, mario, luigi = apps
    created = network.post("/api/prompts", json={"name": "bug", "text": "Bug in {{file}}"}, headers=mario)
    assert created.status_code == 200, created.text
    prompt_id = created.json()["id"]
    assert network.post(f"/api/prompts/{prompt_id}/render", json={"values": {"file": "a.py"}},
                        headers=mario).json() == {"text": "Bug in a.py"}
    assert network.post(f"/api/prompts/{prompt_id}/render", json={"values": {}}, headers=mario).status_code == 400
    for method, path, body in (("get", f"/api/prompts/{prompt_id}", None),
                               ("put", f"/api/prompts/{prompt_id}", {"name": "bug", "text": "stolen"}),
                               ("post", f"/api/prompts/{prompt_id}/restore", {"version": 1}),
                               ("post", f"/api/prompts/{prompt_id}/render", {"values": {"file": "x"}})):
        response = getattr(network, method)(path, headers=luigi, **({"json": body} if body is not None else {}))
        assert response.status_code == 404, (method, path)
    assert network.delete(f"/api/prompts/{prompt_id}", headers=luigi).json() == {"deleted": False}
    assert network.get("/api/prompts", headers=luigi).json() == []
    assert local.get("/api/prompts").json() == []                                       # not even the owner's list
    updated = network.put(f"/api/prompts/{prompt_id}", json={"name": "bug", "text": "Bug in {{file}}!"}, headers=mario)
    assert updated.json()["version"] == 2
    assert network.get(f"/api/prompts/{prompt_id}", headers=mario).json()["text"] == "Bug in {{file}}!"


def test_assistant_collection_only_when_the_user_may_search_it():
    from engine.agents.custom.definition import AgentDefinition
    from engine.agents.custom.turn import apply_collection

    updates = []
    knowledge = SimpleNamespace(collection_for_user=lambda cid, uid: {"id": cid} if uid == "owner" else None)
    services = SimpleNamespace(knowledge=knowledge, conversations=SimpleNamespace(
        update_conversation=lambda cid, **fields: updates.append(fields) or {"id": cid, **fields}))
    agent = AgentDefinition("a", collection="owner-notes")
    request = SimpleNamespace(knowledge_collection="", agent_definition=agent, user_id="lan-user")
    assert apply_collection(services, {"id": "c"}, request, None) == {"id": "c"} and updates == []
    request.user_id = "owner"
    assert apply_collection(services, {"id": "c"}, request, None)["knowledge_collection"] == "owner-notes"
    request.knowledge_collection = "chosen"                                             # the chat chose one
    assert apply_collection(services, {"id": "c"}, request, None) == {"id": "c"}
