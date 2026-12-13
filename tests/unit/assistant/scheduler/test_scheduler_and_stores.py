"""
Tests of the scheduler, the chat store (ownership, projects, temporary chats, versions),
the per-user long-term memory, the calendar.

The Italian texts (chat messages, titles, invalid schedule values) are sample data of an Italian user.
"""

from datetime import datetime, timedelta

import pytest

from engine.assistant.scheduler.schedule_rules import ScheduleError, next_run_after, validate_schedule


# --------------------------------------------------------------------------- #
# Scheduling rules
# --------------------------------------------------------------------------- #

def test_daily_and_weekly_rules():
    monday_morning = datetime(2026, 10, 5, 7, 0).astimezone()          # Monday
    assert next_run_after("daily", {"time": "08:30"}, monday_morning).hour == 8
    friday = next_run_after("weekly", {"time": "09:00", "weekdays": [4]}, monday_morning)
    assert friday.weekday() == 4 and friday.hour == 9
    after_time = monday_morning.replace(hour=10)
    assert next_run_after("daily", {"time": "08:30"}, after_time).day == 6


def test_once_and_interval_rules():
    now = datetime.now().astimezone()
    future = (now + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")
    assert next_run_after("once", {"at": future}, now) is not None
    assert next_run_after("once", {"at": "2020-01-01T10:00"}, now) is None
    assert next_run_after("interval", {"every_minutes": 30}, now) - now == timedelta(minutes=30)


@pytest.mark.parametrize("schedule_type, schedule", [
    ("daily", {"time": "25:00"}), ("weekly", {"time": "09:00", "weekdays": []}),
    ("interval", {"every_minutes": 1}), ("ogni tanto", {}), ("once", {"at": "domani"}),
])
def test_invalid_schedules_are_rejected(schedule_type, schedule):
    with pytest.raises(ScheduleError):
        validate_schedule(schedule_type, schedule)


def test_task_store_runs_and_disables_once(services):
    from engine.assistant.scheduler.task_store import TaskStore

    store = TaskStore(services.database)
    at = (datetime.now() + timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M")
    task = store.create(None, "Prova", "reminder", "testo", "once", {"at": at})
    assert task["enabled"] and not store.due(datetime.now().astimezone())
    assert [t["id"] for t in store.due(datetime.now().astimezone() + timedelta(minutes=11))] == [task["id"]]
    store.mark_run(task, "ok")
    assert not store.get(task["id"])["enabled"]


# --------------------------------------------------------------------------- #
# Conversation store
# --------------------------------------------------------------------------- #

def test_conversations_are_isolated_per_user(services):
    store = services.conversations
    guest_chat = store.create_conversation()
    user_chat = store.create_conversation(user_id="user-1")
    for chat in (guest_chat, user_chat):
        store.add_message(chat["id"], "user", "ciao")
    assert [c["id"] for c in store.list_conversations(user_id=None)] == [guest_chat["id"]]
    assert [c["id"] for c in store.list_conversations(user_id="user-1")] == [user_chat["id"]]
    assert store.belongs_to(user_chat, "user-1") and not store.belongs_to(user_chat, None)


def test_projects_and_temporary_chats_are_filtered(services):
    store = services.conversations
    project = services.projects.create(None, "Tesi")
    in_project = store.create_conversation(project_id=project["id"])
    temporary = store.create_conversation(temporary=True)
    normal = store.create_conversation()
    for chat in (in_project, temporary, normal):
        store.add_message(chat["id"], "user", "x")
    assert [c["id"] for c in store.list_conversations()] == [normal["id"]]
    assert [c["id"] for c in store.list_conversations(project_id=project["id"])] == [in_project["id"]]


def test_answer_variants_are_kept(services):
    store = services.conversations
    chat = store.create_conversation()
    question = store.add_message(chat["id"], "user", "domanda")
    store.add_message(chat["id"], "assistant", "prima risposta")
    store.archive_answer_variant(chat["id"], question)
    store.add_message(chat["id"], "assistant", "seconda risposta")
    info = store.variants_info(chat["id"], question["id"])
    assert info["total"] == 2 and info["current"] == 2
    store.select_variant(chat["id"], question, 1)
    visible = [m["content"] for m in store.list_messages(chat["id"]) if m["role"] == "assistant"]
    assert visible == ["prima risposta"]
    assert store.variants_info(chat["id"], question["id"])["current"] == 1


# --------------------------------------------------------------------------- #
# Calendar
# --------------------------------------------------------------------------- #

def test_calendar_events_and_ics(services, tmp_path):
    from engine.assistant.personal.calendar_store import CalendarError

    calendar = services.calendar
    event = calendar.add_event(None, "Dentista", "2026-10-08T10:00", location="Modena")
    start, end = datetime(2026, 10, 7).astimezone(), datetime(2026, 10, 9).astimezone()
    assert [e["id"] for e in calendar.list_events(None, start, end)] == [event["id"]]
    assert calendar.list_events("other-user", start, end) == []
    with pytest.raises(CalendarError):
        calendar.add_event(None, "Errore", "2026-10-08T10:00", "2026-10-08T09:00")
    ics = calendar.export_ics(None, tmp_path / "c.ics").read_text()
    assert "SUMMARY:Dentista" in ics and "Z" in ics.split("DTSTART:")[1][:17]


def test_conversation_branches_keep_old_messages(services):
    store = services.conversations
    chat = store.create_conversation()
    first = store.add_message(chat["id"], "user", "Parlami dei gatti")
    store.add_message(chat["id"], "assistant", "I gatti sono felini.")
    second = store.add_message(chat["id"], "user", "E i cani?")
    store.add_message(chat["id"], "assistant", "I cani sono canidi.")

    # Editing the second message: the old branch stays, hidden
    store.archive_branch(chat["id"], second["id"])
    edited = store.add_message(chat["id"], "user", "E i cavalli?")
    store.add_message(chat["id"], "assistant", "I cavalli sono equini.")
    visible = store.list_messages(chat["id"])
    assert [m["content"] for m in visible] == ["Parlami dei gatti", "I gatti sono felini.", "E i cavalli?", "I cavalli sono equini."]
    assert store.branch_info(chat["id"], visible) == {edited["id"]: {"total": 2, "current": 2}}

    # Back to the first branch and then to the second again: nothing is lost
    assert store.select_branch(chat["id"], edited, 1)
    visible = store.list_messages(chat["id"])
    assert [m["content"] for m in visible][2:] == ["E i cani?", "I cani sono canidi."]
    assert store.branch_info(chat["id"], visible) == {visible[2]["id"]: {"total": 2, "current": 1}}
    assert store.select_branch(chat["id"], visible[2], 2)
    assert [m["content"] for m in store.list_messages(chat["id"])][2:] == ["E i cavalli?", "I cavalli sono equini."]
    assert first["id"] == store.list_messages(chat["id"])[0]["id"]


def test_turn_sources_numbering_and_selection():
    from engine.agents.prompts.source_registry import TurnSources

    sources = TurnSources()
    assert sources.register("https://a.it/pagina", "Pagina A") == 1
    assert sources.register("https://b.it/", "Pagina B") == 2
    assert sources.register("https://a.it/pagina/", read=True) == 1          # same address, same number
    cited = sources.for_answer("Il dato e' in crescita [2].")
    assert [s["n"] for s in cited] == [2] and cited[0]["domain"] == "b.it"
    assert [s["n"] for s in sources.for_answer("Nessuna citazione.")] == [1]      # no citations: the pages that were read


def test_canvas_documents_keep_versions(services):
    chat = services.conversations.create_conversation()
    store = services.canvas
    document = store.create(chat["id"], None, "Letter", "Dear Anna,\nfirst draft.")
    assert document["version"] == 1 and document["content"].startswith("Dear Anna")
    assert store.save(document["id"], document["content"], "user")["version"] == 1          # unchanged: no new version
    second = store.save(document["id"], "Dear Anna,\nsecond draft.", "user")
    third = store.save(document["id"], "Dear Anna,\nthird draft.", "assistant", "shorter")
    assert (second["version"], third["version"]) == (2, 3)
    assert [v["author"] for v in third["versions"]] == ["assistant", "user", "assistant"]
    assert store.version_content(document["id"], 1) == "Dear Anna,\nfirst draft."
    restored = store.restore(document["id"], 1)
    assert restored["version"] == 4 and restored["content"].endswith("first draft.")
    assert [d["id"] for d in store.list_for_conversation(chat["id"])] == [document["id"]]
    services.conversations.delete_conversation(chat["id"])
    assert store.get(document["id"]) is None                                               # removed with its chat


def test_canvas_tool_create_edit_read(services):
    import asyncio

    from engine.tools.framework.base import ToolContext
    from engine.tools.files.canvas import CanvasDocumentTool

    async def emit(event):
        pass

    services.settings.interface.canvas_documents = True       # the old canvas (off by default: document artifacts)
    chat = services.conversations.create_conversation()
    context = ToolContext(conversation_id=chat["id"], model_name="m", services=services, emit=emit)
    tool = CanvasDocumentTool()
    created = asyncio.run(tool.run({"action": "create", "title": "Post", "content": "Hello wrold."}, context))
    document_id = created.preview["document_id"]
    assert created.ok and created.preview["preview_kind"] == "document"
    edited = asyncio.run(tool.run({"action": "edit", "document_id": document_id, "old_text": "wrold", "new_text": "world"}, context))
    assert edited.ok and "+Hello world." in edited.output
    read = asyncio.run(tool.run({"action": "read", "document_id": document_id}, context))
    assert "Hello world." in read.output and "version 2" in read.output
    assert not asyncio.run(tool.run({"action": "read", "document_id": "missing"}, context)).ok


def test_event_triggers_fire_only_on_change(services, tmp_path):
    import asyncio

    from engine.assistant.scheduler.event_triggers import detect_event, validate_event
    from engine.assistant.scheduler.schedule_rules import ScheduleError, validate_schedule

    watched = tmp_path / "inbox"
    watched.mkdir()
    (watched / "old.pdf").write_text("x")
    schedule = validate_schedule("event", {"event": "folder", "path": str(watched), "pattern": "*.pdf", "ignored": 1})
    assert schedule == {"event": "folder", "check_minutes": 5, "path": str(watched), "pattern": "*.pdf"}
    task = {"schedule": schedule, "state": {}}

    happened, state = asyncio.run(detect_event(services, task, restricted=False))
    assert happened is None and "old.pdf" in state["seen"]                      # first check: baseline only
    (watched / "new.pdf").write_text("y")
    (watched / "notes.txt").write_text("z")                                      # does not match the pattern
    happened, state = asyncio.run(detect_event(services, {**task, "state": state}, restricted=False))
    assert "new.pdf" in happened and "notes.txt" not in happened and "old.pdf" not in happened
    assert asyncio.run(detect_event(services, {**task, "state": state}, restricted=False))[0] is None
    assert asyncio.run(detect_event(services, task, restricted=True))[0] is None  # folders are for the owner only

    with pytest.raises(ScheduleError):
        validate_schedule("event", {"event": "folder", "path": "/does/not/exist"})
    assert validate_event({"event": "webpage", "url": "https://example.org", "contains": "sold out"})["check_minutes"] == 30


def test_task_allowed_tools_cannot_come_from_the_schedule(services):
    from engine.assistant.scheduler.task_store import TaskStore

    tasks = TaskStore(services.database)
    sneaky = tasks.create(None, "x", "agent_task", "do it", "daily", {"time": "08:00", "allowed_tools": ["run_shell"]})
    assert sneaky["allowed_tools"] == []                                         # ignored: only the API parameter counts
    granted = tasks.create(None, "y", "agent_task", "do it", "daily", {"time": "08:00"}, allowed_tools=["read_email"])
    assert granted["allowed_tools"] == ["read_email"]


# --------------------------------------------------------------------------- #
# Values stored in Italian by earlier versions
# --------------------------------------------------------------------------- #

@pytest.mark.single_file_db
def test_legacy_values_are_converted_once(tmp_path):
    import sqlite3

    from engine.maintenance.audit_log import OUTCOME_DENIED, OUTCOME_ERROR, OUTCOME_OK, AuditLog
    from engine.storage.database import Database

    db_file = tmp_path / "old.sqlite3"
    Database(db_file).close()                                                    # creates the schema
    old = sqlite3.connect(db_file)
    old.execute("DELETE FROM meta")                                              # as an earlier version left it
    old.execute("PRAGMA user_version = 0")                                       # (before numbered steps, AR-16)
    old.executemany("INSERT INTO audit_log (id, created_at, tool, outcome) VALUES (?, ?, 'read_file', ?)",
                    [("a", "2026-01-01T10:00:01", "eseguito"), ("b", "2026-01-01T10:00:02", "errore"),
                     ("c", "2026-01-01T10:00:03", "negato")])
    old.execute("INSERT INTO conversations (id, title, profile, created_at, updated_at) "
                "VALUES ('c1', 'Nuova chat', 'sviluppatore', '', '')")
    old.commit()
    old.close()

    database = Database(db_file)
    stored = database.query("SELECT outcome FROM audit_log ORDER BY created_at")
    assert [row["outcome"] for row in stored] == ["ok", "error", "denied"]
    assert [entry["outcome"] for entry in AuditLog(database).list(None)] == [OUTCOME_DENIED, OUTCOME_ERROR, OUTCOME_OK]
    assert database.query("SELECT profile FROM conversations")[0]["profile"] == "developer"
    with database.transaction() as conn:
        conn.execute("UPDATE conversations SET profile = 'preciso'")             # a custom profile created later with that id
    database.close()
    reopened = Database(db_file)
    assert reopened.query("SELECT profile FROM conversations")[0]["profile"] == "preciso"     # converted only once
    reopened.close()


def test_legacy_profile_ids_and_default_titles(tmp_path):
    import json

    from engine.assistant.style.behavior_profiles import DEFAULT_PROFILE_ID, LEGACY_PROFILE_IDS, BehaviorProfileStore
    from engine.storage.conversation_store import DEFAULT_TITLE, is_default_title

    profiles_file = tmp_path / "behavior_profiles.json"
    profiles_file.write_text(json.dumps([{"id": "preciso", "label": "Preciso", "builtin": True},
                                         {"id": "poeta", "label": "Poeta", "directives": "Rispondi in rima."}]), encoding="utf-8")
    store = BehaviorProfileStore(profiles_file)
    assert [p.id for p in store.list()] == ["balanced", "precise", "creative", "concise", "developer", "poeta"]
    assert all(store.get(legacy).id == current for legacy, current in LEGACY_PROFILE_IDS.items())
    assert store.get("poeta").directives == "Rispondi in rima."                 # custom profiles on disk are kept
    assert store.get(None).id == store.get("missing").id == DEFAULT_PROFILE_ID == "balanced"
    with pytest.raises(ValueError):
        store.upsert("Precise", "", "", {})                                      # built-in profiles cannot be changed
    assert is_default_title(DEFAULT_TITLE) and is_default_title("Nuova chat")
    assert not is_default_title("Tesi") and not is_default_title(None)
