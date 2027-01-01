"""
Review r9: ownership checks of the HTTP routes, account deletion and robustness of exports/tables.
Each test failed before its fix.
"""

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def api(isolated_settings):
    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as test_client:     # requests from this computer
        yield test_client


def _register(api, username):
    response = api.post("/api/auth/register", json={"username": username, "password": "secret1234-test-passphrase"})
    assert response.status_code == 200, response.text
    body = response.json()
    return body["user"], {"Authorization": f"Bearer {body['token']}"}


def test_run_bundle_is_served_only_to_the_owner_of_the_chat(api):
    services = api.app.state.services
    chat = api.post("/api/conversations", json={}).json()                  # the guest's chat
    services.conversations.add_message(chat["id"], "user", "my secret request")
    services.conversations.add_message(chat["id"], "assistant", "answer")
    run_id = api.get(f"/api/runs/{chat['id']}").json()["runs"][0]["id"]
    assert api.get(f"/api/runs/{chat['id']}/run/{run_id}/bundle").status_code == 200
    _, other = _register(api, "intruder")
    response = api.get(f"/api/runs/{chat['id']}/run/{run_id}/bundle", headers=other)
    assert response.status_code == 404
    assert "my secret request" not in response.text


def test_deleting_an_account_keeps_the_chats_of_the_members_of_its_projects(api):
    services = api.app.state.services
    _register(api, "admin")              # the first account is the administrator, who always stays (PC-4.4)
    owner, owner_headers = _register(api, "projectowner")
    _, member_headers = _register(api, "member")
    project = api.post("/api/projects", json={"name": "Shared"}, headers=owner_headers).json()
    assert api.post(f"/api/projects/{project['id']}/members", json={"username": "member"},
                    headers=owner_headers).status_code == 200
    chat = api.post("/api/conversations", json={"project_id": project["id"]}, headers=member_headers).json()
    services.conversations.add_message(chat["id"], "user", "work of the member")
    assert api.delete(f"/api/auth/users/{owner['id']}").status_code == 200   # the owner at this computer
    listed = api.get("/api/conversations", headers=member_headers).json()
    assert [c["id"] for c in listed] == [chat["id"]]                       # back in the normal history, not lost
    assert services.conversations.get_conversation(chat["id"])["project_id"] is None


def test_export_of_a_chat_with_a_non_latin_title(api):
    chat = api.post("/api/conversations", json={"title": "日本語のチャット"}).json()
    api.app.state.services.conversations.add_message(chat["id"], "user", "こんにちは")
    for export_format in ("md", "json"):
        response = api.get(f"/api/conversations/{chat['id']}/export?format={export_format}")
        assert response.status_code == 200, export_format
        assert "attachment" in response.headers["content-disposition"]


def test_table_view_of_an_invalid_json_file_is_a_client_error(api):
    chat = api.post("/api/conversations", json={}).json()
    upload = api.post("/api/files/upload", data={"conversation_id": chat["id"]},
                      files={"file": ("data.json", b"{not json", "application/json")}).json()
    response = api.get(f"/api/files/{upload['id']}/table")
    assert response.status_code == 400


def test_an_outsider_cannot_list_the_members_of_a_project_by_leaving_it(api):
    _, owner_headers = _register(api, "owner2")
    _, member_headers = _register(api, "member2")
    outsider, outsider_headers = _register(api, "outsider")
    project = api.post("/api/projects", json={"name": "Private"}, headers=owner_headers).json()
    api.post(f"/api/projects/{project['id']}/members", json={"username": "member2"}, headers=owner_headers)
    response = api.delete(f"/api/projects/{project['id']}/members/{outsider['id']}", headers=outsider_headers)
    assert response.status_code == 404
    assert "member2" not in response.text
    # A real member can still leave
    member_id = next(m["id"] for m in api.get(f"/api/projects/{project['id']}/members", headers=owner_headers).json())
    assert api.delete(f"/api/projects/{project['id']}/members/{member_id}", headers=member_headers).status_code == 200
