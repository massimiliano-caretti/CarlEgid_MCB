"""
The doctor's common blockers (engine/maintenance/doctor_blockers.py, launch report point 5): the GPU taken by a
generation, a training run or another program; the tool calls refused in the last 24 hours; the update that does not
install; the release signature note. Every source is a fake or a temporary folder: nvidia-smi, GitHub and the engine's
own data are never touched.
"""

from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from engine.llm.residency.gpu_memory import GpuMemory
from engine.maintenance import doctor_blockers as blockers


class Planner:
    def __init__(self, memory: GpuMemory):
        self.memory = memory

    async def gpu(self, fresh: bool = False) -> GpuMemory:
        return self.memory


def _gpu_services(available=True, busy=False, queued=0, holders=()):
    coordinator = SimpleNamespace(generation_busy=busy, queued_generations=queued, background_holders=list(holders))
    memory = GpuMemory(8192, 1024, 7168, True) if available else GpuMemory(0, 0, 0, False)
    return SimpleNamespace(ollama=SimpleNamespace(gpu=coordinator), memory_planner=Planner(memory))


def _programs(monkeypatch, rows):
    async def listed():
        return rows
    monkeypatch.setattr(blockers, "gpu_programs", listed)


# --------------------------------------------------------------------------- #
# GPU busy
# --------------------------------------------------------------------------- #

def test_a_free_gpu_is_ok(monkeypatch):
    _programs(monkeypatch, [])
    rows = asyncio.run(blockers.gpu_busy_checks(_gpu_services()))
    assert [(row["id"], row["status"], row["group"]) for row in rows] == [("gpu_busy", "ok", "blockers")]
    assert "7168 MB of 8192 MB" in rows[0]["detail"] and rows[0]["detail_key"]


def test_a_generation_and_a_training_run_are_named(monkeypatch):
    _programs(monkeypatch, [])
    rows = asyncio.run(blockers.gpu_busy_checks(_gpu_services(busy=True, queued=2, holders=["fine-tuning run-7"])))
    found = {row["id"]: row for row in rows}
    assert set(found) == {"gpu_busy_generation", "gpu_busy_training"}
    assert all(row["status"] == "warn" and row["hint"] for row in rows)
    assert "image, video or music generation" in found["gpu_busy_generation"]["detail"]
    assert "(2 running or waiting)" in found["gpu_busy_generation"]["detail"]
    assert "fine-tuning run-7" in found["gpu_busy_training"]["detail"]


def test_another_program_holding_most_of_the_vram_warns_with_its_name(monkeypatch):
    _programs(monkeypatch, [("ComfyUI", 4242, 5000)])
    rows = asyncio.run(blockers.gpu_busy_checks(_gpu_services()))
    assert [row["id"] for row in rows] == ["gpu_busy_programs"]
    assert rows[0]["status"] == "warn" and "ComfyUI (pid 4242, 5000 MB)" in rows[0]["detail"]
    assert "never stops" in rows[0]["hint"]


def test_a_small_program_is_told_but_does_not_warn(monkeypatch):
    _programs(monkeypatch, [("blender", 77, 900)])
    rows = asyncio.run(blockers.gpu_busy_checks(_gpu_services()))
    assert rows[0]["status"] == "ok" and "blender (pid 77, 900 MB)" in rows[0]["detail"]


def test_no_gpu_and_nothing_holding_it_adds_no_row(monkeypatch):
    async def never():
        raise AssertionError("nvidia-smi asked without a GPU")
    monkeypatch.setattr(blockers, "gpu_programs", never)
    assert asyncio.run(blockers.gpu_busy_checks(_gpu_services(available=False))) == []


# --------------------------------------------------------------------------- #
# Permissions denied
# --------------------------------------------------------------------------- #

@pytest.fixture()
def audit(tmp_path, monkeypatch):
    monkeypatch.setenv("CARLEGID_SECRETS_KEY_FILE", str(tmp_path / "key" / "secrets.key"))
    from engine.core.platform import secret_seal
    from engine.maintenance import audit_chain
    from engine.maintenance.audit_log import AuditLog
    from engine.storage.database import Database

    secret_seal.forget_derived()
    database = Database(tmp_path / "data" / "chat_history.sqlite3")
    audit_chain.forget(database)
    return SimpleNamespace(database=database), AuditLog(database)


def test_no_denial_is_ok(audit):
    services, log = audit
    log.record("read_file", {"path": "a"}, "ok", "read", "c1", None)
    row = blockers.denials_check(services)
    assert (row["id"], row["status"], row["group"]) == ("permission_denials", "ok", "blockers")


def test_denials_are_counted_per_tool_and_decision(audit):
    from engine.security.permissions.denial_memory import AUDIT_LABEL

    services, log = audit
    log.record("write_file", {"path": "x"}, "denied", "refused", "c1", None, decided_by="user")
    log.record("write_file", {"path": "y"}, "denied", "refused", "c1", None, decided_by="deny rule ~/.ssh (personal)")
    log.record("run_command", {"command": "rm"}, "denied", "refused", "c1", None, decided_by=AUDIT_LABEL)
    log.record("run_command", {"command": "ls"}, "ok", "done", "c1", None)
    row = blockers.denials_check(services)
    assert row["status"] == "warn"
    assert "3 tool calls refused in the last 24 hours" in row["detail"]
    assert "write_file 2, run_command 1" in row["detail"]
    assert "deny rule ~/.ssh (personal) 1" in row["detail"]
    assert "1 of them repeated a refusal" in row["detail"]
    assert "Settings > Folder permissions" in row["hint"]


def test_denials_older_than_a_day_do_not_count(audit):
    services, log = audit
    log.record("write_file", {"path": "x"}, "denied", "refused", "c1", None)
    later = datetime.now(timezone.utc) + timedelta(hours=25)
    assert blockers.denials_check(services, now=later)["status"] == "ok"
    assert blockers.denials_check(SimpleNamespace(database=None)) is None


# --------------------------------------------------------------------------- #
# Update blocked and the release signature
# --------------------------------------------------------------------------- #

@pytest.fixture()
def copy(tmp_path):
    """A copy of CarlEgid (config/VERSION) and its data folder (run/ holds the saved check and the update state)."""
    root, data = tmp_path / "root", tmp_path / "data"
    (root / "config").mkdir(parents=True)
    (root / "config" / "VERSION").write_text("G:001.0622\n")
    (data / "run").mkdir(parents=True)
    services = SimpleNamespace(settings=SimpleNamespace(paths=SimpleNamespace(data_dir=data)))
    return SimpleNamespace(root=root, data=data, services=services)


def _save(copy, name, payload):
    (copy.data / "run" / name).write_text(json.dumps(payload))


def _said(text):
    return {"text": text, "key": text, "params": {}}


def test_never_checked_is_information(copy):
    row = blockers.update_check(copy.services, root=copy.root)
    assert (row["id"], row["status"], row["group"]) == ("update_blocked", "info", "blockers")
    assert "Not checked yet" in row["detail"]


def test_the_blockers_of_the_last_check_warn(copy):
    _save(copy, "update_check.json", {"state": "available", "version": "G:001.0622", "remote_version": "G:001.0630",
                                      "checked_at": time.time(), "blockers": [_said("Files of CarlEgid changed.")]})
    row = blockers.update_check(copy.services, root=copy.root)
    assert row["status"] == "warn" and "G:001.0630" in row["detail"] and "Files of CarlEgid changed." in row["detail"]
    assert "Settings > Updates" in row["hint"]


def test_a_failed_update_warns_with_its_reason(copy):
    _save(copy, "update_apply.json", {"state": "rolled_back", "requested_at": time.time() - 60,
                                      "error": _said("The update was undone (the new version did not start).")})
    row = blockers.update_check(copy.services, root=copy.root)
    assert row["status"] == "warn" and "rolled_back" in row["detail"] and "did not start" in row["detail"]
    # a later check that finds this copy up to date: the old failure no longer blocks anything
    _save(copy, "update_check.json", {"state": "up_to_date", "version": "G:001.0622", "checked_at": time.time()})
    assert blockers.update_check(copy.services, root=copy.root)["status"] == "ok"


def test_an_available_update_a_failed_check_and_a_stale_check_are_information(copy):
    _save(copy, "update_check.json", {"state": "available", "version": "G:001.0622", "remote_version": "G:001.0630",
                                      "checked_at": time.time(), "blockers": [], "can_update": True})
    assert blockers.update_check(copy.services, root=copy.root)["status"] == "info"
    _save(copy, "update_check.json", {"state": "unavailable", "checked_at": time.time(),
                                      "error": _said("GitHub could not be read: timeout.")})
    row = blockers.update_check(copy.services, root=copy.root)
    assert row["status"] == "info" and "GitHub could not be read" in row["detail"]
    _save(copy, "update_check.json", {"state": "available", "version": "G:001.0600", "checked_at": time.time(),
                                      "blockers": [_said("old")]})
    row = blockers.update_check(copy.services, root=copy.root)
    assert row["status"] == "info" and "before this version was installed" in row["detail"]


def test_the_signature_note_is_information_never_a_warning(copy):
    row = blockers.signature_check(copy.root)
    assert (row["id"], row["status"]) == ("update_signature", "info") and "allowed_signers" in row["detail"]
    (copy.root / "config" / "allowed_signers").write_text(
        "carlegid-release namespaces=\"git\" ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOb1 CarlEgid release\n")
    row = blockers.signature_check(copy.root)
    assert row["status"] == "ok" and "1 release keys" in row["detail"]


def test_blocker_checks_gathers_every_row(copy, monkeypatch):
    _programs(monkeypatch, [])
    monkeypatch.setattr(blockers, "update_check", lambda services: blockers.check(
        "update_blocked", "blockers", "ok", "Update blocked"))
    monkeypatch.setattr(blockers, "signature_check", lambda: blockers.check(
        "update_signature", "blockers", "info", "Release signature"))
    services = SimpleNamespace(**vars(_gpu_services()), database=None, settings=copy.services.settings)
    ids = [row["id"] for row in asyncio.run(blockers.blocker_checks(services))]
    assert ids == ["gpu_busy", "update_blocked", "update_signature"]      # nothing of an earlier version: no row
