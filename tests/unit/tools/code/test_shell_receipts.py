"""
The receipts of a shell / Python run (engine/tools/code/shell_receipts.py, SG-2): what the run recorded, never what
its output says.
"""

from __future__ import annotations

from pathlib import Path

from engine.tools.code import shell_receipts
from engine.tools.framework.receipts import FILE_DELETED, SERVICE_RESTARTED


def test_restarts_and_starts_of_services_are_declared():
    found = shell_receipts.services("cd /srv && sudo systemctl --user restart web.service api && echo ok", 42.0)
    assert [(item.kind, item.target, item.expect) for item in found] == [
        (SERVICE_RESTARTED, "web.service", {"after": 42.0, "user": True}),
        (SERVICE_RESTARTED, "api", {"after": 42.0, "user": True})]
    started = shell_receipts.services("systemctl start nginx; service redis restart", 7.0)
    assert [(item.target, item.expect["after"], item.expect["user"]) for item in started] == [
        ("nginx", 0.0, False), ("redis", 7.0, False)]


def test_other_commands_declare_no_service():
    for command in ("systemctl status web", "systemctl stop web", "echo systemctl restart web",
                    "systemctl restart 'web*'", "journalctl -u web", "ls -la", "unbalanced 'quote"):
        assert shell_receipts.services(command, 1.0) == [], command


def test_only_files_still_gone_and_not_hidden_are_declared_deleted(tmp_path: Path):
    kept, gone, hidden, restored = (tmp_path / "kept.txt", tmp_path / "old.csv", tmp_path / ".cache" / "x",
                                    tmp_path / "put_back.txt")
    kept.write_text("k")
    restored.write_text("r")                               # the deletion guard put it back after the run
    before = {kept: 1.0, gone: 1.0, hidden: 1.0, restored: 1.0}
    after = {kept: 1.0}
    found = shell_receipts.deleted(before, after, tmp_path)
    assert [(item.kind, item.target) for item in found] == [(FILE_DELETED, str(gone))]
