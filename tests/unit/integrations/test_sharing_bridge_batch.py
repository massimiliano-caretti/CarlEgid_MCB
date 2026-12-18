"""
Tests of the shared project assistant, the Telegram bridge and the nightly batch jobs.

  - project memory: isolation between projects and from the personal memory, who may write it
    (owner / editor / viewer / outsider), stable prompt section, routes;
  - Telegram: pairing with a one-time code, foreign accounts ignored, computer access refused,
    permission requests refused, MarkdownV2 escaping and splitting, plain-text fallback, rate limit,
    voice notes and photos, token storage - all against a fake Telegram API (httpx.MockTransport);
  - batch jobs: file selection, idle window, idle machine, outputs and approvals, resume after a crash.
"""

from __future__ import annotations

import asyncio

from engine.integrations.channels.common import OWNER_SENSE_TOOLS
import json
import os
import stat
from datetime import datetime
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

LOCAL = ("127.0.0.1", 50000)
LAN = ("192.168.1.50", 50001)


async def _no_emit(event):
    pass


def _context(services, conversation_id, user_id):
    from engine.tools.framework.base import ToolContext
    return ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=_no_emit, user_id=user_id)


# ---------------------------------------------------------------------------
# Shared project assistant
# ---------------------------------------------------------------------------

def _two_users(services):
    owner = services.users.register("owner1", "password123-test-passphrase")
    member = services.users.register("member1", "password123-test-passphrase")
    return owner["id"], member["id"]


def test_project_memory_is_isolated_between_projects_and_from_personal_memory(services):
    from engine.agents.chat.runner import ChatRunner
    from engine.agents.specialists.project_assistant import project_memory_store

    owner, _ = _two_users(services)
    store = project_memory_store(services)
    first = services.projects.create(owner, "Thesis")
    second = services.projects.create(owner, "Garden")
    store.set_enabled(first["id"], True)
    store.set_enabled(second["id"], True)
    store.save(first["id"], "Chapters are written in British English.", "Spelling convention", "convention", author_id=owner)

    assert "British English" in store.index_text(first["id"])
    assert store.index_text(second["id"]) == ""
    # personal memory untouched in both directions
    assert services.long_term_memory.index_text(owner) == ""
    assert services.database.query("SELECT COUNT(*) AS n FROM memories")[0]["n"] == 0

    runner = ChatRunner(services)
    in_first = services.conversations.create_conversation(user_id=owner, project_id=first["id"])
    in_second = services.conversations.create_conversation(user_id=owner, project_id=second["id"])
    outside = services.conversations.create_conversation(user_id=owner)
    section = runner._project_section(in_first)
    assert "Shared project memory" in section and "British English" in section
    assert "British English" not in runner._project_section(in_second)
    assert runner._project_section(outside) == ""
    # stable prefix: identical between turns, it changes only when the project memory changes
    assert runner._project_section(in_first) == section
    store.save(first["id"], "We use PostgreSQL.", "Database choice", "decision", author_id=owner)
    assert runner._project_section(in_first) != section
    # shared assistant off: nothing is injected (the project instructions stay)
    store.set_enabled(first["id"], False)
    assert "Shared project memory" not in runner._project_section(in_first)


def test_remember_for_project_only_for_owner_and_editors(services):
    from engine.agents.specialists.project_assistant import RememberForProjectTool, project_memory_store, with_project_tools

    owner, member = _two_users(services)
    outsider = services.users.register("outsider1", "password123-test-passphrase")["id"]
    store = project_memory_store(services)
    project = services.projects.create(owner, "Thesis")
    services.projects.add_member(project["id"], member)
    owner_chat = services.conversations.create_conversation(user_id=owner, project_id=project["id"])
    member_chat = services.conversations.create_conversation(user_id=member, project_id=project["id"])
    outsider_chat = services.conversations.create_conversation(user_id=outsider, project_id=project["id"])
    personal_chat = services.conversations.create_conversation(user_id=owner)
    tool = RememberForProjectTool()
    arguments = {"kind": "decision", "description": "Database", "content": "We use PostgreSQL"}

    run = lambda chat, user: asyncio.run(tool.run(dict(arguments), _context(services, chat["id"], user)))
    assert not run(owner_chat, owner).ok                                  # shared assistant still off
    assert with_project_tools(services, owner_chat, owner, []) == []
    store.set_enabled(project["id"], True)
    assert run(owner_chat, owner).ok
    assert run(member_chat, member).ok                                    # members are editors by default
    assert not run(outsider_chat, outsider).ok                            # not a member
    assert not run(personal_chat, owner).ok                               # not a project chat
    store.set_member_role(project["id"], member, "viewer")
    assert not run(member_chat, member).ok
    assert [t.name for t in with_project_tools(services, owner_chat, owner, [])] == ["remember_for_project"]
    assert with_project_tools(services, member_chat, member, []) == []    # viewers do not get the tool
    services.projects.remove_member(project["id"], member)
    assert store.member_role(project, member) is None
    assert len(store.list(project["id"])) == 1                            # same name -> updated, not duplicated


def test_project_memory_routes(isolated_settings):
    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=LOCAL) as local:
        lan = TestClient(app, client=LAN)

        def register(client, name):
            body = client.post("/api/auth/register", json={"username": name, "password": "segreta123-test-passphrase"}).json()
            return body["user"], {"Authorization": f"Bearer {body['token']}"}

        _, owner = register(local, "boss")
        member_user, member = register(lan, "colleague")
        _, outsider = register(lan, "stranger")
        project = local.post("/api/projects", json={"name": "Thesis"}, headers=owner).json()
        base = f"/api/projects/{project['id']}/shared-memory"
        local.post(f"/api/projects/{project['id']}/members", json={"username": "colleague"}, headers=owner)

        assert lan.get(base, headers=outsider).status_code == 404
        assert lan.put(f"{base}/settings", json={"enabled": True}, headers=member).status_code == 403
        assert local.post(base, json={"content": "x"}, headers=owner).status_code == 409          # still off
        assert local.put(f"{base}/settings", json={"enabled": True}, headers=owner).json()["enabled"] is True
        entry = lan.post(base, json={"content": "Use APA citations", "kind": "convention"}, headers=member).json()
        seen = lan.get(base, headers=member).json()
        assert seen["can_edit"] is True and seen["entries"][0]["content"] == "Use APA citations"
        roles = local.put(f"/api/projects/{project['id']}/members/{member_user['id']}/role", json={"role": "viewer"}, headers=owner)
        assert roles.json() == {member_user["id"]: "viewer"}
        assert lan.delete(f"{base}/{entry['id']}", headers=member).status_code == 403
        assert lan.get(base, headers=member).json()["can_edit"] is False
        assert local.patch(f"{base}/{entry['id']}", json={"content": "Use Harvard citations"}, headers=owner).status_code == 200
        assert local.delete(f"{base}/{entry['id']}", headers=owner).json() == {"deleted": True}


# ---------------------------------------------------------------------------
# Telegram bridge
# ---------------------------------------------------------------------------

TOKEN = "123456789:AAEfakeTokenForTestsOnly_abcdefghijk"
OWNER_TG, OWNER_CHAT, STRANGER_TG = 1001, 1001, 666


class FakeTelegram:
    """Minimal Bot API: records what CarlEgid sends; can reject MarkdownV2."""

    def __init__(self, reject_markdown: bool = False):
        self.sent: list[dict] = []
        self.reject_markdown = reject_markdown
        self.files = {"voice-1": b"OggS-voice", "photo-big": b"\xff\xd8jpeg"}

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if "/file/bot" in path:
            return httpx.Response(200, content=self.files[path.rsplit("/", 1)[-1]])
        method = path.rsplit("/", 1)[-1]
        body = json.loads(request.content or b"{}")
        if method == "getMe":
            return httpx.Response(200, json={"ok": True, "result": {"id": 42, "username": "carlegid_test_bot"}})
        if method == "getFile":
            return httpx.Response(200, json={"ok": True, "result": {"file_path": f"files/{body['file_id']}", "file_size": 10}})
        if method == "sendChatAction":
            return httpx.Response(200, json={"ok": True, "result": True})
        if method == "sendMessage":
            if self.reject_markdown and body.get("parse_mode"):
                return httpx.Response(400, json={"ok": False, "description": "Bad Request: can't parse entities"})
            assert len(body["text"]) <= 4096
            self.sent.append(body)
            return httpx.Response(200, json={"ok": True, "result": {"message_id": len(self.sent)}})
        return httpx.Response(404, json={"ok": False, "description": "Not Found"})


class FakeRunner:
    def __init__(self, events=None):
        self.requests = []
        self.events = events or [{"type": "message_start"}, {"type": "token", "text": "**Done**: 3.5 + 1 = 4.5!"}]

    def validate(self, request):
        pass

    async def stream_turn(self, request):
        self.requests.append(request)
        for event in self.events:
            yield f"data: {json.dumps(event)}\n\n"
        yield 'data: {"type": "done"}\n\n'


def _bridge(services, fake: FakeTelegram, runner=None):
    from engine.integrations.telegram_bridge import TelegramApi, TelegramBridge

    def factory(token):
        return TelegramApi(token, api_base="https://fake.telegram", transport=httpx.MockTransport(fake.handler))

    bridge = TelegramBridge(services, runner or FakeRunner(), api_factory=factory)
    bridge.config = {**bridge.config, "max_messages_per_minute": 100}
    return bridge


def _update(update_id, sender, text=None, **extra):
    message = {"message_id": update_id, "from": {"id": sender, "is_bot": False, "first_name": "Max", "language_code": "en-GB"},
               "chat": {"id": sender, "type": "private"}, **extra}
    if text is not None:
        message["text"] = text
    return {"update_id": update_id, "message": message}


async def _paired(services, fake, runner=None):
    bridge = _bridge(services, fake, runner)
    bridge.tokens.save(TOKEN)

    async def no_polling():
        bridge._api = bridge._api_factory(TOKEN)
    bridge.start = no_polling
    code = await bridge.begin_pairing(None)
    return bridge, code


def test_telegram_pairing_accepts_only_the_paired_account(services):
    fake, runner = FakeTelegram(), FakeRunner()

    async def scenario():
        bridge, code = await _paired(services, fake, runner)
        assert bridge.status()["pairing_pending"] and not bridge.status()["paired"]
        await bridge.process_update(_update(1, STRANGER_TG, "/start WRONG-CODE"))
        assert fake.sent == [] and not bridge.load_state().paired              # wrong code: no answer at all
        await bridge.process_update(_update(2, OWNER_TG, f"/start {code.lower()}"))
        state = bridge.load_state()
        assert state.paired and state.telegram_user_id == OWNER_TG and state.offset == 3
        assert fake.sent[-1]["chat_id"] == OWNER_CHAT and "Paired" in fake.sent[-1]["text"]
        sent_before = len(fake.sent)
        await bridge.process_update(_update(3, STRANGER_TG, "hello, I am the owner"))
        await bridge.process_update(_update(4, STRANGER_TG, f"/start {code}"))
        group = _update(5, OWNER_TG, "hi")
        group["message"]["chat"] = {"id": -100, "type": "group"}
        await bridge.process_update(group)
        assert len(fake.sent) == sent_before and runner.requests == []         # foreign users and groups ignored
        await bridge.process_update(_update(6, OWNER_TG, "What's up?"))
        return bridge

    bridge = asyncio.run(scenario())
    request = runner.requests[0]
    assert request.computer_access is False and request.restricted is True and request.user_id is None
    assert request.language == "en"
    assert request.message.endswith("What's up?")
    answer = fake.sent[-1]
    assert answer["parse_mode"] == "MarkdownV2" and answer["text"] == "*Done*: 3\\.5 \\+ 1 \\= 4\\.5\\!"
    # the conversation belongs to the owner and is reused
    conversation = services.conversations.get_conversation(bridge.load_state().conversation_id)
    assert conversation["user_id"] is None and conversation["title"] == "Telegram"


def test_telegram_turns_have_no_computer_access_and_refuse_permissions(services, monkeypatch):
    from engine.integrations.telegram_bridge import ScheduleReminderTool, telegram_tools
    from engine.security.permissions.permission_manager import DENY
    from engine.tools.framework.registry import COMPUTER_ACCESS_GROUPS

    tools = telegram_tools(services)
    names = {t.name for t in tools}
    assert {"web_search", "fetch_webpage", "remember", "recall", "calendar_list_events", "schedule_reminder"} <= names
    assert not names & {"run_shell", "run_python", "read_file", "write_file", "list_directory", "take_screenshot",
                        "mouse_click", "send_email", "find_tools", "schedule_task", "calendar_add_event", "download_file"}
    assert all(t.group not in COMPUTER_ACCESS_GROUPS and t.group != "files" for t in tools)

    # the reminder tool never creates agent tasks or event triggers
    conversation = services.conversations.create_conversation()
    context = _context(services, conversation["id"], None)

    class FakeTasks:
        created = []

        def create(self, *args, **kwargs):          # the real store also takes conversation_id (PD32)
            self.created.append(args)
            return {"title": args[1], "kind": args[2], "description": "once", "next_run_at": "x", "id": "1"}

    monkeypatch.setattr(services, "scheduler", type("S", (), {"tasks": FakeTasks()})(), raising=False)
    tool = ScheduleReminderTool()
    refused = asyncio.run(tool.run({"title": "t", "prompt": "p", "schedule_type": "event",
                                    "schedule": {"event": "folder", "path": "~"}}, context))
    assert not refused.ok and FakeTasks.created == []
    assert asyncio.run(tool.run({"title": "t", "prompt": "p", "schedule_type": "once", "schedule": {"at": "2099-01-01T09:00"},
                                 "kind": "agent_task"}, context)).ok
    assert FakeTasks.created[0][2] == "reminder"

    # a permission request during the turn is denied at once and the user is told to approve in CarlEgid
    resolved = []
    monkeypatch.setattr(services.permissions, "resolve", lambda request_id, decision: resolved.append((request_id, decision)) or True)
    fake = FakeTelegram()
    runner = FakeRunner([{"type": "permission_request", "request_id": "r1", "tool": "calendar_delete_event"},
                         {"type": "message_start"}, {"type": "token", "text": "I could not delete it."}])

    async def scenario():
        bridge, code = await _paired(services, fake, runner)
        await bridge.process_update(_update(1, OWNER_TG, code))
        await bridge.process_update(_update(2, OWNER_TG, "delete my dentist appointment"))

    asyncio.run(scenario())
    assert resolved == [("r1", DENY)]
    assert "open CarlEgid to approve" in fake.sent[-1]["text"]
    # the owner's channel: the camera and the microphone of the home computer too (owner request 2026-11-02)
    assert {t.name for t in runner.requests[0].fixed_tools} == names | set(OWNER_SENSE_TOOLS)


def test_telegram_markdown_escaping_and_splitting():
    from engine.integrations.telegram_bridge import (
        MESSAGE_LIMIT, escape_markdown_v2, markdown_to_telegram, split_markdown, telegram_messages,
    )

    assert escape_markdown_v2("a_b*c[d](e)~`>#+-=|{}.!\\") == "a\\_b\\*c\\[d\\]\\(e\\)\\~\\`\\>\\#\\+\\-\\=\\|\\{\\}\\.\\!\\\\"
    converted = markdown_to_telegram("# Title!\n- item_1\n`x_y`\n[link](https://e.com/a)\n**open bold")
    assert converted.split("\n") == ["*Title\\!*", "• item\\_1", "`x_y`", "[link](https://e.com/a)", "\\*\\*open bold"]
    code = markdown_to_telegram("```python\nprint('a`b\\\\c')\n```")
    assert code == "```python\nprint('a\\`b\\\\\\\\c')\n```"

    long = "\n".join(f"Line {i}: some text with dots... and (brackets)" for i in range(400))
    chunks = split_markdown(long)
    assert len(chunks) > 1 and "\n".join(chunks) == long
    fenced = "intro\n```\n" + "\n".join("x = 1" for _ in range(1500)) + "\n```\nend"
    for chunk in split_markdown(fenced):
        assert chunk.count("```") % 2 == 0                      # every chunk has balanced code fences
    messages = telegram_messages(long + "\n" + fenced)
    assert all(len(text) <= MESSAGE_LIMIT for text, _ in messages)
    assert all(mode == "MarkdownV2" for _, mode in messages)


def test_telegram_plain_fallback_rate_limit_and_commands(services):
    fake, runner = FakeTelegram(reject_markdown=True), FakeRunner()

    async def scenario():
        bridge, code = await _paired(services, fake, runner)
        await bridge.process_update(_update(1, OWNER_TG, code))
        await bridge.process_update(_update(2, OWNER_TG, "hello"))
        assert fake.sent[-1].get("parse_mode") is None and fake.sent[-1]["text"] == "*Done*: 3.5 + 1 = 4.5!"
        first_chat = bridge.load_state().conversation_id
        await bridge.process_update(_update(3, OWNER_TG, "/new"))
        assert bridge.load_state().conversation_id is None and "New chat" in fake.sent[-1]["text"]
        await bridge.process_update(_update(4, OWNER_TG, "/help"))
        assert "/new" in fake.sent[-1]["text"]
        await bridge.process_update(_update(5, OWNER_TG, "again"))
        assert bridge.load_state().conversation_id not in (None, first_chat)
        bridge.config = {**bridge.config, "max_messages_per_minute": 1}
        bridge._recent.clear()
        await bridge.process_update(_update(6, OWNER_TG, "one"))
        await bridge.process_update(_update(7, OWNER_TG, "two"))
        assert "Too many messages" in fake.sent[-1]["text"]
        return len(runner.requests)

    assert asyncio.run(scenario()) == 3


def test_telegram_voice_notes_and_photos(services, monkeypatch):
    fake, runner = FakeTelegram(), FakeRunner()
    monkeypatch.setattr(services.stt, "transcribe", lambda data, language=None: "remind me to call mum" if data == b"OggS-voice" else "")

    async def scenario():
        bridge, code = await _paired(services, fake, runner)
        await bridge.process_update(_update(1, OWNER_TG, code))
        await bridge.process_update(_update(2, OWNER_TG, voice={"file_id": "voice-1", "duration": 2}))
        await bridge.process_update(_update(3, OWNER_TG, caption="what plant is this?",
                                            photo=[{"file_id": "photo-small", "file_size": 1}, {"file_id": "photo-big", "file_size": 9}]))

    asyncio.run(scenario())
    voice, photo = runner.requests
    assert voice.message.endswith("remind me to call mum")
    assert photo.message.endswith("what plant is this?") and len(photo.attachment_ids) == 1
    stored = services.files.get(photo.attachment_ids[0])
    assert Path(stored["path"]).read_bytes() == b"\xff\xd8jpeg" and stored["conversation_id"] == photo.conversation_id


def test_telegram_token_is_stored_protected_and_never_in_settings(services, monkeypatch):
    from engine.core.settings import DEFAULT_CONFIG_PATH

    fake = FakeTelegram()
    bridge = _bridge(services, fake)
    with pytest.raises(ValueError):
        asyncio.run(bridge.set_token("not-a-token"))
    status = asyncio.run(bridge.set_token(TOKEN))
    assert status["token_source"] == "file" and status["bot_username"] == "carlegid_test_bot"
    mode = stat.S_IMODE(os.stat(bridge.tokens.path).st_mode)
    assert mode == 0o600 and stat.S_IMODE(os.stat(bridge.tokens.path.parent).st_mode) == 0o700
    assert TOKEN not in Path(os.environ["CARLEGID_CONFIG"]).read_text() and TOKEN not in DEFAULT_CONFIG_PATH.read_text()
    assert TOKEN not in json.dumps(bridge.status())
    monkeypatch.setenv(bridge.tokens.env_var, "999:" + "B" * 35)
    assert bridge.tokens.source() == "env" and bridge.tokens.token().startswith("999:")
    asyncio.run(bridge.forget_token())
    assert not bridge.tokens.path.exists() and not bridge.load_state().paired


def test_telegram_routes_are_owner_only(isolated_settings):
    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=LOCAL) as local:
        lan = TestClient(app, client=LAN)
        body = lan.post("/api/auth/register", json={"username": "netuser", "password": "segreta123-test-passphrase"}).json()
        headers = {"Authorization": f"Bearer {body['token']}"}
        assert lan.get("/api/integrations/telegram", headers=headers).status_code == 403
        status = local.get("/api/integrations/telegram").json()
        assert status["paired"] is False and status["running"] is False and status["token_source"] in (None, "env")
        if status["token_source"] is None:
            assert local.post("/api/integrations/telegram/pair").status_code == 400     # no token yet


# ---------------------------------------------------------------------------
# Nightly batch jobs
# ---------------------------------------------------------------------------

def test_batch_window_and_file_selection(tmp_path):
    from engine.assistant.scheduler.batch_jobs import in_window, parse_window, select_files

    at = lambda h, m=0: datetime(2026, 10, 5, h, m)
    assert in_window(at(1), "01:00-06:00") and in_window(at(5, 59), "01:00-06:00")
    assert not in_window(at(6), "01:00-06:00") and not in_window(at(0, 59), "01:00-06:00")
    assert in_window(at(23), "22:00-06:00") and in_window(at(3), "22:00-06:00") and not in_window(at(12), "22:00-06:00")
    with pytest.raises(ValueError):
        parse_window("tonight")

    (tmp_path / "sub").mkdir()
    for name in ("a.txt", "b.md", "c.pdf.exe", "image.png", ".hidden.txt", "sub/d.txt", ".env", "id_rsa"):
        (tmp_path / name).write_text("text")
    assert [p.name for p in select_files(tmp_path, "*.txt")] == ["a.txt"]
    assert [p.name for p in select_files(tmp_path, "*.txt; *.md", recursive=True)] == ["a.txt", "b.md", "d.txt"]
    assert [p.name for p in select_files(tmp_path, "*")] == ["a.txt", "b.md"]       # no hidden, sensitive or unreadable files


class FakeChat:
    def __init__(self, crash_on: str | None = None):
        self.calls: list[str] = []
        self.crash_on = crash_on

    async def __call__(self, model, messages, tools=None, think=None, options=None):
        name = messages[-1]["content"].split("File: ", 1)[1].split("\n", 1)[0]
        self.calls.append(name)
        if name == self.crash_on:
            self.crash_on = None
            raise asyncio.CancelledError()                     # the engine stops in the middle of this file
        return {"role": "assistant", "content": f"Summary of {name}"}


def _batch(services, monkeypatch, hour=2, idle=True):
    from types import SimpleNamespace

    from engine.llm.residency.residency import AuxChoice
    from engine.assistant.scheduler.batch_jobs import BatchJobRunner
    from engine.assistant.scheduler.task_store import TaskStore

    async def fits(model, fallback=None, main_model=None):
        return AuxChoice(model, {}, "fits")                    # never asks the live Ollama / nvidia-smi

    monkeypatch.setattr(services.residency, "is_idle", lambda: idle)
    monkeypatch.setattr(services.residency, "choose", fits)
    if services.scheduler is None:
        services.scheduler = SimpleNamespace(tasks=TaskStore(services.database), running={})
    return BatchJobRunner(services, clock=lambda: datetime(2026, 10, 5, hour, 30).astimezone())


def _folder(tmp_path, count=3):
    folder = tmp_path / "papers"
    folder.mkdir()
    for i in range(count):
        (folder / f"paper{i}.txt").write_text(f"Content of paper {i}")
    return folder


def test_batch_job_runs_only_in_the_window_and_when_idle(services, monkeypatch, tmp_path):
    chat = FakeChat()
    monkeypatch.setattr(services.ollama, "chat", chat)
    folder = _folder(tmp_path)
    runner = _batch(services, monkeypatch, hour=14)
    job = runner.create_job(None, folder=str(folder), pattern="*.txt", preset="summarize")
    assert job["total"] == 3 and job["status"] == "waiting"
    asyncio.run(runner.tick(wait=True))
    assert chat.calls == []                                     # 14:30 is outside 01:00-06:00
    busy = _batch(services, monkeypatch, hour=2, idle=False)
    asyncio.run(busy.tick(wait=True))
    assert chat.calls == []                                     # inside the window but a chat is active
    night = _batch(services, monkeypatch, hour=2)
    asyncio.run(night.tick(wait=True))
    finished = night.store.get(job["id"])
    assert chat.calls == ["paper0.txt", "paper1.txt", "paper2.txt"] and finished["status"] == "done"
    report = Path(finished["report_path"])
    # no write approval: the report stays in CarlEgid's own working folder of the job chat
    assert report.is_relative_to(_workspaces(services)) and "Summary of paper1.txt" in report.read_text()
    notes = services.database.query("SELECT title, body FROM notifications")
    assert any("3 of 3" in row["body"] for row in notes)
    messages = services.conversations.list_messages(finished["conversation_id"])
    assert messages[-1]["role"] == "assistant" and messages[-1]["attachments"]


def test_batch_job_outputs_need_preapproval_and_respect_deny_rules(services, monkeypatch, tmp_path):
    from engine.assistant.scheduler.batch_jobs import BatchJobError

    monkeypatch.setattr(services.ollama, "chat", FakeChat())
    folder, output = _folder(tmp_path, 2), tmp_path / "out"
    runner = _batch(services, monkeypatch)
    approved = runner.create_job(None, folder=str(folder), output_mode="folder", output_folder=str(output), write_approved=True)
    asyncio.run(runner.run_job(approved))
    assert sorted(p.name for p in output.iterdir()) == sorted(["paper0.summarize.md", "paper1.summarize.md",
                                                               f"batch-report-{approved['id'][:8]}.md"])
    other = tmp_path / "other"
    not_approved = runner.create_job(None, folder=str(folder), output_mode="folder", output_folder=str(other))
    asyncio.run(runner.run_job(not_approved))
    assert not other.exists()                                    # written in the job chat's working folder instead
    files = runner.store.files(not_approved["id"])
    assert all(Path(f["output_path"]).is_relative_to(_workspaces(services)) for f in files)

    services.path_rules.add(None, "deny", str(output), "file_write")
    with pytest.raises(BatchJobError):
        runner.create_job(None, folder=str(folder), output_folder=str(output), write_approved=True)
    services.path_rules.add(None, "deny", str(folder), "file_read")
    with pytest.raises(BatchJobError):
        runner.create_job(None, folder=str(folder))


def test_batch_job_resumes_after_a_crash_without_redoing_finished_files(services, monkeypatch, tmp_path):
    chat = FakeChat(crash_on="paper1.txt")
    monkeypatch.setattr(services.ollama, "chat", chat)
    folder = _folder(tmp_path, 3)
    runner = _batch(services, monkeypatch)
    job = runner.create_job(None, folder=str(folder), preset="custom", instruction="Extract the title")
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(runner.run_job(job))
    states = {Path(f["path"]).name: f["status"] for f in runner.store.files(job["id"])}
    assert states == {"paper0.txt": "done", "paper1.txt": "running", "paper2.txt": "pending"}
    assert runner.store.get(job["id"])["status"] == "running"

    restarted = _batch(services, monkeypatch)                  # engine start: running files go back to pending
    assert {f["status"] for f in restarted.store.files(job["id"])} == {"done", "pending"}
    asyncio.run(restarted.tick(wait=True))
    assert chat.calls == ["paper0.txt", "paper1.txt", "paper1.txt", "paper2.txt"]   # paper0 never processed twice
    assert restarted.store.get(job["id"])["status"] == "done"
    assert "Extract the title" in restarted.store.get(job["id"])["instruction"]


def test_batch_routes_are_owner_only(isolated_settings, tmp_path):
    from engine.main import create_app

    folder = _folder(tmp_path, 2)
    app = create_app()
    with TestClient(app, client=LOCAL) as local:
        lan = TestClient(app, client=LAN)
        body = lan.post("/api/auth/register", json={"username": "netuser", "password": "segreta123-test-passphrase"}).json()
        headers = {"Authorization": f"Bearer {body['token']}"}
        assert lan.post("/api/batch-jobs", json={"folder": str(folder)}, headers=headers).status_code == 403
        assert local.post("/api/batch-jobs/preview", json={"folder": str(folder)}).json()["count"] == 2
        created = local.post("/api/batch-jobs", json={"folder": str(folder), "preset": "translate", "language": "Italian"}).json()
        assert "Italian" in created["instruction"]
        listing = local.get("/api/batch-jobs").json()
        assert listing["window"] == "01:00-06:00" and listing["jobs"][0]["id"] == created["id"]
        assert local.post(f"/api/batch-jobs/{created['id']}/cancel").json()["status"] == "cancelled"
        assert local.post("/api/batch-jobs", json={"folder": str(tmp_path / "missing")}).status_code == 400


def _workspaces(services) -> Path:
    """The media folder of CarlEgid (no person in this data folder): the chats' working folders now."""
    return services.settings.paths.data_dir / "CARLEGID_SYSTEM" / "media" / "workspace"
