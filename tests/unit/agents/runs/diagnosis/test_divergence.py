"""
The deterministic findings of a diagnosis (engine/agents/runs/diagnosis/divergence.py): request vs arguments, refusals
fixed on retry, quality-lowered / not-loaded lines, the visual check, SG-2 receipts present or absent, a bad end.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from engine.agents.runs.diagnosis.divergence import (
    arg_changes, asked_height, asked_length, asked_vs_told, checks, degradations, findings, refusals,
)
from engine.agents.runs.diagnosis.turn_record import Call, Turn


def turn(request="", calls=(), events=(), notes=(), status="finished", answer="ok", model_calls=()):
    return Turn(chat_id="c", index=1, total=1, request=request, started=0.0, ended=1.0, calls=list(calls),
                events=list(events), notes=list(notes), status=status, answer=answer, model_calls=list(model_calls))


def call(number, name, arguments, ok=True, output="", denied=False):
    return Call(number=number, name=name, arguments=arguments, ok=ok, output=output, denied=denied)


VIDEO_TOOL = SimpleNamespace(input_schema={"properties": {"duration_seconds": {"type": "number", "default": 4},
                                                          "prompt": {"type": "string"}}})


@pytest.mark.parametrize("text, seconds", [
    ("un filmato di 25 secondi", 25), ("a 25 second clip", 25), ("mezzo minuto di video", 30),
    ("une vidéo de 25 secondes", 25), ("un vídeo de 15 segundos", 15), ("ein Video von 12 Sekunden", 12),
    ("видео на 25 секунд", 25), ("做一个25秒的视频", 25), ("2 minuti", 120), ("disegna un gatto", None)])
def test_the_length_asked_in_any_language(text, seconds):
    assert asked_length(text) == seconds


def test_resolution_words():
    assert asked_height("video in 1080p") == 1080 and asked_height("in 4K") == 2160
    assert asked_height("1920x1080 please") == 1080 and asked_height("full hd") == 1080 and asked_height("ciao") is None


def test_a_length_mismatch_a_left_out_length_and_a_corrected_one():
    told = turn("filmato di 25 secondi", [call(1, "create_3d_scene", {"seconds": 10})])
    assert [f.text for f in asked_vs_told(told, [], None)] == ["asked 25 s; create_3d_scene call 1 was told seconds=10"]
    left = turn("filmato di 25 secondi", [call(1, "generate_video", {"prompt": "a kite"})])
    found = asked_vs_told(left, [], {"generate_video": VIDEO_TOOL}.get)
    assert found[0].text == ("asked 25 s; generate_video call 1 got no duration_seconds: left out, the tool's default "
                             "used (its default 4)")
    frames = turn("filmato di 25 secondi", [call(1, "generate_video", {"length_frames": 240, "fps": 24})])
    assert "frames/fps=10" in asked_vs_told(frames, [], None)[0].text
    fixed = asked_vs_told(told, [{"name": "a.mp4", "seconds": 25.0}], None)
    assert "corrected later" in fixed[0].text
    short = asked_vs_told(turn("filmato di 25 secondi", [call(1, "create_3d_scene", {"seconds": 25})]),
                          [{"name": "a.mp4", "seconds": 8.0}], None)
    assert [f.text for f in short] == ["asked 25 s; a.mp4 lasts 8.0 s"]
    assert asked_vs_told(turn("filmato di 25 secondi", [call(1, "create_3d_scene", {"seconds": 25})]), [], None) == []


def test_resolution_and_frame_rate_told():
    found = asked_vs_told(turn("un video 1080p a 60 fps", [call(1, "generate_video", {"resolution": "1280x720",
                                                                                      "fps": 24})]), [], None)
    assert {f.kind for f in found} == {"resolution", "frame rate"}


def test_a_refused_argument_fixed_on_retry_and_one_never_fixed():
    calls = [call(1, "create_3d_scene", {"seconds": 30, "quality": "high"}, ok=False,
                  output="invalid arguments for create_3d_scene: seconds over the maximum\nmore"),
             call(2, "web_search", {"query": "x"}),
             call(3, "create_3d_scene", {"seconds": 10, "quality": "high"}),
             call(4, "send_email", {"to": "a"}, ok=False, output="SMTP refused"),
             call(5, "run_shell", {"command": "rm"}, ok=False, denied=True)]
    texts = [f.line() for f in refusals(turn(calls=calls))]
    assert texts[0] == ('- refused, fixed on retry: create_3d_scene call 1 failed: "invalid arguments for '
                        'create_3d_scene: seconds over the maximum" -> call 3 succeeded with seconds: 30 -> 10')
    assert texts[1] == '- failed, not fixed: send_email call 4: "SMTP refused"'
    assert texts[2] == "- denied: run_shell call 5: the permission was refused"
    assert arg_changes({"a": {"b": 1}}, {"a": {"b": 2}, "c": None}) == "a.b: 1 -> 2"
    assert arg_changes({"a": 1}, {"a": 1}) == "the same arguments"


def test_quality_lowered_and_missing_asset_lines():
    calls = [call(1, "create_3d_scene", {}, output="Video made. Quality LOWERED to finish within the time one call "
                                                   "has: 64 -> 16 samples. Not loaded in Blender: horse.")]
    log = ["12:00:02 WARNING engine.formats.scene3d.assets: asset horse not found, a placeholder box used",
           "12:00:05 ERROR engine.x: boom"]
    kinds = [(f.kind, f.text) for f in degradations(turn(calls=calls), log)]
    assert ("quality lowered", 'create_3d_scene call 1 result: "Quality LOWERED to finish within the time one call has: '
                               '64 -> 16 samples."') in kinds
    assert ("not loaded / missing", 'create_3d_scene call 1 result: "Not loaded in Blender: horse."') in kinds
    assert any(kind == "not loaded / missing" and "placeholder box" in text for kind, text in kinds)
    assert ("error", 'log: "12:00:05 ERROR engine.x: boom"') in kinds
    assert degradations(turn(calls=[call(1, "read_file", {}, output="All good.")]), []) == []


def test_the_visual_check_receipts_and_a_bad_end():
    events = [{"kind": "visual_check", "text": "a.mp4: 2/5 (video, 9 s)", "problem": True, "data": {"score": 2}},
              {"kind": "visual_check", "text": "b.png: 5/5 (image, 3 s)", "problem": False, "data": {"score": 5}},
              {"kind": "argument_refused", "text": "x", "problem": True, "data": {}}]
    found = [f.line() for f in checks(turn(events=events))]
    assert found == ["- visual check: a.mp4: 2/5 (video, 9 s) (a problem)", "- visual check: b.png: 5/5 (image, 3 s) "
                                                                            "(passed)"]
    receipt = {"kind": "effect_receipt", "text": "calendar event not found after the call", "problem": True,
               "data": {}}
    assert "- receipt: effect_receipt: calendar event not found after the call" in [
        f.line() for f in checks(turn(events=[receipt]))]
    ended = checks(turn(status="step_limit", answer="", model_calls=[
        {"done_reason": "length"}, {"prompt_tokens": 7900, "num_ctx": 8192}, {"error": "backend down"}]))
    assert [f.kind for f in ended] == ["model", "model", "model", "turn end"]


def test_findings_are_bounded_and_unique():
    calls = [call(i, "tool", {}, ok=False, output=f"error {i}") for i in range(1, 30)]
    found = findings(turn(calls=calls), [], [])
    assert len(found) <= 16 and sum(f.kind == "failed, not fixed" for f in found) == 3
