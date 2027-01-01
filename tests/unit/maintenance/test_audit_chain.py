"""
SEC-2: the tamper-evident audit log (engine/maintenance/audit_chain.py). Every recorded row is chained with a key kept
outside the data folder; verify() finds a changed row, a deleted row, a row written straight into the database, chain
lines removed, and the right key is needed (another key fails every line). Linking costs little per tool call.
"""

from __future__ import annotations

import json
import time

from engine.maintenance import audit_chain
from engine.maintenance.audit_log import AuditLog
from engine.storage.database import Database


def _log(tmp_path, monkeypatch):
    monkeypatch.setenv("CARLEGID_SECRETS_KEY_FILE", str(tmp_path / "key" / "secrets.key"))
    from engine.core.platform import secret_seal
    secret_seal.forget_derived()
    database = Database(tmp_path / "data" / "chat_history.sqlite3")
    audit_chain.forget(database)
    return database, AuditLog(database)


def test_a_clean_log_verifies_and_every_tamper_is_found(tmp_path, monkeypatch):
    database, log = _log(tmp_path, monkeypatch)
    for number in range(5):
        log.record("run_shell", {"command": f"ls {number}"}, "ok", f"listed {number}", "c1", None)
    report = audit_chain.verify(database)
    assert report["ok"] and report["lines"] == 5 and report["since"]
    assert oct(audit_chain.chain_path(database).stat().st_mode & 0o777) == "0o600"
    rows = database.query("SELECT id FROM audit_log ORDER BY created_at, rowid")
    with database.transaction() as conn:
        conn.execute("UPDATE audit_log SET summary = 'nothing happened' WHERE id = ?", (rows[1]["id"],))
        conn.execute("DELETE FROM audit_log WHERE id = ?", (rows[3]["id"],))
        conn.execute("INSERT INTO audit_log (id, created_at, tool, outcome) VALUES ('forged', ?, 'x', 'ok')",
                     ("9999-01-01T00:00:00+00:00",))
    problems = " | ".join(audit_chain.verify(database)["problems"])
    assert "changed" in problems and rows[1]["id"] in problems
    assert "deleted" in problems and rows[3]["id"] in problems
    assert "without the log" in problems


def test_removed_chain_lines_and_another_key_are_found(tmp_path, monkeypatch):
    database, log = _log(tmp_path, monkeypatch)
    for number in range(4):
        log.record("write_file", {"path": f"f{number}"}, "ok", "", None, None)
    path = audit_chain.chain_path(database)
    lines = path.read_text().splitlines()
    path.write_text("\n".join([lines[0], *lines[2:]]) + "\n")
    report = audit_chain.verify(database)
    assert not report["ok"] and any("missing" in problem for problem in report["problems"])
    path.write_text("\n".join(lines) + "\n")
    assert audit_chain.verify(database)["ok"]
    from engine.core.platform import secret_seal
    monkeypatch.setenv("CARLEGID_SECRETS_KEY_FILE", str(tmp_path / "other" / "secrets.key"))
    secret_seal.forget_derived()
    assert sum("changed" in problem for problem in audit_chain.verify(database)["problems"]) == 4


def test_linking_is_cheap(tmp_path, monkeypatch):
    database, log = _log(tmp_path, monkeypatch)
    started = time.perf_counter()
    for number in range(300):
        audit_chain.link(database, {"id": f"r{number}", "created_at": "2026-11-29", "tool": "t", "outcome": "ok"})
    per_link = (time.perf_counter() - started) / 300
    assert per_link < 0.002, per_link                                  # well under the cost of a tool call
    last = json.loads(audit_chain.chain_path(database).read_text().splitlines()[-1])
    assert last["n"] == 300
