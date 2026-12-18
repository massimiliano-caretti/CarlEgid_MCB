"""
Regression tests of the data/time review fixes (docs/CODE_REVIEW_2026-10-06.md): backups (H17), daylight saving
time (H18), CalDAV isolation (H9), embedding migration of the chats (M42), MCP bridge (M13, M49, M50), tabular
cells (M51), start/stop scripts (M52), eval grading, memory names per user, mirror flush lock, Telegram poller,
MCP catalog file permissions, coding bench permission events.
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import sqlite3
import stat
import subprocess
import sys
import threading
import time
import zipfile
from array import array
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.storage.database import Database
from engine.storage.conversation_store import ConversationStore

PROJECT_ROOT = Path(__file__).resolve().parents[4]


# --------------------------------------------------------------------------- #
# H17: restoring the oldest backup
# --------------------------------------------------------------------------- #

def test_restoring_the_oldest_of_max_backups_keeps_it(services):
    from engine.maintenance.backup_manager import MAX_BACKUPS

    manager = services.backups
    first = manager.create_backup()
    oldest = manager.backup_dir / "carlegid_20200101_000000.zip"
    (manager.backup_dir / first["name"]).rename(oldest)
    for day in range(2, MAX_BACKUPS + 1):                     # 13 newer archives: 14 in total
        with zipfile.ZipFile(manager.backup_dir / f"carlegid_202001{day:02d}_000000.zip", "w") as archive:
            archive.writestr("placeholder", "x")
    assert len(manager.list_backups()) == MAX_BACKUPS
    result = manager.restore_backup(oldest.name)
    assert result["restored"] == oldest.name
    assert oldest.exists()                                    # the archive being restored is never pruned
    names = [b["name"] for b in manager.list_backups()]
    assert len(names) == MAX_BACKUPS and result["safety_backup"] in names


# --------------------------------------------------------------------------- #
# H18: daylight saving time (Europe/Rome: CEST +02:00 -> CET +01:00 on 2026-10-25 at 03:00)
# --------------------------------------------------------------------------- #

@pytest.fixture()
def rome_time(monkeypatch):
    if not hasattr(time, "tzset"):
        pytest.skip("time.tzset not available")
    monkeypatch.setenv("TZ", "Europe/Rome")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def test_naive_times_get_the_offset_of_their_own_date(rome_time):
    from engine.assistant.scheduler.schedule_rules import parse_local_datetime

    assert parse_local_datetime("2026-07-02T10:00").utcoffset() == timedelta(hours=2)
    assert parse_local_datetime("2026-11-02T10:00").utcoffset() == timedelta(hours=1)
    assert parse_local_datetime("2026-11-02T10:00").hour == 10


def test_daily_and_weekly_rules_across_the_dst_change(rome_time):
    from engine.assistant.scheduler.schedule_rules import next_run_after

    saturday = datetime(2026, 10, 24, 9, 0).astimezone()                    # CEST
    sunday = next_run_after("daily", {"time": "08:30"}, saturday)
    assert (sunday.day, sunday.hour, sunday.minute) == (25, 8, 30)
    assert sunday.utcoffset() == timedelta(hours=1)                        # CET: not 07:30 local
    # the run at 08:30 CET must not be followed by another one an hour later the same day
    following = next_run_after("daily", {"time": "08:30"}, sunday)
    assert (following.day, following.hour) == (26, 8)
    monday = next_run_after("weekly", {"time": "09:00", "weekdays": [0]}, saturday)
    assert (monday.day, monday.hour, monday.utcoffset()) == (26, 9, timedelta(hours=1))


def test_task_store_and_calendar_after_the_dst_change(rome_time, tmp_path):
    from engine.assistant.personal.calendar_store import CalendarStore
    from engine.assistant.scheduler.schedule_rules import parse_local_datetime
    from engine.assistant.scheduler.task_store import TaskStore

    database = Database(tmp_path / "carlegid.db")
    try:
        event = CalendarStore(database).add_event(None, "Dentist", "2026-11-03T10:00")
        assert event["start_at"].endswith("+01:00")
        assert parse_local_datetime(event["start_at"]).hour == 10
        task = TaskStore(database).create(None, "Winter", "reminder", "x", "once", {"at": "2099-11-03T10:00"})
        assert task["next_run_at"] == "2099-11-03T09:00:00+00:00"             # 10:00 CET = 09:00 UTC
    finally:
        database.close()


# --------------------------------------------------------------------------- #
# H9 + calendar overlap: CalDAV only for the owner, in a thread, with a timeout
# --------------------------------------------------------------------------- #

def _calendar_with_remote(tmp_path, calls):
    from engine.assistant.personal.calendar_store import CalendarStore

    database = Database(tmp_path / "carlegid.db")
    store = CalendarStore(database, {"url": "https://caldav.example"})

    def remote(start, end):
        calls.append(threading.current_thread() is threading.main_thread())
        return [{"id": "caldav:1", "title": "Owner's remote", "start_at": "2026-10-07T09:00:00+02:00",
                 "end_at": "", "location": "", "source": "caldav"}]
    store._remote_events = remote
    store._push_to_caldav = lambda event: calls.append(threading.current_thread() is threading.main_thread())
    return database, store


def test_remote_events_only_when_asked_and_off_the_event_loop(tmp_path):
    calls = []
    database, store = _calendar_with_remote(tmp_path, calls)
    try:
        start = datetime(2026, 10, 6).astimezone()
        assert store.list_events("alice", start, start + timedelta(days=7)) == []     # default: no remote events
        assert calls == []
        events = asyncio.run(store.list_events_async(None, start, start + timedelta(days=7), include_remote=True))
        assert [e["id"] for e in events] == ["caldav:1"] and calls == [False]         # read in a worker thread
        asyncio.run(store.add_event_async(None, "x", "2026-10-07T10:00"))
        assert calls == [False, False]                                                # pushed in a worker thread
    finally:
        database.close()


def test_calendar_tool_hides_the_owner_calendar_from_network_users(tmp_path):
    from engine.tools.personal.calendar import CalendarListEventsTool

    calls = []
    database, store = _calendar_with_remote(tmp_path, calls)
    try:
        store.add_event("bob", "Bob's own", "2026-10-08T15:00", sync_external=False)
        tool = CalendarListEventsTool()
        args = {"start": "2026-10-06", "end": "2026-10-08"}                           # date-only end: whole day
        network = SimpleNamespace(services=SimpleNamespace(calendar=store), user_id="bob", restricted=True)
        result = asyncio.run(tool.run(args, network))
        assert "Bob's own" in result.output and "Owner's remote" not in result.output and calls == []
        owner = SimpleNamespace(services=SimpleNamespace(calendar=store), user_id=None, restricted=False)
        assert "Owner's remote" in asyncio.run(tool.run(args, owner)).output
    finally:
        database.close()


def test_events_spanning_the_whole_range_are_listed(tmp_path):
    from engine.assistant.personal.calendar_store import CalendarStore

    database = Database(tmp_path / "carlegid.db")
    try:
        store = CalendarStore(database)
        store.add_event(None, "Conference", "2026-10-05T08:00", "2026-10-09T18:00")
        start = datetime(2026, 10, 6, 12, 0).astimezone()
        assert [e["title"] for e in store.list_events(None, start, start + timedelta(hours=1))] == ["Conference"]
        assert store.list_events(None, start + timedelta(days=5), start + timedelta(days=6)) == []
    finally:
        database.close()


def test_caldav_client_has_a_timeout(tmp_path, monkeypatch):
    import caldav

    from engine.assistant.personal.calendar_store import CALDAV_TIMEOUT_SECONDS, CalendarStore

    seen = {}

    class FakeClient:
        def __init__(self, **kwargs):
            seen.update(kwargs)

        def get_principal(self):
            return SimpleNamespace(get_calendars=lambda: [])
    monkeypatch.setattr(caldav, "DAVClient", FakeClient)
    database = Database(tmp_path / "carlegid.db")
    try:
        CalendarStore(database, {"url": "https://caldav.example"})._caldav_calendar()
        assert seen["timeout"] == CALDAV_TIMEOUT_SECONDS
    finally:
        database.close()


# --------------------------------------------------------------------------- #
# M42 + recall: chats re-embedded, mixed sizes, late answers, hidden questions
# --------------------------------------------------------------------------- #

class _Embeddings:
    def __init__(self, size):
        self.size = size

    async def embed(self, model, texts):
        return [[1.0] + [0.5] * (self.size - 1) for _ in texts]


def _exchange(database, conversation_id, seq, size, text="User: q\nCarlEgid: a", user_id="alice"):
    with database.transaction() as conn:
        conn.execute("INSERT INTO conversation_exchanges (id, conversation_id, user_id, user_seq, text, embedding, created_at) "
                     "VALUES (?, ?, ?, ?, ?, ?, '2026-01-01')",
                     (f"x{seq}", conversation_id, user_id, seq, text, array("f", [0.3] * size).tobytes()))


def test_embedding_migration_reembeds_chat_exchanges(services, monkeypatch):
    from engine.maintenance.embedding_migration import migrate_embeddings_if_needed, record_embedding_model

    monkeypatch.setattr(services.ollama, "embed", _Embeddings(4).embed)
    conversation_id = services.conversations.create_conversation(user_id="alice")["id"]
    message = services.conversations.add_message(conversation_id, "user", "q")
    seq = message["seq"] if isinstance(message, dict) and "seq" in message else 1
    _exchange(services.database, conversation_id, seq, 3)
    record_embedding_model(services, "old-model")
    assert asyncio.run(migrate_embeddings_if_needed(services))
    (row,) = services.database.query("SELECT embedding FROM conversation_exchanges")
    assert len(row["embedding"]) == 4 * 4


def test_recall_search_skips_vectors_of_another_size_and_hidden_questions(tmp_path):
    from engine.memory.conversation_recall import ConversationRecall

    database = Database(tmp_path / "carlegid.db")
    try:
        store = ConversationStore(database)
        conversation_id = store.create_conversation(user_id="alice")["id"]
        for text in ("old question", "new question", "hidden question"):
            store.add_message(conversation_id, "user", text)
        seqs = [r["seq"] for r in database.query("SELECT seq FROM messages ORDER BY seq")]
        _exchange(database, conversation_id, seqs[0], 3, "User: old question\nCarlEgid: a")
        _exchange(database, conversation_id, seqs[1], 4, "User: new question\nCarlEgid: a")
        _exchange(database, conversation_id, seqs[2], 4, "User: hidden question\nCarlEgid: a")
        with database.transaction() as conn:
            conn.execute("UPDATE messages SET hidden = 1 WHERE seq = ?", (seqs[2],))
        hits = asyncio.run(ConversationRecall(database, _Embeddings(4), "m").search("question", "alice"))
        assert [h["text"].split("\n")[0] for h in hits] == ["User: new question"]
    finally:
        database.close()


def test_late_answer_replaces_the_empty_exchange(tmp_path):
    from engine.memory.conversation_recall import ConversationRecall

    database = Database(tmp_path / "carlegid.db")
    try:
        store = ConversationStore(database)
        conversation_id = store.create_conversation(user_id="alice")["id"]
        store.add_message(conversation_id, "user", "slow question")
        with database.transaction() as conn:            # older than the grace period: indexed without answer
            conn.execute("UPDATE messages SET created_at = '2020-01-01T00:00:00+00:00'")
        recall = ConversationRecall(database, _Embeddings(4), "m")
        assert asyncio.run(recall.index_pending()) == 1
        (row,) = database.query("SELECT text FROM conversation_exchanges")
        assert row["text"].endswith("CarlEgid:")
        assert asyncio.run(recall.index_pending()) == 0                # still no answer: not indexed again
        store.add_message(conversation_id, "assistant", "the late answer")
        assert asyncio.run(recall.index_pending()) == 1
        rows = database.query("SELECT text FROM conversation_exchanges")
        assert len(rows) == 1 and rows[0]["text"].endswith("the late answer")
        assert asyncio.run(recall.index_pending()) == 0
    finally:
        database.close()


# --------------------------------------------------------------------------- #
# M13, M49, M50: MCP bridge
# --------------------------------------------------------------------------- #

def test_mcp_server_environment_has_no_engine_secrets(monkeypatch):
    from engine.integrations.mcp_bridge import server_environment

    monkeypatch.setenv("CARLEGID_TELEGRAM_TOKEN", "secret")
    monkeypatch.setenv("CARLEGID_CALDAV_PASSWORD", "secret")
    monkeypatch.setenv("LANG", "en_GB.UTF-8")
    environment = server_environment({"env": {"API_KEY": "configured"}})
    assert "CARLEGID_TELEGRAM_TOKEN" not in environment and "CARLEGID_CALDAV_PASSWORD" not in environment
    assert environment["API_KEY"] == "configured" and environment["LANG"] == "en_GB.UTF-8"
    assert environment.get("PATH")


class _Registry:
    def __init__(self):
        self.tools = {}

    def register(self, tool):
        self.tools[tool.name] = tool

    def unregister(self, name):
        self.tools.pop(name, None)

    def get(self, name):
        return self.tools.get(name)


class _Permissions:
    def __init__(self):
        self.policies = {}

    def set_policy(self, name, policy):
        self.policies[name] = policy


def _fake_serve(delay, started):
    from engine.integrations import mcp_bridge

    async def serve(self):
        started.append(self.name)
        try:
            await asyncio.sleep(delay)
            self.tools = [mcp_bridge.McpTool(self, SimpleNamespace(name="ping", description="", inputSchema={}))]
            self.session = object()
            self.status, self.error = mcp_bridge.STATUS_CONNECTED, None
            if self.on_connected and not self._stop.is_set():
                self.on_connected(self)
            self._ready.set()
            await self._stop.wait()
        finally:
            self.session = None
            self._ready.set()
    return serve


def test_mcp_server_connecting_after_the_timeout_gets_its_tools(monkeypatch):
    from engine.integrations import mcp_bridge

    started = []
    monkeypatch.setattr(mcp_bridge, "CONNECT_TIMEOUT_S", 0.05)
    monkeypatch.setattr(mcp_bridge.McpServerConnection, "_serve", _fake_serve(0.2, started))

    async def scenario():
        bridge = mcp_bridge.McpBridge({"slow": {"command": "x", "permission": "auto"}})
        registry, permissions = _Registry(), _Permissions()
        await bridge.start(registry, permissions)
        assert registry.tools == {} and bridge.connections[0].status == mcp_bridge.STATUS_ERROR
        await asyncio.sleep(0.4)
        assert list(registry.tools) == ["mcp__slow__ping"] and permissions.policies["mcp__slow__ping"] == "auto"
        assert bridge.describe()[0]["status"] == mcp_bridge.STATUS_CONNECTED and bridge.describe()[0]["error"] is None
        await bridge.stop()
    asyncio.run(scenario())


def test_mcp_concurrent_start_and_reload_do_not_orphan_servers(monkeypatch):
    from engine.integrations import mcp_bridge

    started = []
    monkeypatch.setattr(mcp_bridge.McpServerConnection, "_serve", _fake_serve(0.05, started))

    async def scenario():
        bridge = mcp_bridge.McpBridge({"one": {"command": "x"}})
        registry, permissions = _Registry(), _Permissions()
        await asyncio.gather(bridge.start(registry, permissions), bridge.start(registry, permissions),
                             bridge.reload({"two": {"command": "x"}}, registry, permissions))
        assert [c.name for c in bridge.connections] == ["two"]
        assert list(registry.tools) == ["mcp__two__ping"]
        stopped = [task for task in asyncio.all_tasks() if task is not asyncio.current_task() and not task.done()]
        assert len(stopped) == 1                                   # only the server of the current set is alive
        await bridge.stop()
        assert bridge.connections == []
    asyncio.run(scenario())
    assert started == ["one", "two"]


# --------------------------------------------------------------------------- #
# M51: tabular cells
# --------------------------------------------------------------------------- #

def test_tabular_cells_are_json_safe_and_keep_long_ids(tmp_path):
    from engine.formats.tabular import _cell, query_table, read_table

    assert _cell("nan") == "nan" and _cell(float("inf")) == "inf" and _cell("-Infinity") == "-Infinity"
    assert _cell("12345678901234567890") == "12345678901234567890"
    assert _cell(12345678901234567890) == "12345678901234567890"
    assert _cell("42") == 42 and _cell("-7") == -7 and _cell("3.5") == 3.5 and _cell("1e3") == 1000.0
    assert _cell(2.5) == 2.5 and _cell(None) == "" and _cell(True) == "True"
    data = tmp_path / "rows.json"
    data.write_text('[{"id": 98765432109876543210, "value": NaN}, {"id": 1, "value": Infinity}]')
    page = query_table(read_table(data))
    json.dumps(page, allow_nan=False)                              # what the HTTP response needs
    assert page["rows"][0] == ["98765432109876543210", "nan"]
    csv_file = tmp_path / "rows.csv"
    csv_file.write_text("id,score\n123456789012345678,inf\n7,1.5\n")
    page = query_table(read_table(csv_file))
    json.dumps(page, allow_nan=False)
    assert page["rows"] == [["123456789012345678", "inf"], [7, 1.5]]


# --------------------------------------------------------------------------- #
# M52 + scripts
# --------------------------------------------------------------------------- #

def _spawn_detached(code: str, *args: str) -> int:
    """A process that is not our child (reparented): its exit is reaped by the system, as for the engine."""
    out = subprocess.run(["bash", "-c", 'nohup "$@" >/dev/null 2>&1 & echo $!', "spawn", sys.executable, "-c", code, *args],
                         capture_output=True, text=True, check=True).stdout
    return int(out.strip())


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    status = Path(f"/proc/{pid}/stat")
    return not (status.exists() and status.read_text().split(")")[-1].split()[0] == "Z")


@pytest.mark.skipif(not Path("/proc").exists(), reason="needs /proc")
def test_stop_script_waits_kills_stubborn_engine_and_ignores_stale_pids(tmp_path):
    data_dir = tmp_path / "staging data"
    run_dir = data_dir / "run"
    run_dir.mkdir(parents=True)
    config = tmp_path / "staging.yaml"
    config.write_text(f"paths:\n  data_dir: {data_dir}\n")
    stubborn = _spawn_detached("import signal, time\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\ntime.sleep(60)",
                               "engine.main")
    unrelated = _spawn_detached("import time\ntime.sleep(60)", "something-else")
    try:
        time.sleep(0.3)
        (run_dir / "engine.pid").write_text(str(stubborn))
        (run_dir / "interface.pid").write_text(str(unrelated))       # stale PID reused by another process
        result = subprocess.run(["bash", str(PROJECT_ROOT / "scripts" / "launch" / "stop_carlegid.sh")], capture_output=True,
                                text=True, timeout=60,
                                env={**os.environ, "CARLEGID_CONFIG": str(config), "CARLEGID_PYTHON": sys.executable,
                                     "CARLEGID_STOP_TIMEOUT": "1", "CARLEGID_STOP_FORCE": "1"})
        assert "engine did not stop within 1s: killed" in result.stdout, result.stdout + result.stderr
        assert "another process" in result.stdout
        assert not _alive(stubborn) and _alive(unrelated)
        assert not (run_dir / "engine.pid").exists()
    finally:
        for pid in (stubborn, unrelated):
            try:
                os.kill(pid, 9)
            except OSError:
                pass


def test_shell_scripts_parse():
    for name in ("launch/start_carlegid.sh", "launch/stop_carlegid.sh", "launch/open_carlegid.sh", "install/ollama_tuning.sh"):
        subprocess.run(["bash", "-n", str(PROJECT_ROOT / "scripts" / name)], check=True)


def test_ollama_tuning_sudo_hint_survives_spaces(tmp_path):
    folder = tmp_path / "with space"
    folder.mkdir()
    script = folder / "ollama_tuning.sh"
    script.write_text((PROJECT_ROOT / "scripts" / "install" / "ollama_tuning.sh").read_text())
    if os.geteuid() == 0:
        pytest.skip("running as root: no sudo hint")
    result = subprocess.run(["bash", str(script), "--method", "snap", "--keep-alive", "1 h"], capture_output=True, text=True)
    hint = next(line for line in result.stdout.splitlines() if line.strip().startswith("sudo "))
    assert "with\\ space/ollama_tuning.sh" in hint and "1\\ h" in hint


# --------------------------------------------------------------------------- #
# run_eval grading, coding bench events
# --------------------------------------------------------------------------- #

def test_eval_integer_grading_does_not_pass_wrong_answers():
    from tests.support.script_folders import add_script_folders
    add_script_folders("bench", "eval")
    import run_eval

    integer = run_eval.extract_integer
    assert integer("Answer: 3.5") == "3.5" != "3"
    assert integer("Answer: 42 = 6*7") == "42"
    assert integer("Answer: m+n = 256+37 = 293") == "293"
    assert integer("Answer: 3.0") == "3"
    assert integer("Answer: $\\boxed{17}$") == "17"
    assert integer("pi is about 3.14") == "3.14"


def test_coding_bench_logs_the_permission_tool():
    from tests.support.script_folders import add_script_folders
    add_script_folders("bench", "eval")
    import run_coding_bench

    event = {"type": "permission_request", "request_id": "r1", "tool": "write_file"}
    assert run_coding_bench._compact_event(event)["tool"] == "write_file"


# --------------------------------------------------------------------------- #
# Long-term memory: names per user, migration of the old UNIQUE constraint, mirror flush lock
# --------------------------------------------------------------------------- #

def test_memory_names_are_unique_per_user(tmp_path):
    from engine.memory.long_term_memory import LongTermMemory

    database = Database(tmp_path / "carlegid.db")
    try:
        memory = LongTermMemory(database, _Embeddings(4), "m")
        memory._embeddings_available = False
        a = asyncio.run(memory.save("blue", "favourite colour", name="favourite-colour", user_id="alice"))
        b = asyncio.run(memory.save("green", "favourite colour", name="favourite-colour", user_id="bob"))
        assert a["name"] == b["name"] == "favourite-colour"
        again = asyncio.run(memory.save("dark green", "favourite colour", name="favourite-colour", user_id="bob"))
        assert again["id"] == b["id"] and len(memory.list_all("bob")) == 1
        with pytest.raises(sqlite3.IntegrityError):
            with database.transaction() as conn:
                conn.execute("INSERT INTO memories (id, name, description, content, user_id, created_at, updated_at) "
                             "VALUES ('dup', 'favourite-colour', 'd', 'c', 'bob', 'x', 'x')")
    finally:
        database.close()


@pytest.mark.single_file_db
def test_old_global_unique_memory_names_are_migrated(tmp_path):
    from engine.storage import database as database_module

    old_schema = database_module.SCHEMA.replace(
        "name                   TEXT NOT NULL,             -- kebab-case slug, used in [[name]] links (unique per user)",
        "name                   TEXT UNIQUE NOT NULL,")
    assert old_schema != database_module.SCHEMA
    db_file = tmp_path / "old.db"
    raw = sqlite3.connect(db_file)
    raw.executescript(old_schema)
    raw.execute("INSERT INTO memories (id, name, description, content, user_id, created_at, updated_at) "
                "VALUES ('m1', 'favourite-colour', 'colour', 'blue', 'alice', 'x', 'x')")
    raw.commit()
    raw.close()
    database = Database(db_file)
    try:
        assert not [r for r in database.query("PRAGMA index_list(memories)") if r[3] == "u"]
        with database.transaction() as conn:
            conn.execute("INSERT INTO memories (id, name, description, content, user_id, created_at, updated_at) "
                         "VALUES ('m2', 'favourite-colour', 'colour', 'green', 'bob', 'x', 'x')")
        found = database.query("SELECT m.id FROM memories_fts f JOIN memories m ON m.rowid = f.rowid "
                               "WHERE memories_fts MATCH 'blue OR green' ORDER BY m.id")
        assert [r["id"] for r in found] == ["m1", "m2"]            # the full-text index survived the rebuild
        triggers = {r["name"] for r in database.query("SELECT name FROM sqlite_master WHERE type = 'trigger'")}
        assert {"memories_ai", "memories_ad", "memories_au"} <= triggers
    finally:
        database.close()
    Database(db_file).close()                                          # a second start is a no-op


def test_mirror_flushes_of_one_user_never_overlap(tmp_path):
    from engine.memory.long_term_memory import LongTermMemory

    database = Database(tmp_path / "carlegid.db")
    try:
        memory = LongTermMemory(database, _Embeddings(4), "m", mirror_dir=tmp_path / "mirror")
        active, peak = [0], [0]

        def slow_flush(user_id):
            active[0] += 1
            peak[0] = max(peak[0], active[0])
            time.sleep(0.05)
            active[0] -= 1
        memory._flush_mirror_user_locked = slow_flush
        threads = [threading.Thread(target=memory._flush_mirror_user, args=("alice",)) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert peak[0] == 1
    finally:
        database.close()


# --------------------------------------------------------------------------- #
# Telegram poller, MCP catalog file
# --------------------------------------------------------------------------- #

def test_telegram_poller_survives_unexpected_errors(services, monkeypatch):
    from engine.integrations import telegram_bridge

    monkeypatch.setattr(telegram_bridge, "ERROR_BACKOFF_S", (0,))
    bridge = telegram_bridge.TelegramBridge(services, None, api_factory=lambda token: None)
    # menu and held_notices: the fields fetch() reads since the command menu and the held task notices (2026-12-14);
    # without them every poll failed before get_updates and, with no backoff, the loop never ended
    state = SimpleNamespace(enabled=True, paired=True, pairing_pending=False, offset=0, last_error=None,
                            menu={}, held_notices=[])
    monkeypatch.setattr(bridge, "load_state", lambda: state)
    recorded = []
    monkeypatch.setattr(bridge, "save_state", lambda s: recorded.append(s.last_error))
    calls = []

    class Api:
        async def get_updates(self, offset, timeout):
            calls.append(offset)
            if len(calls) == 1:
                raise ValueError("bad JSON from a proxy")
            if len(calls) == 2:
                return [{"update_id": 1}, {"update_id": 2}]
            raise asyncio.CancelledError
    processed = []

    async def process_update(update):
        processed.append(update["update_id"])
        if update["update_id"] == 1:
            raise RuntimeError("broken update")
    bridge._api = Api()
    monkeypatch.setattr(bridge, "process_update", process_update)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(bridge._poll_loop())
    assert len(calls) == 3 and processed == [1, 2] and any("ValueError" in (error or "") for error in recorded)
    assert state.last_error == ""                       # the next poll worked: the error is no longer shown


def test_mcp_catalog_file_is_private_and_replaced_atomically(tmp_path):
    from engine.integrations.mcp_catalog import McpConfigStore

    target = tmp_path / "mcp" / "servers.json"
    store = McpConfigStore(target)
    store.add("github", {"command": "npx", "env": {"TOKEN": "secret"}})
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    store.add("other", {"command": "npx"})
    assert set(store.load()) == {"github", "other"}
    assert [p.name for p in target.parent.iterdir()] == ["servers.json"]          # no temporary file left


def test_calendar_route_gives_remote_events_only_to_the_owner(isolated_settings, monkeypatch):
    from fastapi.testclient import TestClient

    from engine.main import create_app
    from engine.assistant.personal.calendar_store import CalendarStore

    remote = [{"id": "caldav:1", "title": "Owner's remote", "start_at": "2999-01-01T09:00:00+00:00", "end_at": "",
               "location": "", "source": "caldav"}]
    monkeypatch.setattr(CalendarStore, "_remote_events", lambda self, start, end: list(remote))
    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        assert [e["id"] for e in local.get("/api/calendar/events").json()] == ["caldav:1"]
        local.post("/api/auth/register", json={"username": "owner", "password": "segreta123-test-passphrase"})
        token = local.post("/api/auth/register", json={"username": "mario", "password": "segreta123-test-passphrase"}).json()["token"]
        network = TestClient(app, client=("192.168.1.50", 50000))           # same running app, from the network
        response = network.get("/api/calendar/events", headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 200, response.text
        assert response.json() == []
