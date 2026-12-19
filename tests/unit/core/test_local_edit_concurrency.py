"""
CRIT-3 (owner's finding 2026-12-19, P1): two saves of different keys at the same time both answered OK and one key
vanished. engine/core/settings/local_edit.py read the file, edited it and replaced it with no lock around the three
steps and through one fixed temporary name. Now: one lock (in the process and on the file, across processes) over
the whole read-modify-write, a check that the file did not change under it, a unique temporary file.
"""

from __future__ import annotations

import subprocess
import sys
import threading
import time
from pathlib import Path

import yaml

from engine.core.settings import local_edit

ROOT = Path(__file__).resolve().parents[3]


def _slow_edits(monkeypatch, pause: float = 0.3) -> None:
    """Every edit waits a moment after reading the file: two saves started together both read the same old text."""
    real = local_edit.edited_text

    def slow(text, changes):
        time.sleep(pause)
        return real(text, changes)

    monkeypatch.setattr(local_edit, "edited_text", slow)


def test_two_threads_saving_different_keys_keep_both(tmp_path, monkeypatch):
    path = tmp_path / "settings.local.yaml"
    path.write_text("server:\n  port: 8780\n", encoding="utf-8")
    _slow_edits(monkeypatch)
    errors: list[BaseException] = []

    def save(keys, value):
        try:
            local_edit.write_local_values([(keys, value)], path, tmp_path / "backups", "test")
        except BaseException as exc:                    # noqa: BLE001 - the failure is the finding
            errors.append(exc)

    threads = [threading.Thread(target=save, args=(("updates", "notify"), False)),
               threading.Thread(target=save, args=(("media", "ai_mark"), True))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors
    saved = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert saved == {"server": {"port": 8780}, "updates": {"notify": False}, "media": {"ai_mark": True}}
    assert not list(tmp_path.glob(".settings.local.yaml.*tmp*"))          # no temporary file left behind


def test_two_processes_saving_different_keys_keep_both(tmp_path, monkeypatch):
    """Another process (a second engine, a script) saving at the same moment: the file lock serialises them."""
    path = tmp_path / "settings.local.yaml"
    path.write_text("server:\n  port: 8780\n", encoding="utf-8")
    child = subprocess.Popen([sys.executable, "-c", (
        "import sys, time; from pathlib import Path; sys.path.insert(0, sys.argv[1])\n"
        "from engine.core.settings import local_edit\n"
        "real = local_edit.edited_text\n"
        "local_edit.edited_text = lambda text, changes: (time.sleep(0.6), real(text, changes))[1]\n"
        "local_edit.write_local_values([(('updates', 'notify'), False)], Path(sys.argv[2]), Path(sys.argv[3]), 't')\n"),
        str(ROOT), str(path), str(tmp_path / "backups")])
    time.sleep(0.3)                                      # the child holds its read: this save starts in the middle
    local_edit.write_local_values([(("media", "ai_mark"), True)], path, tmp_path / "backups", "test")
    assert child.wait(timeout=60) == 0
    saved = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert saved == {"server": {"port": 8780}, "updates": {"notify": False}, "media": {"ai_mark": True}}


def test_a_change_made_outside_the_lock_is_never_overwritten(tmp_path, monkeypatch):
    """The owner's editor saves the file between our read and our write: its change stays, ours is applied on top."""
    path = tmp_path / "settings.local.yaml"
    path.write_text("server:\n  port: 8780\n", encoding="utf-8")
    real, calls = local_edit.edited_text, []

    def edited_while_reading(text, changes):
        calls.append(text)
        if len(calls) == 1:                              # the first attempt: the editor writes meanwhile
            path.write_text("server:\n  port: 8780\n  lan_access: true\n", encoding="utf-8")
        return real(text, changes)

    monkeypatch.setattr(local_edit, "edited_text", edited_while_reading)
    local_edit.write_local_values([(("media", "ai_mark"), True)], path, tmp_path / "backups", "test")
    saved = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert saved == {"server": {"port": 8780, "lan_access": True}, "media": {"ai_mark": True}}


def test_a_removal_and_a_save_together_keep_both(tmp_path, monkeypatch):
    path = tmp_path / "settings.local.yaml"
    path.write_text("server:\n  port: 8780\nupdates:\n  notify: true\n", encoding="utf-8")
    real_removed = local_edit.removed_text

    def slow_removed(text, keys):
        time.sleep(0.3)
        return real_removed(text, keys)

    monkeypatch.setattr(local_edit, "removed_text", slow_removed)
    remover = threading.Thread(target=local_edit.remove_local_values,
                               args=([("updates", "notify")], path, tmp_path / "backups", "test"))
    remover.start()
    time.sleep(0.1)
    local_edit.write_local_values([(("media", "ai_mark"), True)], path, tmp_path / "backups", "test")
    remover.join()
    assert yaml.safe_load(path.read_text(encoding="utf-8")) == {"server": {"port": 8780}, "media": {"ai_mark": True}}


def test_the_permission_rules_writer_takes_the_same_lock(tmp_path, monkeypatch):
    """agent.permission_rules (engine/integrations/external_import/local_settings.py) edits the same file."""
    from engine.integrations.external_import import local_settings

    path = tmp_path / "settings.local.yaml"
    path.write_text("server:\n  port: 8780\n", encoding="utf-8")
    real = local_settings.with_rules

    def slow(text, rules):
        time.sleep(0.3)
        return real(text, rules)

    monkeypatch.setattr(local_settings, "with_rules", slow)
    writer = threading.Thread(target=local_settings.write_permission_rules, args=({"allow": ["Read"]}, path))
    writer.start()
    time.sleep(0.1)
    local_edit.write_local_values([(("media", "ai_mark"), True)], path, tmp_path / "backups", "test")
    writer.join()
    saved = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert saved["media"] == {"ai_mark": True} and saved["agent"]["permission_rules"] == {"allow": ["Read"]}


def test_a_writer_holding_the_lock_too_long_gets_a_clear_refusal(tmp_path, monkeypatch):
    import pytest

    from engine.core.platform import file_lock

    path = tmp_path / "settings.local.yaml"
    path.write_text("server:\n  port: 8780\n", encoding="utf-8")
    monkeypatch.setattr(local_edit, "LOCK_TIMEOUT_S", 0.2)
    held, release = threading.Event(), threading.Event()

    def holder():
        with file_lock.held(path.with_name(f".{path.name}.lock")):
            held.set()
            release.wait(5)

    thread = threading.Thread(target=holder)
    thread.start()
    held.wait(5)
    try:
        with pytest.raises(ValueError, match="another writer"):
            local_edit.write_local_values([(("media", "ai_mark"), True)], path, tmp_path / "backups", "test")
    finally:
        release.set()
        thread.join()
    assert path.read_text(encoding="utf-8") == "server:\n  port: 8780\n"
