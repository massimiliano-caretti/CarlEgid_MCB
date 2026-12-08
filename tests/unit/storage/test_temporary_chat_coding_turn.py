"""
A coding turn in a temporary chat (engine/storage/temporary_chat): the write guard keeps everything inside the chat's
folder, and the coding agent keeps its checks.

  - the verification session is created, with its working folder inside the chat's tmp/ (before: in
    <data>/verification/work, refused, so the turn ran with no verification at all); it reads the project's measured
    history and never writes or shares it;
  - the audit row of a tool call goes with the chat and is not chained (the chain line would name a removed row), with
    no warning, and the doctor's check does not take it for a row forged into the database;
  - the edit tools' statistics are not counted (in memory, saved later by an ordinary chat) nor saved;
  - the project the chat has open may sit in the system's temporary folder (allowed by
    engine/coding/workspace/project.py): the turn edits it there as anywhere else; the data folder and the rest of the
    temporary folder stay refused.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.core import temporary_scope
from engine.core.ids import new_id
from engine.storage import temporary_chat
from engine.storage.temporary_chat import manifest, write_guard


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


def _chat():
    cid = new_id()
    temporary_chat.mark(cid)
    return cid, temporary_chat.layout_of(cid)


# --------------------------------------------------------------------------- #
# Verification
# --------------------------------------------------------------------------- #

def _loop(project: Path, data: Path, cid: str):
    agent = SimpleNamespace(verification="standard", verification_max_s=0, python_executable="python3",
                            verification_command="", verification_light_baseline=False)
    services = SimpleNamespace(settings=SimpleNamespace(agent=agent, paths=SimpleNamespace(data_dir=data)),
                               files=None, checkpoints=None)
    context = SimpleNamespace(project_root=project, computer_access=True, restricted=False, plan_mode=False,
                              effort="normal", conversation_id=cid, status=None, workspace=data / "workspace",
                              verification_level=None)
    return SimpleNamespace(_config=SimpleNamespace(coding=True, stream_to_user=True), _ctx=context,
                           _services=services)


def test_a_temporary_coding_turn_keeps_its_verification_inside_the_chat_folder(data, tmp_path, caplog):
    from engine.coding.verification import loop_hooks
    from engine.coding.verification.history import ProjectHistory, _history_file
    from tests.unit.coding.verification.test_verification_core import make_project

    project = make_project(tmp_path / "proj")
    store = data / "verification" / "history"
    store.mkdir(parents=True)
    _history_file(store, project).write_text(json.dumps({"durations": {"pytest": {"tests/test_calc.py": 0.4}}}))
    kept = _history_file(store, project).read_text()
    cid, layout = _chat()
    with caplog.at_level(logging.INFO), temporary_chat.turn(layout):
        session = loop_hooks.create_session(_loop(project, data, cid))
        assert session is not None                                         # before: PermissionError, no session
        assert session.work_dir.is_relative_to(layout.root) and session.work_dir.is_dir()
        assert session.history.data["durations"] == {"pytest": {"tests/test_calc.py": 0.4}}   # the project's, read
        session.history.data["durations"]["pytest"]["tests/test_calc.py"] = 9.0
        session.history.save()                                             # never written: no refusal, no warning
    assert session.history is not ProjectHistory.for_project(store, project)   # never shared with ordinary chats
    assert _history_file(store, project).read_text() == kept
    assert not (data / "verification" / "work").exists()
    assert "refused" not in caplog.text and "not created" not in caplog.text and "not saved" not in caplog.text
    loop_hooks.register(_loop(project, data, cid)._services, cid, None)
    session.cleanup()


def test_an_ordinary_coding_turn_keeps_its_verification_where_it_was(data, tmp_path):
    from engine.coding.verification import loop_hooks
    from tests.unit.coding.verification.test_verification_core import make_project

    project = make_project(tmp_path / "proj")
    cid = new_id()
    session = loop_hooks.create_session(_loop(project, data, cid))
    assert session.work_dir == data / "verification" / "work" / cid
    session.history.save()
    assert list((data / "verification" / "history").glob("*.json"))
    session.cleanup()


# --------------------------------------------------------------------------- #
# Audit log
# --------------------------------------------------------------------------- #

def test_a_temporary_chats_audit_rows_are_not_chained_and_not_taken_for_forged_ones(data, monkeypatch, caplog):
    from engine.core.ids import utc_now_iso
    from engine.core.platform import secret_seal
    from engine.maintenance import audit_chain
    from engine.maintenance.audit_log import AuditLog
    from engine.storage.database import Database

    monkeypatch.setenv("CARLEGID_SECRETS_KEY_FILE", str(data.parent / "key" / "secrets.key"))
    secret_seal.forget_derived()
    database = Database(data / "chat_history.sqlite3")
    audit_chain.forget(database)
    log = AuditLog(database)
    log.record("read_file", {"path": "a"}, "ok", "", "ordinary", None)            # the chain begins
    cid, layout = _chat()
    with database.transaction() as conn:
        conn.execute("INSERT INTO conversations (id, temporary, created_at, updated_at) VALUES (?, 1, ?, ?)",
                     (cid, utc_now_iso(), utc_now_iso()))
    with caplog.at_level(logging.INFO), temporary_chat.turn(layout):
        log.record("edit_file", {"path": "b"}, "ok", "", cid, None)
        log.record("run_tests", {}, "ok", "", cid, None)
    assert "not chained" not in caplog.text and "refused" not in caplog.text
    assert len(database.query("SELECT id FROM audit_log WHERE conversation_id = ?", (cid,))) == 2   # go with the chat
    log.record("read_file", {"path": "c"}, "ok", "", "ordinary", None)
    report = audit_chain.verify(database)
    assert report["ok"], report["problems"]
    assert report["lines"] == 2
    with database.transaction() as conn:                 # a row forged straight into the database is still found
        conn.execute("INSERT INTO audit_log (id, created_at, conversation_id, tool, outcome) VALUES ('forged', ?, "
                     "'ordinary', 'x', 'ok')", ("9999-01-01T00:00:00+00:00",))
    assert any("without the log" in problem for problem in audit_chain.verify(database)["problems"])


# --------------------------------------------------------------------------- #
# Edit statistics
# --------------------------------------------------------------------------- #

def test_a_temporary_chats_edits_are_not_measured(data, caplog):
    from engine.llm.catalogue.edit_stats import EditStats

    stats = EditStats(data / "edit_stats.json")
    stats.record("m", "edit_file", True)
    before = (data / "edit_stats.json").read_text()
    _cid, layout = _chat()
    with caplog.at_level(logging.INFO), temporary_chat.turn(layout):
        stats.record("m", "edit_file", False)
        stats.record("m", "write_file", True)
    assert stats.counts("m", ("edit_file", "write_file")) == (1, 0)    # not counted: an ordinary save keeps nothing
    assert (data / "edit_stats.json").read_text() == before
    assert "not saved" not in caplog.text and "refused" not in caplog.text
    stats.record("m", "edit_file", False)                                # outside it: as before
    assert stats.counts("m", ("edit_file",)) == (1, 1)


# --------------------------------------------------------------------------- #
# The open project inside the system's temporary folder
# --------------------------------------------------------------------------- #

def test_the_open_project_may_sit_in_the_system_temporary_folder(data, tmp_path, monkeypatch):
    system_temp = tmp_path / "system_tmp"
    project = system_temp / "tmpabc" / "m01"
    (project / "pkg").mkdir(parents=True)
    (project / "pkg" / "clamp.py").write_text("x = 1\n", encoding="utf-8")
    monkeypatch.setattr(write_guard, "system_temp_dir", lambda: str(system_temp))
    _cid, layout = _chat()
    with temporary_chat.turn(layout):
        with pytest.raises(PermissionError):                 # a project not yet open: the temporary folder's rule
            (project / "pkg" / "clamp.py").write_text("x = 2\n", encoding="utf-8")
        temporary_scope.open_projects([project])
        (project / "pkg" / "clamp.py").write_text("x = 2\n", encoding="utf-8")    # before: PermissionError
        from engine.core.atomic_write import atomic_write
        atomic_write(project / "pkg" / "clamp.py", "x = 3\n")
        (project / "tests").mkdir()
        (project / "tests" / "test_clamp.py").write_text("", encoding="utf-8")
        with pytest.raises(PermissionError):                 # the rest of the temporary folder: refused
            (system_temp / "tmpabc" / "elsewhere.txt").write_text("x", encoding="utf-8")
        with pytest.raises(PermissionError):                 # the data folder: refused
            (data / "edit_stats.json").write_text("{}", encoding="utf-8")
    assert (project / "pkg" / "clamp.py").read_text(encoding="utf-8") == "x = 3\n"
    made = {path for _kind, path in manifest.entries(layout.root)}
    assert str(project / "tests" / "test_clamp.py") in made           # what it made: removed at the chat's end
    assert str(project / "pkg" / "clamp.py") not in made              # what it changed: the project's own file
    with temporary_chat.turn(layout):                                 # a new turn: no project until it opens one
        assert temporary_scope.projects() == ()
        with pytest.raises(PermissionError):
            (project / "pkg" / "clamp.py").write_text("x = 4\n", encoding="utf-8")


def test_the_temporary_folder_itself_or_the_data_folder_never_counts_as_the_project(data, tmp_path, monkeypatch):
    system_temp = tmp_path / "system_tmp"
    system_temp.mkdir()
    monkeypatch.setattr(write_guard, "system_temp_dir", lambda: str(system_temp))
    (data / "proj").mkdir()
    _cid, layout = _chat()
    with temporary_chat.turn(layout):
        temporary_scope.open_projects([system_temp, tmp_path, data / "proj"])
        with pytest.raises(PermissionError):
            (system_temp / "loose.txt").write_text("x", encoding="utf-8")
        with pytest.raises(PermissionError):
            (data / "proj" / "x.py").write_text("x", encoding="utf-8")
    assert temporary_scope.projects() == ()                            # outside a temporary turn: nothing open
    temporary_scope.open_projects([tmp_path])                          # and nothing to open
    assert temporary_scope.projects() == ()
