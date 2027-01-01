"""
The chat history import of Claude Code / Cursor (engine/integrations/external_import/history.py and its readers) on
a fake home folder built from tests/fixtures/external_import:

  - a Claude Code transcript keeps the main thread's text only: Claude Code's additions, sidechains, meta entries,
    command output, thinking and tool results are left out; an answer split over several entries is one message; a
    tool call is one compact line; a slash command stays "/name args"; secrets and e-mail addresses are masked; the
    title comes from the custom title / summary / first message; a session copied into two folders is listed once;
  - Cursor's state.vscdb (the chat panel and the composer, inline or split into bubbles) is read read-only, a value in
    another shape is skipped, a file that is not a database is a problem named, not an error;
  - the listing writes nothing; only the chosen sessions are imported, with their title and timestamps, as text; a
    second import of the same session is skipped (no duplicate); a session changed after the listing is skipped; a
    deleted imported chat may be imported again.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
from pathlib import Path

import pytest

from engine.integrations.external_import import claude_history, cursor_history
from engine.integrations.external_import.history import HistoryRefused, build_history, import_sessions

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "external_import"
SESSION = "5f0c2a1e-0000-4000-8000-000000000001"


def sqlite_from(sql: Path, target: Path) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(target) as connection:
        connection.executescript(sql.read_text(encoding="utf-8"))
    connection.close()
    return target


def history_home(home: Path) -> Path:
    project = home / ".claude" / "projects" / "-work-proj"
    project.mkdir(parents=True)
    shutil.copy(FIXTURES / "claude_session.jsonl", project / f"{SESSION}.jsonl")
    copy = home / ".claude" / "projects" / "-work-proj-old"            # the same session in a second folder
    copy.mkdir()
    (copy / f"{SESSION}.jsonl").write_text((FIXTURES / "claude_session.jsonl").read_text().splitlines()[2] + "\n")
    (project / "empty.jsonl").write_text('{"type":"queue-operation"}\n')
    user = home / ".config" / "Cursor" / "User"
    sqlite_from(FIXTURES / "cursor_workspace.sql", user / "workspaceStorage" / "abc" / "state.vscdb")
    (user / "workspaceStorage" / "abc" / "workspace.json").write_text(json.dumps({"folder": f"file://{home}/my%20app"}))
    sqlite_from(FIXTURES / "cursor_global.sql", user / "globalStorage" / "state.vscdb")
    (user / "workspaceStorage" / "broken").mkdir()
    (user / "workspaceStorage" / "broken" / "state.vscdb").write_bytes(b"not a database at all" * 10)
    return home


@pytest.fixture()
def home(tmp_path):
    return history_home(tmp_path / "home")


def by_id(history):
    return {session["id"]: session for session in history["sessions"]}


def test_a_claude_code_transcript_keeps_the_conversation_text_only():
    session = claude_history.read_session(FIXTURES / "claude_session.jsonl")
    assert session["title"] == "Listing the project files" and session["project"] == "/work/proj"
    roles = [message["role"] for message in session["messages"]]
    assert roles == ["user", "assistant", "user", "assistant", "user", "assistant"]
    texts = [message["content"] for message in session["messages"]]
    assert texts[0] == "What files are in this project?"
    assert texts[1] == "Let me look.\n\n> Bash: ls -la\n\nTwo files: README.md and .env."
    assert texts[2] == "/review main"
    assert "hunter2secret" not in texts[3] and "owner@example.com" not in texts[3] and "[masked]" in texts[3]
    assert texts[4] == "Thanks, and this screenshot?\n\n[image]"
    everything = json.dumps(session)
    for left_out in ("internal context", "private reasoning", "TOOLRESULTSECRET", "subagent", "Caveat", "reviewed",
                     "iVBORw0KGgo"):
        assert left_out not in everything, left_out
    assert session["messages"][1]["model"] == "claude-opus-5-5" and session["messages"][3]["model"] is None
    assert session["started"] == "2026-10-19T14:14:13+00:00" and session["updated"] == "2026-10-19T14:16:30+00:00"
    assert session["messages"][1]["created_at"] == "2026-10-19T14:14:16+00:00"


def test_the_title_prefers_the_owners_title_then_the_first_message(tmp_path):
    lines = (FIXTURES / "claude_session.jsonl").read_text().splitlines()
    named = tmp_path / "named.jsonl"
    named.write_text("\n".join(lines + ['{"type":"custom-title","customTitle":"My own name"}']) + "\n")
    assert claude_history.read_session(named)["title"] == "My own name"
    plain = tmp_path / "plain.jsonl"
    plain.write_text("\n".join(line for line in lines if '"summary"' not in line) + "\n")
    assert claude_history.read_session(plain)["title"] == "What files are in this project?"


def test_cursor_chats_are_read_from_both_databases(home):
    problems: list[str] = []
    rows = {row["original_id"]: row for row in cursor_history.sessions(home, problems)}
    assert set(rows) == {"chat:tab-1", "composer:c-inline", "composer:c-split"}
    panel = rows["chat:tab-1"]
    assert panel["title"] == "Fix the parser" and panel["project"] == "~/my app" and panel["messages"] == 2
    assert [m["content"] for m in panel["conversation"]] == [
        "Why does parse() fail on empty input?",
        "Because the loop reads index 0 before checking the length.\n\nAdd a guard at the top."]
    assert "abcdef123456" not in json.dumps(rows["composer:c-inline"]["conversation"])
    split = rows["composer:c-split"]
    assert split["title"] == "Write a test for the cache" and split["messages"] == 2
    assert split["conversation"][1]["content"] == "Here is the test."
    assert split["started"].startswith("2026-") and split["updated"] >= split["started"]
    assert any("broken/state.vscdb" in problem for problem in problems)


def test_the_listing_writes_nothing_and_lists_each_session_once(services, home):
    before = services.database.query("SELECT COUNT(*) AS n FROM conversations")[0]["n"]
    history = build_history(services, home)
    sessions = by_id(history)
    assert set(sessions) == {f"claude_code:{SESSION}", "cursor:chat:tab-1", "cursor:composer:c-inline",
                             "cursor:composer:c-split"}
    claude = sessions[f"claude_code:{SESSION}"]
    assert claude["messages"] == 6 and claude["project"] == "/work/proj" and claude["conversation_id"] == ""
    assert history["total"] == 4 and any("broken" in problem for problem in history["problems"])
    assert services.database.query("SELECT COUNT(*) AS n FROM conversations")[0]["n"] == before


def test_only_the_chosen_sessions_are_imported_once(services, home):
    history = by_id(build_history(services, home))
    claude, cursor = history[f"claude_code:{SESSION}"], history["cursor:chat:tab-1"]
    with pytest.raises(HistoryRefused):
        import_sessions(services, None, [], home)
    result = import_sessions(services, None, [{"id": claude["id"], "digest": claude["digest"]},
                                              {"id": cursor["id"], "digest": cursor["digest"]},
                                              {"id": "claude_code:nope", "digest": "x"}], home)
    assert [item["id"] for item in result["imported"]] == [claude["id"], cursor["id"]]
    assert len(result["skipped"]) == 1 and "not found" in result["skipped"][0]
    chat = services.conversations.get_conversation(result["imported"][0]["conversation_id"])
    assert chat["title"] == "Listing the project files" and chat["user_id"] is None
    assert chat["created_at"] == "2026-10-19T14:14:13+00:00" and chat["updated_at"] == "2026-10-19T14:16:30+00:00"
    messages = services.conversations.list_messages(chat["id"])
    assert [m["role"] for m in messages] == ["user", "assistant", "user", "assistant", "user", "assistant"]
    assert all(not m["tool_calls"] for m in messages) and messages[0]["created_at"] == "2026-10-19T14:14:13+00:00"
    assert chat["id"] in {c["id"] for c in services.conversations.list_conversations(None)}
    # the listing says so, and a second import writes nothing
    again = by_id(build_history(services, home))
    assert again[claude["id"]]["conversation_id"] == chat["id"]
    count = services.database.query("SELECT COUNT(*) AS n FROM conversations")[0]["n"]
    second = import_sessions(services, None, [{"id": claude["id"], "digest": claude["digest"]}], home)
    assert second["imported"] == [] and "already imported" in second["skipped"][0]
    assert services.database.query("SELECT COUNT(*) AS n FROM conversations")[0]["n"] == count
    # deleted: it may come back
    services.conversations.delete_conversation(chat["id"])
    assert by_id(build_history(services, home))[claude["id"]]["conversation_id"] == ""
    assert import_sessions(services, None, [{"id": claude["id"], "digest": claude["digest"]}], home)["imported"]


def test_a_session_changed_after_the_listing_is_skipped(services, home):
    claude = by_id(build_history(services, home))[f"claude_code:{SESSION}"]
    path = home / ".claude" / "projects" / "-work-proj" / f"{SESSION}.jsonl"
    with path.open("a", encoding="utf-8") as handle:
        handle.write('{"type":"user","timestamp":"2026-10-19T15:00:00Z","message":{"role":"user","content":"more"}}\n')
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))
    result = import_sessions(services, None, [{"id": claude["id"], "digest": claude["digest"]}], home)
    assert result["imported"] == [] and "changed since the preview" in result["skipped"][0]
    fresh = by_id(build_history(services, home))[claude["id"]]
    assert fresh["messages"] == 7 and fresh["digest"] != claude["digest"]


def test_size_caps(tmp_path, monkeypatch):
    project = tmp_path / ".claude" / "projects" / "-p"
    project.mkdir(parents=True)
    (project / "big.jsonl").write_text((FIXTURES / "claude_session.jsonl").read_text())
    monkeypatch.setattr(claude_history, "MAX_FILE_BYTES", 100)
    problems: list[str] = []
    assert claude_history.sessions(tmp_path, problems) == [] and "too large" in problems[0]
    monkeypatch.setattr(claude_history, "MAX_FILE_BYTES", 10**9)
    monkeypatch.setattr(claude_history, "MAX_LINE_BYTES", 280)           # the long entries are skipped unread
    session = claude_history.read_session(project / "big.jsonl")
    assert len(session["messages"]) < 6 and "What files" not in json.dumps(session["messages"])
    monkeypatch.setattr(claude_history, "MAX_LINE_BYTES", 10**7)
    monkeypatch.setattr(claude_history, "MAX_MESSAGE_CHARS", 10)
    assert claude_history.read_session(project / "big.jsonl")["messages"][0]["content"].endswith("[...]")


def test_no_history_at_all(services, tmp_path):
    assert build_history(services, tmp_path) == {"sessions": [], "problems": [], "total": 0}
