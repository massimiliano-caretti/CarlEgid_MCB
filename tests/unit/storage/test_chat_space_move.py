"""
The chat-space move (engine/maintenance/chat_space_move, scripts/dev/migrate_chat_spaces.py) on a synthetic data
folder: a main person with her account, a second account with a male person of its own. CarlEgid's coding chats
(the named one and the VS Code chat of the engine's log) leave the main person's file with every row tied to them and
the memories made in them; the second account's chat and ALL its memories go to its person; every other chat and
memory stays. The rows summed over the spaces are the same before and after, the full-text indexes follow, the
engine's router finds each chat in its space, and a second run moves nothing.
"""

from __future__ import annotations

import importlib.util
import json
import sqlite3
from contextlib import closing
from argparse import Namespace
from pathlib import Path

import pytest

from engine.agents.runs.task_store import TaskStore
from engine.core import persons
from engine.core.ids import utc_now_iso
from engine.maintenance.chat_space_move import checks, files, move, schema_map
from engine.storage import space_ids
from engine.storage.chat_spaces import chat_space
from engine.storage.conversation_store import ConversationStore

ROOT = Path(__file__).resolve().parents[3]
MAIN_USER, OTHER_USER = "aaaa1111bbbb2222", "cccc3333dddd4444"
MAIN, OTHER = "main-friend", "other-friend"
SPACE_MAIN, SPACE_OTHER = space_ids.person_space(MAIN), space_ids.person_space(OTHER)
SPACE_SYSTEM = space_ids.system_space(MAIN_USER)


def _script():
    spec = importlib.util.spec_from_file_location("migrate_chat_spaces", ROOT / "scripts/dev/migrate_chat_spaces.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _person(data: Path, person_id: str, owner: str, username: str, gender: str) -> None:
    persons.create(data, persons.Person(id=person_id, role="main", first_name=person_id.split("-")[0].title(),
                                        last_name="Example", born="2026-01-01", gender=gender, owner=owner),
                   persons.user_folder_name(username, owner))


def _memory(conn, memory_id: str, user: str | None, source: str | None, text: str) -> None:
    now = utc_now_iso()
    conn.execute("INSERT INTO memories (id, name, type, description, content, source_conversation_id, created_at, "
                 "updated_at, user_id) VALUES (?, ?, 'project', ?, ?, ?, ?, ?, ?)",
                 (memory_id, memory_id, text, text, source, now, now, user))


@pytest.fixture()
def data(tmp_path):
    data = tmp_path / "data"
    _person(data, MAIN, MAIN_USER, "first.user", "feminine")
    _person(data, OTHER, OTHER_USER, "second.user", "masculine")      # a male person: nothing depends on gender
    spaces = move.open_spaces(data, SPACE_MAIN)
    try:
        with spaces.transaction() as conn:
            for user, name in ((MAIN_USER, "first.user"), (OTHER_USER, "second.user")):
                conn.execute("INSERT INTO users (id, username, display_name, password_hash, created_at) VALUES "
                             "(?, ?, ?, 'x', ?)", (user, name, name, utc_now_iso()))
        store, tasks = ConversationStore(spaces), TaskStore(spaces)
        ids = {}
        for key, user, folder in (("named", None, "/code/a"), ("vscode", None, "/code/b"), ("person", MAIN_USER, None),
                                  ("other", OTHER_USER, None), ("guest", None, None)):
            chat = store.create_conversation(title=key, user_id=user)["id"]
            if folder:
                with spaces.transaction() as conn:
                    conn.execute("UPDATE conversations SET code_folder = ? WHERE id = ?", (folder, chat))
            store.add_message(chat, "user", f"the word {key}zebra in a request")
            store.add_message(chat, "assistant", f"an answer about {key}zebra")
            run = tasks.begin_run(chat, user, request_text="do it")
            tasks.write(run, parts={"plan": ["a step"]}, events=[{"seq": 0, "kind": "tool", "at": 1.0, "name": "read_file"}])
            ids[key] = chat
        with spaces.transaction() as conn:
            _memory(conn, "m-named", None, ids["named"], "made in the coding chat")
            _memory(conn, "m-guest", None, ids["guest"], "made in a guest chat")
            _memory(conn, "m-person", MAIN_USER, ids["person"], "the main account's")
            _memory(conn, "m-other-1", OTHER_USER, ids["other"], "the second account's")
            _memory(conn, "m-other-2", OTHER_USER, None, "the second account's, from nowhere")
    finally:
        spaces.close()
    (data / "logs").mkdir()
    (data / "logs" / "engine.log").write_text(
        f'INFO: 127.0.0.1:1 - "GET /api/editor/changes/{ids["vscode"]} HTTP/1.1" 200 OK\n'
        f'INFO: 127.0.0.1:1 - "GET /api/conversations/{ids["guest"]} HTTP/1.1" 200 OK\n', encoding="utf-8")
    return data, ids


def _args(data: Path, chat: str) -> Namespace:
    return Namespace(chat=[chat], no_editor_log=False, editor_log=str(data / "logs" / "engine.log"),
                     system_user="main")


def test_the_schema_map_reaches_every_table_of_a_chat(data):
    folder, _ = data
    with closing(files.read_only(persons.layout(persons.folders(folder)[MAIN], MAIN).conversations_file)) as connection:
        mapping = schema_map.build(connection, "main")
    assert {"messages", "task_runs", "task_events", "task_state", "conversation_imports"} <= set(mapping.links)
    assert mapping.links["task_events"].parent == "task_runs" and mapping.links["memory_versions"].root == "memories"
    assert mapping.order.index("conversations") < mapping.order.index("task_runs") < mapping.order.index("task_events")


def test_the_move_puts_each_chat_and_memory_in_its_space(data):
    folder, ids = data
    script = _script()
    before = checks.totals(files.space_files(folder)[1:])
    out = script.run(folder, SPACE_MAIN, _args(folder, ids["named"]))
    moves = out["plan"]["moves"]
    assert {chat.split(" ")[0] for chat in moves[SPACE_SYSTEM]["chats"]} == {ids["named"], ids["vscode"]}
    assert moves[SPACE_SYSTEM]["memories"] == 1 and moves[SPACE_OTHER]["memories"] == 2
    assert out["totals_equal"] and checks.totals(files.space_files(folder)[1:]) == before
    assert all(item["integrity"] == "ok" and all(item["fts"].values()) for item in out["checks"].values())

    spaces = move.open_spaces(folder, SPACE_MAIN)
    try:
        store, tasks = ConversationStore(spaces), TaskStore(spaces)
        listed = {chat["id"]: space for user in (None, MAIN_USER, OTHER_USER)
                  for space, chat in store.list_conversations(user_id=user, with_spaces=True)}
        expected = {"named": SPACE_SYSTEM, "vscode": SPACE_SYSTEM, "other": SPACE_OTHER, "person": SPACE_MAIN,
                    "guest": SPACE_MAIN}
        assert {key: listed[chat] for key, chat in ids.items()} == expected
        for key, space in expected.items():
            with chat_space(space):
                assert store.count_messages(ids[key]) == 2
                run = tasks.runs(ids[key])[0]
                assert tasks.events(run["id"]) and tasks.state(run["id"])
                assert spaces.query("SELECT count(*) AS n FROM messages_fts WHERE messages_fts MATCH ?",
                                    (f"{key}zebra",))[0]["n"] == 2
            if space != SPACE_MAIN:
                with chat_space(SPACE_MAIN):
                    assert store.get_conversation(ids[key]) is None
                    assert not spaces.query("SELECT 1 FROM messages_fts WHERE messages_fts MATCH ?", (f"{key}zebra",))
        held = {}
        for space in spaces.spaces():
            with chat_space(space):
                held[space] = {row["id"] for row in spaces.query("SELECT id FROM memories")}
        assert held == {SPACE_MAIN: {"m-guest", "m-person"}, SPACE_SYSTEM: {"m-named"},
                        SPACE_OTHER: {"m-other-1", "m-other-2"}}
    finally:
        spaces.close()

    again = script.run(folder, SPACE_MAIN, _args(folder, ids["named"]))
    assert again["result"] == "nothing to move" and checks.totals(files.space_files(folder)[1:]) == before


def test_a_conflict_in_the_target_moves_nothing(data):
    folder, ids = data
    files_by_space = move.prepare(folder, _plan(folder, ids))
    target = files_by_space[SPACE_SYSTEM]
    with closing(sqlite3.connect(target)) as connection:          # the same chat id already in the target
        connection.execute("INSERT INTO conversations (id, title, created_at, updated_at) VALUES (?, 'x', ?, ?)",
                           (ids["named"], utc_now_iso(), utc_now_iso()))
        connection.commit()
    before = checks.totals(files.space_files(folder)[1:])
    with pytest.raises(RuntimeError, match="already exists"):
        move.execute(folder / files.FRAMEWORK, _plan(folder, ids), files_by_space)
    assert checks.totals(files.space_files(folder)[1:]) == before
    with closing(sqlite3.connect(folder / files.FRAMEWORK)) as connection:
        assert connection.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert not connection.execute("SELECT 1 FROM chat_spaces").fetchall()


def test_the_dry_run_and_the_running_engine_guard_write_nothing(data, monkeypatch, capsys):
    folder, ids = data
    script = _script()
    before = {path: path.read_bytes() for path in files.space_files(folder)}
    base = ["migrate_chat_spaces.py", "--data", str(folder), "--person", MAIN, "--chat", ids["named"]]
    monkeypatch.setattr("sys.argv", base)
    assert script.main() == 0
    out = json.loads(capsys.readouterr().out)
    assert out["dry_run"] and out["totals_equal"] and out["rows_moved"]
    monkeypatch.setattr(script, "engine_answers", lambda port: True)
    monkeypatch.setattr("sys.argv", [*base, "--execute"])
    assert script.main() == 2
    assert {path: path.read_bytes() for path in files.space_files(folder)} == before
    assert not list((folder / "backups").glob("before_chat_spaces_*"))


def _plan(folder: Path, ids: dict):
    from engine.maintenance.chat_space_move import plan

    person_file = persons.layout(persons.folders(folder)[MAIN], MAIN).conversations_file
    with closing(files.read_only(folder / files.FRAMEWORK)) as connection:
        connection.execute("ATTACH DATABASE ? AS person", (str(person_file),))
        return plan.build(connection, folder, SPACE_MAIN, {ids["named"]}, folder / "logs" / "engine.log")
