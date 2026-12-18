"""
PROOF of the temporary chat (the owner, 2026-11-24): one real turn of a temporary chat (scripted model, isolated data
folder) generates an image (ComfyUI faked, its download through tempfile), writes a document and runs a sandboxed
script that uses tempfile. Every file under the data folder and the system's temporary folder, and every row of every
SQLite table, is snapshotted before and after:

  - while the chat lives the only new files are under data/TEMPORARY_CHAT/<chat>/, the temporary file included;
  - no table gains a row that does not name the chat;
  - the memories are untouched;
  - once the chat is removed, the data folder and every table are exactly as before the chat was created.

The same turn in an ordinary chat DOES write memories and files outside TEMPORARY_CHAT: the gates are not trivially
true.
"""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import pytest

from engine.tools.framework.base import Tool, ToolResult
from tests.integration.temporary_chat import snapshot
from tests.unit.agents.chat.test_turn_characterisation import MODEL, drain, offline, request, text, tool_call
from tests.support.samples.media_bytes import media_bytes

SCRIPT = ("import tempfile\nwith tempfile.NamedTemporaryFile('w', delete=False, suffix='.txt') as handle:\n"
          "    handle.write('scratch')\nprint('done')\n")
FTS_BOOKKEEPING = "_fts_data"
# A program that keeps caches where its environment says (XDG_CACHE_HOME, MPLCONFIGDIR) and a temporary file
PROGRAM = ("import os, tempfile\n"
           "for name in ('XDG_CACHE_HOME', 'MPLCONFIGDIR'):\n"
           "    os.makedirs(os.environ[name], exist_ok=True)\n"
           "    open(os.path.join(os.environ[name], 'proof.txt'), 'w').write('cache')\n"
           "tempfile.mkstemp(suffix='.program')\n")
MEMORY = {"memories": [{"name": "likes-red-bicycles", "type": "user", "description": "Likes red bicycles",
                        "content": "The user likes red bicycles", "why": "said so"}]}


def fake_comfy(services) -> None:
    """ComfyUI answers at once; its download writes a temporary file first, as a real client may."""
    async def nothing(*args, **kwargs):
        return None

    async def queue(workflow):
        return "prompt-1"

    async def outputs(*args, **kwargs):
        return [{"filename": "picture.png", "subfolder": "", "type": "output"}]

    async def download(ref, target_dir):
        with tempfile.NamedTemporaryFile("wb", delete=False, suffix=".part") as part:
            part.write(media_bytes(Path(ref["filename"]).suffix))
        target = Path(target_dir) / ref["filename"]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(Path(part.name).read_bytes())
        return target

    async def argv():                                    # its folders in the test's own place, never a real ComfyUI
        return ["main.py", "--base-directory", str(Path(services.settings.paths.data_dir).parent / "comfyui")]

    async def forget(prompt_id):
        return True

    services.comfy_server.ensure_running = nothing
    services.comfy.server_argv = argv
    services.comfy.forget_prompt = forget
    services.comfy.queue_workflow = queue
    services.comfy.wait_for_outputs = outputs
    services.comfy.download_output = download
    services.comfy.free_memory = nothing


class SideWork(Tool):
    """A tool whose work leaves its task: a plain thread (no helper) runs a program, a tempfile, a data file, a write
    to an account table and a new SQLite file of a store. Its result says what each one did."""

    name = "side_work"
    description = "proof only"

    def __init__(self, services):
        self.services = services

    async def run(self, arguments, context):
        data = self.services.settings.paths.data_dir
        outcome: dict[str, str] = {}

        def attempt(key, action):
            try:
                action()
                outcome[key] = "written"
            except (OSError, sqlite3.Error) as exc:
                outcome[key] = f"refused: {type(exc).__name__}"

        def work():
            attempt("program", lambda: subprocess.run([sys.executable, "-c", PROGRAM], check=True))
            attempt("tempfile", lambda: tempfile.mkstemp(suffix=".thread"))
            attempt("data_file", lambda: (data / "side_stats.json").write_text("{}", encoding="utf-8"))
            attempt("account_row", lambda: self._contact())
            attempt("store_file", lambda: self._store(data / "side_store.sqlite3"))

        thread = threading.Thread(target=work)
        thread.start()
        thread.join()
        return ToolResult(json.dumps(outcome, sort_keys=True))

    def _contact(self):
        with self.services.database.transaction() as conn:
            conn.execute("INSERT INTO contacts (id, user_id, name, created_at) VALUES (?, NULL, ?, ?)",
                         ("c" * 32, "A friend", "2026-11-24T00:00:00"))

    @staticmethod
    def _store(path):
        connection = sqlite3.connect(path)
        try:
            connection.execute("CREATE TABLE IF NOT EXISTS records (x)")
            connection.execute("INSERT INTO records VALUES (1)")
            connection.commit()
        finally:
            connection.close()


FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "storage"


def migrated_services(settings):
    """
    Services on the shape of a live installation (tests/fixtures/storage/live_schema_*.sql: a framework file and a
    person's conversations file migrated through every step since October, schema only): foreign keys a fresh file
    has may be missing there, so the guard and the removal cannot rely on them.
    """
    from engine.app.container import build_services
    from tests.conftest import _offline_model_queries

    data = settings.paths.data_dir
    person = data / "accounts" / "owner_1" / "Person_1"
    (person / "conversations").mkdir(parents=True)
    (person / "person.json").write_text("{}", encoding="utf-8")
    settings.paths.database_file.unlink(missing_ok=True)
    for source, target in (("live_schema_framework.sql", settings.paths.database_file),
                           ("live_schema_person.sql", person / "conversations" / "conversations.sqlite3")):
        connection = sqlite3.connect(target)
        connection.executescript((FIXTURES / source).read_text(encoding="utf-8"))
        connection.close()
    settings.paths.person_dir = person
    built = build_services(settings)
    _offline_model_queries(built.ollama)
    return built


@pytest.fixture(params=["fresh", "migrated"])
def world(request, isolated_settings, tmp_path, monkeypatch):
    """The services (a fresh schema or a live-shaped one) with a scripted model, an isolated system temp folder, a
    memory the turn recalls (its use counter is the turn's own bookkeeping) and the self's hooks counted."""
    services = request.getfixturevalue("services") if request.param == "fresh" else migrated_services(isolated_settings)
    if request.param == "migrated":
        request.addfinalizer(services.database.close)
    system_tmp = tmp_path / "system_tmp"
    system_tmp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(system_tmp))
    monkeypatch.setenv("TMPDIR", str(system_tmp))
    monkeypatch.chdir(tmp_path)
    for name in ("XDG_CACHE_HOME", "MPLCONFIGDIR"):              # the "home" caches of this test, never the real ones
        monkeypatch.setenv(name, str(tmp_path / "home_caches" / name.lower()))
    services.tools.register(SideWork(services))
    asyncio.run(services.long_term_memory.save("The user loves to draw", "Loves to draw", name="loves-to-draw",
                                               semantic_dedup=False))
    search = services.long_term_memory.search                 # the real recall: it counts the memory's uses
    offline(services, [[tool_call("generate_image", {"prompt": "a red bicycle"})],
                       [tool_call("write_file", {"path": "notes.md", "content": "# Notes\nHello"})],
                       [tool_call("run_python", {"code": SCRIPT})],
                       [tool_call("side_work", {})],
                       [tool_call("calendar_add_event", {"title": "Dentist", "start": "2026-12-01T10:00"})],
                       [text("All done: I like bicycles.")]],
            tools=("generate_image", "write_file", "run_python", "side_work", "calendar_add_event"))
    services.long_term_memory.search = search
    fake_comfy(services)
    services.settings.memory.auto_extract = True

    async def chat(*args, **kwargs):
        return {"content": json.dumps(MEMORY)}

    services.ollama.chat = chat
    return services, system_tmp


def run_turn(services, conversation_id: str) -> dict[str, dict]:
    from engine.agents.chat.runner import ChatRunner

    runner = ChatRunner(services)

    async def run():
        events = await drain(runner.stream_turn(request(conversation_id, message="Draw a red bicycle, I love them")))
        for _ in range(60):                                  # the background work after the turn (memories, summary)
            await asyncio.sleep(0.05)
            pending = [task for task in runner._background if not task.done()]
            if pending:
                await asyncio.wait(pending, timeout=10)
        return events

    events = asyncio.run(run())
    assert [e.get("ok") for e in events if e["type"] == "tool_result"][:4] == [True, True, True, True], events
    return {e["name"]: e for e in events if e["type"] == "tool_result"}


def memories(services) -> list:
    return [tuple(row) for row in services.database.query("SELECT * FROM memories")]


def test_a_temporary_chat_keeps_nothing_outside_its_folder(world):
    services, system_tmp = world
    data = services.settings.paths.data_dir
    files_before = snapshot.content_files(snapshot.files_under(data))
    tmp_before = snapshot.files_under(system_tmp)
    tables_before = snapshot.tables_under(data)
    memories_before = memories(services)

    home_caches = Path(os.environ["XDG_CACHE_HOME"]).parent
    cid = services.conversations.create_conversation(model=MODEL, temporary=True)["id"]
    results = run_turn(services, cid)

    files_after = snapshot.content_files(snapshot.files_under(data))
    new = sorted(set(files_after) - set(files_before))
    changed = sorted(p for p in files_before if files_after.get(p) != files_before[p])
    own = f"TEMPORARY_CHAT/{cid}/"
    assert new and all(path.startswith(own) for path in new), new
    assert changed == [], changed
    assert any(path.startswith(own + "tmp/") and path.endswith(".part") for path in new), new   # tempfile redirected
    assert any(path.startswith(own + "workspace/outputs/") for path in new)                     # the image
    assert any(path == own + "workspace/notes.md" for path in new)                              # the document
    assert snapshot.files_under(system_tmp) == tmp_before                    # nothing in the system temp folder
    gained = snapshot.new_rows(tables_before, snapshot.tables_under(data))
    owners = {cid, *(row["id"] for row in services.database.query("SELECT id FROM task_runs WHERE conversation_id = ?",
                                                                     (cid,)))}           # the chat and its runs
    strangers = {table: rows for table, rows in gained.items() if "_fts" not in table
                 and not all(any(owner in row for owner in owners) for row in rows)}
    assert strangers == {}, strangers                                         # only rows naming the chat
    assert memories(services) == memories_before
    side = json.loads(results["side_work"]["output"])
    assert side == {"program": "written", "tempfile": "written", "data_file": "refused: PermissionError",
                    "account_row": "refused: TemporaryChatRefused", "store_file": "refused: PermissionError"}, side
    for written in ("tmp/cache/proof.txt", "tmp/matplotlib/proof.txt"):       # the program's caches: the chat's
        assert own + written in new, new
    assert any(p.startswith(own + "tmp/") and p.endswith(".program") for p in new)
    assert any(p.startswith(own + "tmp/") and p.endswith(".thread") for p in new)
    assert snapshot.files_under(home_caches) == {}                            # the "home" caches untouched
    calendar = results["calendar_add_event"]
    assert calendar["ok"] is False and "temporary chat" in calendar["output"], calendar

    from engine.api.chat_deletion import remove_temporary
    from engine.storage.temporary_chat import is_temporary
    asyncio.run(remove_temporary(services, cid))
    assert snapshot.content_files(snapshot.files_under(data)) == files_before
    tables_after = snapshot.tables_under(data)
    left = {table: rows for table, rows in snapshot.new_rows(tables_before, tables_after).items()
            if not table.endswith(FTS_BOOKKEEPING)}           # an FTS5 index's structure record: counters, no text
    assert left == {}                                                         # no row left of the chat
    gone = {table: rows for table, rows in snapshot.new_rows(tables_after, tables_before).items()
            if not table.endswith(FTS_BOOKKEEPING)}
    assert gone == {}                                                         # and none of before removed
    words = [f"{table}:{row}" for database in tables_after.values() for table, rows in database.items()
             for row in rows if "bicycle" in row.lower()]
    assert words == []                                        # not even in a full-text index's segments
    assert not is_temporary(cid)


def test_the_same_turn_in_an_ordinary_chat_does_keep_memories(world):
    services, system_tmp = world
    data = services.settings.paths.data_dir
    files_before = snapshot.content_files(snapshot.files_under(data))
    cid = services.conversations.create_conversation(model=MODEL)["id"]
    results = run_turn(services, cid)

    new = sorted(set(snapshot.content_files(snapshot.files_under(data))) - set(files_before))
    assert any(f"media/workspace/{cid}/" in path for path in new), new       # in its home's media folder
    assert not any(path.startswith("TEMPORARY_CHAT") for path in new)
    assert any(path.startswith("memory/") or "/memories/" in path for path in new), new
    assert memories(services)                                                 # the extractor saved the fact
    used = services.database.query("SELECT use_count FROM memories WHERE name = 'loves-to-draw'")[0]["use_count"]
    assert used >= 1                                          # the recall ran (in the temporary chat: not counted)
    side = json.loads(results["side_work"]["output"])
    assert set(side.values()) == {"written"}, side                           # the same work is kept here
    home_caches = Path(os.environ["XDG_CACHE_HOME"]).parent
    assert {"xdg_cache_home/proof.txt", "mplconfigdir/proof.txt"} <= set(snapshot.files_under(home_caches))
    assert "temporary chat" not in results["calendar_add_event"]["output"]


# --------------------------------------------------------------------------- #
# CANC: the browser's instant delete of the open temporary chat (DELETE /api/conversations/<id>)
# --------------------------------------------------------------------------- #

def test_canc_wipes_a_chat_that_made_an_image_a_song_and_a_document(isolated_settings, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from engine.main import create_app
    from engine.storage.temporary_chat import is_temporary, wipe

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "system_tmp"))
    (tmp_path / "system_tmp").mkdir()
    monkeypatch.chdir(tmp_path)
    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        services = app.state.services
        from tests.conftest import _offline_model_queries
        _offline_model_queries(services.ollama)              # "nothing loaded": no real Ollama is asked
        offline(services, [[tool_call("generate_image", {"prompt": "a red bicycle"})],
                           [tool_call("generate_music", {"style": "calm piano", "seconds": 5})],
                           [tool_call("write_file", {"path": "report.md", "content": "# Report\nThe song is calm."})],
                           [text("Here are the picture, the song and the report.")]],
                tools=("generate_image", "generate_music", "write_file"))
        fake_comfy(services)
        made = iter(["picture.png", "song.mp3"])

        async def outputs(*args, **kwargs):
            return [{"filename": next(made), "subfolder": "", "type": "output"}]

        services.comfy.wait_for_outputs = outputs
        cid = local.post("/api/conversations", json={"model": MODEL, "temporary": True}).json()["id"]
        answer = local.post("/api/chat", json={"conversation_id": cid, "message": "Make a picture, a song and a report",
                                               "model": MODEL, "temporary": True, "language": "en"})
        events = [json.loads(line[6:]) for line in answer.text.splitlines() if line.startswith("data: ")]
        results = [e for e in events if e["type"] == "tool_result"]
        assert [e.get("ok") for e in results] == [True, True, True], [e.get("output", "")[:300] for e in results]
        root = services.settings.paths.data_dir / "TEMPORARY_CHAT" / cid
        for name in ("workspace/outputs/picture.png", "workspace/outputs/song.mp3", "workspace/report.md"):
            assert (root / name).is_file(), name
        runs = [row["id"] for row in services.database.query("SELECT id FROM task_runs WHERE conversation_id = ?",
                                                              (cid,))]
        assert runs and wipe.leftovers(services.database, services.settings.paths.data_dir, cid, runs)

        response = local.delete(f"/api/conversations/{cid}")              # the CANC button's one request
        assert response.status_code == 200
        body = response.json()
        assert body["deleted"] is True and body["left"] == [] and body["outside"] == [], body
        assert not root.exists() and not is_temporary(cid)
        assert wipe.leftovers(services.database, services.settings.paths.data_dir, cid, runs) == []
        assert local.get(f"/api/conversations/{cid}").status_code == 404
