"""
A repair made before the computer was restarted and never checked is named once, in a notice that opens its chat
(technician/reminders.py); a verified one, one of this same start, an old one and one of a deleted chat are not.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from engine.app.warm_up import repairs_to_check
from engine.domains.computing.sysadmin.technician import reminders, store


@pytest.fixture
def desk(tmp_path, monkeypatch):
    monkeypatch.setattr(reminders, "boot_id", lambda: "boot-2")
    sent = []
    services = SimpleNamespace(
        settings=SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path), sysadmin=SimpleNamespace(technician=True)),
        conversations=SimpleNamespace(get_conversation=lambda chat: None if chat == "deleted" else {"user_id": "u1"}),
        scheduler=SimpleNamespace(tasks=SimpleNamespace(notify=lambda *args: sent.append(args))))
    return tmp_path, services, sent


CASE = {"kind": "webcam", "boot_id": "boot-1", "cause": "module", "applied": {"action": "load", "outcome": "ok"}}


def test_a_repair_never_checked_is_named_once_after_the_restart(desk):
    data_dir, services, sent = desk
    store.save(data_dir, "chat-1", CASE)
    asyncio.run(repairs_to_check(services))
    asyncio.run(repairs_to_check(services))                          # the engine started again: not a second time
    assert [(args[0], args[3]) for args in sent] == [("u1", "chat-1")]
    kept = store.load(data_dir, "chat-1")
    assert kept["applied"] == CASE["applied"] and kept["cause"] == "module"      # the case still verifies


def test_nothing_is_said_when_there_is_nothing_to_check(desk):
    data_dir, services, sent = desk
    assert asyncio.run(repairs_to_check(services)) == ""             # no case at all
    store.save(data_dir, "same-start", {**CASE, "boot_id": "boot-2"})
    store.save(data_dir, "verified", {**CASE, "resolved": True})
    store.save(data_dir, "only-proposed", {**CASE, "applied": None})
    store.save(data_dir, "deleted", CASE)
    store.save(data_dir, "old", CASE)
    old = store.path_of(data_dir, "old")
    old.write_text(json.dumps({**json.loads(old.read_text()), "updated": 1.0}))
    (store.folder(data_dir) / "broken.json").write_text("[")
    asyncio.run(repairs_to_check(services))
    assert sent == []


def test_nothing_is_said_with_the_technician_off(desk):
    data_dir, services, sent = desk
    store.save(data_dir, "chat-1", CASE)
    services.settings.sysadmin.technician = False
    asyncio.run(repairs_to_check(services))
    assert sent == []


def test_a_system_without_a_boot_id_reminds_of_nothing(desk):
    data_dir, _, _ = desk
    store.save(data_dir, "chat-1", CASE)
    assert reminders.waiting(data_dir, "", 0.0) == []
