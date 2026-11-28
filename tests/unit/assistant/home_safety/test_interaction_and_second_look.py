"""
Home safety HS8 and HS9 (engine/assistant/home_safety):
  - the two-skeleton interaction: approach, strike and down cues from synthetic skeletons; one person, people apart
    or somebody lying alone give nothing; a reading is a suspicion and NEVER an alarm alone; it confirms an
    aggression sound only (a scream yes, glass no), and that alarm is silent;
  - the second look: the local vision model's JSON parsed into categories; a cloud model refused; a timeout and a
    failure logged, never raised; off it does nothing; its latency logged on every look; the pipeline's own cost
    on a tiny frame with a mock model measured (no model, no GPU).
"""

from __future__ import annotations

import asyncio
import statistics
import time
from types import SimpleNamespace

import pytest

from engine.assistant.home_safety import interaction, monitor, second_look, skeletons
from engine.assistant.home_safety.signals import Signal
from engine.core.settings.home_safety import HomeSafetySettings
from tests.unit.assistant.home_safety import skeleton_fixtures as fx

T0 = 1_760_000_000.0
TINY_JPEG = bytes.fromhex("ffd8ffe000104a46494600010100000100010000ffdb004300") + b"\x08" * 64 + b"\xff\xd9"


def hs(**more) -> HomeSafetySettings:
    return HomeSafetySettings(enabled=True, **more)


def approach_frames(strike: bool = False, fall: bool = False) -> list[tuple[float, list[dict]]]:
    """Two people walking into each other in one second, then (optionally) a blow to the head and a fall."""
    frames = [(T0 + i * 0.2, [fx.standing(0.2 + i * 0.05), fx.standing(0.8 - i * 0.05)]) for i in range(6)]
    at = T0 + 1.2
    if strike:
        hitter = fx.standing(0.45, ((0.47, 0.6), (0.37, 0.6)))
        frames.append((at, [hitter, fx.standing(0.55)]))
        frames.append((at + 0.2, [fx.standing(0.45, ((0.55, 0.33), (0.37, 0.6))), fx.standing(0.55)]))
        at += 0.4
    if fall:
        frames.append((at, [fx.standing(0.45), fx.lying(0.5)]))
    return frames


def run(frames) -> tuple[float, list[str]]:
    tracker = interaction.InteractionTracker()
    best: tuple[float, list[str]] = (0.0, [])
    for at, bodies in frames:
        score, cues = tracker.step(at, bodies)
        if score > best[0]:
            best = (score, cues)
    return best


# ---------------------------------------------------------------------------
# HS8: the cues
# ---------------------------------------------------------------------------

def test_an_approach_alone_is_under_the_threshold():
    score, cues = run(approach_frames())
    assert cues == ["approach"] and score == interaction.WEIGHTS["approach"]
    assert interaction.signal_of(hs(), score, cues, T0) is None


def test_a_strike_and_a_fall_raise_the_score():
    score, cues = run(approach_frames(strike=True))
    assert "strike" in cues and score >= 0.5
    score, cues = run(approach_frames(strike=True, fall=True))
    assert set(cues) == {"approach", "strike", "down"} and score == 1.0
    signal = interaction.signal_of(hs(), score, cues, T0, "living")
    assert signal.source == "interaction" and signal.labels == {"cues": ["approach", "down", "strike"],
                                                                "camera": "living"}


def test_one_person_people_apart_or_a_person_lying_alone_give_nothing():
    assert run([(T0 + i * 0.2, [fx.standing(0.5)]) for i in range(10)]) == (0.0, [])
    assert run([(T0 + i * 0.2, [fx.standing(0.1), fx.standing(0.9)]) for i in range(10)]) == (0.0, [])
    sofa = [(T0 + i * 0.2, [fx.lying(0.2), fx.standing(0.9)]) for i in range(10)]
    assert run(sofa) == (0.0, [])


# ---------------------------------------------------------------------------
# HS8: never an alarm alone, a confirmation of an aggression sound
# ---------------------------------------------------------------------------

@pytest.fixture
def armed(tmp_path, isolated_settings):
    monitor.forget()
    skeletons.forget()
    isolated_settings.home_safety = hs(sense_sounds=True, sense_interaction=True, second_look=True)
    watch = monitor.monitor_for(tmp_path)
    watch.arm(isolated_settings, True, "owner", T0)
    yield isolated_settings, watch
    monitor.forget()
    skeletons.forget()


def poke(at: float) -> Signal:
    return Signal("interaction", interaction.KIND, 0.75, at, labels={"cues": ["strike"]})


def test_an_interaction_alone_is_a_suspicion_never_an_alarm(armed):
    settings, watch = armed
    rows = watch.observe(settings, [poke(T0 + 1)], T0 + 1)
    assert [row["decision"] for row in rows] == ["suspicion"]
    assert not watch.may_speak(T0 + 2)                                     # the aggression path keeps her quiet


def test_an_interaction_confirms_an_aggression_sound_silently_but_not_glass(armed):
    settings, watch = armed
    rows = watch.observe(settings, [Signal("sound", "incident.glass", 0.8, T0 + 1), poke(T0 + 2)], T0 + 2)
    assert [row["decision"] for row in rows] == ["suspicion", "suspicion"]
    rows = watch.observe(settings, [Signal("sound", "incident.scream", 0.8, T0 + 3)], T0 + 3)
    assert rows[0]["decision"] == "alarm" and rows[0]["silent"] is True
    assert rows[0]["with"] == ["interaction:interaction.aggression"]


def test_the_frames_hook_reads_the_interaction(armed, tmp_path):
    settings, watch = armed
    rows = []
    for at, bodies in approach_frames(strike=True):
        rows += skeletons.frame(settings, tmp_path, "living", at, bodies)
    assert [row["decision"] for row in rows] == ["suspicion"]
    assert rows[0]["signal"]["source"] == "interaction"


def test_the_pose_stream_feeds_every_person_of_a_frame(armed, tmp_path):
    """The stream's helper line ("ps": every person, HS8) reaches the interaction through the same points."""
    from engine.assistant.home_safety import pose_watch

    settings, watch = armed
    stream = SimpleNamespace(settings=SimpleNamespace(home_safety=settings.home_safety,
                                                      paths=SimpleNamespace(data_dir=tmp_path)),
                             name="living", profile=SimpleNamespace(aspect=4 / 3))
    rows = []
    for at, bodies in approach_frames(strike=True):
        line = {"p": {str(k): list(v) for k, v in bodies[0].items()},
                "ps": [{str(k): list(v) for k, v in body.items()} for body in bodies]}
        points = {int(k): tuple(v) for k, v in line["p"].items()}
        rows += asyncio.run(pose_watch.PoseStream._skeletons(stream, line, points, at))
    assert [row["signal"]["source"] for row in rows] == ["interaction"]
    stream.settings.home_safety = hs()                                     # both senses off: nothing read
    assert asyncio.run(pose_watch.PoseStream._skeletons(stream, line, points, T0 + 9)) == []


def test_the_helper_is_asked_for_two_people_only_with_the_model_file():
    from engine.assistant.home_safety import pose_watch
    from engine.sandbox.helpers import pose_stream

    profile = SimpleNamespace(width=320, height=240, fps=5.0, complexity=1)
    assert pose_watch.helper_command("py", profile, "/m.task", None, 2)[-1] == "--poses=2"
    assert "--poses=2" not in pose_watch.helper_command("py", profile, "", None, 2)    # bundled model: one person
    assert pose_stream.frame_line(3, 600, None, 1) == {"i": 3, "t": 600, "p": {}}
    assert pose_stream.frame_line(3, 600, [], 2) == {"i": 3, "t": 600, "p": {}, "ps": []}


# ---------------------------------------------------------------------------
# HS9: the second look
# ---------------------------------------------------------------------------

def services(model_name: str = "qwen2.5vl:3b", source: str = "ollama", reply: str = "", delay: float = 0.0):
    async def first_with(capability, preferred=None):
        return SimpleNamespace(name=model_name, source=source)

    async def chat(model, messages, think=False):
        if delay:
            await asyncio.sleep(delay)
        assert messages[0]["images"]                                        # the frame, base64, in memory only
        return {"content": reply}

    return SimpleNamespace(settings=SimpleNamespace(ollama=SimpleNamespace(vision_model="")),
                           models=SimpleNamespace(first_with=first_with), ollama=SimpleNamespace(chat=chat))


def test_the_verdict_is_parsed_into_categories_only():
    assert second_look.parse('ok {"verdict": "Person_Down", "confidence": 0.8}') == ("person_down", 0.8)
    assert second_look.parse('{"verdict": "Massimo on the floor"}') == ("", 0.0)
    assert second_look.parse("no json") == ("", 0.0)
    assert second_look.parse('{"verdict": "fight", "confidence": "high"}') == ("fight", 0.5)
    assert second_look.parse('{"verdict": "fight", "confidence": 7}') == ("fight", 1.0)


def test_a_look_answers_with_its_latency_and_a_cloud_model_is_refused():
    found = asyncio.run(second_look.look(services(reply='{"verdict": "fight", "confidence": 0.9}'), TINY_JPEG, 5))
    assert found["verdict"] == "fight" and found["model"] == "qwen2.5vl:3b" and found["latency_ms"] >= 0
    refused = asyncio.run(second_look.look(services("qwen3-vl:235b-cloud"), TINY_JPEG, 5))
    assert refused["error"] == "no_local_model"
    late = asyncio.run(second_look.look(services(reply="{}", delay=0.5), TINY_JPEG, 0.05))
    assert late["error"] == "timeout" and late["latency_ms"] >= 40


def test_after_an_alarm_the_look_is_logged_and_its_verdict_observed(armed, tmp_path):
    settings, watch = armed
    alarm = [{"at": T0 + 1, "decision": "alarm"}]
    look = services(reply='{"verdict": "person_down", "confidence": 0.7}')
    rows = asyncio.run(second_look.after_alarm(look, settings, tmp_path, alarm, TINY_JPEG, T0 + 2))
    assert [(row["decision"], row["signal"]["kind"]) for row in rows] == [("suspicion", "vision.person_down")]
    [noted] = [row for row in watch.events(settings, now=T0 + 3) if row["decision"] == "second_look"]
    assert noted["of"] == T0 + 1 and noted["verdict"] == "person_down" and "latency_ms" in noted
    assert asyncio.run(second_look.after_alarm(look, settings, tmp_path, [{"decision": "suspicion"}], TINY_JPEG)) == []
    assert asyncio.run(second_look.after_alarm(look, settings, tmp_path, alarm, None)) == []
    settings.home_safety = hs(sense_sounds=True)                           # second_look off
    assert asyncio.run(second_look.after_alarm(look, settings, tmp_path, alarm, TINY_JPEG)) == []


def test_a_streams_alarm_grabs_one_frame_of_its_camera(armed, tmp_path):
    settings, watch = armed
    real = SimpleNamespace(home_safety=settings.home_safety, paths=SimpleNamespace(data_dir=tmp_path))
    alarm = [{"at": T0 + 1, "decision": "alarm"}]
    grabbed = []

    async def inputs(attempt):
        return ["-i", "rtsp://camera/stream"]

    async def grabber(args):
        grabbed.append(args)
        return TINY_JPEG

    look = services(reply='{"verdict": "fight", "confidence": 0.9}')
    rows = asyncio.run(second_look.of_stream(look, real, inputs, alarm, grabber))
    assert grabbed == [["-i", "rtsp://camera/stream"]] and rows[0]["signal"]["kind"] == "vision.fight"
    assert asyncio.run(second_look.of_stream(look, real, None, alarm, grabber)) == []       # the webcam: no frame
    assert any(row.get("error") == "no_frame" for row in watch.events(real))


def test_the_second_look_pipeline_costs_little_without_the_model():
    """The latency of everything but the model (encode, prompt, wait, parse) on a tiny frame with a mock model: the
    real look's latency is the vision model's own, logged per look (latency_ms) for HS18."""
    mock = services(reply='{"verdict": "person_ok", "confidence": 0.6}')
    times = []
    for _ in range(20):
        started = time.perf_counter()
        asyncio.run(second_look.look(mock, TINY_JPEG, 5))
        times.append((time.perf_counter() - started) * 1000)
    assert statistics.median(times) < 50
