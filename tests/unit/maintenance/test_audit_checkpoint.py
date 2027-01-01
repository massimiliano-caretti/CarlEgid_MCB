"""
SR26-37: the audit chain's checkpoint outside data/ (engine/maintenance/audit_checkpoint.py), on temporary stores and
a temporary key folder. A clean log moves the checkpoint forward (kept beside the secrets key, 0600, never in data/);
the whole store put back to an older copy, the chain's last lines cut, the chain rewritten and the checkpoint file
altered are each reported and the checkpoint stays where it was until the owner accepts the log as it is; rows written
before the chain began are counted apart; concurrent writes never read as a finding; another key (key recovery
without the right key) makes the checkpoint unreadable, the right key back makes it good again.
"""

from __future__ import annotations

import json
import shutil
import threading

from engine.maintenance import audit_chain, audit_checkpoint
from engine.maintenance.audit_log import AuditLog
from engine.storage.database import Database


def _store(tmp_path, monkeypatch, key="key"):
    monkeypatch.setenv("CARLEGID_SECRETS_KEY_FILE", str(tmp_path / key / "secrets.key"))
    from engine.core.platform import secret_seal
    secret_seal.forget_derived()
    database = Database(tmp_path / "data" / "chat_history.sqlite3")
    audit_chain.forget(database)
    return database, AuditLog(database)


def _record(log, count, start=0):
    for number in range(start, start + count):
        log.record("run_shell", {"command": f"ls {number}"}, "ok", f"listed {number}", None, None)


def test_a_clean_log_moves_its_checkpoint_forward_outside_data(tmp_path, monkeypatch):
    database, log = _store(tmp_path, monkeypatch)
    _record(log, 3)
    first = audit_checkpoint.check(database)
    assert first["state"] == "ok" and first["finding"] == "" and first["checkpoint"]["lines"] == 3
    path = audit_checkpoint.checkpoint_path(database)
    assert path.parent.parent == tmp_path / "key" and (tmp_path / "data") not in path.parents
    assert oct(path.stat().st_mode & 0o777) == "0o600"
    _record(log, 2, 3)
    assert audit_checkpoint.check(database)["checkpoint"]["lines"] == 5
    assert "digest" not in json.dumps(first)                              # the status never carries the digest


def test_an_older_copy_of_the_store_is_reported_until_accepted(tmp_path, monkeypatch):
    database, log = _store(tmp_path, monkeypatch)
    _record(log, 3)
    audit_checkpoint.check(database)
    database.checkpoint()
    copy = tmp_path / "copy"
    shutil.copytree(tmp_path / "data", copy)                          # a backup of the whole store
    _record(log, 4, 3)
    assert audit_checkpoint.check(database)["checkpoint"]["lines"] == 7
    database.close()
    shutil.rmtree(tmp_path / "data")
    shutil.copytree(copy, tmp_path / "data")                          # ... put back: every line still verifies
    database = Database(tmp_path / "data" / "chat_history.sqlite3")
    audit_chain.forget(database)
    report = audit_checkpoint.check(database)
    assert report["problems"] == [] and report["state"] == "failed" and report["finding"] == "older_copy"
    assert report["checkpoint"]["lines"] == 7                          # never moved back by a check
    assert audit_checkpoint.check(database)["finding"] == "older_copy"
    audit_checkpoint.accept(database)
    assert audit_checkpoint.check(database)["state"] == "ok"


def test_a_cut_tail_and_a_rewritten_chain_are_reported(tmp_path, monkeypatch):
    database, log = _store(tmp_path, monkeypatch)
    _record(log, 5)
    audit_checkpoint.check(database)
    path = audit_chain.chain_path(database)
    lines = path.read_text().splitlines()
    path.write_text("\n".join(lines[:3]) + "\n")                        # the last two lines cut
    report = audit_checkpoint.check(database)
    assert report["finding"] == "cut_tail" and report["state"] == "failed"
    path.write_text("")                                                 # the whole chain emptied
    assert audit_checkpoint.check(database)["finding"] == "cut_tail"
    rewritten = [*lines[:4], json.dumps({**json.loads(lines[4]), "h": "0" * 64})]
    path.write_text("\n".join(rewritten) + "\n")
    assert audit_checkpoint.check(database)["finding"] == "rewritten"
    path.write_text("\n".join(lines) + "\n")
    assert audit_checkpoint.check(database)["state"] == "ok"


def test_an_altered_checkpoint_and_another_key_are_reported(tmp_path, monkeypatch):
    database, log = _store(tmp_path, monkeypatch)
    _record(log, 2)
    audit_checkpoint.check(database)
    path = audit_checkpoint.checkpoint_path(database)
    saved = json.loads(path.read_text())
    tampered = {**saved, "body": {**saved["body"], "lines": 1}}
    path.write_text(json.dumps(tampered))
    assert audit_checkpoint.check(database)["finding"] == "checkpoint_altered"
    path.write_text(json.dumps(saved))
    assert audit_checkpoint.check(database)["state"] == "ok"
    from engine.core.platform import secret_seal
    key = tmp_path / "key" / "secrets.key"
    original = key.read_bytes()
    key.write_bytes(b"A" * 43 + b"=")                                  # a key recovered wrongly
    secret_seal.forget_derived()
    wrong = audit_checkpoint.check(database)
    assert wrong["state"] == "failed" and wrong["finding"] == "checkpoint_altered"
    key.write_bytes(original)                                           # the right key back
    secret_seal.forget_derived()
    assert audit_checkpoint.check(database)["state"] == "ok"


def test_rows_from_before_the_chain_are_counted_apart(tmp_path, monkeypatch):
    database, log = _store(tmp_path, monkeypatch)
    with database.transaction() as connection:
        for number in range(3):
            connection.execute("INSERT INTO audit_log (id, created_at, tool, outcome) VALUES (?, ?, 'old', 'ok')",
                               (f"old{number}", f"2020-01-0{number + 1}T00:00:00+00:00"))
    assert audit_checkpoint.check(database)["unchained"] == 3           # no chain yet: every row is historical
    _record(log, 2)
    report = audit_checkpoint.check(database)
    assert report["state"] == "ok" and report["unchained"] == 3 and report["lines"] == 2


def test_concurrent_writes_never_read_as_a_finding(tmp_path, monkeypatch):
    database, log = _store(tmp_path, monkeypatch)
    _record(log, 2)
    stop, reports = threading.Event(), []

    def writer():
        number = 100
        while not stop.is_set():
            _record(log, 1, number)
            number += 1

    thread = threading.Thread(target=writer)
    thread.start()
    try:
        for _ in range(25):
            reports.append(audit_checkpoint.check(database))
    finally:
        stop.set()
        thread.join()
    assert all(report["finding"] == "" for report in reports)
    assert not any("damaged" in problem for report in reports for problem in report["problems"])
    assert audit_checkpoint.check(database)["state"] == "ok"
