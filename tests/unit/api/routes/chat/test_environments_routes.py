"""
The environments of a chat's code project (engine/api/routes/chat/environments.py, T46): the file read, validated and
written; the state of every environment (setup cached, secrets missing); "Run setup" with a FAKE runner and its log;
the secrets stored by name, never answered back; owner only (a network user gets 403), the chat's own user only.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from engine.agents.delegation import container_tasks
from engine.sandbox.core import detection
from engine.sandbox.core import limits as limits_module

SECRET = "route-secret-value"
TEXT = "base: host\nsetup: python -m venv $CARLEGID_ENV_CACHE/venv\nsecrets: [API_TOKEN]\nnetwork: [pypi.org]\n"


@pytest.fixture()
def clients(isolated_settings, tmp_path, monkeypatch):
    from engine.main import create_app

    monkeypatch.setattr(detection, "bwrap_works", lambda: True)
    monkeypatch.setattr(detection, "bwrap_path", lambda: "/usr/bin/bwrap")
    monkeypatch.setattr(limits_module, "systemd_scope_works", lambda: False)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg"))
    ran = []

    async def runner(argv, cwd, env, timeout, log):
        ran.append(argv)
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(log.read_text() + "Successfully installed requests\n" if log.exists() else "")
        return 0

    monkeypatch.setattr(container_tasks, "SETUP_RUNNER", runner)
    from engine.sandbox.network import proxy

    monkeypatch.setattr(proxy, "endpoint_for", lambda hosts: None)
    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        local.post("/api/auth/register", json={"username": "owner", "password": "secret1234-test-passphrase"})
        token = local.post("/api/auth/register", json={"username": "mario", "password": "secret1234-test-passphrase"}).json()["token"]
        yield local, TestClient(app, client=("192.168.1.50", 50000)), {"Authorization": f"Bearer {token}"}, \
            app.state.services, ran


def test_define_test_and_store_a_secret(clients, tmp_path):
    local, network, mario, services, ran = clients
    project = tmp_path / "proj"
    project.mkdir()
    chat = services.conversations.create_conversation(title="Envs")
    base = f"/api/chat/{chat['id']}/environments"
    assert local.get(base).status_code == 409                                     # no code folder yet
    services.conversations.update_conversation(chat["id"], code_folder=str(project))
    empty = local.get(base).json()
    assert empty["environments"] == [] and empty["text"] == "" and empty["isolation"]["bubblewrap"] is True
    bad = local.put(base, json={"text": "network: everywhere\n"})
    assert bad.status_code == 422 and not (project / ".carlegid" / "environment.yaml").exists()
    saved = local.put(base, json={"text": TEXT})
    assert saved.status_code == 200, saved.text
    environment = saved.json()["environments"][0]
    assert environment["name"] == "default" and environment["ready"] is False
    assert environment["secrets_missing"] == ["API_TOKEN"] and environment["domains"] == ["pypi.org"]
    assert (project / ".carlegid" / "environment.yaml").read_text() == TEXT
    # the secret: stored by name, never answered back nor listed
    stored = local.put(f"{base}/secrets/API_TOKEN", json={"value": SECRET})
    assert stored.status_code == 200 and SECRET not in stored.text
    assert local.put(f"{base}/secrets/bad name", json={"value": "x"}).status_code in (404, 422)
    listed = local.get(base)
    assert listed.json()["environments"][0]["secrets_missing"] == [] and SECRET not in listed.text
    assert container_tasks.secret_store(services, "API_TOKEN").token() == SECRET
    # "Run setup": the fake runner ran once, the log comes back, the second time it is cached
    first = local.post(f"{base}/default/setup", json={})
    assert first.status_code == 200, first.text
    assert first.json()["ok"] is True and first.json()["cached"] is False and len(ran) == 1
    assert SECRET not in " ".join(ran[0]) and SECRET not in first.text
    assert local.get(base).json()["environments"][0]["ready"] is True
    again = local.post(f"{base}/default/setup", json={}).json()
    assert again["cached"] is True and len(ran) == 1
    assert "setup of environment default" in local.get(f"{base}/default/log").json()["log"]
    assert local.post(f"{base}/missing/setup", json={}).status_code == 404
    assert local.delete(f"{base}/secrets/API_TOKEN").json() == {"name": "API_TOKEN", "stored": False}
    # a network user: refused before anything is read
    for method, path in (("get", base), ("put", base), ("post", f"{base}/default/setup"),
                         ("put", f"{base}/secrets/API_TOKEN")):
        body = {} if method == "get" else {"json": {"text": "", "value": "x"}}
        answer = getattr(network, method)(path, headers=mario, **body)
        assert answer.status_code == 403, (method, path)
    assert Path(project / ".carlegid" / "environment.yaml").read_text() == TEXT
