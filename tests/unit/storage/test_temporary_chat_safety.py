"""
The safety pieces of the temporary chat (engine/storage/temporary_chat): the resolver of a chat's folders, the write
guard and the tempfile hook while a temporary turn runs (and untouched outside it), the removal that never leaves
TEMPORARY_CHAT (links refused), the sweep of abandoned chats and orphan folders, and log lines without content.
"""

from __future__ import annotations

import asyncio
import logging
import os
import tempfile
from datetime import datetime, timedelta, timezone

import pytest

from engine.core.ids import new_id
from engine.storage import temporary_chat
from engine.storage.temporary_chat import removal


@pytest.fixture()
def data(tmp_path):
    from engine.storage.temporary_chat import registry

    before = registry._data_dir, set(registry._known)
    folder = tmp_path / "data"
    folder.mkdir()
    temporary_chat.configure(folder)
    yield folder
    registry._data_dir = before[0]                     # never this test's folder for the later tests
    registry._known.clear()
    registry._known.update(before[1])


def test_an_ordinary_chat_keeps_its_folders_exactly_as_before(data):
    cid = new_id()
    assert temporary_chat.chat_folder(data / "workspace", cid, "workspace") == (data / "workspace" / cid).resolve()
    assert not temporary_chat.is_temporary(cid)


def test_a_temporary_chat_resolves_inside_its_own_folder(data):
    cid = new_id()
    temporary_chat.mark(cid)
    for part in ("files", "workspace", "checkpoints", "prompt_state"):
        folder = temporary_chat.chat_folder(data / part, cid, part)
        assert folder == data / "TEMPORARY_CHAT" / cid / part and folder.is_dir()
    temporary_chat.forget(cid)
    assert temporary_chat.is_temporary(cid)              # its folder still there: known after a restart


def test_the_guard_refuses_writes_outside_the_chat_folder_only_while_its_turn_runs(data):
    cid = new_id()
    temporary_chat.mark(cid)
    layout = temporary_chat.layout_of(cid)
    (data / "kept.json").write_text("{}", encoding="utf-8")
    with temporary_chat.turn(layout):
        with pytest.raises(PermissionError):
            (data / "stats.json").write_text("1", encoding="utf-8")
        with pytest.raises(PermissionError):
            os.replace(data / "kept.json", data / "moved.json")
        assert (data / "kept.json").read_text(encoding="utf-8") == "{}"           # reads are free
        (layout.workspace_dir / "notes.md").write_text("ok", encoding="utf-8")   # its own folder is free
        with tempfile.NamedTemporaryFile(delete=False) as handle:
            handle.write(b"x")
        assert os.path.dirname(handle.name) == str(layout.tmp_dir)
        assert temporary_chat.subprocess_env()["TMPDIR"] == str(layout.tmp_dir)
    (data / "stats.json").write_text("1", encoding="utf-8")                      # outside the turn: as before
    assert os.path.dirname(tempfile.mkstemp()[1]) != str(layout.tmp_dir)
    assert temporary_chat.subprocess_env() == {}


def test_the_removal_never_follows_a_link_out_of_temporary_chat(data, tmp_path):
    outside = tmp_path / "precious"
    outside.mkdir()
    (outside / "file.txt").write_text("keep", encoding="utf-8")
    cid = new_id()
    (data / "TEMPORARY_CHAT").mkdir()
    (data / "TEMPORARY_CHAT" / cid).symlink_to(outside, target_is_directory=True)
    assert removal.remove_folder(data, cid) is False
    assert (outside / "file.txt").read_text(encoding="utf-8") == "keep"
    other = new_id()
    inner = data / "TEMPORARY_CHAT" / other
    inner.mkdir()
    (inner / "link").symlink_to(outside, target_is_directory=True)               # a link inside: only the link goes
    assert removal.remove_folder(data, other) is True and not inner.exists()
    assert (outside / "file.txt").read_text(encoding="utf-8") == "keep"
    assert removal.safe_target(data, "../precious") is None


def test_a_container_that_is_a_link_is_refused(data, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    (elsewhere / new_id()).mkdir(parents=True)
    (data / "TEMPORARY_CHAT").symlink_to(elsewhere, target_is_directory=True)
    cid = next(iter(elsewhere.iterdir())).name
    assert removal.remove_folder(data, cid) is False and (elsewhere / cid).is_dir()


def test_the_sweep_removes_abandoned_chats_and_orphan_folders(services):
    from engine.api.chat_deletion import sweep_temporary

    data = services.settings.paths.data_dir
    old = services.conversations.create_conversation(temporary=True)["id"]
    fresh = services.conversations.create_conversation(temporary=True)["id"]
    ordinary = services.conversations.create_conversation()["id"]
    for cid in (old, fresh):
        (temporary_chat.layout_of(cid).workspace_dir / "a.txt").write_text("x", encoding="utf-8")
    orphan = data / "TEMPORARY_CHAT" / new_id()
    orphan.mkdir()
    stale = (datetime.now(timezone.utc) - timedelta(hours=30)).isoformat(timespec="seconds")
    with services.database.transaction() as conn:
        conn.execute("UPDATE conversations SET updated_at = ? WHERE id IN (?, ?)", (stale, old, ordinary))
    assert asyncio.run(sweep_temporary(services, 24)) == 1
    assert services.conversations.get_conversation(old) is None and not (data / "TEMPORARY_CHAT" / old).exists()
    assert services.conversations.get_conversation(fresh) is not None
    assert (data / "TEMPORARY_CHAT" / fresh / "workspace" / "a.txt").exists()
    assert services.conversations.get_conversation(ordinary) is not None       # never an ordinary chat
    assert not orphan.exists()


def test_log_lines_of_a_temporary_chat_keep_metadata_only(data):
    from engine.core.temporary_log_filter import TemporaryChatFilter

    cid = new_id()
    temporary_chat.mark(cid)
    record = logging.LogRecord("x", logging.WARNING, __file__, 1, "Turn %s: %s (%d)",
                               (cid, "what the person wrote about her health", 3), None)
    plain = logging.LogRecord("x", logging.WARNING, __file__, 1, "%s", ("ordinary text kept",), None)
    TemporaryChatFilter().filter(plain)
    assert plain.getMessage() == "ordinary text kept"
    with temporary_chat.turn(temporary_chat.layout_of(cid)):
        TemporaryChatFilter().filter(record)
    assert record.getMessage() == "Turn <temporary chat>: <redacted 38 chars> (3)"      # not even its id is kept


# --------------------------------------------------------------------------- #
# Programs, threads, account data, the temporary / ordinary switch
# --------------------------------------------------------------------------- #

def test_every_program_started_in_the_scope_gets_the_chat_folders(data):
    import subprocess
    import sys

    cid = new_id()
    temporary_chat.mark(cid)
    layout = temporary_chat.layout_of(cid)
    show = [sys.executable, "-c", "import os; print(os.environ.get('XDG_CACHE_HOME', '')); print(os.environ['TMPDIR'])"]
    with temporary_chat.turn(layout):
        inside = subprocess.run(show, capture_output=True, text=True, env={"TMPDIR": "/elsewhere"}).stdout.split()
        inherited = subprocess.run(show, capture_output=True, text=True).stdout.split()
    outside = subprocess.run(show, capture_output=True, text=True, env={**os.environ, "TMPDIR": "/elsewhere"}).stdout
    assert inside == inherited == [str(layout.tmp_dir / "cache"), str(layout.tmp_dir)]
    assert "/elsewhere" in outside and str(layout.tmp_dir) not in outside


def test_threads_follow_the_turn_but_pool_workers_never_stay_bound(data):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    from engine.core import temporary_scope

    cid = new_id()
    temporary_chat.mark(cid)
    seen: list[bool] = []
    pool = ThreadPoolExecutor(max_workers=1)
    with temporary_chat.turn(temporary_chat.layout_of(cid)):
        thread = threading.Thread(target=lambda: seen.append(temporary_scope.active()))
        thread.start()
        thread.join()
        assert pool.submit(temporary_scope.active).result() is True        # run_in_executor goes through submit
    assert pool.submit(temporary_scope.active).result() is False           # the same worker, ordinary work again
    pool.shutdown()
    assert seen == [True]


def test_account_tools_are_refused_with_a_reason_only_in_a_temporary_chat(data):
    from types import SimpleNamespace

    from engine.tools.framework.temporary_refusal import refusal, saves_beyond_chat

    calendar = SimpleNamespace(name="calendar_add_event", group="calendar", read_only=False)
    working = SimpleNamespace(name="update_working_memory", group="memory", read_only=False)
    listing = SimpleNamespace(name="calendar_list_events", group="calendar", read_only=True)
    assert saves_beyond_chat(calendar) and not saves_beyond_chat(working) and not saves_beyond_chat(listing)
    assert refusal(calendar) is None
    cid = new_id()
    temporary_chat.mark(cid)
    with temporary_chat.turn(temporary_chat.layout_of(cid)):
        assert "temporary chat" in refusal(calendar)
        assert refusal(working) is None


def test_every_listed_saving_tool_is_a_real_tool():
    import re
    from pathlib import Path

    from engine.tools.framework.temporary_refusal import SAVING_TOOLS

    root = Path(__file__).resolve().parents[3] / "engine"
    names = {match for path in root.rglob("*.py")
             for match in re.findall(r'^\s+name = "([a-z0-9_]+)"', path.read_text(encoding="utf-8"), re.M)}
    assert SAVING_TOOLS - names == set()


def test_the_chat_tables_include_a_runs_state_and_exclude_the_account_tables(services):
    from engine.agents.runs import task_store
    from engine.storage.temporary_chat.sql_guard import chat_tables

    task_store.TaskStore(services.database)                 # the run tables, as the chat runner makes them
    with services.database.transaction() as conn:
        tables = chat_tables(conn)
    assert {"conversations", "messages", "files", "task_runs", "task_state", "task_events", "audit_log"} <= tables
    assert not {"memories", "contacts", "calendar_events", "skills", "users", "meta"} & tables


def test_a_chat_cannot_switch_between_temporary_and_ordinary(services):
    temporary = services.conversations.create_conversation(temporary=True)["id"]
    ordinary = services.conversations.create_conversation()["id"]
    for cid, value in ((temporary, False), (ordinary, True)):
        with pytest.raises(ValueError):
            services.conversations.update_conversation(cid, temporary=value)
    assert services.conversations.update_conversation(temporary, temporary=True)["temporary"] is True


# --------------------------------------------------------------------------- #
# The turn's own bookkeeping, a migrated file's run rows, the log line, the cleanup command
# --------------------------------------------------------------------------- #

def test_bookkeeping_is_skipped_but_a_tool_write_fails_with_the_table_name(services):
    from engine.core.temporary_scope import running_tool
    from engine.storage.temporary_chat.sql_guard import TemporaryChatRefused

    cid = services.conversations.create_conversation(temporary=True)["id"]
    with services.database.transaction() as conn:
        conn.execute("INSERT INTO meta (key, value) VALUES ('kept', '1')")
    with temporary_chat.turn(temporary_chat.layout_of(cid)):
        with services.database.transaction() as conn:
            conn.execute("UPDATE meta SET value = '2' WHERE key = 'kept'")           # skipped, the turn goes on
        with pytest.raises(TemporaryChatRefused, match="contacts"), running_tool("contacts_save"):
            with services.database.transaction() as conn:
                conn.execute("INSERT INTO contacts (id, name, created_at) VALUES ('x', 'y', 'z')")
    assert services.database.query("SELECT value FROM meta WHERE key = 'kept'")[0]["value"] == "1"
    assert services.database.query("SELECT COUNT(*) AS n FROM contacts")[0]["n"] == 0


def test_the_refusal_keeps_its_table_name_in_the_log(data):
    from engine.core.temporary_log_filter import TemporaryChatFilter
    from engine.storage.temporary_chat.sql_guard import TemporaryChatRefused, refusal

    cid = new_id()
    temporary_chat.mark(cid)
    try:
        raise TemporaryChatRefused(refusal("memories"))
    except TemporaryChatRefused:
        import sys
        record = logging.LogRecord("x", logging.ERROR, __file__, 1, "Error during the turn", (), sys.exc_info())
    with temporary_chat.turn(temporary_chat.layout_of(cid)):
        TemporaryChatFilter().filter(record)
    assert "memories" in record.exc_text and record.exc_text.startswith("TemporaryChatRefused:")


def test_rows_keyed_by_the_chats_runs_go_even_without_a_foreign_key(services):
    from engine.agents.runs import task_store

    store = task_store.TaskStore(services.database)
    cid = services.conversations.create_conversation(temporary=True)["id"]
    run = store.begin_run(cid, None, request_text="x")
    with services.database.transaction() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS run_notes_without_key (run_id TEXT, note TEXT)")
        conn.execute("INSERT INTO run_notes_without_key VALUES (?, 'n')", (run,))
        conn.execute("INSERT INTO run_notes_without_key VALUES ('another-run', 'kept')")
    removal.delete_rows(services.database, cid)
    left = services.database.query("SELECT note FROM run_notes_without_key")
    assert [row["note"] for row in left] == ["kept"]
    assert services.database.query("SELECT COUNT(*) AS n FROM task_runs WHERE conversation_id = ?", (cid,))[0]["n"] == 0


def test_a_temporary_chat_is_found_for_its_deletion_in_any_space(services):
    from engine.api.chat_deletion import temporary_of

    mine = services.conversations.create_conversation(temporary=True, user_id="u1")["id"]
    ordinary = services.conversations.create_conversation(user_id="u1")["id"]
    assert temporary_of(services, mine, "u1")["id"] == mine
    assert temporary_of(services, mine, "u2") is None                      # never someone else's
    assert temporary_of(services, ordinary, "u1") is None                  # an ordinary chat: the usual path


def test_the_cleanup_command_lists_then_removes_and_refuses_a_running_engine(services, monkeypatch, capsys):
    from engine.maintenance import temporary_cleanup

    cid = services.conversations.create_conversation(temporary=True)["id"]
    (temporary_chat.layout_of(cid).workspace_dir / "a.txt").write_text("x", encoding="utf-8")
    orphan = services.settings.paths.data_dir / "TEMPORARY_CHAT" / new_id()
    orphan.mkdir()
    chats, orphans = temporary_cleanup.found(services)
    assert [chat["id"] for chat in chats] == [cid] and orphans == [orphan.name]
    asyncio.run(temporary_cleanup.clean(services, chats, orphans))
    assert temporary_cleanup.found(services) == ([], [])
    assert not (services.settings.paths.data_dir / "TEMPORARY_CHAT" / cid).exists() and not orphan.exists()
    monkeypatch.setattr(temporary_cleanup, "engine_running", lambda settings: True)
    assert temporary_cleanup.main([]) == 2 and "stop CarlEgid" in capsys.readouterr().out


def test_the_wipe_removes_every_path_of_its_manifest_and_nothing_else(data, tmp_path):
    from engine.storage.temporary_chat import manifest, wipe

    cid = new_id()
    temporary_chat.mark(cid)
    layout = temporary_chat.layout_of(cid)
    inside = data / "stray" / "made.txt"
    inside.parent.mkdir()
    inside.write_text("x", encoding="utf-8")
    outside = tmp_path / "elsewhere.txt"                    # made by the chat outside the data folder: it goes too
    outside.write_text("y", encoding="utf-8")
    other = data / "TEMPORARY_CHAT" / new_id() / "theirs.txt"
    other.parent.mkdir(parents=True)
    other.write_text("z", encoding="utf-8")
    neighbour = tmp_path / "neighbour.txt"                  # never noted: never touched
    neighbour.write_text("keep", encoding="utf-8")
    for path in (inside, outside, other):
        manifest.note(layout, str(path))
    kept = wipe.after(data, cid, {"files": [], "entries": manifest.entries(layout.root)})
    assert not inside.exists() and not outside.exists() and other.exists() and neighbour.exists()
    assert kept == [str(other)]
    assert manifest.entries(layout.root) == [(manifest.MADE, str(other))]     # kept for the next sweep
