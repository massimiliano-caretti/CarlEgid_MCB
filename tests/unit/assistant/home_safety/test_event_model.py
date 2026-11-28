"""
Home safety's event model and its store (engine/assistant/home_safety, HS4):
  - one sound is a suspicion, never an alarm; a sound with a corroborating source (a pose, later) is an alarm; a
    source that alarms alone does; the same kind inside the cooldown is a repeat; one alert per incident;
  - a weak or media-weighed signal is dismissed with its reason; every decision is a JSON row of labels;
  - the store keeps the armed state and the decisions within the retention and the count limit;
  - the monitor does nothing while off or disarmed, logs everything while armed, sends nothing (the alert stub);
  - every future source is declared (HS6-HS9) and plugs in without touching the model.
"""

from __future__ import annotations

import json

from engine.assistant.home_safety import alerts, media, model, monitor, signals, sounds
from engine.assistant.home_safety.signals import Signal
from engine.assistant.home_safety.store import SafetyStore
from engine.core.settings.home_safety import HomeSafetySettings

T0 = 1_760_000_000.0


def hs(**more) -> HomeSafetySettings:
    return HomeSafetySettings(enabled=True, sense_sounds=True, **more)


def sound(kind: str = "incident.thud", score: float = 0.8, at: float = T0, media_on: bool = False) -> Signal:
    return Signal("sound", kind, score, at, labels={"media": True} if media_on else {})


# ---------------------------------------------------------------------------
# The model
# ---------------------------------------------------------------------------

def test_one_sound_is_a_suspicion_and_repeats_inside_the_cooldown():
    state, config = model.ModelState(), hs(cooldown_s=60)
    assert model.decide(state, sound(), config)["decision"] == "suspicion"
    repeat = model.decide(state, sound(at=T0 + 10), config)
    assert repeat["decision"] == "repeat" and repeat["reason"] == "cooldown"
    assert model.decide(state, sound("incident.glass", at=T0 + 11), config)["decision"] == "suspicion"   # other kind
    assert model.decide(state, sound(at=T0 + 61), config)["decision"] == "suspicion"


def test_weak_and_media_weighed_signals_are_dismissed_with_their_reason():
    state, config = model.ModelState(), hs()
    assert model.decide(state, sound(score=0.1), config)["reason"] == "low"
    dismissed = model.decide(state, sound(score=0.2, media_on=True), config)
    assert dismissed["decision"] == "dismissed" and dismissed["reason"] == "media"


def test_a_sound_with_a_pose_is_an_alarm_and_one_alert_per_incident():
    state, config = model.ModelState(), hs(corroboration_s=30, cooldown_s=120)
    model.decide(state, sound(), config)
    alarm = model.decide(state, Signal("pose", "fall", 0.9, T0 + 5), config)
    assert alarm["decision"] == "alarm" and alarm["with"] == ["sound:incident.thud"]
    again = model.decide(state, Signal("pose", "fall_again", 0.9, T0 + 6), config)
    assert again["decision"] == "repeat" and again["reason"] == "alarm_cooldown"
    late = model.ModelState()
    model.decide(late, sound(), config)
    assert model.decide(late, Signal("pose", "fall", 0.9, T0 + 31), config)["decision"] == "suspicion"


def test_a_source_that_alarms_alone_does_and_an_unknown_one_is_dismissed():
    state, config = model.ModelState(), hs()
    assert model.decide(state, Signal("long_lie", "still", 0.9, T0), config)["decision"] == "alarm"
    assert model.decide(state, Signal("nose", "smoke", 0.9, T0), config)["reason"] == "unknown_source"


def test_every_source_is_declared_built_and_switched_separately():
    assert [name for name, spec in signals.SOURCES.items() if spec.built] == [
        "sound", "pose", "long_lie", "voice_check", "distress_phrase", "distress_gesture", "intrusion",
        "interaction", "vision_check"]
    assert all(spec.setting for spec in signals.SOURCES.values())
    items = {spec.item for spec in signals.SOURCES.values()}
    assert {"HS2", "HS3", "HS5", "HS6", "HS7", "HS8", "HS9"} <= items
    assert all(pair <= set(signals.SOURCES) for pair in signals.CORROBORATING)
    assert not signals.switched_on(hs(), "pose")                     # built, but its own switch is off
    assert signals.switched_on(hs(sense_pose=True), "pose")
    assert not signals.switched_on(hs(), "distress_phrase")          # built, its own switch off


def test_a_decision_row_is_labels_and_numbers_only():
    row = model.decide(model.ModelState(), Signal("sound", "incident.scream", 0.4, T0, raw_score=0.8,
                                                  labels={"media": True}), hs())
    assert json.loads(json.dumps(row)) == row
    assert row["signal"] == {"source": "sound", "kind": "incident.scream", "score": 0.4, "raw_score": 0.8, "at": T0,
                             "media": True}


# ---------------------------------------------------------------------------
# The sounds
# ---------------------------------------------------------------------------

def test_sound_signals_are_weighed_down_while_media_plays():
    media.reset()
    quiet = {"incident_classes": {"incident.thud": 0.6, "incident.glass": 0.1}, "media_score": 0.0}
    found = sounds.signals_of(hs(), quiet, T0)
    assert [(item.kind, item.score, item.raw_score) for item in found] == [("incident.thud", 0.6, None)]
    tv = {**quiet, "media_score": 0.5}
    [weighed] = sounds.signals_of(hs(media_weight=0.5), tv, T0)
    assert weighed.score == 0.3 and weighed.raw_score == 0.6 and weighed.labels == {"media": True}
    media.note({"playing": True, "position": 10, "duration": 100}, T0)       # her own player
    assert sounds.media_present(quiet, T0 + 80) and not sounds.media_present(quiet, T0 + 95)
    media.note(None, T0)
    assert not media.playing(T0 + 1)
    assert sounds.signals_of(hs(), {"hearing_status": "working"}, T0) == []


# ---------------------------------------------------------------------------
# The store and the monitor
# ---------------------------------------------------------------------------

def test_the_store_keeps_the_retention_and_the_limit(tmp_path):
    store = SafetyStore(tmp_path)
    assert store.state()["armed"] is False and not store.folder.exists()     # nothing created by a read
    store.append([{"at": T0 - 40 * 86400, "decision": "suspicion"}], T0 - 40 * 86400)
    store.append([{"at": T0 + i, "decision": "suspicion", "i": i} for i in range(100)], T0, 30, 20)
    rows = store.events(limit=1000, now=T0, retention_days=30, max_events=20)
    assert len(rows) == 20 and rows[0]["i"] == 99                            # newest first, the oldest gone
    lines = (store.folder / "events.jsonl").read_text().splitlines()
    assert len(lines) == 20                                                   # the rewrite happened


def test_the_monitor_is_silent_off_and_disarmed_and_logs_when_armed(tmp_path, isolated_settings):
    monitor.forget()
    settings = isolated_settings
    watch = monitor.Monitor(tmp_path)
    assert watch.observe(settings, [sound()], T0) == []                       # off by default
    settings.home_safety = hs()
    assert watch.observe(settings, [sound()], T0) == []                       # on, disarmed
    assert not (tmp_path / "home_safety" / "events.jsonl").exists()
    status = watch.arm(settings, True, "owner", T0)
    assert status["armed"] and status["senses"][0]["name"] == "sound"
    rows = watch.observe(settings, [sound(at=T0 + 1), Signal("long_lie", "still", 0.9, T0 + 2)], T0 + 2)
    assert [row["decision"] for row in rows] == ["suspicion"]                 # long_lie is not built: never read
    logged = watch.events(settings, now=T0 + 3)
    assert [row["decision"] for row in logged] == ["suspicion", "armed"]


def test_an_alarm_and_the_test_alert_reach_only_the_stub(tmp_path, isolated_settings, monkeypatch):
    settings = isolated_settings
    settings.home_safety = hs()
    monkeypatch.setitem(signals.SOURCES, "pose", signals.SOURCES["pose"].__class__("pose", "sense_sounds",
                                                                                 "suspicion", True, "HS2"))
    watch = monitor.Monitor(tmp_path)
    watch.arm(settings, True, "owner", T0)
    rows = watch.observe(settings, [sound(at=T0), Signal("pose", "fall", 0.9, T0 + 3)], T0 + 3)
    assert rows[-1]["decision"] == "alarm" and rows[-1]["alert"] == alerts.NOT_CONFIGURED
    outcome = watch.test_alert(settings, "owner", T0 + 4)
    assert outcome["sent"] == [] and outcome["message"] == alerts.NOT_CONFIGURED_TEXT
    assert outcome["message_key"] == alerts.NOT_CONFIGURED_TEXT
    assert watch.events(settings, now=T0 + 5)[0] == {"at": T0 + 4, "by": "owner", "decision": "test_alert",
                                                    "alert": "not_configured"}


def test_the_sound_sense_says_what_it_still_needs(isolated_settings):
    settings = isolated_settings
    settings.home_safety = hs()
    needs = monitor.sound_needs(settings)
    assert needs == [monitor.NO_LISTENER]                              # the self's hearing is gone
    [sense] = [item for item in monitor.senses(settings) if item["name"] == "sound"]
    assert sense["on"] and not sense["ready"]
