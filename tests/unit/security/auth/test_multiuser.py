"""
Multi-user tests: network gate, roles, limits of the users connected from the
network (routes, tools, paths, web addresses) and GPU coordination.

Requests "from the network" are simulated with the client address of TestClient.
"""

import asyncio

import pytest
from fastapi.testclient import TestClient

LOCAL = ("127.0.0.1", 50000)
LAN = ("192.168.1.50", 50001)
INTERNET = ("8.8.8.8", 50002)


@pytest.fixture()
def app(isolated_settings):
    from engine.main import create_app

    application = create_app()
    with TestClient(application, client=LOCAL):        # starts and then closes the engine (lifespan)
        yield application


def client_from(app, address):
    return TestClient(app, client=address)


def register(client, username, password="segreta123-test-passphrase"):
    response = client.post("/api/auth/register", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    body = response.json()
    return body["user"], {"Authorization": f"Bearer {body['token']}"}


def test_network_gate(app):
    lan = client_from(app, LAN)
    assert client_from(app, INTERNET).get("/api/health").status_code == 403
    assert lan.get("/api/health").status_code == 200
    assert lan.get("/api/conversations").status_code == 401            # no guest from the network
    config = lan.get("/api/config").json()
    assert config["access"] == {"owner": False, "local": False, "login_required": True, "registration": True,
                                "ai_disclosure": True, "invite_required": False,
                                "oidc": {"enabled": False, "label": "SSO"}}
    assert config["network"] is None
    assert client_from(app, LOCAL).get("/api/config").json()["access"]["owner"] is True


def test_roles_and_owner_only_routes(app):
    local, lan = client_from(app, LOCAL), client_from(app, LAN)
    owner, owner_headers = register(local, "padrone")
    member, member_headers = register(lan, "ospite_rete")
    assert owner["role"] == "admin" and member["role"] == "user"
    assert register(local, "secondo")[0]["role"] == "user"            # only the first local account is admin

    for method, path in [("get", "/api/backups"), ("get", "/api/auth/users"), ("get", "/api/mcp/servers"),
                         ("post", "/api/models/refresh")]:
        assert getattr(lan, method)(path, headers=member_headers).status_code == 403, path
    folder = str(app.state.services.settings.paths.data_dir)
    assert lan.post("/api/knowledge/sources", json={"path": folder}, headers=member_headers).status_code == 403
    assert lan.get("/api/conversations", headers=member_headers).status_code == 200
    # An administrator is the owner from the network too
    assert lan.get("/api/auth/users", headers=owner_headers).status_code == 200


def test_owner_manages_users(app):
    local, lan = client_from(app, LOCAL), client_from(app, LAN)
    created = local.post("/api/auth/users", json={"username": "anna", "password": "primapass-test-passphrase"}).json()
    login = lan.post("/api/auth/login", json={"username": "anna", "password": "primapass-test-passphrase"}).json()
    headers = {"Authorization": f"Bearer {login['token']}"}
    chat = lan.post("/api/conversations", json={}, headers=headers).json()

    assert local.patch(f"/api/auth/users/{created['id']}", json={"new_password": "secondapass-test-passphrase"}).status_code == 200
    assert lan.get("/api/conversations", headers=headers).status_code == 401        # session closed
    assert local.delete(f"/api/auth/users/{created['id']}").json()["deleted"] is True
    assert app.state.services.conversations.get_conversation(chat["id"]) is None
    assert [u["username"] for u in local.get("/api/auth/users").json()] == []


def test_remote_registration_can_be_disabled(app):
    app.state.services.settings.server.remote_registration = False
    try:
        lan = client_from(app, LAN)
        assert lan.post("/api/auth/register", json={"username": "pippo", "password": "segreta123-test-passphrase"}).status_code == 403
        assert lan.get("/api/config").json()["access"]["registration"] is False
    finally:
        app.state.services.settings.server.remote_registration = True


def test_failed_logins_are_throttled(app):
    lan = client_from(app, LAN)
    register(client_from(app, LOCAL), "mario")
    codes = [lan.post("/api/auth/login", json={"username": "mario", "password": "sbagliata"}).status_code for _ in range(9)]
    assert codes[:8] == [401] * 8 and codes[8] == 429


def test_network_chat_is_always_restricted(app):
    lan = client_from(app, LAN)
    _, headers = register(lan, "luca")
    runner = app.state.chat_runner
    captured = []

    async def fake_stream(request):
        captured.append(request)
        yield 'data: {"type": "done"}\n\n'

    runner.stream_turn = fake_stream
    lan.post("/api/chat", json={"message": "ciao", "computer_access": True, "full_access": True}, headers=headers)
    request = captured[0]
    assert request.restricted is True and request.computer_access is False and request.full_access is False


# --------------------------------------------------------------------------- #
# Tools for network users
# --------------------------------------------------------------------------- #

def restricted_context(services, user_id):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        pass

    conversation = services.conversations.create_conversation(user_id=user_id)
    return ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit,
                       computer_access=False, user_id=user_id, restricted=True)


def test_access_guard_paths_and_urls(services):
    from engine.tools.framework.access_guard import check_restricted_call
    from engine.tools.framework.registry import ToolRegistry

    tool = ToolRegistry().get
    context = restricted_context(services, "utente_a")
    other = restricted_context(services, "utente_b")
    check = lambda name, args: asyncio.run(check_restricted_call(tool(name), args, context))   # noqa: E731

    own_file = context.workspace / "outputs" / "nota.txt"
    arguments = {"path": "outputs/nota.txt"}
    assert check("read_file", arguments) is None and arguments["path"] == str(own_file)   # relative -> absolute
    assert check("read_file", {"path": "/etc/passwd"})
    assert check("read_file", {"path": "../../../config/settings.yaml"})
    assert check("read_file", {"path": str(other.workspace / "outputs" / "x.txt")})          # someone else's chat
    assert check("run_shell", {"command": "ls"})                                            # access to the computer
    assert check("fetch_webpage", {"url": "http://127.0.0.1:8780/api/conversations"})
    assert check("fetch_webpage", {"url": "http://192.168.1.1/"})
    assert check("fetch_webpage", {"url": "file:///etc/passwd"})
    assert check("create_document", {"filename": "../../evil.docx"})
    assert check("create_document", {"filename": "relazione.docx"}) is None


def test_gpu_coordinator_gives_generations_exclusive_use():
    from engine.llm.residency.gpu_coordinator import GpuCoordinator

    async def scenario():
        gpu = GpuCoordinator()
        events = []

        async def chat(name, delay):
            async with gpu.shared():
                events.append(f"{name}+")
                await asyncio.sleep(delay)
                events.append(f"{name}-")

        async def generation():
            async with gpu.exclusive():
                events.append("gen+")
                await asyncio.sleep(0.05)
                events.append("gen-")

        first = asyncio.create_task(chat("a", 0.05))
        await asyncio.sleep(0.01)
        gen = asyncio.create_task(generation())
        await asyncio.sleep(0.01)
        late = asyncio.create_task(chat("b", 0))           # arrives while the generation is queued: it waits
        await asyncio.gather(first, gen, late)
        return events

    assert asyncio.run(scenario()) == ["a+", "a-", "gen+", "gen-", "b+", "b-"]


def test_code_folders_and_editor_are_owner_only(app, tmp_path):
    local, lan = client_from(app, LOCAL), client_from(app, LAN)
    _, headers = register(lan, "remoto")
    remote_chat = lan.post("/api/conversations", json={}, headers=headers).json()
    assert lan.patch(f"/api/conversations/{remote_chat['id']}", json={"code_folder": str(tmp_path)},
                     headers=headers).status_code == 403
    assert lan.post("/api/projects", json={"name": "x", "code_folder": str(tmp_path)}, headers=headers).status_code == 403
    assert lan.post("/api/editor/context", json={"file": "/etc/passwd"}, headers=headers).status_code == 403

    chat = local.post("/api/conversations", json={}).json()
    opened = local.patch(f"/api/conversations/{chat['id']}", json={"code_folder": str(tmp_path)}).json()
    assert opened["code_folder"] == str(tmp_path)
    assert local.patch(f"/api/conversations/{chat['id']}", json={"code_folder": "/etc"}).status_code == 400
    assert local.get(f"/api/conversations/{chat['id']}/checkpoints").json() == []
    assert local.post("/api/editor/context", json={"file": "/p/a.py"}).json()["ok"] is True


def test_two_step_sign_in_and_sessions(app):
    import time

    from engine.security.auth import totp

    local = client_from(app, LOCAL)
    _, headers = register(local, "giulia", "password1-test-passphrase")
    setup = local.post("/api/auth/totp/setup", headers=headers).json()
    assert setup["uri"].startswith("otpauth://totp/CarlEgid") and "<svg" in setup["qr_svg"]
    assert local.post("/api/auth/totp/enable", json={"code": "000000"}, headers=headers).status_code == 400
    code = totp.code_at(setup["secret"], int(time.time() // 30))
    assert local.post("/api/auth/totp/enable", json={"code": code}, headers=headers).json()["user"]["totp_enabled"] is True

    assert local.post("/api/auth/login", json={"username": "giulia", "password": "password1-test-passphrase"}).json() == {"totp_required": True}
    assert local.post("/api/auth/login", json={"username": "giulia", "password": "password1-test-passphrase", "code": "123456"}).status_code == 401
    login = local.post("/api/auth/login", json={"username": "giulia", "password": "password1-test-passphrase", "code": code}).json()
    second = {"Authorization": f"Bearer {login['token']}"}

    sessions = local.get("/api/auth/sessions", headers=second).json()
    assert len(sessions) == 2 and sum(s["current"] for s in sessions) == 1
    assert local.post("/api/auth/sessions/revoke-others", headers=second).json() == {"revoked": 1}
    assert local.get("/api/auth/me", headers=headers).json()["user"] is None            # the first device was signed out
    assert local.post("/api/auth/totp/disable", json={"password": "password1-test-passphrase"}, headers=second).json()["user"]["totp_enabled"] is False


def test_totp_codes_follow_the_rfc():
    from engine.security.auth import totp

    # RFC 6238 test vector (SHA-1, secret "12345678901234567890"), truncated to 6 digits
    secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
    assert totp.code_at(secret, 59 // 30) == "287082"
    assert totp.verify(secret, "287 082", now=59) and not totp.verify(secret, "287082", now=59 + 120)


def test_shared_link_gives_read_only_access(app):
    local, lan = client_from(app, LOCAL), client_from(app, LAN)
    chat = local.post("/api/conversations", json={}).json()
    store = app.state.services.conversations
    store.add_message(chat["id"], "user", "What is the capital of Italy?")
    store.add_message(chat["id"], "assistant", "Rome.", thinking="secret reasoning")
    store.add_message(chat["id"], "tool", "internal output", tool_call_id="x", tool_name="web_search")

    token = local.post(f"/api/conversations/{chat['id']}/share").json()["token"]
    assert local.post(f"/api/conversations/{chat['id']}/share").json()["token"] == token       # one link per chat
    shared = lan.get(f"/api/shared/{token}")                                                   # no sign-in needed
    assert shared.status_code == 200
    body = shared.json()
    assert [m["role"] for m in body["messages"]] == ["user", "assistant"] and "thinking" not in body["messages"][1]
    assert lan.get(f"/api/conversations/{chat['id']}").status_code == 401                      # the link opens nothing else
    assert lan.get("/api/shared/not-a-real-token-123456").status_code == 404
    local.delete(f"/api/conversations/{chat['id']}/share")
    assert lan.get(f"/api/shared/{token}").status_code == 404


def test_shared_project_members_read_but_do_not_own(app):
    local, lan = client_from(app, LOCAL), client_from(app, LAN)
    _, owner = register(local, "capo")
    member_user, member = register(lan, "collega")
    _, outsider = register(lan, "estraneo")
    project = local.post("/api/projects", json={"name": "Thesis", "instructions": "Academic style"}, headers=owner).json()
    chat = local.post("/api/conversations", json={"project_id": project["id"]}, headers=owner).json()
    app.state.services.conversations.add_message(chat["id"], "user", "First chapter outline")

    assert lan.get(f"/api/conversations/{chat['id']}", headers=member).status_code == 404         # not shared yet
    assert local.post(f"/api/projects/{project['id']}/members", json={"username": "nessuno"}, headers=owner).status_code == 404
    members = local.post(f"/api/projects/{project['id']}/members", json={"username": "collega"}, headers=owner).json()
    assert [m["username"] for m in members] == ["collega"]

    listed = lan.get("/api/projects", headers=member).json()
    assert listed[0]["id"] == project["id"] and listed[0]["shared"] is True and listed[0]["owner_name"] == "capo"
    opened = lan.get(f"/api/conversations/{chat['id']}", headers=member).json()
    assert opened["read_only"] is True and opened["messages"][0]["content"] == "First chapter outline"
    chats = lan.get("/api/conversations", params={"project_id": project["id"]}, headers=member).json()
    assert chats[0]["read_only"] is True and chats[0]["owner_name"] == "capo"
    assert lan.delete(f"/api/conversations/{chat['id']}", headers=member).status_code == 404        # reading is not owning
    assert lan.post("/api/conversations", json={"project_id": project["id"]}, headers=member).status_code == 200
    assert lan.get(f"/api/conversations/{chat['id']}", headers=outsider).status_code == 404
    assert lan.delete(f"/api/projects/{project['id']}", headers=member).status_code == 404
    left = lan.delete(f"/api/projects/{project['id']}/members/{member_user['id']}", headers=member)   # a member may leave
    assert left.status_code == 200 and lan.get("/api/projects", headers=member).json() == []


def test_usage_statistics_summary(app):
    services = app.state.services
    local = client_from(app, LOCAL)
    services.usage.record_turn("c1", None, "qwen3.5:4b", "2099-01-01T10:00:00+00:00", 12.5, 3, 2, 1, 900, 120, False, "normal")
    services.usage.record_turn("c2", None, "qwen3-coder:30b", "2099-01-01T11:00:00+00:00", 200, 9, 6, 0, 30000, 800, True, "deep")
    stats = local.get("/api/stats", params={"days": 30}).json()
    assert stats["totals"]["turns"] == 2 and stats["totals"]["coding_turns"] == 1 and stats["totals"]["tool_errors"] == 1
    assert {m["model"] for m in stats["per_model"]} == {"qwen3.5:4b", "qwen3-coder:30b"} and stats["per_day"][0]["turns"] == 2
