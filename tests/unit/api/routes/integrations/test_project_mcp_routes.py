"""
A project's .mcp.json consent routes (engine/api/routes/integrations/project_mcp.py): GET /api/mcp/project tells the
folder's servers and status; POST .../consent records the owner's answer for the file as it is (a stale digest: 409)
and the approved servers join the bridge at once; DELETE forgets it and they leave; a signed-in network user gets
403 on every one of them.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

FAKE = Path(__file__).resolve().parents[4] / "support" / "fake_mcp_server.py"


@pytest.fixture()
def api(isolated_settings):
    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        yield client


def test_the_project_consent_routes(api, tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    server = {"command": sys.executable, "args": [str(FAKE), "10"]}      # the bridge tests' fake MCP server
    (root / ".mcp.json").write_text(json.dumps({"mcpServers": {"docs": server}}))
    status = api.get("/api/mcp/project", params={"folder": str(root)})
    assert status.status_code == 200, status.text
    body = status.json()
    assert body["status"] == "pending" and [s["name"] for s in body["servers"]] == ["docs"]
    assert api.post("/api/mcp/project/consent", json={"folder": str(root), "digest": "x", "approved": True}
                    ).status_code == 409
    approved = api.post("/api/mcp/project/consent", json={"folder": str(root), "digest": body["digest"],
                                                          "approved": True})
    assert approved.status_code == 200 and approved.json()["status"] == "approved"
    tools = [tool.name for tool in api.app.state.services.tools.all() if tool.name.startswith("mcp__docs-")]
    assert any(name.endswith("__echo") for name in tools)                 # joined the bridge at once
    forgotten = api.delete("/api/mcp/project", params={"folder": str(root)})
    assert forgotten.status_code == 200 and forgotten.json()["status"] == "pending"
    assert not any(tool.name.startswith("mcp__docs-") for tool in api.app.state.services.tools.all())
    assert api.get("/api/mcp/project", params={"folder": "relative/path"}).status_code == 400


def test_network_users_are_refused(isolated_settings, tmp_path):
    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as local:
        local.post("/api/auth/register", json={"username": "boss", "password": "secret1234-test-passphrase"})
        member = local.post("/api/auth/register", json={"username": "member", "password": "secret1234-test-passphrase"}).json()
    headers = {"Authorization": f"Bearer {member['token']}"}
    with TestClient(create_app(), client=("192.168.1.50", 50000)) as lan:
        for method, path, body in (("get", f"/api/mcp/project?folder={tmp_path}", None),
                                   ("post", "/api/mcp/project/consent",
                                    {"folder": str(tmp_path), "digest": "x", "approved": True}),
                                   ("delete", f"/api/mcp/project?folder={tmp_path}", None)):
            answer = getattr(lan, method)(path, headers=headers, **({"json": body} if body is not None else {}))
            assert answer.status_code == 403, (path, answer.text)
