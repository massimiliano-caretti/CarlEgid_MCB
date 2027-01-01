"""
The update notice (FEAT-2, engine/app/updates.py): updates.notify is off by default and then GitHub is never asked;
on, the background check asks at most once a day (the last saved check, the button's included, counts; a failed or
unsaved attempt too; a clock moved back asks once more); the notice is read from the saved check only, for THIS
version; the settings route writes the owner's settings.local.yaml and /api/config carries the notice. No network:
the check itself is a fake.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

from engine.app import updates

DAY = updates.NOTICE_INTERVAL_S


def settings_for(tmp_path, notify=True):
    return SimpleNamespace(updates=SimpleNamespace(notify=notify), paths=SimpleNamespace(data_dir=tmp_path))


def save(tmp_path, **check):
    path = updates.check_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(check))


def test_off_by_default_and_never_asks(tmp_path, isolated_settings):
    assert isolated_settings.updates.notify is False and updates.notify_on(isolated_settings) is False
    asked = []
    check = updates.NoticeCheck(settings_for(tmp_path, notify=False), clock=lambda: 1e9, run=asked.append)
    assert check.run_if_due() is False and asked == []
    assert updates.notify_on(SimpleNamespace()) is False                     # an old settings object: off
    assert updates.notify_on(settings_for(tmp_path, notify="yes")) is False   # only a real true turns it on


def test_the_daily_throttle(tmp_path, monkeypatch):
    from engine.core.platform import net_block

    monkeypatch.setattr(net_block, "blocked_for", lambda user_id: False)
    now = [1_000_000.0]
    asked = []

    def fake_check(data_dir):                         # what check() does: the answer saved with its time
        asked.append(now[0])
        save(data_dir, state="up_to_date", checked_at=now[0])

    check = updates.NoticeCheck(settings_for(tmp_path), clock=lambda: now[0], run=fake_check)
    assert check.run_if_due() is True and asked == [1_000_000.0]       # never checked: asked at once
    for step in (60, 3600, DAY - 61):                                  # the same day: never again
        now[0] = 1_000_000.0 + step
        assert check.run_if_due() is False
    assert len(asked) == 1
    now[0] = 1_000_000.0 + DAY                                         # a day later: once more
    assert check.run_if_due() is True and check.run_if_due() is False and len(asked) == 2

    # the button's check counts too: pressed an hour ago, the background check waits for its day
    fresh = updates.NoticeCheck(settings_for(tmp_path), clock=lambda: now[0], run=fake_check)
    save(tmp_path, state="available", checked_at=now[0] - 3600)
    assert fresh.run_if_due() is False and len(asked) == 2


def test_a_failed_or_unsaved_attempt_and_a_clock_moved_back(tmp_path, monkeypatch):
    from engine.core.platform import net_block

    monkeypatch.setattr(net_block, "blocked_for", lambda user_id: False)
    now = [5_000_000.0]
    attempts = []

    def full_disk(data_dir):
        attempts.append(now[0])
        raise OSError("No space left on device")

    check = updates.NoticeCheck(settings_for(tmp_path), clock=lambda: now[0], run=full_disk)
    try:
        check.run_if_due()
    except OSError:
        pass
    now[0] += 600
    assert check.run_if_due() is False and len(attempts) == 1          # remembered in memory: not every tick
    assert updates.notice_due({"checked_at": now[0] + 3600}, now[0])    # a check dated in the future: due once
    assert updates.notice_due({"checked_at": "garbage"}, now[0]) and updates.notice_due({}, now[0])
    assert not updates.notice_due({"checked_at": now[0] - 10}, now[0])


def test_the_internet_blocked_by_the_owner(tmp_path, monkeypatch):
    from engine.core.platform import net_block

    monkeypatch.setattr(net_block, "blocked_for", lambda user_id: True)
    asked = []
    check = updates.NoticeCheck(settings_for(tmp_path), clock=lambda: 1e9, run=asked.append)
    assert check.run_if_due() is False and asked == []


def test_the_notice_comes_from_the_saved_check_for_this_version(tmp_path):
    assert updates.notice(tmp_path, "G:001.0619") is None                       # never checked
    save(tmp_path, state="available", version="G:001.0619", remote_version="G:001.0622", remote_head="f" * 40,
         behind=7)
    assert updates.notice(tmp_path, "G:001.0619") == {"version": "G:001.0622", "head": "f" * 40, "behind": 7}
    assert updates.notice(tmp_path, "G:001.0622") is None                       # already updated (by the CLI too)
    save(tmp_path, state="up_to_date", version="G:001.0619", remote_head="f" * 40)
    assert updates.notice(tmp_path, "G:001.0619") is None
    updates.check_path(tmp_path).write_text("{not json")
    assert updates.notice(tmp_path, "G:001.0619") is None


def test_the_setting_route_and_the_config(isolated_settings, monkeypatch):
    from fastapi.testclient import TestClient

    from engine.app.launch import config_file
    from engine.core import version
    from engine.core.settings.config_files import local_config_path
    from engine.main import create_app

    import asyncio
    import time

    from engine.core.platform import net_block

    def no_network(*args, **kwargs):
        raise AssertionError("GitHub may not be asked from a test")
    monkeypatch.setattr(updates, "inspect", no_network)
    monkeypatch.setattr(net_block, "blocked_for", lambda user_id: False)
    asked = []
    monkeypatch.setattr(updates, "check", lambda data_dir: asked.append(data_dir))
    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        job = next(job for job in app.state.services.scheduler._system_jobs if job.name == "Update check")
        asyncio.run(job.action())
        assert asked == []                                              # off: the engine's job asks nothing
        assert client.get("/api/config").json()["update_notice"] is None
        assert client.get("/api/system/updates").json()["notify"] is False
        save(isolated_settings.paths.data_dir, state="available", version=version.current(),
             remote_version="G:999.0001", remote_head="a" * 40, behind=3)
        assert client.get("/api/config").json()["update_notice"] is None           # off: nothing shown
        assert client.put("/api/system/updates/notify", json={"on": True}).json()["notify"] is True
        data_dir = isolated_settings.paths.data_dir
        save(data_dir, state="up_to_date", checked_at=time.time() - 3600)    # checked an hour ago: not due
        asyncio.run(job.action())
        assert asked == []
        save(data_dir, state="up_to_date", checked_at=time.time() - updates.NOTICE_INTERVAL_S - 1)   # a day ago: once
        asyncio.run(job.action())
        asyncio.run(job.action())
        assert asked == [data_dir]
        save(data_dir, state="available", version=version.current(), remote_version="G:999.0001",
             remote_head="a" * 40, behind=3)
        local = local_config_path(config_file()).read_text(encoding="utf-8")
        assert "updates:" in local and "notify: true" in local
        assert client.get("/api/config").json()["update_notice"] == {"version": "G:999.0001", "head": "a" * 40,
                                                                    "behind": 3}
        assert client.put("/api/system/updates/notify", json={"on": False}).json()["notify"] is False
        assert client.get("/api/config").json()["update_notice"] is None
    with TestClient(app, client=("192.168.1.50", 50000)) as other:
        assert other.put("/api/system/updates/notify", json={"on": True}).status_code in (401, 403)
