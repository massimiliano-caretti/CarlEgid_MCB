"""
Garmin live cues reach Presence (engine/domains/everyday/presence/workout.py, the listener of engine/domains/everyday/garmin/live.py):

  - a running live session appears in the here-and-now note (heart rate, zone, minutes, last cue); nothing when no
    session runs, when the broadcast is stale, or for a network user;
  - zone cues become interface notifications (never pushed to phone channels) ONLY when the session was started with
    announce_cues; the end of the session clears the state;
  - garmin_live start connects Presence (its schema offers announce_cues).
"""

from __future__ import annotations

import time
from datetime import datetime
from types import SimpleNamespace

import pytest

from engine.domains.everyday.garmin import live
from engine.domains.everyday.presence import here_now, workout


class FakeTasks:
    def __init__(self):
        self.sent = []

    def notify(self, user_id, title, body, conversation_id=None, push=True):
        self.sent.append((user_id, str(title), body, push))


@pytest.fixture()
def services():
    tasks = FakeTasks()
    yield SimpleNamespace(scheduler=SimpleNamespace(tasks=tasks), tasks=tasks)
    workout.disconnect()


def _session():
    return live.LiveSession(zones=[(1, 100, 120), (2, 120, 140), (3, 140, 160), (4, 160, 180), (5, 180, 200)],
                            cue_hold_s=0, cue_interval_s=0)


def test_cues_announced_only_when_asked(services):
    workout.connect(services, announce_cues=True)
    session = _session()
    now = time.time()
    session.add({"heart_rate": 150}, now)
    session.add({"heart_rate": 165}, now + 1)
    assert [s[2] for s in services.tasks.sent] == ["You're in zone 3 (150 bpm)", "You're in zone 4 (165 bpm)"]
    assert all(s[0] is None and s[1] == "Workout" and s[3] is False for s in services.tasks.sent)
    lines = workout.provider(services, None, datetime.now())
    assert lines and "165 bpm" in lines[0] and "zone 4" in lines[0] and "last cue: You're in zone 4" in lines[0]
    assert workout.provider(services, "network-user", datetime.now()) == []
    live._publish({"type": "stopped"})
    assert workout.provider(services, None, datetime.now()) == []

    services.tasks.sent.clear()
    workout.connect(services, announce_cues=False)
    quiet = _session()
    quiet.add({"heart_rate": 150}, time.time())
    assert services.tasks.sent == [] and "zone 3" in workout.provider(services, None, datetime.now())[0]


def test_stale_and_no_session(services):
    workout.connect(services)
    assert workout.provider(services, None, datetime.now()) == []
    _session().add({"heart_rate": 130}, time.time() - 600)              # last broadcast 10 minutes ago
    assert workout.provider(services, None, datetime.now()) == []
    assert workout.PROVIDER in here_now._providers
    workout.disconnect()
    assert workout.PROVIDER not in here_now._providers


def test_garmin_live_start_connects_presence():
    import inspect

    from engine.domains.everyday.garmin.tools import GarminLiveTool

    assert "announce_cues" in GarminLiveTool.input_schema["properties"]
    source = inspect.getsource(GarminLiveTool.run)
    assert "workout.connect(context.services" in source
