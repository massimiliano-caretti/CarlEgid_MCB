"""
The screens' synthetic triggers (scripts/trials/screen_triggers.py, owner 2026-12-11: no switch left "cannot be
triggered"), with fakes only: no engine, no staging copy, no model, no GPU. A seeded chat through the
OpenAI-compatible path and whether it outgrew the window, the side-step outcomes primed in the copy's data folder,
the camera route asked only as the interface asks it, a record run without a diarization backend, the light-lane
race, a trigger that was not reached (not_measured), and the off copy that carries a screen's prerequisites.
"""

from __future__ import annotations

import hashlib
import json
import types
from pathlib import Path

from tests.support.script_folders import add_script_folders

SCRIPTS = add_script_folders("trials")
import screen_runner as sr  # noqa: E402
import screen_triggers as triggers  # noqa: E402
import screens as sc  # noqa: E402
import screens_chat  # noqa: E402
import screens_engine  # noqa: E402
import screens_media  # noqa: E402


class FakeClient:
    """The engine's answers a ChatRunner reads; every request kept."""

    def __init__(self, events=(), answers=None):
        self.calls: list[tuple] = []
        self.events = list(events)
        self.answers = answers or {}

    def create_conversation(self, model):
        self.calls.append(("create", model))
        return {"id": f"chat{len(self.calls)}"}

    def stream_chat(self, body):
        self.calls.append(("chat", body["conversation_id"], body["message"], body.get("model")))
        yield from self.events
        yield {"type": "done"}

    def get_conversation(self, conversation):
        return {"messages": [{"role": "assistant", "content": "risposta"}]}

    def request(self, method, path, body=None, timeout=None):
        self.calls.append((method, path, body))
        return self.answers.get(path)

    def get(self, path):
        self.calls.append(("GET", path))
        found = self.answers.get(path)
        return found.pop(0) if isinstance(found, list) else found

    def post(self, path, body=None):
        self.calls.append(("POST", path, body))
        return self.answers.get(path) or {}


def runner(client, tmp_path, **extra):
    return sr.ChatRunner(client, "qwen3.5:4b", tmp_path, tmp_path, sleep=lambda s: None, **extra)


def test_a_seeded_chat_goes_through_the_compatible_path_and_says_whether_it_outgrew_the_window(tmp_path):
    client = FakeClient(events=[{"type": "context_usage", "measured": True, "used": 3000, "window": 4096},
                                {"type": "status", "text": "Older messages folded into the summary"}])
    probe = sc.Probe("Quando?", sc.Check("present", "14"), setup=("Bene.",), history=(("user", "x" * 20000),
                                                                                     ("assistant", "ok")))
    found = runner(client, tmp_path)(probe, {}, [probe.check])
    seeded = next(call for call in client.calls if call[:2] == ("POST", "/v1/chat/completions"))
    assert seeded[2]["model"] == "carlegid" and seeded[2]["messages"][-1] == {"role": "user", "content": "Bene."}
    conversation = "vscode" + hashlib.sha256(("x" * 20000).encode()).hexdigest()[:24]
    assert ("chat", conversation, "Quando?", "qwen3.5:4b") in client.calls                 # the probe in that chat
    assert not any(call[0] == "chat" and call[2] == "Bene." for call in client.calls)     # setup[0] was the seed
    assert found["over_window"] == 1.0 and found["window"] == 4096 and found["statuses"]
    assert triggers.over_window((("user", "short"),), 4096) == 0.0 and triggers.over_window((), None) is None


def test_the_side_steps_are_primed_only_when_the_engine_wrote_its_own_keys(tmp_path):
    assert triggers.prime_side_steps(tmp_path) == 0.0                                   # switch off: no file
    (tmp_path / "side_steps.json").write_text(json.dumps({"m|pc|localization": {"fails": 0, "useful": 1}}))
    assert triggers.prime_side_steps(tmp_path) == 1.0
    entry = json.loads((tmp_path / "side_steps.json").read_text())["m|pc|localization"]
    assert entry["fails"] == triggers.FAILS_TO_SKIP and entry["useful"] == 1


def test_the_camera_route_is_asked_only_as_the_interface_asks_it(tmp_path):
    (tmp_path / "frame.jpg").write_bytes(b"jpeg")
    probe = sc.Probe("Dove si trova il quadrato rosso?", sc.Check("metric", "box_hit"), upload="frame.jpg", prime="boxes")
    posted = []
    original = triggers._multipart
    triggers._multipart = lambda client, path, fields, name, file: posted.append(path) or {
        "boxes": [{"label": "quadrato", "x": 0.6, "y": 0.15, "w": 0.3, "h": 0.3}]}
    try:
        off = runner(FakeClient(answers={"/api/camera/settings": {"highlight_boxes": False}}), tmp_path)(probe, {}, [])
        on = runner(FakeClient(answers={"/api/camera/settings": {"highlight_boxes": True}}), tmp_path)(probe, {}, [])
        other = sc.Probe("Di che colore è?", probe.check, upload="frame.jpg", prime="boxes")
        plain = runner(FakeClient(answers={"/api/camera/settings": {"highlight_boxes": True}}), tmp_path)(other, {}, [])
    finally:
        triggers._multipart = original
    assert off["box_hit"] == 0.0 and on["box_hit"] == 1.0 and plain["asked"] == 0.0 and posted == ["/api/camera/boxes"]
    missing = runner(FakeClient(), tmp_path)(sc.Probe("Dove?", probe.check, upload="none.jpg", prime="boxes"), {}, [])
    assert "was not made" in missing["missing"]


def test_a_record_run_without_a_diarization_backend_is_missing_with_the_engines_reason(tmp_path):
    (tmp_path / "two.wav").write_bytes(b"RIFF")
    state = {"state": "done", "speakers": [], "speakers_error": "Speaker diarization is not installed"}
    client = FakeClient(answers={"/api/record/start": {"id": "r1"}, "/api/record/r1": [state]})
    original = triggers._multipart
    triggers._multipart = lambda *args: {}
    try:
        probe = sc.Probe("", sc.Check("metric", "speakers"), upload="two.wav", prime="record")
        found = runner(client, tmp_path)(probe, {}, [])
        client.answers["/api/record/r1"] = [{"state": "done", "speakers": [{"id": 1}, {"id": 2}]}]
        counted = runner(client, tmp_path)(probe, {}, [])
    finally:
        triggers._multipart = original
    assert "not installed" in found["missing"] and counted["speakers"] == 2.0
    assert ("POST", "/api/record/start", {"conversation_id": "chat1", "consent": True, "language": "it"}) in client.calls


def test_the_race_asks_the_short_question_on_the_other_model_while_the_long_turn_streams(tmp_path):
    client = FakeClient(events=[{"type": "status", "text": "Answering with qwen3.5:4b while another chat's model "
                                                           "is busy."}, {"type": "token", "text": "56"}])
    probe = sc.Probe("7 per 8?", sc.Check("metric", "seconds"), setup=("Un racconto lungo.",), prime="race")
    found = runner(client, tmp_path, other_model="qwen3.5:9b")(probe, {}, [])
    assert found["lane"] == 1.0 and found["text"] == "56" and found["long_seconds"] is not None
    assert ("chat", "chat2", "7 per 8?", "qwen3.5:9b") in client.calls


def test_a_trigger_not_reached_is_not_measured_and_the_off_arm_can_carry_it():
    screen = sc.Screen("s.x", "true", sc.Probe("p", sc.Check("present", "ok")), "c1",
                       trigger=sc.Check("metric", "over_window"))
    module = types.SimpleNamespace(SCREENS=(screen,), BASE=(), JOINT=(), CONTROLS=())
    result = sr.GroupRun()
    result.runs[sr._key("c1", "on", screen.probe, {})] = {"text": "ok", "over_window": 0.0}
    result.runs[sr._key("off", "off", screen.probe, {})] = {"text": "no"}
    verdict, reason = sr._decide_screen(screen, (), result, True)
    assert verdict == "not_measured" and "trigger was not reached" in reason
    result.runs[sr._key("c1", "on", screen.probe, {})]["over_window"] = 1.0
    assert sr._decide_screen(screen, (), result, True)[0] == "adopt"
    fix = sc.Screen("s.y", "true", sc.Probe("w", sc.Check("absent", "e a X")), "c1",
                    trigger=sc.Check("present", "e a X"), trigger_arm="off")
    result.runs[sr._key("c1", "on", fix.probe, {})] = {"text": "a te"}
    result.runs[sr._key("off", "off", fix.probe, {})] = {"text": "a te"}
    assert sr._decide_screen(fix, (), result, True)[0] == "not_measured"           # the case never happened
    result.runs[sr._key("off", "off", fix.probe, {})] = {"text": "a te e a X"}
    assert sr._decide_screen(fix, (), result, True)[0] == "adopt"
    assert module.SCREENS


def test_an_off_copy_of_its_own_carries_the_prerequisites_and_never_the_switch():
    copies = {plan.name: plan for plan in sc.plan_copies(screens_chat.SCREENS, screens_chat.BASE)}
    assert set(screens_chat.SMALL_WINDOW) <= set(copies["c5-off"].settings)
    assert not any(item.startswith(("virtual_context.situation_model", "agent.fresh_restart"))
                   for item in copies["c5-off"].settings)
    engine = {plan.name: plan for plan in sc.plan_copies(screens_engine.SCREENS, screens_engine.BASE)}
    assert set(screens_engine.LLAMA) <= set(engine["e-llama"].settings)
    assert "llamacpp.kv_unified=true" in engine["e3"].settings and "llamacpp.kv_unified=true" not in \
        engine["e-llama"].settings
    assert all("cameras" not in item for item in screens_media.BASE)                    # the camera route mounted
    for module in (screens_chat, screens_engine, screens_media):
        assert not sc.conflicts(module.SCREENS)
        assert not [item for item in module.NOT_TRIALLED if item.kind == "cannot_trigger"
                    and item.switch not in ("agent.run_model_by_reliability", "llamacpp.self_calibration")]


def test_the_trigger_samples_are_planned_and_the_frame_matches_the_box_centre():
    assert {"boxes_frame.jpg", "two_voices.wav"} <= set(screens_media.SAMPLES)
    x, y = triggers.BOX_CENTRE
    assert abs(x - (400 + 160 / 2) / 640) < 0.01 and abs(y - (80 + 120 / 2) / 480) < 0.01
    assert triggers.LOCATE.search(screens_media.WHERE) and not triggers.LOCATE.search("Di che colore è?")
    assert Path(triggers.__file__).name == "screen_triggers.py"
