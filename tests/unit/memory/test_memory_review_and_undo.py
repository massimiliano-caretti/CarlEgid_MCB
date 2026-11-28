"""
P24 memories with why / scope / review date / confirmation, P23 request templates in the composer, and Q1 undo for
the commands of projects without git (bounded file snapshot).

  - migration of an old database: every existing memory stays confirmed, no review date, same mirror file
  - the extractor saves inferred facts unconfirmed (with a why), facts the user asked to remember confirmed
  - nothing is extracted from automation / scheduled-task or temporary chats
  - confirm / review (keep) routes
  - non-git snapshot: changed and deleted files come back byte-exact, created files go, ignored folders untouched
  - caps: no snapshot beyond them, with a one-line note; the git path is unchanged
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
import subprocess
from datetime import date, timedelta
from pathlib import Path

import pytest

from engine.memory.long_term_memory import LongTermMemory, default_review_at, review_overdue
from engine.storage.database import Database
from engine.tools.framework.base import ToolContext

PROJECT_ROOT = Path(__file__).resolve().parents[3]
OLD_MEMORIES_SCHEMA = """
CREATE TABLE memories (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, type TEXT NOT NULL DEFAULT 'user', description TEXT NOT NULL,
    content TEXT NOT NULL, embedding TEXT, source_conversation_id TEXT, user_id TEXT, created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL, last_used_at TEXT, use_count INTEGER NOT NULL DEFAULT 0
);
"""


def run(coro):
    return asyncio.run(coro)


def fake_vector(text: str) -> list[float]:
    vector = [0.0] * 16
    for word in text.lower().split():
        vector[sum(map(ord, word)) % 16] += 1.0
    return vector


class FakeEmbeddings:
    async def embed(self, model, texts):
        return [fake_vector(text) for text in texts]


def offline_embeddings(services):
    async def embed(model, texts):
        return [fake_vector(text) for text in texts]
    services.ollama.embed = embed


# --------------------------------------------------------------------------- #
# P24: schema, migration, mirror
# --------------------------------------------------------------------------- #

def test_migration_of_an_old_database_keeps_every_memory_confirmed(tmp_path):
    path = tmp_path / "old.db"
    connection = sqlite3.connect(path)
    connection.executescript(OLD_MEMORIES_SCHEMA)
    connection.execute("INSERT INTO memories (id, name, type, description, content, created_at, updated_at) "
                       "VALUES ('m1', 'favourite-editor', 'user', 'Uses VS Code', 'The user works in VS Code.', "
                       "'2025-01-01T00:00:00', '2025-01-01T00:00:00')")
    connection.commit()
    connection.close()
    for _ in range(2):                                         # idempotent: a second start changes nothing
        database = Database(path)
        columns = {row[1] for row in database.query("PRAGMA table_info(memories)")}
        assert {"why", "scope", "review_at", "confirmed"} <= columns
        memory = LongTermMemory(database, FakeEmbeddings(), "fake", tmp_path / "mirror")
        (old,) = memory.list_all()
        assert old["confirmed"] == 1 and old["scope"] == "user" and old["review_at"] is None and old["why"] is None
        assert old["content"] == "The user works in VS Code." and not review_overdue(old)
        database.close()
    # The readable copy of an old memory has exactly the format of the previous versions
    from engine.memory.long_term_memory import _mirror_file_text
    assert _mirror_file_text(old) == ("---\nname: favourite-editor\ndescription: Uses VS Code\ntype: user\n"
                                      "updated_at: 2025-01-01T00:00:00\n---\n\nThe user works in VS Code.\n")


def test_save_records_why_scope_review_date_and_never_unconfirms(tmp_path):
    database = Database(tmp_path / "db.sqlite")
    memory = LongTermMemory(database, FakeEmbeddings(), "fake", tmp_path / "mirror", review_days_fact=10,
                            review_days_feedback=20)
    today = date.today()
    fact = run(memory.save("Deadline of the thesis: 2026-12-01.\nWhy: the user said so.", "Thesis deadline",
                           "project", scope="project", confirmed=False))
    assert fact["confirmed"] == 0 and fact["why"] == "the user said so." and fact["scope"] == "project"
    assert fact["review_at"] == (today + timedelta(days=10)).isoformat()
    feedback = run(memory.save("Answer briefly.", "Brief answers", "feedback"))
    assert feedback["confirmed"] == 1 and feedback["review_at"] == (today + timedelta(days=20)).isoformat()
    identity = run(memory.save("The user is called Max.", "User name", "user"))
    assert identity["review_at"] is None                                         # identity facts: never reviewed
    preference = run(memory.save("The user prefers dark themes.", "Prefers dark themes", "user"))
    assert preference["review_at"] == (today + timedelta(days=20)).isoformat()
    # An inferred update of a confirmed memory keeps it confirmed; an explicit save confirms an inferred one
    again = run(memory.save("The user is called Max.", "User name", "user", confirmed=False))
    assert again["id"] == identity["id"] and again["confirmed"] == 1
    confirmed = run(memory.save("Deadline of the thesis: 2026-12-01.", "Thesis deadline", "project"))
    assert confirmed["id"] == fact["id"] and confirmed["confirmed"] == 1
    # Mirror front matter: the new keys only when they say something
    memory.flush_mirror()
    text = (tmp_path / "mirror" / f"{fact['name']}.md").read_text()
    assert "why: the user said so.\nscope: project\nreview_at: " in text and "confirmed" not in text
    assert default_review_at("reference", "x", "y", 0, 0) is None                 # 0 = never
    database.close()


def test_keep_moves_the_review_date_forward_and_confirms(tmp_path):
    database = Database(tmp_path / "db.sqlite")
    memory = LongTermMemory(database, FakeEmbeddings(), "fake")
    saved = run(memory.save("Docs at https://example.org/docs", "Docs URL", "reference", confirmed=False,
                            review_at="2020-01-01"))
    assert review_overdue(saved)
    kept = memory.keep(saved["id"])
    assert kept["confirmed"] == 1 and not review_overdue(kept) and kept["review_at"] > date.today().isoformat()
    database.close()


# --------------------------------------------------------------------------- #
# P24: extractor rules
# --------------------------------------------------------------------------- #

def scripted_extractor(services, items):
    from engine.memory.memory_extractor import MemoryExtractor

    offline_embeddings(services)
    calls = []

    async def chat(model, messages, **kwargs):
        calls.append(messages)
        return {"content": json.dumps({"memories": items})}
    services.ollama.chat = chat
    return MemoryExtractor(services.ollama, "aux", services.long_term_memory), calls


def test_extractor_saves_inferred_facts_unconfirmed_and_asked_ones_confirmed(services):
    item = {"name": "home-city", "type": "user", "description": "Lives in Turin", "content": "The user lives in Turin.",
            "why": "mentioned while planning a trip"}
    extractor, _ = scripted_extractor(services, [item])
    chat = services.conversations.create_conversation()
    (inferred,) = run(extractor.consolidate(chat["id"], "Find me trains from Turin to Milan tomorrow", "Here they are."))
    assert inferred["confirmed"] == 0 and inferred["why"] == "mentioned while planning a trip"
    assert inferred["scope"] == "user"
    project = {"name": "carlegid-release", "type": "project", "description": "Release on 2026-11-01",
               "content": "CarlEgid 1.0 ships on 2026-11-01."}
    extractor, _ = scripted_extractor(services, [project])
    (asked,) = run(extractor.consolidate(chat["id"], "Ricordati che la release è il primo novembre", "Ok."))
    assert asked["confirmed"] == 1 and asked["scope"] == "project" and asked["review_at"]
    assert asked["why"] == "the user asked to remember it"
    # The remember tool (explicit) saves confirmed memories
    from engine.tools.personal.memory import RememberTool

    async def emit(event):
        pass
    context = ToolContext(conversation_id=chat["id"], model_name="m", services=services, emit=emit)
    run(RememberTool().run({"type": "user", "description": "Likes tea", "content": "The user likes tea."}, context))
    assert services.long_term_memory.get_by_name("likes-tea")["confirmed"] == 1


def test_nothing_is_extracted_from_automation_or_temporary_chats(services):
    from engine.memory.memory_extractor import learning_blocked, mark_automation_conversation

    item = {"name": "x-fact", "type": "user", "description": "A fact", "content": "A fact about the user."}
    extractor, calls = scripted_extractor(services, [item])
    # Chat of a scheduled task (linked in the database after its first run)
    from engine.assistant.scheduler.task_store import TaskStore

    tasks = TaskStore(services.database)
    task = tasks.create(None, "Daily news", "agent_task", "Summarise the news", "daily", {"time": "08:00"})
    scheduled = services.conversations.create_conversation(title="Daily news")
    tasks.record_run(task["id"], "completed", scheduled["id"])
    assert learning_blocked(services.database, scheduled["id"])
    assert run(extractor.consolidate(scheduled["id"], "Summarise the news of today please", "Done.")) == []
    # Chat registered by the scheduler before its first turn
    fresh = services.conversations.create_conversation()
    mark_automation_conversation(fresh["id"])
    assert run(extractor.consolidate(fresh["id"], "Summarise the news of today please", "Done.")) == []
    temporary = services.conversations.create_conversation(temporary=True)
    assert run(extractor.consolidate(temporary["id"], "I live in Turin and like trains", "Ok.")) == []
    assert calls == []                                                           # no model call at all
    normal = services.conversations.create_conversation()
    assert not learning_blocked(services.database, normal["id"])
    assert len(run(extractor.consolidate(normal["id"], "I live in Turin and like trains", "Ok."))) == 1


# --------------------------------------------------------------------------- #
# P24: API
# --------------------------------------------------------------------------- #

def test_confirm_and_review_routes(isolated_settings):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        services = client.app.state.services
        offline_embeddings(services)
        inferred = run(services.long_term_memory.save("The user lives in Turin.", "Lives in Turin", "user",
                                                      confirmed=False, why="inferred", review_at="2020-01-01"))
        listed = {m["id"]: m for m in client.get("/api/memory").json()}
        assert listed[inferred["id"]]["confirmed"] == 0 and listed[inferred["id"]]["review_overdue"] is True
        assert listed[inferred["id"]]["why"] == "inferred" and listed[inferred["id"]]["scope"] == "user"
        confirmed = client.post(f"/api/memory/{inferred['id']}/confirm").json()
        assert confirmed["confirmed"] == 1 and confirmed["review_overdue"] is True       # still to review
        kept = client.post(f"/api/memory/{inferred['id']}/review").json()
        assert kept["review_overdue"] is False
        assert client.post("/api/memory/nope/confirm").status_code == 404
        assert client.post("/api/memory/nope/review").status_code == 404
        created = client.post("/api/memory", json={"content": "Uses Linux.", "description": "OS", "type": "user"}).json()
        assert created["confirmed"] == 1
        patched = client.patch(f"/api/memory/{created['id']}", json={"review_at": "2030-01-02"}).json()
        assert patched["review_at"] == "2030-01-02"
        assert client.patch(f"/api/memory/{created['id']}", json={"review_at": "soon"}).status_code == 400


# --------------------------------------------------------------------------- #
# P23 / P24: interface
# --------------------------------------------------------------------------- #

def test_interface_templates_and_memory_decisions():
    composer = (PROJECT_ROOT / "interface" / "js" / "components" / "composer.js").read_text()
    for template in ("bug", "feature", "research", "appointment", "trip", "document"):
        assert f'id: "{template}"' in composer
    assert 'mark("What happens:")' in composer and 'mark("How to reproduce:")' in composer
    assert '"aria-haspopup": "menu"' in composer and 'role: "menuitem"' in composer and '"Escape"' in composer
    css = (PROJECT_ROOT / "interface" / "css" / "composer.css").read_text()
    assert ".templates-menu" in css and "@media (max-width: 600px)" in css
    panel = (PROJECT_ROOT / "interface" / "js" / "components" / "memory_panel.js").read_text()
    assert "confirmMemory" in panel and "keepMemory" in panel and 't("Unconfirmed")' in panel
    assert 't("Review overdue")' in panel and 't("Keep")' in panel
    client = (PROJECT_ROOT / "interface" / "js" / "api" / "engine_client.js").read_text()
    assert "/confirm`" in client and "/review`" in client


@pytest.mark.skipif(subprocess.run(["which", "node"], capture_output=True).returncode != 0, reason="node not available")
def test_changed_scripts_parse():
    for name in ("components/composer.js", "components/memory_panel.js", "api/engine_client.js"):
        done = subprocess.run(["node", "--check", str(PROJECT_ROOT / "interface" / "js" / name)], capture_output=True,
                              text=True, timeout=30)
        assert done.returncode == 0, done.stderr


# --------------------------------------------------------------------------- #
# Q1: undo for the commands of projects without git
# --------------------------------------------------------------------------- #

def plain_project(tmp_path) -> Path:
    root = tmp_path / "plain"
    (root / "src").mkdir(parents=True)
    (root / "node_modules" / "lib").mkdir(parents=True)
    (root / "src" / "main.py").write_text("print('hello')\n")
    (root / "data.bin").write_bytes(bytes(range(256)) * 4 + b"\r\n\x00end")
    (root / "notes.txt").write_text("keep me\n")
    (root / "readonly.cfg").write_text("frozen=1\n")
    (root / "readonly.cfg").chmod(0o444)
    (root / "node_modules" / "lib" / "index.js").write_text("module.exports = 1;\n")
    return root


def tool_context(services, root):
    chat = services.conversations.create_conversation()
    services.checkpoints.begin(chat["id"], "run the build")

    async def emit(event):
        pass
    return ToolContext(conversation_id=chat["id"], model_name="m", services=services, emit=emit, project_root=root)


def test_non_git_snapshot_and_undo_restore_byte_exact(services, tmp_path):
    from engine.coding.workspace import command_snapshot as cs
    from engine.tools.code.project import UndoChangesTool

    root = plain_project(tmp_path)
    context = tool_context(services, root)
    original_bin = (root / "data.bin").read_bytes()
    snapshot = cs.snapshot_before_commands(context)
    assert snapshot["kind"] == "files" and snapshot["files"] == 4                # node_modules not copied
    assert Path(snapshot["dir"]).is_relative_to(services.checkpoints.chat_folder(context.conversation_id))
    assert cs.snapshot_before_commands(context) is None                          # once per turn
    # The "commands" change, delete and create files, and touch an ignored folder
    (root / "data.bin").write_bytes(b"garbage")
    (root / "src" / "main.py").unlink()
    (root / "src").rmdir()
    (root / "readonly.cfg").chmod(0o644)
    (root / "readonly.cfg").write_text("frozen=0\n")
    (root / "readonly.cfg").chmod(0o444)
    (root / "out").mkdir()
    (root / "out" / "result.txt").write_text("new\n")
    (root / "node_modules" / "lib" / "index.js").write_text("changed by npm\n")
    (root / "node_modules" / "new.js").write_text("installed\n")
    rows = cs.differences(snapshot)
    assert rows == [("M", "data.bin"), ("A", "out/result.txt"), ("M", "readonly.cfg"), ("D", "src/main.py")]
    tool = UndoChangesTool()
    assert "copy of 4 files" in run(tool.run({"action": "list"}, context)).output
    previews = []

    async def confirm(conversation_id, tool_name, arguments, summary, preview, emit):
        previews.append(preview)
        return "confirmed"
    services.permissions.confirm_destructive = confirm
    restored = run(tool.run({"action": "undo_commands"}, context))
    assert restored.ok and "created: out/result.txt" in previews[0]["items"][0]["lines"]
    assert (root / "data.bin").read_bytes() == original_bin
    assert (root / "src" / "main.py").read_text() == "print('hello')\n"
    assert (root / "readonly.cfg").read_text() == "frozen=1\n" and (root / "readonly.cfg").stat().st_mode & 0o777 == 0o444
    assert not (root / "out").exists()                                           # created file and its folder gone
    assert (root / "notes.txt").read_text() == "keep me\n"
    # Ignored folders are never touched
    assert (root / "node_modules" / "lib" / "index.js").read_text() == "changed by npm\n"
    assert (root / "node_modules" / "new.js").exists()
    assert cs.differences(snapshot) == []
    assert "Nothing to restore" in run(tool.run({"action": "undo_commands"}, context)).output


def test_file_snapshot_caps_and_retention(services, tmp_path):
    from engine.coding.workspace import command_snapshot as cs

    root = plain_project(tmp_path)
    context = tool_context(services, root)
    services.settings.agent.command_snapshot_max_files = 2
    skipped = cs.snapshot_before_commands(context)
    assert skipped["skipped"] and skipped["note"] == "[no undo for commands: project more than 2 files]"
    assert services.checkpoints.snapshots(context.conversation_id) == []
    services.settings.agent.command_snapshot_max_files = 5000
    services.settings.agent.command_snapshot_max_mb = 0.0005                    # ~500 bytes
    skipped = cs.snapshot_before_commands(context)
    assert skipped["skipped"] and "larger than" in skipped["note"] and "MB" in skipped["note"]
    assert not (services.checkpoints.chat_folder(context.conversation_id) / "commands").exists() or not any(
        (services.checkpoints.chat_folder(context.conversation_id) / "commands").iterdir())
    # Only the last 3 file snapshots of a chat are kept (older copies freed)
    services.settings.agent.command_snapshot_max_mb = 50
    folders = []
    for turn in range(5):
        services.checkpoints.begin(context.conversation_id, f"turn {turn}")
        snapshot = cs.snapshot_before_commands(context)
        folders.append(Path(snapshot["dir"]))
    kept = services.checkpoints.snapshots(context.conversation_id)
    assert len(kept) == 3 and [Path(s["dir"]) for s in kept] == folders[:-4:-1]
    assert not folders[0].exists() and not folders[1].exists() and folders[4].exists()


def test_over_cap_note_reaches_the_command_result(services, tmp_path):
    from engine.agents.loop.agent_loop import AgentConfig, AgentLoop
    from engine.llm.catalogue.model_registry import ModelInfo
    from engine.tools.framework.base import Tool, ToolResult

    class Shell(Tool):
        name = "run_shell"
        description = "fake shell"
        input_schema = {"type": "object", "properties": {}, "required": []}

        async def run(self, arguments, context):
            return ToolResult(output="built")

    root = plain_project(tmp_path)
    context = tool_context(services, root)
    services.settings.agent.command_snapshot_max_files = 1
    model = ModelInfo(name="m", capabilities=["tools"], context_length=8192)
    shell = Shell()
    loop = AgentLoop(services, AgentConfig(model=model, tools=[shell], initial_analysis=False), None, context,
                     lambda: None)
    run(loop._before_side_effect({"id": "c1", "name": "run_shell", "arguments": {}}, shell))
    assert loop._commands_snapshot_note == "[no undo for commands: project more than 1 files]"


def test_git_projects_keep_the_git_snapshot(services, tmp_path):
    from engine.coding.workspace import command_snapshot as cs

    root = tmp_path / "repo"
    root.mkdir()
    env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
           "PATH": "/usr/bin:/bin", "HOME": str(root)}
    subprocess.run(["git", "init", "-q"], cwd=root, check=True, env=env)
    (root / "a.txt").write_text("one\n")
    subprocess.run(["git", "add", "."], cwd=root, check=True, env=env)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=root, check=True, env=env)
    context = tool_context(services, root)
    snapshot = cs.snapshot_before_commands(context)
    assert snapshot["ref"].startswith("refs/carlegid/") and "kind" not in snapshot and "top" in snapshot
    assert not (services.checkpoints.chat_folder(context.conversation_id) / "commands").exists()
    (root / "a.txt").write_text("broken\n")
    assert cs.differences(snapshot) == [("M", "a.txt")]
    cs.restore(snapshot)
    assert (root / "a.txt").read_text() == "one\n"
