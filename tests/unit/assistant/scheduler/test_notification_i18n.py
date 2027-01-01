"""
Notifications in the user's language: a msg() title/body is stored with its i18n template and parameters
(title_key/title_params, body_key/body_params) and translated by the interface when shown, so a notification
created before a language change follows the new language. Free text and rows of older versions keep the
stored text.

  - store: key/params saved and served, plain text without key, push callback unchanged;
  - migration: a database created before the columns existed gets them, its old rows still work;
  - API: GET /api/notifications returns the fields;
  - multi-turn through the real ChatRunner: "Answer ready" of a turn nobody watched carries its key,
    and a second turn works;
  - interface (node): notificationTexts translates with the key, else shows the stored text.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import sqlite3
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.core.i18n import msg

PROJECT_ROOT = Path(__file__).resolve().parents[4]
LOCAL = ("127.0.0.1", 50000)


def test_store_keeps_the_template_of_translatable_texts(services):
    from engine.assistant.scheduler.task_store import TaskStore

    store = TaskStore(services.database)
    pushed = []
    store.on_notify = lambda *args: pushed.append(args)
    store.notify(None, msg("⏰ {title}", title="Call Anna"), "free text from the task", "c1")
    store.notify(None, "Plain title", msg("The result could not be sent by email: {error}", error="timeout"))
    store.notify(None, "Plain", "plain body")
    by_title = {n["title"]: n for n in store.notifications(None)}

    reminder = by_title["⏰ Call Anna"]
    assert reminder["title_key"] == "⏰ {title}" and reminder["title_params"] == {"title": "Call Anna"}
    assert reminder["body_key"] is None and reminder["body"] == "free text from the task"
    failed = by_title["Plain title"]
    assert failed["title_key"] is None and failed["body"] == "The result could not be sent by email: timeout"
    assert failed["body_key"] == "The result could not be sent by email: {error}"
    assert failed["body_params"] == {"error": "timeout"}
    plain = by_title["Plain"]
    assert plain["title_key"] is None and plain["body_key"] is None and plain["read"] is False
    assert [args[1] for args in pushed] == ["⏰ Call Anna", "Plain title", "Plain"]     # push gets the text as before


def test_old_database_gets_the_columns_and_old_rows_keep_their_text(tmp_path):
    from engine.assistant.scheduler.task_store import TaskStore
    from engine.storage.database import Database

    db_file = tmp_path / "old.sqlite3"
    Database(db_file).close()
    old = sqlite3.connect(db_file)                    # as a version before the i18n columns left it
    for column in ("title_key", "title_params", "body_key", "body_params"):
        old.execute(f"ALTER TABLE notifications DROP COLUMN {column}")
    old.execute("PRAGMA user_version = 0")            # (before numbered migration steps, AR-16)
    old.execute("INSERT INTO notifications (id, user_id, title, body, conversation_id, created_at, read) "
                "VALUES ('n1', NULL, '✅ Risposta pronta: Meteo', 'Sole', NULL, '2026-01-01T10:00:00', 0)")
    old.commit()
    old.close()

    database = Database(db_file)
    store = TaskStore(database)
    [legacy] = store.notifications(None)
    assert legacy["title"] == "✅ Risposta pronta: Meteo" and legacy["title_key"] is None and legacy["body"] == "Sole"
    store.notify(None, msg("✅ Answer ready: {title}", title="Weather"), "Sunny")
    newest = store.notifications(None)[0]
    assert newest["title_key"] == "✅ Answer ready: {title}" and newest["title_params"] == {"title": "Weather"}
    database.close()


def test_api_returns_the_translation_fields(isolated_settings):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    application = create_app()
    with TestClient(application, client=LOCAL) as client:
        tasks = application.state.services.scheduler.tasks
        tasks.on_notify = None
        tasks.notify(None, msg("To do for you: {title}", title="Renew the passport"), "body text")
        [item] = [n for n in client.get("/api/notifications").json() if n["title"].startswith("To do for you")]
        assert item["title_key"] == "To do for you: {title}" and item["title_params"] == {"title": "Renew the passport"}
        assert item["body_key"] is None and item["body"] == "body text"


def test_answer_ready_keeps_its_key_across_turns(services):
    from engine.agents.chat.runner import ChatTurnRequest
    from engine.assistant.scheduler.task_store import TaskStore
    from tests.unit.coding.verification.test_agent_loop_fixes import MODEL, drain, offline_runner

    runner, fake = offline_runner(services, [])
    services.scheduler = SimpleNamespace(tasks=TaskStore(services.database))

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        cid = conversation["id"]
        fake.scripts = [{"message": {"content": "First answer."}, "done": True}]
        stream = runner.stream_turn(ChatTurnRequest(conversation_id=cid, message="Hello", model=MODEL, language="it"))
        await stream.__anext__()                              # the turn runs; nobody keeps listening
        await stream.aclose()
        task = runner._active.get(cid)
        if task is not None:
            await asyncio.wait({task}, timeout=10)
        await asyncio.sleep(0)
        fake.scripts = [{"message": {"content": "Second answer."}, "done": True}]
        second = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=cid, message="Again", model=MODEL,
                                                                language="it")))
        return cid, second

    cid, second = asyncio.run(scenario())
    assert second[-1]["type"] == "done" and not [e for e in second if e["type"] == "error"]
    notes = services.scheduler.tasks.notifications(None)
    assert len(notes) == 1                                    # the watched second turn adds none
    [note] = notes
    title = services.conversations.get_conversation(cid)["title"]
    assert note["conversation_id"] == cid and note["title_key"] == "✅ Answer ready: {title}"
    assert note["title_params"] == {"title": title} and note["body"] == "First answer." and note["body_key"] is None


@pytest.mark.skipif(shutil.which("node") is None, reason="node not available")
def test_interface_translates_keyed_notifications_and_keeps_old_text():
    js = (PROJECT_ROOT / "interface" / "js").as_uri()
    catalog_file = PROJECT_ROOT / "interface" / "i18n" / "it.json"
    script = f"""
import {{ readFileSync }} from "node:fs";
globalThis.document = {{ documentElement: {{}} }};
globalThis.fetch = async () => ({{ ok: true, json: async () => JSON.parse(readFileSync({json.dumps(str(catalog_file))}, "utf8")) }});
const {{ setLanguage }} = await import("{js}/i18n/index.js");
const {{ notificationTexts }} = await import("{js}/components/activity_panel.js");
const keyed = {{ title: "✅ Answer ready: Weather", body: "Sunny", title_key: "✅ Answer ready: {{title}}",
  title_params: {{ title: "Weather" }}, body_key: null, body_params: {{}} }};
const old = {{ title: "✅ Answer ready: Old", body: null }};
const english = [notificationTexts(keyed), notificationTexts(old)];
await setLanguage("it");
console.log(JSON.stringify({{ english, italian: [notificationTexts(keyed), notificationTexts(old)] }}));
"""
    result = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    out = json.loads(result.stdout.strip().splitlines()[-1])
    italian_template = json.loads(catalog_file.read_text(encoding="utf-8"))["✅ Answer ready: {title}"]
    assert out["english"] == [{"title": "✅ Answer ready: Weather", "body": "Sunny"},
                              {"title": "✅ Answer ready: Old", "body": ""}]
    assert out["italian"][0] == {"title": italian_template.replace("{title}", "Weather"), "body": "Sunny"}
    assert out["italian"][1] == {"title": "✅ Answer ready: Old", "body": ""}        # old row: stored text
