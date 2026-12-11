"""
PC-3.3, a folder of another computer over SSH, against a real OpenSSH server: the linuxserver/openssh-server stand-in
of scripts/trials/trial_ssh_remote.py on 127.0.0.1 (with python3 and bubblewrap added), a key made for the trial and
kept as CarlEgid's own (data/secrets/remote_ssh_127.0.0.1, mode 600; never the owner's ssh-agent). It replaces "the
second PC": the engine's code runs here, its remote side runs in the container. Through the in-process app's routes
(TestClient: no engine is started) and the terminal client's own code (carlegid_cli/remote_folder.py, what
`carlegid chat --remote` and `carlegid acp --remote` call):

  - a host not in remote_workspace.hosts is refused;
  - the first binding stops at the host key with its fingerprint (the same as the server's own key, read by the
    trial); --yes alone never accepts it; accepted with that fingerprint, the chat is bound to the resolved folder;
  - the remote sandbox is detected (the probe's programs, the choice: bubblewrap when it isolates there, else "none",
    said as not isolated); the turn's workspace runs a command, writes, reads and lists remote files;
  - back to this computer (/remote off).
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

CLI = Path(__file__).resolve().parents[3] / "integrations" / "cli"
if str(CLI) not in sys.path:
    sys.path.insert(0, str(CLI))

from carlegid_cli import remote_folder  # noqa: E402
from carlegid_cli.client import EngineError  # noqa: E402


class RouteClient:
    """The terminal client's engine calls (get / post / request), answered by the in-process app."""

    def __init__(self, client: TestClient):
        self.client = client

    def request(self, method: str, path: str, body=None):
        answer = self.client.request(method, path, json=body)
        if answer.status_code >= 400:
            raise EngineError(answer.status_code, answer.text[:300])
        return answer.json() if answer.content else None

    def get(self, path: str):
        return self.request("GET", path)

    def post(self, path: str, body=None):
        return self.request("POST", path, body)


@pytest.fixture()
def app(standin, isolated_settings, monkeypatch):
    from engine.main import create_app

    monkeypatch.delenv("SSH_AUTH_SOCK", raising=False)          # never the owner's agent: the trial's key only
    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        services = client.app.state.services
        secrets = Path(services.settings.paths.data_dir) / "secrets"
        secrets.mkdir(parents=True, exist_ok=True)
        key = secrets / f"remote_ssh_{standin['host']}"
        shutil.copyfile(standin["key_file"], key)
        os.chmod(key, 0o600)
        services.settings.remote_workspace.hosts = [f"{standin['user']}@{standin['host']}:{standin['port']}"]
        yield client


def test_remote_folder_over_ssh(standin, app):
    from engine.coding.remote import binding

    services = app.app.state.services
    engine = RouteClient(app)
    conversation = services.conversations.create_conversation()
    target = f"ssh://{standin['user']}@{standin['host']}:{standin['port']}{standin['folder']}"
    stranger = f"ssh://{standin['user']}@localhost:{standin['port']}{standin['folder']}"
    with pytest.raises(EngineError) as refused:
        remote_folder.bind(engine, conversation["id"], stranger)
    assert refused.value.status == 403                                          # not in the allow-list
    with pytest.raises(remote_folder.HostKeyUnknown) as unknown:
        remote_folder.bind(engine, conversation["id"], target)
    assert unknown.value.fingerprint == standin["fingerprint"]                  # the server's own key
    state = remote_folder.bind(engine, conversation["id"], target, accept=unknown.value.fingerprint)
    assert state["url"].endswith(standin["folder"]) and state["host"].endswith(standin["host"])
    line = remote_folder.describe(state)
    isolation = state["isolation"] or {}
    assert isolation.get("kind") in ("bubblewrap", "none"), isolation
    assert "bwrap" in (isolation.get("found") or []), isolation               # the probe saw what the host has
    if isolation["kind"] == "none":
        assert "without isolation" in line                                     # said, never hidden

    async def work():
        workspace = binding.workspace_for(services, services.conversations.get_conversation(conversation["id"]))
        assert workspace is not None
        result, _ = await workspace.run("python3 -c 'print(6 * 7)'", workspace.root, 60)
        note = workspace.path("notes/hello.txt")                    # what the file tools pass: a checked remote path
        await workspace.write(note, b"written over ssh\n")
        data, size = await workspace.read(note, 1000)
        names = [entry.name for entry in await workspace.listing(workspace.path("notes"))]
        return result, data, size, names

    result, data, size, names = asyncio.run(work())
    assert result.exit_status == 0 and result.text().strip() == "42"
    assert data == b"written over ssh\n" and size == len(data) and "hello.txt" in names
    hosts = engine.get("/api/remote/hosts")["hosts"]
    row = next(row for row in hosts if row.get("allowed"))
    assert (row.get("isolation") or {}).get("kind") == isolation["kind"]
    report = standin.get("report")
    if report:
        Path(report).write_text(json.dumps({"isolation": isolation, "describe": line}), encoding="utf-8")
    assert remote_folder.unbind(engine, conversation["id"])["url"] == ""       # /remote off
