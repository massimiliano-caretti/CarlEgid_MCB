"""
The camera watches in the "here and now" note (engine/domains/everyday/presence/here_now.py _camera_watch; I181, the
presence row "layer 1" of docs/AGENT_REVIEW_2026-10-10.md), behind presence.camera_watch_note (off by default):

  - off: no line, even with a watch running (the note is byte-identical to before);
  - on: the running watch's cameras (a dropped camera left out), its end time, the motion snapshots and how long ago
    the last one was; an ended or stopped watch says nothing; a network user never sees it;
  - the camera module is never imported by the note: no watch ever ran = nothing to say, no import cost.
"""

from __future__ import annotations

import asyncio
import subprocess
import sys
import time
from datetime import datetime, timedelta
from types import SimpleNamespace

from engine.core.settings import PresenceSettings
from engine.domains.everyday.presence import here_now


class Running:
    def done(self) -> bool:
        return False


def _services(on: bool):
    return SimpleNamespace(settings=SimpleNamespace(presence=PresenceSettings(camera_watch_note=on)))


def _watch(stopped: str = "", task=None):
    from engine.domains.everyday.cameras.watch import Watch

    now = datetime(2026, 12, 22, 22, 0).astimezone()
    watch = Watch("w1", ["c1", "c2", "c3"], {"c1": "Garden", "c2": "Porch", "c3": "Garage"}, now,
                  now + timedelta(hours=8), 30.0, 60, captures=3, dropped=["c3"], stopped=stopped)
    watch.recent = {"c1": [time.monotonic() - 900], "c2": [time.monotonic() - 125]}
    watch.task = Running() if task is None else task
    return watch, now


def test_off_by_default_and_on_names_the_running_watch(monkeypatch):
    from engine.domains.everyday.cameras import watch as watch_module

    watch, now = _watch()
    monkeypatch.setattr(watch_module, "WATCHES", {"w1": watch})
    assert PresenceSettings().camera_watch_note is False
    assert here_now._camera_watch(_services(False), None, now, now) == []
    lines = here_now._camera_watch(_services(True), None, now, now)
    assert lines == ["- Camera watch running: Garden, Porch until 06:00; 3 motion snapshots so far, the last 2 min "
                     "ago (camera_analyze describes them when asked)"]
    assert here_now._camera_watch(_services(True), "network-user", now, now) == []
    situation = "\n".join(here_now.situation(_services(True), None, now))
    assert "Camera watch running: Garden, Porch" in situation
    assert "Camera watch" not in "\n".join(here_now.situation(_services(False), None, now))


def test_ended_or_stopped_watches_say_nothing(monkeypatch):
    from engine.domains.everyday.cameras import watch as watch_module

    stopped, now = _watch(stopped="stopped by the user")
    finished = asyncio.new_event_loop()
    try:
        done_task = finished.create_task(asyncio.sleep(0))
        finished.run_until_complete(done_task)
    finally:
        finished.close()
    ended, _ = _watch(task=done_task)
    monkeypatch.setattr(watch_module, "WATCHES", {"a": stopped, "b": ended})
    assert here_now._camera_watch(_services(True), None, now, now) == []


def test_the_note_never_imports_the_camera_module():
    code = ("import sys; from types import SimpleNamespace; from engine.core.settings import PresenceSettings;"
            "from engine.domains.everyday.presence import here_now;"
            "s = SimpleNamespace(settings=SimpleNamespace(presence=PresenceSettings(camera_watch_note=True)));"
            "from datetime import datetime; now = datetime.now().astimezone();"
            "assert here_now._camera_watch(s, None, now, now) == [];"
            "assert here_now.WATCH_MODULE not in sys.modules; print('ok')")
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert result.stdout.strip() == "ok", result.stderr[-800:]
