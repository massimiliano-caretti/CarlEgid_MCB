"""
Defects found by the line-by-line review of the core / storage / scheduler / maintenance slice: each test failed
before its fix.
"""

from __future__ import annotations


def test_an_unknown_setting_is_named_in_the_error():
    import pytest

    from engine.core.settings import _build_settings, unknown_keys

    with pytest.raises(ValueError, match=r"agent\.max_stepz") as raised:
        _build_settings({"agent": {"max_stepz": 3}, "integrations": {"anything": {"goes": 1}}})
    assert "integrations" not in str(raised.value)               # free mappings accept any key
    assert unknown_keys({"agnet": {}}) == (["agnet"], [])
    assert _build_settings({"agnet": {"x": 1}}).agent.max_steps > 0    # an unknown section is only a warning


def test_the_shipped_configuration_has_no_unknown_key():
    from engine.core.settings import DEFAULT_CONFIG_PATH, unknown_keys

    import yaml

    assert unknown_keys(yaml.safe_load(DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))) == ([], [])


def test_launcher_reads_the_local_overlay_like_the_engine(tmp_path, monkeypatch):
    """server.lan_access set in settings.local.yaml (as the template suggests) must give the launcher the https URL."""
    from engine import launch

    settings = tmp_path / "settings.yaml"
    settings.write_text("server:\n  interface_port: 9999\n", encoding="utf-8")
    (tmp_path / "settings.local.yaml").write_text("server:\n  lan_access: true\n", encoding="utf-8")
    monkeypatch.delenv("CARLEGID_LOCAL_CONFIG", raising=False)
    monkeypatch.setenv("CARLEGID_CONFIG", str(settings))
    assert launch.interface_url(launch.load_config()) == "https://127.0.0.1:9999"


# ---------------------------------------------------------------------------
# Storage
# ---------------------------------------------------------------------------

import os  # noqa: E402
import shutil  # noqa: E402
from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

from engine.storage.canvas_store import CanvasStore  # noqa: E402
from engine.storage.conversation_store import ConversationStore  # noqa: E402
from engine.storage.database import Database  # noqa: E402
from engine.storage.file_store import FileStore  # noqa: E402
from engine.storage.share_store import ShareStore  # noqa: E402
from engine.storage.trash import Trash  # noqa: E402


@pytest.fixture
def database(tmp_path):
    db = Database(tmp_path / "db.sqlite3")
    yield db
    db.close()


def test_a_racing_second_save_of_the_same_message_updates_instead_of_failing(database, monkeypatch):
    """The duplicate check used to run before (outside) the insert transaction: a save racing in between failed."""
    store = ConversationStore(database)
    chat = store.create_conversation()
    store.add_message(chat["id"], "assistant", "partial", message_id="m1")
    real_query = database.query

    def racing_query(sql, params=()):               # the other save inserted the row right after this check
        return [] if sql.startswith("SELECT conversation_id, role FROM messages") else real_query(sql, params)

    monkeypatch.setattr(database, "query", racing_query)
    saved = store.add_message(chat["id"], "assistant", "final", message_id="m1")
    assert saved["content"] == "final"
    assert [m["content"] for m in store.list_messages(chat["id"])] == ["final"]


def test_chat_search_treats_percent_and_underscore_literally(database):
    store = ConversationStore(database)
    hit, miss = store.create_conversation(title="Discount 50%"), store.create_conversation(title="Discount 500")
    for chat in (hit, miss):
        store.add_message(chat["id"], "user", "hello")
    assert [c["id"] for c in store.list_conversations(search="50%")] == [hit["id"]]
    assert store.list_conversations(search="a_b") == []


def test_file_names_keep_their_whole_stem_when_numbered(database, tmp_path):
    files = FileStore(database, tmp_path / "files")
    first = files.save_bytes("chat1", "report__final.txt", b"1")
    second = files.save_bytes("chat1", "report__final.txt", b"2")
    assert (first["name"], second["name"]) == ("report__final.txt", "report__final__1.txt")


def test_two_uploads_racing_for_one_name_never_overwrite_each_other(database, tmp_path, monkeypatch):
    files = FileStore(database, tmp_path / "files")
    real_unique = files._unique_path
    calls = []

    def racing_unique(directory, name):
        path = real_unique(directory, name)
        if not calls:                                 # another upload takes the same name right after the check
            path.write_bytes(b"other upload")
        calls.append(path)
        return path

    monkeypatch.setattr(files, "_unique_path", racing_unique)
    info = files.save_bytes("chat1", "photo.jpg", b"mine")
    assert Path(info["path"]).read_bytes() == b"mine"
    assert (Path(info["path"]).parent / "photo.jpg").read_bytes() == b"other upload"


def test_trash_keeps_the_full_copy_when_the_cross_device_removal_stops_halfway(tmp_path, monkeypatch):
    """Copy across file systems, then the removal of the original fails midway: the copy was deleted with it."""
    folder = tmp_path / "work"
    (folder / "sub").mkdir(parents=True)
    (folder / "a.txt").write_text("A")
    (folder / "sub" / "b.txt").write_text("B")
    trash = Trash(tmp_path / "trash")
    real_rename, real_rmtree = os.rename, shutil.rmtree

    def cross_device(source, target):
        if Path(source) == folder:
            raise OSError(18, "Invalid cross-device link")
        return real_rename(source, target)

    def partial_rmtree(path, *args, **kwargs):
        if Path(path) == folder:
            (folder / "a.txt").unlink()               # part of the original is gone, then the removal fails
            raise PermissionError("read-only subfolder")
        return real_rmtree(path, *args, **kwargs)

    monkeypatch.setattr("engine.storage.trash.os.rename", cross_device)
    monkeypatch.setattr("engine.storage.trash.shutil.rmtree", partial_rmtree)
    assert trash.keep(folder, reason="test") is None
    entries = trash.list()
    assert len(entries) == 1 and "partial_removal" in entries[0]["extra"]
    payload = tmp_path / "trash" / entries[0]["day"] / entries[0]["id"] / "payload" / Path(*folder.parts[1:])
    assert (payload / "a.txt").read_text() == "A" and (payload / "sub" / "b.txt").read_text() == "B"


def test_trash_entry_file_is_written_atomically(tmp_path, monkeypatch):
    trash = Trash(tmp_path / "trash")
    victim = tmp_path / "f.txt"
    victim.write_text("x")
    replaced = []
    real_replace = os.replace
    monkeypatch.setattr("engine.storage.trash.os.replace", lambda a, b: (replaced.append(Path(b).name), real_replace(a, b)))
    assert trash.keep(victim) is not None
    assert replaced == ["entry.json"]


def test_two_canvas_saves_from_the_same_version_get_consecutive_numbers(database, monkeypatch):
    canvas = CanvasStore(database)
    chat = ConversationStore(database).create_conversation()
    document = canvas.create(chat["id"], None, "Doc", "v1")
    stale = canvas.get(document["id"])
    monkeypatch.setattr(canvas, "get", lambda document_id: stale if document_id == document["id"] else None)
    canvas.save(document["id"], "v2", "user")
    canvas.save(document["id"], "v3", "assistant")       # used to reuse number 2 and fail on UNIQUE
    monkeypatch.undo()
    assert [v["number"] for v in canvas.versions(document["id"])] == [3, 2, 1]
    assert canvas.get(document["id"])["content"] == "v3"


def test_a_racing_share_link_creation_returns_the_existing_link(database, monkeypatch):
    conversations = ConversationStore(database)
    chat = conversations.create_conversation()
    shares = ShareStore(database)
    first = shares.create(chat["id"], None)
    monkeypatch.setattr(shares, "token_for", lambda conversation_id: None)   # the check ran before the other insert
    assert shares.create(chat["id"], None) == first


# ---------------------------------------------------------------------------
# Backups
# ---------------------------------------------------------------------------

import zipfile  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from engine.maintenance import backup_manager as backup_module  # noqa: E402


def _backups(tmp_path, database):
    data = tmp_path / "data"
    paths = SimpleNamespace(data_dir=data, memory_dir=data / "memory")
    return backup_module.BackupManager(SimpleNamespace(paths=paths, backup=SimpleNamespace(encrypt=False)), database)


def test_a_backup_cut_halfway_never_counts_as_the_newest_one(tmp_path, database, monkeypatch):
    manager = _backups(tmp_path, database)

    def disk_full(self, *args, **kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(zipfile.ZipFile, "write", disk_full)
    with pytest.raises(OSError):
        manager.create_backup()
    assert manager.list_backups() == [] and manager.is_due()
    assert list(manager.backup_dir.iterdir()) == []                     # no partial file left behind


def test_restoring_an_archive_without_a_usable_database_changes_nothing(tmp_path, database):
    manager = _backups(tmp_path, database)
    ConversationStore(database).create_conversation(title="keep me")
    for name, content in (("carlegid_20200101_000000.zip", None), ("carlegid_20200102_000000.zip", b"not sqlite")):
        with zipfile.ZipFile(manager.backup_dir / name, "w") as archive:
            archive.writestr("personas.json", "{}")
            if content is not None:
                archive.writestr("chat_history.sqlite3", content)
        with pytest.raises(backup_module.BackupArchiveError):
            manager.restore_backup(name)
    (manager.backup_dir / "carlegid_20200103_000000.zip").write_bytes(b"not a zip")
    with pytest.raises(backup_module.BackupCryptoError):                 # the route answers 409, not 500
        manager.restore_backup("carlegid_20200103_000000.zip")
    assert [c["title"] for c in database.query("SELECT title FROM conversations")] == ["keep me"]
    assert len(manager.list_backups()) == 3                             # no safety backup was even needed


def test_the_operations_view_shows_the_three_newest_backups(tmp_path):
    import asyncio

    from engine.maintenance import doctor

    newest_first = [{"name": f"carlegid_2020010{day}_000000.zip"} for day in (5, 4, 3, 2, 1)]

    async def resources():
        return {}

    services = SimpleNamespace(
        memory_planner=SimpleNamespace(resources=resources), users=SimpleNamespace(list_users=lambda: []),
        ollama=SimpleNamespace(), scheduler=None, database=SimpleNamespace(query=lambda *args: []), mcp=None,
        backups=SimpleNamespace(list_backups=lambda: newest_first, encryption=lambda: {}),
        settings=SimpleNamespace(server=SimpleNamespace(max_parallel_turns=1), paths=SimpleNamespace(data_dir=tmp_path)))
    view = asyncio.run(doctor.operations_view(services))
    assert view["backups"]["latest"] == newest_first[:3]


# ---------------------------------------------------------------------------
# Engine shutdown
# ---------------------------------------------------------------------------

def test_shutdown_runs_every_step_even_when_one_fails(monkeypatch):
    """A component that failed to stop used to skip the rest: memory files unwritten, database left open."""
    import asyncio

    from engine import main

    done: list[str] = []

    def sync(name):
        return lambda: done.append(name)

    def coro(name):
        async def run():
            done.append(name)
        return run

    async def broken():
        raise RuntimeError("channel stuck")

    services = SimpleNamespace(
        scheduler=SimpleNamespace(stop=coro("scheduler")), channels=SimpleNamespace(stop_all=broken),
        kernels=SimpleNamespace(shutdown=coro("kernels")), shells=SimpleNamespace(shutdown=coro("shells")),
        browsers=SimpleNamespace(shutdown=coro("browsers")), mcp=SimpleNamespace(stop=coro("mcp")),
        comfy_server=SimpleNamespace(stop=sync("comfy")), llamacpp=None, steering=None,
        ollama=SimpleNamespace(aclose=coro("ollama")), long_term_memory=SimpleNamespace(flush_mirror=sync("memory")),
        database=SimpleNamespace(close=sync("database")))
    runner = SimpleNamespace(shutdown=coro("turns"))
    monkeypatch.setattr("engine.domains.computing.julia.session.shutdown_all", coro("julia"))
    monkeypatch.setattr("engine.coding.lsp.shutdown_all", coro("lsp"))
    asyncio.run(main.shutdown_services(services, runner))
    assert done == ["scheduler", "turns", "kernels", "julia", "shells", "browsers", "lsp", "mcp", "comfy", "ollama",
                    "memory", "database"]


# ---------------------------------------------------------------------------
# Scheduler
# ---------------------------------------------------------------------------

def test_a_batch_result_never_overwrites_a_file_it_did_not_write(tmp_path, monkeypatch):
    from engine.assistant.scheduler.batch_jobs import BatchJobRunner

    source_dir, out_dir = tmp_path / "in", tmp_path / "out"
    source_dir.mkdir()
    out_dir.mkdir()
    source = source_dir / "notes.txt"
    users_file = out_dir / "notes.summarize.md"
    users_file.write_text("the user's own notes", encoding="utf-8")
    runner = BatchJobRunner.__new__(BatchJobRunner)
    runner.store = SimpleNamespace(files=lambda job_id: [{"path": str(source)}])
    monkeypatch.setattr(runner, "_output_dir", lambda job: out_dir)
    job = {"id": "j1", "folder": str(source_dir), "preset": "summarize"}
    written = runner._write_output(job, source, "summary")
    assert users_file.read_text(encoding="utf-8") == "the user's own notes"
    assert written == out_dir / "notes.summarize (2).md"
    assert runner._write_output(job, source, "summary v2", str(written)) == written   # a retry rewrites its own output
    assert written.read_text(encoding="utf-8").strip() == "summary v2"


# ---------------------------------------------------------------------------
# SQLite tools
# ---------------------------------------------------------------------------

def test_the_read_only_connection_that_falls_back_to_immutable_closes_the_first_one(tmp_path, monkeypatch):
    import sqlite3

    from engine.formats.sqlite import guard

    database_file = tmp_path / "x.db"
    sqlite3.connect(database_file).close()
    opened = []
    real_connect = sqlite3.connect

    def recording_connect(*args, **kwargs):
        connection = real_connect(*args, **kwargs)
        opened.append(connection)
        return connection

    real_harden, calls = guard._harden, []

    def failing_once(connection, deadline):
        calls.append(connection)
        if len(calls) == 1:
            raise sqlite3.OperationalError("unable to open the -shm file")
        real_harden(connection, deadline)

    monkeypatch.setattr(guard.sqlite3, "connect", recording_connect)
    monkeypatch.setattr(guard, "_harden", failing_once)
    connection, _, note = guard.open_readonly(database_file, 5)
    try:
        assert "immutable" in note and len(opened) == 2
        with pytest.raises(sqlite3.ProgrammingError):              # the first connection was closed
            opened[0].execute("SELECT 1")
    finally:
        connection.close()


# ---------------------------------------------------------------------------
# Network
# ---------------------------------------------------------------------------

def test_a_url_with_an_invalid_port_is_refused_not_an_exception():
    import asyncio

    from engine.core.platform.network import check_public_url

    assert "port" in asyncio.run(check_public_url("http://example.com:99999/x"))


def test_the_system_time_zone_is_never_a_file_path(monkeypatch):
    """Windows (or a system without the /etc/localtime link): the path itself was returned as the time zone."""
    from engine.core.awareness import location_awareness

    monkeypatch.setattr(location_awareness.os.path, "realpath", lambda path: "C:/etc/localtime")
    monkeypatch.setattr(location_awareness.time, "tzname", ("CET", "CEST"))
    assert location_awareness._system_timezone() == "CET"
    monkeypatch.setattr(location_awareness.os.path, "realpath", lambda path: "/usr/share/zoneinfo/Europe/Rome")
    assert location_awareness._system_timezone() == "Europe/Rome"


def test_a_program_found_at_a_fixed_home_path_is_returned_expanded(tmp_path, monkeypatch):
    from engine.core.platform import program_paths

    program = tmp_path / "Apps" / "tool"
    program.parent.mkdir()
    program.write_text("#!/bin/sh\n")
    program.chmod(0o755)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("CARLEGID_PROGRAM_AUTODETECT", "1")
    monkeypatch.setattr(program_paths, "which_any", lambda *names: None)
    assert program_paths.find_installed(("tool",), fixed=("~/Apps/tool",)) == str(program)


# ---------------------------------------------------------------------------
# Personal data files
# ---------------------------------------------------------------------------

def test_a_url_or_uid_with_a_line_break_cannot_add_properties_to_a_written_vcard():
    from engine.formats.pim.vcard import parse_vcards, write_vcards

    text = write_vcards([{"name": "Ann Lee", "url": "https://a.example\r\nEMAIL:attacker@example.com",
                          "uid": "x\nTEL:+100"}])
    (contact,) = parse_vcards(text)
    assert contact.all("EMAIL") == [] and contact.all("TEL") == []
    assert contact.first("URL") == "https://a.exampleEMAIL:attacker@example.com"


def test_an_event_with_one_zoned_and_one_floating_time_is_a_clear_error():
    pytest.importorskip("icalendar")
    from engine.formats.pim.ics import CalendarError, write_calendar

    with pytest.raises(CalendarError, match="time zone"):
        write_calendar([{"summary": "Call", "start": "2026-10-12T09:30", "end": "2026-10-12T10:30Z"}])
