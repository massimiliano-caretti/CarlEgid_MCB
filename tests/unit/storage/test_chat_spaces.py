"""
Chat spaces (engine/storage/chat_spaces.py, space_schema.py, space_ids.py): a chat database per interlocutor behind a
router with Database's API. Switching spaces, one shared lock, a generation that a switch never changes, each_space(),
the default space's schema copied to a new space (columns of later steps and tables of the stores included), a later
numbered step reaching a space opened after it, a schema change made in one space reaching the others, the joins
with the framework's tables from any space; and the conversation_imports and workflow_examples fixes (main_migrations
steps 20 and 22).
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.core import persons
from engine.core.ids import new_id, utc_now_iso
from engine.storage import chat_spaces as chat_spaces_module, database as database_module, space_ids, space_schema
from engine.storage.chat_spaces import CHAT_SPACE, ChatSpaces, chat_space
from engine.storage.conversation_import import import_conversation, imported_ids
from engine.storage.conversation_store import ConversationStore
from engine.storage.database import Database
from engine.storage.main_migrations import MAIN_STEPS
from engine.storage.migrations import Step, add_columns, user_version

USER = "a1b2c3d4e5f6"


def _spaces(tmp_path: Path) -> ChatSpaces:
    database = Database(tmp_path / "chat_history.sqlite3", tmp_path / "main_person" / "conversations.sqlite3")
    with database.transaction() as conn:
        conn.execute("INSERT OR IGNORE INTO users (id, username, display_name, password_hash, created_at) VALUES "
                     "(?, 'some.user', 'Some User', 'x', ?)", (USER, utc_now_iso()))
    return ChatSpaces(database, tmp_path, space_ids.person_space("main-id"))


def _columns(connection, table: str) -> list[str]:
    return [row[1] for row in connection.execute(f"PRAGMA person.table_info({table})")]


@pytest.fixture()
def spaces(tmp_path):
    router = _spaces(tmp_path)
    yield router
    router.close()


CarlEgid = space_ids.system_space(USER)


# -- the router -------------------------------------------------------------------------------------------------------

def test_without_a_space_everything_is_the_default_space(spaces):
    assert CHAT_SPACE.get() is None and spaces.current is spaces.default
    assert spaces.space == space_ids.person_space("main-id")
    assert spaces.spaces() == [spaces.default_space]          # no registry row: only the default space


def test_a_space_keeps_its_own_chats_in_its_own_file(spaces, tmp_path):
    store = ConversationStore(spaces)
    in_default = store.create_conversation(title="default chat")["id"]
    with chat_space(CarlEgid):
        in_system = store.create_conversation(title="system chat")["id"]
        assert store.get_conversation(in_default) is None and store.get_conversation(in_system)
        assert spaces.person_file == persons.system_conversations_file(tmp_path, "some.user", USER)
        assert spaces.person_file.parent.parent.name == "some.user_a1b2c3d4"
    assert store.get_conversation(in_system) is None and store.get_conversation(in_default)
    assert CHAT_SPACE.get() is None


def test_one_lock_for_every_space_and_a_switch_keeps_the_generation(spaces):
    before = spaces.generation
    carlegid = spaces.open(CarlEgid)
    assert carlegid is not spaces.default and carlegid.lock is spaces.default.lock is spaces.lock
    with chat_space(CarlEgid):
        assert spaces.generation == before
    spaces.generation += 1                               # what a restore does
    assert spaces.generation == before + 1 and spaces.default.generation == 1


def test_each_space_visits_the_registered_spaces_and_restores_the_space(spaces):
    store = ConversationStore(spaces)
    with chat_space(CarlEgid):
        chat = store.create_conversation(title="system chat")["id"]
    space_ids.register(spaces, chat, CarlEgid)
    assert space_ids.space_of(spaces, chat) == CarlEgid
    seen = {space: [row["title"] for row in spaces.query("SELECT title FROM conversations")]
            for space in spaces.each_space()}
    assert seen == {spaces.default_space: [], CarlEgid: ["system chat"]}
    assert CHAT_SPACE.get() is None


def test_a_person_space_is_her_folder_and_an_unknown_one_the_default(spaces, tmp_path):
    folder = persons.create(tmp_path, persons.Person(id="friend-id", role="friend", first_name="Leo",
                                                     last_name="Example", born="2026-01-01", gender="masculine"))
    friend = spaces.open(space_ids.person_space("friend-id"))
    assert friend.person_file == persons.layout(folder, "friend-id").conversations_file
    assert spaces.open(space_ids.person_space("nobody")) is spaces.default
    with pytest.raises(ValueError):
        spaces.open("somewhere:else")


def test_a_renamed_account_keeps_its_system_folder(tmp_path):
    first = persons.system_conversations_file(tmp_path, "old.name", USER)
    first.parent.mkdir(parents=True)
    assert persons.system_conversations_file(tmp_path, "new.name", USER) == first


@pytest.mark.single_file_db
def test_one_file_has_one_space(tmp_path):
    router = ChatSpaces(Database(tmp_path / "single.sqlite3"), tmp_path, space_ids.person_space("main-id"))
    try:
        assert not router.enabled and router.open(CarlEgid) is router.default
        assert router.spaces() == [router.default_space]
    finally:
        router.close()


def test_a_space_is_never_opened_inside_another_spaces_transaction(spaces):
    with pytest.raises(RuntimeError):
        with spaces.transaction() as conn:
            conn.execute("UPDATE users SET display_name = 'x'")
            spaces.open(CarlEgid)


# -- the schema of a new space ----------------------------------------------------------------------------------------

def test_a_new_space_copies_the_default_spaces_current_schema(spaces):
    from engine.agents.runs.task_store import TaskStore

    TaskStore(spaces)                                      # a store's own person tables, made after SCHEMA
    carlegid = spaces.open(CarlEgid)
    source, target = space_schema.objects(spaces.default._connection), space_schema.objects(carlegid._connection)
    assert set(target) == set(source) and "task_runs" in target and "conversation_imports" in target
    for name, (kind, _, _) in source.items():
        if kind == "table":
            assert _columns(carlegid._connection, name) == _columns(spaces.default._connection, name), name
    assert "participants" in _columns(carlegid._connection, "conversations")     # a column of a later step
    assert space_schema.space_version(carlegid._connection) == len(MAIN_STEPS)


def test_the_full_text_index_and_the_joins_with_the_framework_work_in_a_space(spaces):
    store = ConversationStore(spaces)
    with chat_space(CarlEgid):
        chat = store.create_conversation(title="system chat", user_id=USER)["id"]
        store.add_message(chat, "user", "a distinctive pineapple word")
        hits = spaces.query("SELECT rowid FROM messages_fts WHERE messages_fts MATCH 'pineapple'")
        joined = spaces.query("SELECT users.username FROM conversations JOIN users ON users.id = "
                              "conversations.user_id WHERE conversations.id = ?", (chat,))
        assert spaces.message_fts
    assert len(hits) == 1 and joined[0]["username"] == "some.user"


def test_a_schema_change_in_one_space_reaches_the_others(spaces):
    from engine.agents.virtual_context.archive import SessionArchive

    carlegid = spaces.open(CarlEgid)
    with chat_space(CarlEgid):
        SessionArchive(spaces)._ensure()                   # tables made on first use, in the current space
    assert "vc_items" in space_schema.objects(spaces.default._connection)
    with spaces.transaction() as conn:                     # a column added in the default space
        add_columns(conn, {"conversations": [("later_column", "TEXT NOT NULL DEFAULT ''")]})
    assert "later_column" in _columns(carlegid._connection, "conversations")


def test_a_later_numbered_step_reaches_a_space_opened_after_it(tmp_path, monkeypatch):
    router = _spaces(tmp_path)
    with chat_space(CarlEgid):
        chat = ConversationStore(router).create_conversation(title="kept")["id"]
    router.close()

    def later(connection):
        add_columns(connection, {"conversations": [("later_flag", "TEXT")]})
        connection.execute("UPDATE conversations SET later_flag = 'done' WHERE later_flag IS NULL")

    steps = (*MAIN_STEPS, Step(len(MAIN_STEPS) + 1, "a later step", later))
    monkeypatch.setattr(database_module, "MAIN_STEPS", steps)
    monkeypatch.setattr(chat_spaces_module, "MAIN_STEPS", steps)
    router = _spaces(tmp_path)
    try:
        assert user_version(router.default._connection) == len(steps)
        carlegid = router.open(CarlEgid)
        assert space_schema.space_version(carlegid._connection) == len(steps)
        with chat_space(CarlEgid):
            assert router.query("SELECT later_flag FROM conversations WHERE id = ?", (chat,))[0][0] == "done"
    finally:
        router.close()


# -- the switch -------------------------------------------------------------------------------------------------------

def test_the_container_passes_the_router_only_with_the_switch(tmp_path):
    from engine.app.container import _chat_database
    from engine.core.settings.root import PathSettings

    paths = PathSettings(data_dir=tmp_path)
    for switch, kind in ((False, Database), (True, ChatSpaces)):
        database = _chat_database(SimpleNamespace(paths=paths, storage=SimpleNamespace(chat_spaces=switch)))
        try:
            assert type(database) is kind
        finally:
            database.close()


# -- conversation_imports with the chats (step 20) --------------------------------------------------------------------

def test_an_import_is_written_beside_the_chats(tmp_path):
    database = Database(tmp_path / "chat_history.sqlite3", tmp_path / "person.sqlite3")
    try:
        made = import_conversation(database, source="tool", original_id="s1", title="imported", user_id=None,
                                   messages=[{"role": "user", "content": "hello"}])
        assert made and imported_ids(database, "tool") == {"s1": made}
        assert import_conversation(database, source="tool", original_id="s1", title="again", user_id=None,
                                   messages=[]) is None
        assert database.query("SELECT 1 FROM person.sqlite_master WHERE name = 'conversation_imports'")
        assert not database.query("SELECT 1 FROM main.sqlite_master WHERE name = 'conversation_imports'")
    finally:
        database.close()


def test_the_misplaced_imports_table_moves_to_the_persons_file(tmp_path):
    framework, person = tmp_path / "chat_history.sqlite3", tmp_path / "person.sqlite3"
    database = Database(framework, person)
    chat = ConversationStore(database).create_conversation(title="chat")["id"]
    database.close()
    with closing(sqlite3.connect(person)) as connection:            # the shape of before step 20
        connection.execute("DROP TABLE conversation_imports")
        connection.commit()
    with closing(sqlite3.connect(framework)) as connection:
        connection.execute("CREATE TABLE conversation_imports (source TEXT NOT NULL, original_id TEXT NOT NULL, "
                           "conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE, "
                           "imported_at TEXT NOT NULL, PRIMARY KEY (source, original_id))")
        connection.execute("INSERT INTO conversation_imports VALUES ('tool', 's0', ?, ?)", (chat, utc_now_iso()))
        connection.execute("PRAGMA user_version = 19")
        connection.commit()
    database = Database(framework, person)
    try:
        assert imported_ids(database, "tool") == {"s0": chat}
        assert not database.query("SELECT 1 FROM main.sqlite_master WHERE name = 'conversation_imports'")
        assert import_conversation(database, source="tool", original_id=new_id(), title="t", user_id=None,
                                   messages=[])
    finally:
        database.close()


# -- workflow_examples with the chats (step 22) -----------------------------------------------------------------------

def test_the_workflow_examples_are_written_beside_the_chats(tmp_path):
    from engine.agents.tool_choice.workflow_examples import WorkflowExampleStore

    database = Database(tmp_path / "chat_history.sqlite3", tmp_path / "person.sqlite3")
    try:
        chat = ConversationStore(database).create_conversation(title="coding")["id"]
        store = WorkflowExampleStore(database)
        store.add(None, chat, None, "fix the parser", ["1. read parser.py"], "m", "e", [1.0, 0.0])
        assert store.count(None) == 1
        assert database.query("SELECT 1 FROM person.sqlite_master WHERE name = 'workflow_examples'")
        assert not database.query("SELECT 1 FROM main.sqlite_master WHERE name = 'workflow_examples'")
    finally:
        database.close()


def test_the_misplaced_workflow_examples_move_to_the_persons_file(tmp_path):
    from engine.agents.tool_choice.workflow_examples import SCHEMA, WorkflowExampleStore

    framework, person = tmp_path / "chat_history.sqlite3", tmp_path / "person.sqlite3"
    database = Database(framework, person)
    chat = ConversationStore(database).create_conversation(title="coding")["id"]
    database.close()
    with closing(sqlite3.connect(framework)) as connection:          # the shape of before step 22
        for statement in SCHEMA:
            connection.execute(statement)
        connection.execute("INSERT INTO workflow_examples (id, user_id, conversation_id, request, steps, "
                           "embedding_model, embedding, created_at) VALUES ('w1', NULL, ?, 'r', '[]', 'e', '[1]', ?)",
                           (chat, utc_now_iso()))
        connection.execute("PRAGMA user_version = 21")
        connection.commit()
    database = Database(framework, person)
    try:
        assert not database.query("SELECT 1 FROM main.sqlite_master WHERE tbl_name = 'workflow_examples'")
        assert database.query("SELECT 1 FROM person.sqlite_master WHERE name = 'idx_workflow_examples_user'")
        store = WorkflowExampleStore(database)
        assert store.count(None) == 1
        store.add(None, chat, None, "another task", ["1. edit a.py"], "m", "e", [0.0, 1.0])
        assert store.count(None) == 2
    finally:
        database.close()
