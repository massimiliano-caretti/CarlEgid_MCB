"""
The shared terminal panel's routes (engine/api/routes/chat/terminal.py, engine/agents/runs/user_terminal.py, T44):
owner only (a network user gets 403 on every route), the person's command runs as a shell_session call through the
loop's permission path (a refusal runs nothing and tells the agent nothing), its result and the note for the agent,
Stop, and the panel's stream: the state with the local addresses a server printed, the output, bounded.
"""

from __future__ import annotations

import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from engine.agents.runs import user_terminal
from engine.coding.workspace.terminal_feed import BACKLOG_BYTES, CHUNK_BYTES


@pytest.fixture()
def clients(isolated_settings):
    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        local.post("/api/auth/register", json={"username": "owner", "password": "secret1234-test-passphrase"})
        token = local.post("/api/auth/register", json={"username": "mario", "password": "secret1234-test-passphrase"}).json()["token"]
        yield local, TestClient(app, client=("192.168.1.50", 50000)), {"Authorization": f"Bearer {token}"}, \
            app.state.services


def sse(response) -> list[dict]:
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]


def test_a_network_user_never_reaches_a_terminal(clients):
    local, network, mario, services = clients
    chat = services.conversations.create_conversation(title="Mine")
    base = f"/api/chat/{chat['id']}/terminal"
    for method, path, body in (("get", base, None), ("get", f"{base}/stream", None),
                               ("post", f"{base}/run", {"command": "id"}), ("post", f"{base}/stop", {"name": "x"})):
        answer = getattr(network, method)(path, headers=mario, **({"json": body} if body else {}))
        assert answer.status_code == 403, (path, answer.text)
    assert services.shells.current(chat["id"]) is None and services.shells.take_user_runs(chat["id"]) == []


def test_the_person_s_command_runs_through_the_permission_path_and_reaches_the_agent(clients, tmp_path):
    local, _, _, services = clients
    chat = services.conversations.create_conversation(title="Build")
    services.conversations.update_conversation(chat["id"], code_folder=str(tmp_path))
    asked = []
    real_request = services.permissions.request

    async def refuse(conversation_id, tool_name, arguments, summary, emit, **options):
        asked.append((tool_name, dict(arguments), options.get("hook_allow")))
        return False

    services.permissions.request = refuse
    refused = sse(local.post(f"/api/chat/{chat['id']}/terminal/run", json={"command": "echo should-not-run"}))
    assert asked == [("shell_session", {"action": "run", "command": "echo should-not-run"}, True)]
    result = refused[-2]
    assert refused[-1]["type"] == "done" and result["type"] == "terminal_result"
    assert result["ran"] is False and result["ok"] is False and "DENIED" in result["output"]
    assert services.shells.take_user_runs(chat["id"]) == [] and services.shells.current(chat["id"]) is None

    services.permissions.request = real_request
    services.permissions.set_full_access(chat["id"], True)
    events = sse(local.post(f"/api/chat/{chat['id']}/terminal/run", json={"command": "echo built-ok; ls"}))
    result = events[-2]
    assert result["type"] == "terminal_result" and result["ran"] is True and result["exit_code"] == 0
    assert "built-ok" in result["output"] and result["cwd"] == str(tmp_path)
    runs = services.shells.take_user_runs(chat["id"])
    assert [(run.command, run.exit_code) for run in runs] == [("echo built-ok; ls", 0)]
    shown = bytes(services.shells.transcript(chat["id"]).data).decode()
    assert "[you]" in shown and "$ echo built-ok; ls" in shown and "built-ok" in shown
    state = local.get(f"/api/chat/{chat['id']}/terminal").json()
    assert state["shell"] == {"open": True, "cwd": str(tmp_path), "source": "shell"} and state["processes"] == []
    local.portal.call(services.shells.close_conversation, chat["id"])   # in the loop the shell was started in


def test_the_panel_streams_the_state_and_the_output_bounded_and_stops_a_process(clients, tmp_path):
    local, _, _, services = clients
    chat = services.conversations.create_conversation(title="Dev")
    cid = chat["id"]
    script = tmp_path / "server.sh"
    script.write_text(f"head -c {BACKLOG_BYTES + 9000} /dev/zero | tr '\\0' y; echo; "
                      "echo '  Local: http://localhost:5173/'; echo '  Network: http://192.168.1.20:5173/'; sleep 30\n")

    async def scenario():
        process = await services.shells.start_background(cid, "dev", f"sh {script}", tmp_path, tmp_path / "logs")
        for _ in range(400):                                     # the panel opens once the server printed its address
            if b"Local:" in process.log_path.read_bytes():
                break
            await asyncio.sleep(0.025)
        seen: list = []

        async def gone() -> bool:
            states = [e for e in seen if e.type == "terminal_state" and e.data["processes"]
                      and e.data["processes"][0]["urls"]]
            return bool(states) and "Local:" in "".join(e.data["data"] for e in seen if e.type == "terminal_output")

        async def collect():
            async for event in user_terminal.watch(services, cid, gone, tick_s=0.05):
                seen.append(event)

        await asyncio.wait_for(collect(), timeout=20)
        return seen

    seen = local.portal.call(scenario)                       # the loop of the app: Stop below waits in it
    outputs = [e.data for e in seen if e.type == "terminal_output"]
    assert outputs[0]["source"] == "bg:dev" and outputs[0]["missed"] > 0              # a long log: its newest bytes
    assert all(len(o["data"].encode()) <= CHUNK_BYTES for o in outputs)
    assert sum(len(o["data"].encode()) for o in outputs) <= BACKLOG_BYTES + 200
    process = [e.data for e in seen if e.type == "terminal_state"][-1]["processes"][0]
    assert process["name"] == "dev" and process["running"] is True and process["urls"] == ["http://localhost:5173/"]
    stopped = local.post(f"/api/chat/{cid}/terminal/stop", json={"name": "dev"}).json()
    assert stopped == {"stopped": True} and services.shells.background(cid) == {}
    assert local.post(f"/api/chat/{cid}/terminal/stop", json={"name": "dev"}).json() == {"stopped": False}


def test_typing_answers_only_the_plain_dialog():
    call = user_terminal.UserTerminalCall.__new__(user_terminal.UserTerminalCall)
    call._hook_permissions = {"t2": "ask"}
    assert call._hook_permission({"id": "t1"}) == "allow"
    assert call._hook_permission({"id": "t2"}) == "ask"                    # a project hook that asks still asks
