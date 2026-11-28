"""
Home safety HS6 and HS7 (engine/assistant/home_safety):
  - the distress phrase: matched whole (case, accents, punctuation ignored), too short a phrase refused, never the
    words logged; a SILENT alarm alone; nothing while off, disarmed, or for an automation's turn;
  - the distress gesture: held for the hold time, reported once per hold, a short detector gap tolerated; the
    skeleton senses start the pose streams (two people a frame for the interaction);
  - the aggression path keeps her quiet (may_speak) for the cooldown: the voice check of HS5 says nothing;
  - intrusion: only while armed with the home empty; a person in the local vision verdict alarms with the snapshot's
    archive id; a false alarm of the camera is no signal; the watch's hook does nothing (no task) while off.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from engine.assistant.home_safety import gestures, intrusion, monitor, phrase, pose_watch, skeletons
from engine.core.settings.home_safety import HomeSafetySettings
from tests.unit.assistant.home_safety import skeleton_fixtures as fx

T0 = 1_760_000_000.0
PHRASES = ["Have you seen my blue umbrella", "ombrello blu"]


def hs(**more) -> HomeSafetySettings:
    return HomeSafetySettings(enabled=True, **more)


@pytest.fixture
def armed(tmp_path, isolated_settings):
    monitor.forget()
    skeletons.forget()
    isolated_settings.home_safety = hs(sense_phrase=True, distress_phrases=list(PHRASES), sense_gesture=True,
                                       distress_gesture="hands_on_head", gesture_hold_s=2.0, sense_intrusion=True)
    watch = monitor.monitor_for(tmp_path)
    watch.arm(isolated_settings, True, "owner", T0)
    yield isolated_settings, watch
    monitor.forget()
    skeletons.forget()


# ---------------------------------------------------------------------------
# HS6: the phrase
# ---------------------------------------------------------------------------

def test_the_phrase_is_matched_whole_ignoring_case_accents_and_punctuation():
    assert phrase.matched("hey... HAVE you   seen my Blue-Umbrella?!", PHRASES) == 0
    assert phrase.matched("dov'è l'Ombrèllo  BLU", PHRASES) == 1
    assert phrase.matched("have you seen my blue umbrellas", PHRASES) is None        # whole words only
    assert phrase.matched("aiuto", ["aiuto"]) is None                                # one word: refused
    assert phrase.usable(["aiuto", "Ombrello Blu"]) == ["", "ombrello blu"]


def test_the_phrase_raises_a_silent_alarm_and_logs_no_words(armed, tmp_path):
    settings, watch = armed
    rows = phrase.heard(settings, tmp_path, "Ciao, hai visto il mio ombrello blu?", "telegram", T0 + 1)
    assert [(row["decision"], row["reason"], row.get("silent")) for row in rows] == [("alarm", "alone", True)]
    assert rows[0]["signal"] == {"source": "distress_phrase", "kind": "phrase", "score": 1.0, "at": T0 + 1,
                                 "phrase": 1, "channel": "telegram"}
    logged = (tmp_path / "home_safety" / "events.jsonl").read_text()
    assert "ombrello" not in logged.lower() and "ciao" not in logged.lower()
    assert not watch.may_speak(T0 + 2) and watch.may_speak(T0 + 1 + 121)          # quiet for the cooldown
    assert phrase.heard(settings, tmp_path, "nothing to see here", "chat", T0 + 3) == []


def test_the_phrase_does_nothing_off_or_disarmed(tmp_path, isolated_settings):
    monitor.forget()
    isolated_settings.home_safety = hs(sense_phrase=False, distress_phrases=list(PHRASES))
    assert phrase.heard(isolated_settings, tmp_path, "ombrello blu", "chat", T0) == []
    isolated_settings.home_safety = hs(sense_phrase=True, distress_phrases=list(PHRASES))
    assert phrase.heard(isolated_settings, tmp_path, "ombrello blu", "chat", T0) == []     # disarmed
    assert not (tmp_path / "home_safety").exists()
    with pytest.raises(ValueError):
        HomeSafetySettings(distress_gesture="wave")


def test_the_phrase_sense_says_it_needs_a_phrase(isolated_settings):
    isolated_settings.home_safety = hs(sense_phrase=True, distress_phrases=["aiuto"])
    [sense] = [s for s in monitor.senses(isolated_settings) if s["name"] == "distress_phrase"]
    assert sense["on"] and not sense["ready"] and sense["needs"] == ["home_safety.distress_phrases"]


# ---------------------------------------------------------------------------
# HS6: the gesture
# ---------------------------------------------------------------------------

def test_the_gesture_rules_tell_the_gestures_from_standing():
    assert gestures.hands_on_head(fx.hands_on_head()) and not gestures.hands_on_head(fx.standing())
    assert gestures.arms_crossed(fx.arms_crossed()) and not gestures.arms_crossed(fx.standing())
    assert not gestures.hands_on_head(fx.arms_crossed()) and not gestures.arms_crossed(fx.hands_on_head())
    hidden = dict(fx.hands_on_head())
    hidden[15] = (0.5, 0.3, 0.0, 0.1)                                               # not visible: no guess
    assert not gestures.hands_on_head(hidden)


def test_the_gesture_counts_once_held_and_tolerates_a_short_gap():
    tracker = gestures.GestureTracker("hands_on_head", hold_s=2.0)
    shown = [tracker.step(T0 + i * 0.5, [fx.standing(0.2), fx.hands_on_head(0.7)]) for i in range(4)]
    assert shown == [False, False, False, False]                                    # 1.5 s held
    assert tracker.step(T0 + 2.0, []) is False                                      # one frame lost
    assert tracker.step(T0 + 2.1, [fx.hands_on_head()]) is True                     # 2.1 s: once
    assert tracker.step(T0 + 2.6, [fx.hands_on_head()]) is False                    # not again while held
    assert tracker.step(T0 + 4.0, []) is False                                      # released
    assert tracker.step(T0 + 4.2, [fx.hands_on_head()]) is False                    # a new hold starts


def test_the_gesture_frames_raise_a_silent_alarm(armed, tmp_path, monkeypatch):
    settings, watch = armed
    rows = []
    for i in range(6):
        rows += skeletons.frame(settings, tmp_path, "kitchen", T0 + i * 0.5, [fx.hands_on_head()])
    assert [(row["decision"], row.get("silent")) for row in rows] == [("alarm", True)]
    assert rows[0]["signal"]["gesture"] == "hands_on_head" and rows[0]["signal"]["camera"] == "kitchen"
    monkeypatch.setattr(pose_watch, "needs", lambda settings: [])                  # MediaPipe + ffmpeg found
    [sense] = [s for s in monitor.senses(settings) if s["name"] == "distress_gesture"]
    assert sense["ready"] and sense["needs"] == []


def test_the_skeleton_senses_need_the_pose_stream_and_start_it(isolated_settings, monkeypatch):
    skeletons.forget()
    monkeypatch.setattr(pose_watch, "needs", lambda settings: ["pose:mediapipe"])
    isolated_settings.home_safety = hs(sense_gesture=True, distress_gesture="arms_crossed", sense_interaction=True)
    found = {s["name"]: s for s in monitor.senses(isolated_settings)}
    assert found["distress_gesture"]["needs"] == ["pose:mediapipe"]
    assert found["interaction"]["needs"] == ["home_safety.sense_sounds", "pose:mediapipe", skeletons.TWO_PEOPLE]
    assert pose_watch.watching(isolated_settings) and skeletons.poses_wanted(isolated_settings) == 2
    isolated_settings.home_safety = hs(sense_gesture=True)                          # no gesture chosen
    assert not pose_watch.watching(isolated_settings) and skeletons.poses_wanted(isolated_settings) == 1


def test_her_voice_check_stays_silent_on_the_aggression_path(armed, tmp_path):
    from engine.assistant.home_safety import voice_check

    settings, _ = armed
    settings.home_safety.voice_check = True
    monitor.monitor_for(settings.paths.data_dir).arm(settings, True, "owner")       # the engine's own data folder
    assert phrase.heard(settings, settings.paths.data_dir, "ombrello blu", "chat")  # the silent alarm, now
    spoken = []

    class Voice:
        async def say(self, text):
            spoken.append(text)

    stream = SimpleNamespace(key="webcam", name="webcam")
    note = asyncio.run(voice_check.after_fall(SimpleNamespace(settings=settings), stream, {}, Voice()))
    assert note["reason"] == "silenced" and spoken == []


# ---------------------------------------------------------------------------
# HS7: intrusion
# ---------------------------------------------------------------------------

def verdict(relevant, subjects):
    return SimpleNamespace(relevant=relevant, subjects=subjects, model="qwen2.5vl:3b")


def test_a_person_in_the_verdict_is_an_intrusion_and_a_false_alarm_is_not():
    signal = intrusion.signal_of(verdict(True, ["person", "cat"]), "garden", "abc123", T0)
    assert signal.source == "intrusion" and signal.score == 1.0
    assert signal.labels == {"camera": "garden", "snapshot": "abc123", "subjects": ["person"], "model": "qwen2.5vl:3b"}
    assert intrusion.signal_of(verdict(False, ["person"]), "garden", "x", T0) is None
    assert intrusion.signal_of(verdict(True, ["cat"]), "garden", "x", T0) is None
    assert intrusion.signal_of(verdict(None, ["person"]), "garden", "x", T0).score == intrusion.UNCLEAR_SCORE


def test_intrusion_only_while_the_home_is_empty(armed, tmp_path, monkeypatch):
    settings, watch = armed
    snapshot = tmp_path / "snap.jpg"
    snapshot.write_bytes(b"\xff\xd8 tiny")
    calls = []

    async def analyse(services, images, focus=""):
        calls.append((images, focus))
        return verdict(True, ["person"])

    from engine.domains.everyday.cameras import vision
    monkeypatch.setattr(vision, "analyse", analyse)
    assert not intrusion.active(settings, tmp_path)                              # armed, somebody home
    assert intrusion.after_motion(None, settings, tmp_path, "door", "i1", snapshot, T0 + 1) is None
    watch.arm(settings, True, "owner", T0 + 2, away=True)
    assert watch.status(settings, T0 + 2)["away"] is True
    rows = asyncio.run(intrusion.look(None, settings, tmp_path, "door", "i2", snapshot, T0 + 3))
    assert calls == [([b"\xff\xd8 tiny"], intrusion.FOCUS)]
    assert rows[0]["decision"] == "alarm" and rows[0]["signal"]["snapshot"] == "i2"
    assert "tiny" not in (tmp_path / "home_safety" / "events.jsonl").read_text()     # never the picture
    watch.arm(settings, True, "owner", T0 + 4)                                    # back home: no intrusion read
    from engine.assistant.home_safety.signals import Signal
    assert watch.observe(settings, [Signal("intrusion", "intrusion.person", 1.0, T0 + 5)], T0 + 5) == []


def test_a_look_without_a_local_model_is_logged_and_never_raises(armed, tmp_path, monkeypatch):
    settings, watch = armed
    watch.arm(settings, True, "owner", T0, away=True)
    from engine.domains.everyday.cameras import vision

    async def unavailable(services, images, focus=""):
        raise vision.LocalVisionUnavailable("none")

    monkeypatch.setattr(vision, "analyse", unavailable)
    snapshot = tmp_path / "s.jpg"
    snapshot.write_bytes(b"x")
    assert asyncio.run(intrusion.look(None, settings, tmp_path, "door", "i", snapshot, T0 + 1)) == []
    [row] = [r for r in watch.events(settings, now=T0 + 2) if r["decision"] == "look_failed"]
    assert row["reason"] == "no_local_model" and json.loads(json.dumps(row)) == row


def test_the_watch_hook_does_nothing_while_off(tmp_path, isolated_settings):
    monitor.forget()
    assert intrusion.after_motion(None, isolated_settings, tmp_path, "door", "i", tmp_path / "s.jpg", T0) is None
    assert not (tmp_path / "home_safety").exists()
