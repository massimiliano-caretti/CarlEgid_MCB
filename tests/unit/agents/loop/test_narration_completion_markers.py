"""
Repetition guard on reworded summaries (engine/agents/loop/narration_repeats.py; coding review 2026-10-12 item 4e):
"## Summary" / "## Final Summary" / "## Refactoring Complete ✅" with the same body are the same narration (headings,
emoji and punctuation do not count), and two announcements of the end of the work with mostly the same body are a
repeat at a lower threshold; a progressing turn and a summary followed by real work are not.
"""

from __future__ import annotations

from engine.agents.loop.narration_repeats import NOTE, STOP, NarrationRepeats, body, similar

BODY = ("I refactored the shapes module: a `Shape` base class with `require_positive`, `Circle`, `Square` and "
        "`Triangle` inherit from it, and the duplicated validation was removed. The tests pass.")
SUMMARY = f"## Summary\n\n{BODY}\n\nAll requirements met."
FINAL = f"## Final Summary\n\n{BODY}\n\nAll requirements met. ✅"
COMPLETE = f"## Refactoring Complete ✅\n\n{BODY}\n\n**Task complete.**"
REWORDED = ("## Implementation Complete\n\nThe shapes module now has a `Shape` base class with `require_positive`; "
            "`Circle`, `Square` and `Triangle` inherit from it and the duplicated validation is gone. The tests pass. "
            "All requirements met.")
PROGRESS_1 = ("## Summary of the failing test\n\nThe test expects line_net to be a Decimal; the code returns a float "
              "because round() is applied to a float. Next I read invoice.py.")
PROGRESS_2 = ("## Summary of the fix\n\nline_net now quantizes a Decimal with ROUND_HALF_UP; the test passes. Next I "
              "check line_vat and the totals for the same problem.")


def test_headings_and_emoji_do_not_count():
    assert body(SUMMARY) == body(FINAL)                                   # "## Summary" / "## Final Summary" + emoji
    assert "task complete" not in body(COMPLETE)                          # a bold line is a heading too
    assert similar(SUMMARY, FINAL) and similar(FINAL, COMPLETE) and similar(SUMMARY, COMPLETE)


def test_two_announcements_of_the_end_with_mostly_the_same_body_are_a_repeat():
    assert similar(SUMMARY, REWORDED)
    assert not similar(PROGRESS_1, PROGRESS_2)             # both headed "Summary", different content: progress
    assert not similar(SUMMARY, PROGRESS_1)                # a completion summary vs an analysis: not the same


def test_guard_notes_then_stops_on_reworded_summaries():
    guard = NarrationRepeats()
    guard.observe_text(SUMMARY)
    assert guard.after_step() is None
    guard.observe_text(FINAL)
    assert guard.after_step() == NOTE
    guard.observe_text(COMPLETE)
    assert guard.after_step() == STOP
    assert guard.best_answer() in (SUMMARY, FINAL, COMPLETE)


# --------------------------------------------------------------------------- #
# Speed (review 2026-10-29): the exact upper bounds decide most pairs, the verdicts are difflib's
# --------------------------------------------------------------------------- #

def _reference_similar(a: str, b: str) -> bool:
    """The guard before the bounds: difflib's ratio on every pair."""
    import re
    from difflib import SequenceMatcher

    from engine.agents.loop import narration_repeats as nr

    def ratio(x, y):
        return SequenceMatcher(None, x[:nr.COMPARE_CHARS], y[:nr.COMPARE_CHARS], autojunk=False).ratio()

    def sentences(text):
        return {nr.normalise(p) for p in re.split(r"[.!?:\n]+", text) if len(nr.normalise(p)) >= nr.SHARED_SENTENCE_CHARS}

    left, right = body(a), body(b)
    if len(left) < nr.MIN_TEXT_CHARS or len(right) < nr.MIN_TEXT_CHARS:
        return False
    value = ratio(left, right)
    if value >= nr.TEXT_SIMILARITY:
        return True
    if value >= nr.COMPLETION_SIMILARITY and nr.has_completion_markers(a) and nr.has_completion_markers(b):
        return True
    return any(ratio(x, y) >= nr.TEXT_SIMILARITY for x in sentences(a) for y in sentences(b))


def _narrations(seed: int, count: int):
    import random
    rng = random.Random(seed)
    words = "the model reads file test function change value error step now must check again result plan".split()
    base = [". ".join(" ".join(rng.choice(words) for _ in range(rng.randint(4, 16)))
                      for _ in range(rng.randint(1, 8))) for _ in range(count)]
    texts = []
    for text in base:
        texts.append(text)
        keep = rng.choice([0.7, 0.9, 0.97])                            # near the thresholds too
        texts.append(" ".join(w if rng.random() < keep else rng.choice(words) for w in text.split(" ")))
    return texts + [SUMMARY, FINAL, COMPLETE, REWORDED, PROGRESS_1, PROGRESS_2]


def test_bounded_verdicts_match_difflib_on_every_pair():
    texts = _narrations(7, 20)
    verdicts = [(similar(a, b), _reference_similar(a, b)) for a in texts for b in texts[:20]]
    assert all(new == old for new, old in verdicts)
    assert any(new for new, _ in verdicts) and not all(new for new, _ in verdicts)


def test_a_long_turn_of_long_narrations_stays_fast_and_off_the_event_loop():
    """
    CPU times, not wall-clock gaps: on a loaded machine (load 70 on 20 threads) the whole process waits for a core and the
    heartbeats drifted past 0.3 s apart. What is checked instead: the comparisons of a long turn run in a worker thread
    (never on the loop's thread), the loop's own CPU between two heartbeats stays small, and the turn costs a few
    seconds of CPU at most. Each narration is its own step, as in a turn (the model's next answer comes in between):
    the short ones observed inline back to back added up to ~0.25 s without a heartbeat.
    """
    import asyncio
    import random
    import threading
    import time

    from engine.agents.loop.narration_repeats import OFFLOAD_CHARS

    rng = random.Random(5)
    words = "the model reads file test function change value error step now must check again result plan".split()
    texts = [". ".join(" ".join(rng.choice(words) for _ in range(rng.randint(10, 18)))
                       for _ in range(rng.randint(15, 30))) + "." for _ in range(25)]

    async def main():
        guard, stretches, calls = NarrationRepeats(), [], []
        loop_thread, last = threading.get_ident(), time.thread_time()
        observe_text = guard.observe_text

        def spy(content):                             # where each comparison ran, and on how much text
            calls.append((threading.get_ident(), len(content) + sum(map(len, guard.narrations))))
            observe_text(content)

        guard.observe_text = spy

        async def heartbeat():
            nonlocal last
            while True:
                await asyncio.sleep(0.01)
                now = time.thread_time()              # CPU of the loop's thread only
                stretches.append(now - last)
                last = now

        beat = asyncio.create_task(heartbeat())
        started = time.process_time()
        for text in texts:
            await guard.observe(text)
            await asyncio.sleep(0)                    # the next step of the turn
        beat.cancel()
        return time.process_time() - started, max(stretches or [0]), loop_thread, calls

    total, worst_stretch, loop_thread, calls = asyncio.run(main())
    assert total < 5.0                   # difflib on every pair: ~30 s on this turn (measured before the bounds)
    offloaded = [thread for thread, chars in calls if chars > OFFLOAD_CHARS]
    assert len(calls) == len(texts) and len(offloaded) >= 10                # most of this turn is past the bound
    assert loop_thread not in offloaded                                     # those never ran on the event loop
    assert worst_stretch < 0.15, worst_stretch           # the short inline ones: ~0.04 s of CPU each at most
