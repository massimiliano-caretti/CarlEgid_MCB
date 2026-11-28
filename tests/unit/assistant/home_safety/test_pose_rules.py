"""
HS2 and HS3 on synthetic skeleton sequences (tests/unit/assistant/home_safety/skeletons.py), pure:
  - a fall (0.6 s, at 8, 4 and 3 fps) is seen once, on the floor; sitting down, lying down slowly on a bed and a noisy
    frame are not falls; a fast drop onto a raised surface is "lying_raised" with score 0 (logged as dismissed);
  - the long lie: its levels one by one with a rising score, ended by getting up or by the voice check's cancel,
    started by a thud followed by a person lying, never by a thud alone or by lying on a bed;
  - the event model lets a HIGHER long-lie level through the alarm cooldown (escalated), a fall with a thud is an
    alarm; the hardware profile; the drill.
"""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from engine.assistant.home_safety import drill, model, monitor, pose_profile
from engine.assistant.home_safety.fall import Falls
from engine.assistant.home_safety.long_lie import LongLie
from engine.assistant.home_safety.pose_session import PoseSession
from engine.assistant.home_safety.signals import Signal
from engine.assistant.home_safety.skeleton import Body, motion
from engine.core.settings.home_safety import HomeSafetySettings

from tests.unit.assistant.home_safety import skeletons as sk

T0 = 1_760_000_000.0


def hs(**more) -> HomeSafetySettings:
    return HomeSafetySettings(**{"enabled": True, "sense_pose": True, "sense_long_lie": True, **more})


def run(frames, settings=None, thud_at=None) -> tuple[list[Signal], PoseSession]:
    session = PoseSession(settings or hs(), "hall", aspect=1.0)
    found = []
    for t, points in frames:
        if thud_at is not None and abs(t - thud_at) < 1e-6:
            session.thud(T0 + t)
        found += session.frame(points, T0 + t)
    return found, session


def kinds(signals) -> list[str]:
    return [signal.kind for signal in signals]


# ---------------------------------------------------------------------------
# The geometry
# ---------------------------------------------------------------------------

def test_the_geometry_of_a_standing_and_a_lying_body():
    up, down = Body.of(sk.standing(), 1.0), Body.of(sk.lying_on(0.92), 1.0)
    assert up.trunk_deg == pytest.approx(90.0) and up.box_h > up.box_w and up.ankle_y == pytest.approx(0.95)
    assert down.trunk_deg < 10 and down.box_w > down.box_h
    assert Body.of({}, 1.0) is None and Body.of({23: (0.5, 0.5, 0, 0.1), 11: (0.5, 0.3, 0, 1)}, 1.0) is None
    assert motion(sk.lying_on(0.92), sk.lying_on(0.92), 1.0) == pytest.approx(0.0)
    assert motion(sk.lying_on(0.92), sk.lying_on(0.92, hip_x=0.6), 1.0) > 0.1


# ---------------------------------------------------------------------------
# HS2: the fall rules
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("fps", [8.0, 4.0, 3.0])
def test_a_fall_is_seen_once_on_the_floor(fps):
    found, _ = run(sk.fall(fps), hs(sense_long_lie=False))
    assert kinds(found) == ["fall"]
    fall = found[0]
    assert fall.source == "pose" and fall.score >= 0.6 and fall.labels["floor"] == "floor"
    assert fall.labels["drop"] >= 0.3 and fall.labels["speed"] >= 0.6 and fall.labels["camera"] == "hall"


@pytest.mark.parametrize("frames", [sk.sit_down(), sk.lie_down_slowly(), sk.fall(8.0, fall_s=2.5)],
                         ids=["sit_down", "lie_down_on_a_bed", "slow_lowering"])
def test_sitting_and_lying_down_slowly_are_not_falls(frames):
    found, _ = run(frames, hs(sense_long_lie=False))
    assert found == []


def test_a_fast_drop_onto_a_raised_surface_is_logged_as_lying_raised():
    found, _ = run(sk.flop_on_sofa(), hs(sense_long_lie=False))
    assert kinds(found) == ["lying_raised"] and found[0].score == 0.0 and found[0].labels["floor"] == "raised"
    row = model.decide(model.ModelState(), found[0], hs())
    assert row["decision"] == "dismissed" and row["reason"] == "low"


def test_one_noisy_lying_frame_is_not_a_fall_and_no_floor_learned_is_unknown():
    frames = sk.sequence(8.0, (3.0, lambda p: sk.standing()))
    noisy = frames[:12] + [(frames[12][0], sk.lying_on(0.92))] + [(t, sk.standing()) for t, _ in frames[13:]]
    assert run(noisy, hs(sense_long_lie=False))[0] == []
    falls = Falls(hs())                                          # first seen already lying: no height, no fall
    assert all(falls.frame(Body.of(sk.lying_on(0.92), 1.0), T0 + i) is None for i in range(5))
    assert falls.floor_of(Body.of(sk.lying_on(0.92), 1.0)) == "unknown"


def test_no_person_seen_is_never_a_fall():
    found, session = run([(i / 8, {}) for i in range(40)])
    assert found == [] and session.frames == 40 and session.with_person == 0


# ---------------------------------------------------------------------------
# HS3: the long lie
# ---------------------------------------------------------------------------

def test_the_long_lie_rises_level_by_level_after_a_fall():
    frames = sk.fall(8.0, lie_s=1.0)
    frames += sk.lie_still(200, fps=2.0, start=frames[-1][0] + 0.5)
    found, _ = run(frames)
    assert kinds(found) == ["fall", "long_lie.level1", "long_lie.level2", "long_lie.level3"]
    lies = found[1:]
    assert [s.labels["level"] for s in lies] == [1, 2, 3] and lies[0].labels["cause"] == "fall"
    assert lies[0].score < lies[1].score < lies[2].score <= 1.0
    assert lies[0].labels["seconds"] >= 30 and lies[0].labels["still_s"] >= 0.8 * lies[0].labels["seconds"]


def test_getting_up_ends_the_long_lie_and_the_cancel_too():
    frames = sk.fall(8.0, lie_s=1.0)
    frames += sk.lie_still(10, start=frames[-1][0] + 0.5)
    frames += sk.get_up(60, start=frames[-1][0] + 0.5)             # up before level 1, and staying up
    found, session = run(frames)
    assert kinds(found) == ["fall"] and session.long_lie.ended == "recovered"
    frames = sk.fall(8.0, lie_s=1.0)
    session = PoseSession(hs(), "hall", 1.0)
    for t, points in frames:
        session.frame(points, T0 + t)
    session.cancel()                                               # "sto bene" (HS5)
    later = [s for t, p in sk.lie_still(60, start=frames[-1][0] + 0.5) for s in session.frame(p, T0 + t)]
    assert later == [] and session.long_lie.ended == "cancelled"


def test_a_thud_then_lying_on_the_floor_starts_the_timer_never_a_thud_alone_or_a_bed():
    still = sk.lie_still(40)
    found, _ = run(still, thud_at=0.0)
    assert kinds(found) == ["long_lie.level1"] and found[0].labels["cause"] == "thud"
    assert run(still)[0] == []                                     # no thud, no fall: sleeping on the floor
    late = sk.lie_still(60)
    assert run(late[50:], thud_at=None)[0] == []
    session = PoseSession(hs(), "hall", 1.0)
    session.thud(T0)
    assert [s for t, p in sk.lie_still(30, start=30.0) for s in session.frame(p, T0 + t)] == []   # window passed
    lie = LongLie(hs())
    lie.thud(T0)
    for i in range(40):
        lie.frame(Body.of(sk.lying_on(0.6), 1.0), sk.lying_on(0.6), T0 + i, "raised")
    assert not lie.active


def test_the_long_lie_is_off_without_its_switch():
    frames = sk.fall(8.0, lie_s=1.0) + sk.lie_still(60, start=5.0)
    found, session = run(frames, hs(sense_long_lie=False))
    assert kinds(found) == ["fall"] and session.long_lie is None


# ---------------------------------------------------------------------------
# The event model with the new sources
# ---------------------------------------------------------------------------

def test_a_higher_long_lie_level_escalates_through_the_alarm_cooldown():
    state, config = model.ModelState(), hs(cooldown_s=600)
    first = model.decide(state, Signal("long_lie", "long_lie.level1", 0.8, T0, labels={"level": 1}), config)
    assert first["decision"] == "alarm" and first["reason"] == "alone"
    second = model.decide(state, Signal("long_lie", "long_lie.level2", 0.9, T0 + 60, labels={"level": 2}), config)
    assert second["decision"] == "alarm" and second["reason"] == "escalated"
    voice = model.decide(state, Signal("voice_check", "voice_check.no_answer", 0.9, T0 + 70), config)
    assert voice["decision"] == "repeat" and voice["reason"] == "alarm_cooldown"


def test_a_fall_with_a_thud_is_an_alarm_and_a_fall_alone_a_suspicion(tmp_path):
    settings = SimpleNamespace(home_safety=hs(sense_sounds=True), personality=SimpleNamespace(),
                               paths=SimpleNamespace(data_dir=tmp_path))
    mon = monitor.Monitor(tmp_path)
    mon.arm(settings, True, "owner", T0)
    fall, _ = run(sk.fall(8.0), hs(sense_long_lie=False))
    alone = mon.observe(settings, fall, T0 + 4)
    assert [row["decision"] for row in alone] == ["suspicion"]
    other = monitor.Monitor(tmp_path / "b")
    other.arm(settings, True, "owner", T0)
    other.observe(settings, [Signal("sound", "incident.thud", 0.8, T0 + 3.2)], T0 + 3.2)
    assert other.last_counted("sound", ("incident.thud", "incident.crash")) == T0 + 3.2
    rows = other.observe(settings, fall, T0 + 4)
    assert rows[0]["decision"] == "alarm" and rows[0]["with"] == ["sound:incident.thud"]
    assert rows[0]["alert"] == "not_configured"                    # the stub: nothing leaves the computer


def test_the_status_lists_the_new_senses_and_their_needs(tmp_path, monkeypatch):
    from engine.assistant.home_safety import pose_watch

    monkeypatch.setitem(pose_watch._PROBES, "python-missing", {"ok": False, "why": "mediapipe"})
    settings = SimpleNamespace(home_safety=hs(voice_check=True), personality=SimpleNamespace(),
                               paths=SimpleNamespace(data_dir=tmp_path),
                               agent=SimpleNamespace(python_executable="python-missing"))
    senses = {sense["name"]: sense for sense in monitor.senses(settings)}
    assert senses["pose"]["built"] and senses["pose"]["on"] and "pose:mediapipe" in senses["pose"]["needs"]
    assert senses["pose"]["streams"] == [] and senses["long_lie"]["on"] and senses["voice_check"]["on"]
    assert senses["distress_phrase"]["built"] and not senses["distress_phrase"]["on"]       # HS6: its own switch
    off = SimpleNamespace(home_safety=HomeSafetySettings(enabled=True), personality=SimpleNamespace(),
                          paths=SimpleNamespace(data_dir=tmp_path))
    quiet = {sense["name"]: sense for sense in monitor.senses(off)}
    assert quiet["pose"]["needs"] == [] and not quiet["pose"]["on"] and "streams" not in quiet["pose"]


# ---------------------------------------------------------------------------
# The hardware profile, the drill, the exam
# ---------------------------------------------------------------------------

def test_the_profile_follows_the_cpu_and_the_settings():
    small, big = pose_profile.choose(hs(), cores=2), pose_profile.choose(hs(), cores=16)
    assert small.fps < big.fps and small.complexity == 0 and big.complexity == 1
    assert pose_profile.choose(hs(pose_fps=30, pose_complexity="heavy"), cores=4).public() == \
        {"fps": 15.0, "size": [320, 240], "model": "heavy"}


def test_the_drill_passes_with_the_defaults_and_fails_on_a_broken_threshold():
    started = time.perf_counter()
    found = drill.run(hs())
    assert found["ok"] and found["long_lie_levels"] == [1, 2, 3]
    assert time.perf_counter() - started < 0.25                    # far from an event-loop stall
    broken = drill.run(hs(fall_drop=0.9))
    assert not broken["ok"] and not broken["fall"]
