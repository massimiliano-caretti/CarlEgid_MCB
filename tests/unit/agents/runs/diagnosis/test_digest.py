"""
The digest of a past turn (engine/agents/runs/diagnosis/digest.py) on real-shaped records (tests/support/
diagnosis_fixture.py): the 3D video whose subject never showed, the turn the user means, the user's own chats only,
secrets masked, the size bound, the trace files when the store has no run, and its cost.
"""

from __future__ import annotations

import pytest

from engine.agents.runs.diagnosis import HARD_MAX_TOKENS, diagnose
from engine.agents.runs.diagnosis.digest import METHOD, choose
from engine.tools.media.scene3d import Create3DSceneTool
from tests.support.diagnosis_fixture import SECRET, DiagnosisFixture, noon_yesterday

REQUEST = "Prepara un'animazione 3D di 20 secondi con un cane che cammina su una collina"
TOOLS = {"create_3d_scene": Create3DSceneTool()}


def lost_subject_turn(fx: DiagnosisFixture, chat_id: str, base: float) -> None:
    video = fx.made_file(chat_id, "cane.mp4")
    fx.turn(chat_id, REQUEST, [
        {"name": "create_3d_scene", "arguments": {"seconds": 30, "objects": [{"name": "dog", "motion": "walk"}]},
         "output": "invalid arguments for create_3d_scene: seconds 30 is over scene3d.max_seconds (20)", "ok": False},
        {"name": "create_3d_scene", "arguments": {"seconds": 10, "objects": [{"name": "dog", "motion": "walk"}]},
         "output": "3D video made: cane.mp4, 10 s, 240 frames.\nQuality LOWERED to finish within the time one call "
                   "has: 64 -> 16 samples.\nNot loaded in Blender: dog (placeholder used).",
         "attachments": [video], "duration_s": 412.0}],
        "Ecco il video del cane sulla collina!", at=base, seconds=420,
        events=[{"data": {"type": "visual_check", "text": "cane.mp4: 2/5 (video, 18.2 s)", "problem": True,
                          "score": 2}}],
        notes=["The visual check looked at cane.mp4: a hill under a grey sky; no dog in any frame."])
    fx.work_file(chat_id, "scene3d/ab12cd34/plan.json", "plan.json", base + 10)
    fx.work_file(chat_id, "scene3d/ab12cd34/control.json", "control.json", base + 30)
    fx.work_file(chat_id, "scene3d/old/plan.json", "plan.json", base - 7200)          # an earlier job: not this turn


@pytest.fixture()
def fx(tmp_path):
    return DiagnosisFixture(tmp_path)


def test_the_invisible_subject_is_diagnosed_from_its_own_record(fx):
    chat, base = fx.chat(), noon_yesterday()
    lost_subject_turn(fx, chat["id"], base)
    fx.turn(chat["id"], "perché il video è venuto male?", [], "", at=base + 3600, seconds=5)   # the running turn
    fx.log(chat["id"], base)
    found = diagnose(fx.sources(tool_lookup=TOOLS.get), None, chat["id"])
    text = found.text
    assert found.ok and found.turn == 1 and METHOD in text and f"ASKED: {REQUEST}" in text
    assert "asked 20 s; create_3d_scene call 2 was told seconds=10" in text
    assert "call 2 succeeded with seconds: 30 -> 10" in text
    assert "quality lowered: create_3d_scene call 2 result" in text
    assert "Not loaded in Blender: dog (no model of it in the library)" in text           # the log line
    assert "visual check: cane.mp4: 2/5" in text and "no dog in any frame" in text
    assert "steps[camera].params.distance=88.0" in text and "reason=probe pace" in text     # the work files
    assert "scene3d/old/plan.json" not in text
    assert "dragon" not in text and "a later turn" not in text      # another chat's line, a later turn's line
    assert "error: log: " in text and "TimeoutError" in text
    assert "cane.mp4 (video, 2.0 KB)" in text and "412.0 s" in text
    assert found.tokens <= 1800 and found.elapsed_ms < 2000


def test_the_turn_the_user_means_by_words_or_turns_back(fx):
    chat, base = fx.chat(), noon_yesterday()
    lost_subject_turn(fx, chat["id"], base)
    picture = fx.made_file(chat["id"], "lampada.png")
    fx.turn(chat["id"], "Disegna una lampada", [{"name": "generate_image", "arguments": {"prompt": "lamp"},
                                                  "output": "Image made", "attachments": [picture]}],
            "Ecco la lampada", at=base + 1200, seconds=30)
    fx.turn(chat["id"], "perché il filmato è venuto male?", [], "", at=base + 3600, seconds=5)
    sources = fx.sources(tool_lookup=TOOLS.get)
    assert diagnose(sources, None, chat["id"]).turn == 1                   # "filmato": the video's turn
    assert diagnose(sources, None, chat["id"], about="the picture").turn == 2
    assert diagnose(sources, None, chat["id"], turns_back=1).turn == 2
    assert diagnose(sources, None, chat["id"], turns_back=2).turn == 1
    assert not diagnose(sources, None, chat["id"], turns_back=3).ok        # the running turn is never one


def test_choose_without_words_takes_the_latest_that_made_or_failed():
    def part(content, tool=None, ok=True, files=None):
        messages = [{"role": "user", "content": content, "seq": 0}]
        if tool:
            messages += [{"role": "assistant", "tool_calls": [{"name": tool}]},
                         {"role": "tool", "tool_ok": ok, "attachments": files or []}]
        return messages[0], messages
    turns = [part("x", "generate_image", files=[{"name": "a.png"}]), part("hello"), part("y", "web_search")]
    assert choose(turns, "") == 0 and choose(turns, "zzz") == 0 and choose([], "") is None
    assert choose([part("ciao"), part("hello")], "") == 1


def test_only_the_users_own_chats(fx):
    base = noon_yesterday()
    mine, theirs = fx.chat("Mine", user_id="alice"), fx.chat("Cane segreto", user_id="bob")
    lost_subject_turn(fx, theirs["id"], base)
    fx.turn(theirs["id"], "why did the video fail?", [], "", at=base + 3000, seconds=5)
    fx.turn(mine["id"], "perché il video è venuto male?", [], "", at=base + 3600, seconds=5)
    sources = fx.sources(tool_lookup=TOOLS.get)
    for name in (theirs["id"], "Cane segreto", "segreto"):
        refused = diagnose(sources, "alice", mine["id"], chat=name)
        assert not refused.ok and "No chat of yours" in refused.text and REQUEST not in refused.text
    assert not diagnose(sources, "alice", theirs["id"]).ok               # running inside bob's chat as alice
    assert diagnose(sources, "bob", theirs["id"], turns_back=1).ok       # bob reads his own
    assert not diagnose(sources, None, mine["id"], chat="Mine").ok       # a guest is another user too


def test_another_own_chat_by_name_and_the_fallback_to_the_latest(fx):
    base = noon_yesterday()
    video_chat = fx.chat("Cane 3D", user_id="alice")
    lost_subject_turn(fx, video_chat["id"], base)
    new = fx.chat("Nuova", user_id="alice")
    fx.turn(new["id"], "perché il video di prima è venuto male?", [], "", at=base + 3600, seconds=5)
    sources = fx.sources(tool_lookup=TOOLS.get)
    named = diagnose(sources, "alice", new["id"], chat="cane 3d")
    assert named.ok and named.chat_id == video_chat["id"] and "another of your chats" in named.text
    fallback = diagnose(sources, "alice", new["id"])
    assert fallback.ok and fallback.chat_id == video_chat["id"] and "most recent other chat" in fallback.text


def test_secrets_are_masked(fx):
    chat, base = fx.chat(), noon_yesterday()
    fx.turn(chat["id"], "Pubblica lo script", [{"name": "run_shell", "arguments": {"command": f"export T={SECRET}"},
                                                "output": f"token {SECRET} rejected", "ok": False}],
            "Non è andata", at=base, seconds=20)
    fx.turn(chat["id"], "why did it fail?", [], "", at=base + 600, seconds=5)
    text = diagnose(fx.sources(), None, chat["id"]).text
    assert SECRET not in text and "secret masked" in text


def test_the_digest_stays_within_its_bound(fx):
    chat, base = fx.chat(), noon_yesterday()
    calls = [{"name": "run_python", "arguments": {"code": "x" * 3000}, "output": ("line\n" * 400) + "Traceback: boom",
              "ok": i % 5 != 0} for i in range(40)]
    fx.turn(chat["id"], "Analizza i dati " + "molto " * 400, calls, "fatto " * 500, at=base, seconds=900)
    fx.turn(chat["id"], "cosa è andato storto?", [], "", at=base + 1800, seconds=5)
    for limit in (400, 1000, 1800, 99999):
        found = diagnose(fx.sources(), None, chat["id"], max_tokens=limit)
        assert found.ok and found.tokens <= min(max(limit, 400), HARD_MAX_TOKENS)
    small = diagnose(fx.sources(), None, chat["id"], max_tokens=400).text
    assert "FINDINGS" in small and "left out: size bound" in small
    roomy = diagnose(fx.sources(), None, chat["id"], max_tokens=4000).text
    assert "more calls not shown" in roomy


def test_the_trace_files_when_the_store_has_no_run(fx):
    chat, base = fx.chat(), noon_yesterday()
    fx.turn(chat["id"], "Disegna un logo 512x512", [{"name": "generate_image", "arguments": {"width": "large"},
                                                      "output": "invalid arguments: `width` must be integer",
                                                      "ok": False}],
            "Non ci sono riuscito", at=base, seconds=10, store=False)
    fx.trace(chat["id"], base)
    fx.turn(chat["id"], "why did the image fail?", [], "", at=base + 600, seconds=5, store=False)
    found = diagnose(fx.sources(task_store=False), None, chat["id"])
    assert "trace files (1)" in found.text and "model call 1 was cut at its output limit" in found.text
    assert "argument_refused" in found.text and "failed, not fixed: generate_image call 1" in found.text
