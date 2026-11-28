"""
The chat bridge (engine/integrations/agent_bridge, engine/tools/orchestration/external_chats.py) on fake Claude Code
and Codex folders and fake programs: nothing real is read, run or sent.
"""

from __future__ import annotations

import asyncio
import fcntl
import json
import os
import stat
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.core.settings.agent_bridge import AgentBridgeSettings
from engine.integrations.agent_bridge import chats, live, send
from engine.integrations.agent_bridge.transcripts import BRIDGE_MARK, lines_backward, lines_forward
from engine.tools.framework.base import ToolContext
from engine.tools.orchestration import external_chats as tools

CLAUDE_ID = "11111111-2222-3333-4444-555555555555"
CLAUDE_OTHER = "99999999-2222-3333-4444-555555555555"
CODEX_ID = "01a21d72-da53-7c72-bf28-f1158e0be63e"
SECRET = "sk-ant-api03-" + "A1b2C3d4E5" * 5


def _line(item: dict) -> str:
    return json.dumps(item) + "\n"


def _claude_entry(kind: str, content, cwd: str, at: str, **extra) -> dict:
    return {"type": kind, "message": {"role": kind, "content": content}, "timestamp": at, "cwd": cwd,
            "sessionId": CLAUDE_ID, **extra}


@pytest.fixture()
def homes(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    claude = tmp_path / "claude"
    folder = claude / "projects" / "-tmp-project"
    folder.mkdir(parents=True)
    (claude / "sessions").mkdir()
    lines = [
        _claude_entry("user", "Can you check the parser?", str(project), "2026-11-28T08:00:00Z"),
        _claude_entry("assistant", [{"type": "text", "text": "Checking."},
                                    {"type": "tool_use", "name": "Read", "input": {"file_path": "/p/parser.py"}}],
                      str(project), "2026-11-28T08:00:05Z"),
        _claude_entry("user", [{"type": "tool_result", "content": "file body"}], str(project), "2026-11-28T08:00:06Z"),
        _claude_entry("assistant", [{"type": "text", "text": f"Done. Should I also fix the tests? key {SECRET}"}],
                      str(project), "2026-11-28T08:00:09Z"),
        _claude_entry("user", "subagent noise", str(project), "2026-11-28T08:00:10Z", isSidechain=True),
        {"type": "ai-title", "aiTitle": "Parser check", "sessionId": CLAUDE_ID},
        {"type": "custom-title", "customTitle": "pippo", "sessionId": CLAUDE_ID},
    ]
    (folder / f"{CLAUDE_ID}.jsonl").write_text("".join(_line(item) for item in lines))
    other = [_claude_entry("user", "Another topic entirely", str(project), "2026-11-27T08:00:00Z")]
    (folder / f"{CLAUDE_OTHER}.jsonl").write_text("".join(_line(item) for item in other))
    os.utime(folder / f"{CLAUDE_OTHER}.jsonl", (time.time() - 3600, time.time() - 3600))

    codex = tmp_path / "codex"
    day = codex / "sessions" / "2026" / "11" / "28"
    day.mkdir(parents=True)
    (codex / "thread-writer-locks").mkdir()
    rollout = day / f"rollout-2026-11-28T09-00-00-{CODEX_ID}.jsonl"
    events = [
        {"timestamp": "2026-11-28T09:00:00Z", "type": "session_meta", "payload": {"id": CODEX_ID, "cwd": str(project)}},
        {"timestamp": "2026-11-28T09:00:01Z", "type": "event_msg", "payload": {"type": "user_message",
                                                                               "message": "Review the API"}},
        {"timestamp": "2026-11-28T09:00:02Z", "type": "event_msg", "payload": {"type": "agent_message",
                                                                               "message": "Looking at it."}},
        {"timestamp": "2026-11-28T09:00:09Z", "type": "event_msg", "payload": {"type": "agent_message",
                                                                               "message": "Two issues found."}},
    ]
    rollout.write_text("".join(_line(item) for item in events))
    (codex / "session_index.jsonl").write_text(_line({"id": CODEX_ID, "thread_name": "old name"})
                                               + _line({"id": CODEX_ID, "thread_name": "API review"}))
    settings = SimpleNamespace(
        agent_bridge=AgentBridgeSettings(claude_home=str(claude), codex_home=str(codex)),
        paths=SimpleNamespace(data_dir=str(tmp_path / "data")))
    return SimpleNamespace(tmp=tmp_path, project=project, claude=claude, codex=codex, rollout=rollout,
                           claude_file=folder / f"{CLAUDE_ID}.jsonl", settings=settings)


# --------------------------------------------------------------------------- #
# Reading files from their end
# --------------------------------------------------------------------------- #

def test_lines_backward_skips_oversized_lines_and_spans_blocks(tmp_path, monkeypatch):
    from engine.integrations.agent_bridge import transcripts

    monkeypatch.setattr(transcripts, "BLOCK", 16)
    monkeypatch.setattr(transcripts, "MAX_LINE_BYTES", 40)
    path = tmp_path / "f.jsonl"
    path.write_bytes(b"first line\n" + b"x" * 100 + b"\nthird one is long enough to span\n\nlast")
    assert list(lines_backward(path, 10_000)) == [b"last", b"third one is long enough to span", b"first line"]
    assert [line for _, line in lines_forward(path, 10_000)] == [b"first line\n", b"third one is long enough to span\n",
                                                                 b"\n"]
    assert list(lines_backward(path, 10_000, start=len(b"first line\n") + 101)) == [
        b"last", b"third one is long enough to span"]


# --------------------------------------------------------------------------- #
# Listing and reading
# --------------------------------------------------------------------------- #

def test_claude_chats_titles_folders_messages_and_masking(homes):
    found = chats.all_chats(homes.settings, "claude")
    assert [chat.title for chat in found] == ["pippo", "Another topic entirely"]
    chat = found[0]
    assert chat.cwd == str(homes.project) and not chat.open
    items = chats.last_messages(homes.settings, chat, 10)
    assert [item.role for item in items] == ["user", "assistant"]
    assert "Checking." in items[1].text and "> Read: /p/parser.py" in items[1].text and "Done." in items[1].text
    text = chats.transcript(homes.settings, chat, items)
    assert SECRET not in text and "subagent noise" not in text and "file body" not in text


def test_a_title_appended_later_is_read_from_the_new_bytes_only(homes):
    chats.all_chats(homes.settings, "claude")
    with homes.claude_file.open("a") as handle:
        handle.write(_line({"type": "custom-title", "customTitle": "pluto", "sessionId": CLAUDE_ID}))
    assert chats.all_chats(homes.settings, "claude")[0].title == "pluto"


def test_codex_chats_latest_name_merged_answers_and_the_open_lock(homes):
    chat = chats.all_chats(homes.settings, "codex")[0]
    assert (chat.title, chat.cwd, chat.open) == ("API review", str(homes.project), False)
    items = chats.last_messages(homes.settings, chat, 5)
    assert [(item.role, item.text) for item in items] == [("user", "Review the API"),
                                                          ("assistant", "Looking at it.\n\nTwo issues found.")]
    lock = homes.codex / "thread-writer-locks" / f"{CODEX_ID}.lock"
    lock.touch()
    with lock.open("w") as handle:
        if live.held_flocks() is None:
            pytest.skip("no /proc/locks here")
        fcntl.flock(handle, fcntl.LOCK_EX)
        assert chats.all_chats(homes.settings, "codex")[0].open
        fcntl.flock(handle, fcntl.LOCK_UN)
    assert not chats.all_chats(homes.settings, "codex")[0].open


def test_a_running_claude_session_is_open_and_a_reused_pid_is_not(homes):
    record = {"pid": os.getpid(), "sessionId": CLAUDE_ID, "procStart": live._start_ticks(os.getpid()),
              "status": "idle", "name": "PIPPO_WINDOW"}
    path = homes.claude / "sessions" / f"{os.getpid()}.json"
    path.write_text(json.dumps(record))
    chat = chats.resolve(homes.settings, "claude", "pippo_window")[0]
    assert chat is not None and chat.open and chat.state == "idle"
    path.write_text(json.dumps({**record, "procStart": "1"}))
    assert not chats.resolve(homes.settings, "claude", "pippo")[0].open


def test_resolve_by_id_prefix_name_part_and_ambiguity(homes):
    assert chats.resolve(homes.settings, "any", CODEX_ID[:8])[0].agent == "codex"
    assert chats.resolve(homes.settings, "claude", "«Pippo»")[0].id == CLAUDE_ID
    assert chats.resolve(homes.settings, "claude", "another")[0].id == CLAUDE_OTHER
    chat, candidates, note = chats.resolve(homes.settings, "any", "e")
    assert chat is None and len(candidates) == 2 and "match" in note     # API review, Another topic
    assert chats.resolve(homes.settings, "claude", "")[0].id == CLAUDE_ID        # the newest
    assert chats.resolve(homes.settings, "gemini", "x")[2].startswith("unknown agent")


# --------------------------------------------------------------------------- #
# Guards
# --------------------------------------------------------------------------- #

def test_refusals_open_chat_size_hourly_cap_and_the_relay_streak(homes):
    settings, data = homes.settings, Path(homes.settings.paths.data_dir)
    chat = chats.resolve(settings, "claude", "pippo")[0]
    os.utime(homes.claude_file, (time.time() - 60, time.time() - 60))
    chat.updated = time.time() - 60
    assert send.refusal(settings, data, "claude", "chat", chat, "hello") == ""
    assert "characters" in send.refusal(settings, data, "claude", "chat", chat, "x" * 20001)
    assert "Codex" in send.refusal(settings, data, "codex", "chat", chat, "hello")
    chat.open = True
    assert "open in a window" in send.refusal(settings, data, "claude", "chat", chat, "hello")
    assert send.refusal(settings, data, "claude", "fork", chat, "hello") == ""
    chat.open = False
    for _ in range(20):
        send.write_log(data, {"at": time.time(), "chat": CLAUDE_ID})
    assert "last hour" in send.refusal(settings, data, "claude", "chat", chat, "hello")
    send.log_path(data).unlink()
    with homes.claude_file.open("a") as handle:
        for index in range(6):
            handle.write(_line(_claude_entry("user", send.compose(f"relay {index}"), str(homes.project),
                                             "2026-11-28T08:01:00Z")))
            handle.write(_line(_claude_entry("assistant", [{"type": "text", "text": "ok"}], str(homes.project),
                                             "2026-11-28T08:01:01Z")))
    os.utime(homes.claude_file, (time.time() - 60, time.time() - 60))
    assert "owner has to write" in send.refusal(settings, data, "claude", "chat", chat, "hello")


# --------------------------------------------------------------------------- #
# Sending through fake programs
# --------------------------------------------------------------------------- #

FAKE_CLAUDE = """#!{python}
import json, os, sys, time
from pathlib import Path
prompt = sys.stdin.read()
record = {{"argv": sys.argv[1:], "cwd": os.getcwd(), "env": sorted(os.environ), "prompt": prompt}}
with open(Path(__file__).with_name("calls.jsonl"), "a") as handle:
    handle.write(json.dumps(record) + "\\n")
if "sleep" in prompt:
    time.sleep(60)
session = sys.argv[sys.argv.index("--resume") + 1] if "--resume" in sys.argv else "new-session"
if "--fork-session" in sys.argv:
    session = "forked-session"
print(json.dumps({{"type": "system", "subtype": "init", "session_id": session}}), flush=True)
print(json.dumps({{"type": "assistant", "message": {{"content": [{{"type": "tool_use", "name": "Read",
      "input": {{"file_path": "parser.py"}}}}]}}}}), flush=True)
print(json.dumps({{"type": "result", "subtype": "success", "is_error": False, "session_id": session,
      "result": "Yes, please fix the tests too.", "total_cost_usd": 0.0123}}), flush=True)
"""

FAKE_CODEX = """#!{python}
import json, os, sys
from pathlib import Path
prompt = sys.stdin.read()
with open(Path(__file__).with_name("calls.jsonl"), "a") as handle:
    handle.write(json.dumps({{"argv": sys.argv[1:], "cwd": os.getcwd(), "env": sorted(os.environ),
                              "prompt": prompt}}) + "\\n")
out = sys.argv[sys.argv.index("-o") + 1]
print(json.dumps({{"type": "thread.started", "thread_id": "thread-new"}}), flush=True)
print(json.dumps({{"type": "item.started", "item": {{"type": "command_execution", "command": "rg parser"}}}}), flush=True)
Path(out).write_text("Fix the tests: they still import the old module.")
print(json.dumps({{"type": "turn.completed", "usage": {{}}}}), flush=True)
"""


def _program(folder: Path, name: str, body: str) -> str:
    path = folder / name
    path.write_text(body.format(python=sys.executable))
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return str(path)


@pytest.fixture()
def programs(homes, monkeypatch):
    folder = homes.tmp / "bin"
    folder.mkdir()
    homes.settings.agent_bridge.binaries = {"claude": _program(folder, "claude", FAKE_CLAUDE),
                                            "codex": _program(folder, "codex", FAKE_CODEX)}
    monkeypatch.setenv("CARLEGID_SECRET_TOKEN", "do-not-pass")
    os.utime(homes.claude_file, (time.time() - 60, time.time() - 60))
    os.utime(homes.rollout, (time.time() - 60, time.time() - 60))

    def calls() -> list[dict]:
        path = folder / "calls.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
    return calls


def test_send_into_a_claude_chat_read_only_prompt_on_stdin_clean_env_and_log(homes, programs):
    chat = chats.resolve(homes.settings, "claude", "pippo")[0]
    chat.updated = time.time() - 60
    steps: list[str] = []
    outcome = asyncio.run(send.send(homes.settings, Path(homes.settings.paths.data_dir), "claude",
                                    send.compose("Please answer"), "chat", chat, on_step=steps.append))
    assert outcome.ok and outcome.reply == "Yes, please fix the tests too." and outcome.chat_id == CLAUDE_ID
    assert outcome.cost_usd == pytest.approx(0.0123) and steps == ["Read parser.py"]
    call = programs()[0]
    assert call["argv"][call["argv"].index("--resume") + 1] == CLAUDE_ID
    assert call["argv"][call["argv"].index("--permission-mode") + 1] == "dontAsk"
    assert call["argv"][call["argv"].index("--allowedTools") + 1] == "Read,Grep,Glob"
    assert "Please answer" not in " ".join(call["argv"]) and call["prompt"].startswith(BRIDGE_MARK)
    assert call["cwd"] == str(homes.project) and "CARLEGID_SECRET_TOKEN" not in call["env"]
    record = json.loads(send.log_path(Path(homes.settings.paths.data_dir)).read_text())
    assert record["chat"] == CLAUDE_ID and record["ok"] and "Please answer" not in json.dumps(record)


def test_send_to_codex_fork_and_new_use_the_read_only_sandbox(homes, programs):
    chat = chats.resolve(homes.settings, "codex", "API review")[0]
    data = Path(homes.settings.paths.data_dir)
    forked = asyncio.run(send.send(homes.settings, data, "codex", "hi", "fork", chat))
    fresh = asyncio.run(send.send(homes.settings, data, "codex", "hi", "new", None, folder=str(homes.project)))
    assert forked.ok and forked.chat_id == "thread-new" and forked.steps == ["$ rg parser"]
    assert fresh.ok and fresh.reply.startswith("Fix the tests")
    fork_call, new_call = programs()
    assert fork_call["argv"][:2] == ["exec", "fork"] and CODEX_ID in fork_call["argv"]
    assert 'sandbox_mode="read-only"' in fork_call["argv"] and "--ephemeral" in new_call["argv"]


def test_a_stuck_agent_is_stopped_at_the_timeout(homes, programs):
    homes.settings.agent_bridge.timeout_s = 1
    started = time.monotonic()
    outcome = asyncio.run(send.send(homes.settings, Path(homes.settings.paths.data_dir), "claude", "sleep", "new",
                                    None, folder=str(homes.project)))
    assert not outcome.ok and "no answer within 1 s" in outcome.error
    assert time.monotonic() - started < 10


# --------------------------------------------------------------------------- #
# The tools
# --------------------------------------------------------------------------- #

class Permissions:
    def __init__(self, answers: list[bool]):
        self.answers, self.asked, self.options = list(answers), [], []

    async def request(self, conversation_id, tool, arguments, summary, emit, **options):
        self.asked.append(summary)
        self.options.append(options)
        return self.answers.pop(0)

    def take_deferred(self, *args):
        return True


def _context(homes, permissions=None) -> ToolContext:
    async def emit(event):
        return None
    services = SimpleNamespace(settings=homes.settings, permissions=permissions or Permissions([]))
    return ToolContext(conversation_id="c1", model_name="m", services=services, emit=emit)


def test_the_read_tool_lists_and_reads(homes):
    tool = tools.ExternalChatsTool()
    listing = asyncio.run(tool.run({"operation": "list", "agent": "any"}, _context(homes)))
    assert listing.ok and "«pippo»" in listing.output and "«API review»" in listing.output
    read = asyncio.run(tool.run({"operation": "read", "agent": "claude", "chat": "pippo"}, _context(homes)))
    assert read.ok and "Should I also fix the tests?" in read.output and SECRET not in read.output
    missing = asyncio.run(tool.run({"operation": "read", "agent": "claude", "chat": "nothing like it"},
                                   _context(homes)))
    assert not missing.ok and "no chat named" in missing.output


def test_relay_two_dialogs_the_exact_draft_then_the_answer(homes, programs):
    permissions = Permissions([True, True])
    arguments = {"operation": "relay", "from_agent": "claude", "from_chat": "pippo", "to_agent": "codex",
                 "instruction": "answer it properly"}
    result = asyncio.run(tools.ExternalChatSendTool().run(arguments, _context(homes, permissions)))
    assert result.ok, result.output
    assert "Fix the tests" in permissions.asked[1] and "Yes, please fix the tests too." in result.output
    assert [options["scope"] for options in permissions.options] == [f"read:codex:chat:claude:{CLAUDE_ID}",
                                                                    f"chat:claude:{CLAUDE_ID}"]
    assert all(not options["always_ask"] and options["scope_kind"] == "chat" for options in permissions.options)
    draft_call, delivery_call = programs()
    assert "Should I also fix the tests?" in draft_call["prompt"] and "answer it properly" in draft_call["prompt"]
    assert draft_call["argv"][0] == "exec" and "--ephemeral" in draft_call["argv"]
    assert delivery_call["prompt"].startswith(BRIDGE_MARK) and "written by Codex" in delivery_call["prompt"]
    assert delivery_call["prompt"].rstrip().endswith("Fix the tests: they still import the old module.")


def test_relay_refused_at_the_second_dialog_returns_the_draft_and_sends_nothing(homes, programs):
    permissions = Permissions([True, False])
    arguments = {"operation": "relay", "from_agent": "claude", "from_chat": "pippo"}
    result = asyncio.run(tools.ExternalChatSendTool().run(arguments, _context(homes, permissions)))
    assert result.ok and "did not send it" in result.output and len(programs()) == 1


def test_relay_to_an_open_chat_is_refused_before_any_draft(homes, programs):
    record = {"pid": os.getpid(), "sessionId": CLAUDE_ID, "procStart": live._start_ticks(os.getpid())}
    (homes.claude / "sessions" / "1.json").write_text(json.dumps(record))
    result = asyncio.run(tools.ExternalChatSendTool().run(
        {"operation": "relay", "from_agent": "claude", "from_chat": "pippo"}, _context(homes, Permissions([]))))
    assert not result.ok and "delivery fork" in result.output and programs() == []


def test_send_dialog_names_the_chat_and_shows_the_exact_text(homes):
    tool = tools.ExternalChatSendTool()
    plan = tool.permission_plan({"operation": "send", "agent": "claude", "chat": "pip", "message": "Hello there"},
                                _context(homes))
    assert "«pippo»" in plan.summary and "Hello there" in plan.summary
    assert (plan.scope, plan.scope_label, plan.scope_kind) == (f"chat:claude:{CLAUDE_ID}", "«pippo»", "chat")
    assert not tool.always_confirm({}, _context(homes)) and "Anthropic" in tool.remote_destination(
        {"agent": "claude"}, _context(homes))
    new_chat = tool.permission_plan({"operation": "send", "agent": "codex", "mode": "new", "message": "x"},
                                    _context(homes))
    assert new_chat.scope == ""                                  # a new chat: allow once or always in this chat


def test_the_usual_choices_one_chat_the_whole_tool_and_never_full_access():
    from engine.security.permissions.permission_manager import PermissionManager

    async def scenario() -> list:
        manager, shown = PermissionManager({"external_chat_send": "ask"}), []

        async def emit(event):
            if event.type == "permission_request":
                shown.append(event.data)
                answer = answers.pop(0)
                asyncio.get_running_loop().call_soon(manager.resolve, event.data["request_id"], answer)

        async def ask(scope: str, conversation: str = "c1") -> bool:
            return await manager.request(conversation, "external_chat_send", {"scope": scope}, "Send", emit,
                                         scope=scope, scope_label="«pippo»", scope_kind="chat")
        answers = ["allow_scope", "allow_always"]
        results = [await ask("chat:claude:a"), await ask("chat:claude:a"), await ask("chat:claude:b"),
                   await ask("chat:codex:c")]
        manager.set_full_access("c2", True)
        answers.append("deny")
        results.append(await ask("chat:claude:a", "c2"))
        return [results, shown]
    results, shown = asyncio.run(scenario())
    # pippo granted -> no dialog the second time; chat b asks (granted for the whole tool) -> codex c no dialog;
    # full access in another conversation still asks (and was denied)
    assert results == [True, True, True, True, False] and len(shown) == 3
    assert shown[0]["scope"] == {"key": "chat:claude:a", "label": "«pippo»", "kind": "chat"}


def test_registered_only_when_enabled(homes):
    class Registry(dict):
        def get(self, name):
            return dict.get(self, name)

        def register(self, tool):
            self[tool.name] = tool
    services = SimpleNamespace(settings=homes.settings, tools=Registry(), tool_selector=None, permissions=None)
    homes.settings.agent_bridge.enabled = False
    assert not tools.register_bridge_tools(services) and not services.tools
    homes.settings.agent_bridge.enabled = True
    assert tools.register_bridge_tools(services) and set(services.tools) == {"external_chats", "external_chat_send"}


def test_claude_resumes_from_the_folder_the_chat_started_in():
    from engine.integrations.agent_bridge.claude_chats import launch_folder

    assert launch_folder("-home-me-PYTHON-CODE-Carl-MCB", "/home/me/PYTHON CODE/Carl_MCB/engine/sub") == \
        "/home/me/PYTHON CODE/Carl_MCB"
    assert launch_folder("-somewhere-else", "/home/me/x") == "/home/me/x"


def test_a_program_that_cannot_start_is_an_error_not_a_crash(homes, programs):
    homes.settings.agent_bridge.binaries = {"claude": str(homes.tmp / "bin" / "calls.jsonl")}
    (homes.tmp / "bin" / "calls.jsonl").write_text("")
    (homes.tmp / "bin" / "calls.jsonl").chmod(0o755)
    outcome = asyncio.run(send.send(homes.settings, Path(homes.settings.paths.data_dir), "claude", "hi", "new", None,
                                    folder=str(homes.project)))
    assert not outcome.ok and "could not start" in outcome.error


def test_the_relay_prompt_may_exceed_the_owners_limit_and_an_oversized_draft_is_not_sent(homes, programs):
    homes.settings.agent_bridge.max_send_chars = 30            # the draft (48 characters) is longer
    permissions = Permissions([True])
    result = asyncio.run(tools.ExternalChatSendTool().run(
        {"operation": "relay", "from_agent": "claude", "from_chat": "pippo"}, _context(homes, permissions)))
    assert result.ok and result.output.startswith("Not sent") and "Fix the tests" in result.output
    assert len(programs()) == 1 and len(permissions.asked) == 1
