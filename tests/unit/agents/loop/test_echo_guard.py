"""
The echo guard (engine/agents/loop/echo_guard.py), found live: a small model answered a new message with its
previous answer word for word. Through the real ChatRunner, several turns:

  - the copy is withdrawn (never saved), the next request carries the note and extends the previous one byte for
    byte (prompt-cache contract), only the new answer is saved;
  - a person asking to repeat ("ripeti") gets the repetition;
  - short identical answers ("Ok.") are never an echo; one rewrite per turn at most (a second copy is kept).
"""

from __future__ import annotations

import asyncio
import difflib
import json
import random
import time

from engine.agents.loop import echo_guard
from tests.unit.agents.chat.test_agents_turns import setup
from tests.unit.domains.framework.test_framework_on_demand import _requests, _turn
from tests.unit.agents.chat.test_workflow_examples import MODEL

FIRST = ("Mi dispiace scaldare tanto il tuo processore! Mi sento ansioso per la temperatura ma felice di aver "
         "risolto il tuo calcolo.")
NEW = "Mi chiamo CarlEgid e mi piacciono la fisica e la musica: e tu, Alex, cosa ti appassiona?"


def _answer(text):
    return {"message": {"content": text}, "done": True}


def _assistant_texts(services, chat):
    return [m["content"] for m in services.conversations.list_messages(chat["id"])
            if m["role"] == "assistant" and (m["content"] or "").strip()]


def test_rules():
    assert echo_guard.is_echo(FIRST, FIRST, "parliamo di te")
    assert echo_guard.is_echo(FIRST + " ", FIRST.upper(), "")                   # spacing and case do not matter
    assert not echo_guard.is_echo(NEW, FIRST, "")
    assert not echo_guard.is_echo("Ok.", "Ok.", "")                             # short answers may be the same
    assert not echo_guard.is_echo(FIRST, FIRST, "me lo ripeti?")                # asked for a repetition
    assert not echo_guard.is_echo(FIRST, FIRST, "say it again please")


def test_a_copy_is_withdrawn_and_written_again(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.settings.agent.domain_agents = False
    chat = services.conversations.create_conversation(model=MODEL)
    _turn(runner, fake, chat, "va bene così, come ti senti?", scripts=[_answer(FIRST)])
    start = len(seen)
    events = _turn(runner, fake, chat, "prima parliamo di te, io sono Alex",
                   scripts=[_answer(FIRST), _answer(NEW)])
    requests = _requests(seen, start)
    assert len(requests) == 2
    first, second = (json.dumps(item["messages"], ensure_ascii=False) for item in requests)
    assert echo_guard.ECHO_NOTE in second and echo_guard.ECHO_NOTE not in first
    assert second.startswith(first[:-1])                                          # a prefix-extension
    assert _assistant_texts(services, chat) == [FIRST, NEW]                       # the copy was never saved
    ends = [e for e in events if e.get("type") == "message_end"]
    payload = [e.get("message") or e.get("data") or e for e in ends]
    assert any(not str(item.get("content") or "").strip() for item in payload), ends   # the interface drops the copy


def test_asked_to_repeat_and_one_rewrite_at_most(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.settings.agent.domain_agents = False
    chat = services.conversations.create_conversation(model=MODEL)
    _turn(runner, fake, chat, "come ti senti?", scripts=[_answer(FIRST)])
    start = len(seen)
    _turn(runner, fake, chat, "me lo ripeti per favore?", scripts=[_answer(FIRST)])
    assert len(_requests(seen, start)) == 1 and _assistant_texts(services, chat) == [FIRST, FIRST]
    start = len(seen)
    _turn(runner, fake, chat, "e adesso parlami di te", scripts=[_answer(FIRST), _answer(FIRST)])
    assert len(_requests(seen, start)) == 2                                        # rewritten once...
    assert _assistant_texts(services, chat) == [FIRST, FIRST, FIRST]              # ...the second copy is kept


def test_a_copy_withdrawn_on_the_last_step_is_still_written_again(services, tmp_path, monkeypatch):
    """Review 2026-10-29: on the run's last step the withdrawn copy left only the step-limit notice; one step back."""
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.settings.agent.domain_agents = False
    chat = services.conversations.create_conversation(model=MODEL)
    _turn(runner, fake, chat, "va bene così, come ti senti?", scripts=[_answer(FIRST)])
    services.settings.agent.max_steps = 1
    start = len(seen)
    _turn(runner, fake, chat, "prima parliamo di te, io sono Alex", scripts=[_answer(FIRST), _answer(NEW)])
    assert len(_requests(seen, start)) == 2
    assert _assistant_texts(services, chat) == [FIRST, NEW]                       # no step-limit notice


# --------------------------------------------------------------------------- #
# Speed (I217 M1 a): the same values as difflib, and the event loop never blocked by a long comparison
# --------------------------------------------------------------------------- #

def _reference(first: str, second: str) -> float:
    a, b = echo_guard.normalised(first), echo_guard.normalised(second)
    if not a or not b:
        return 0.0
    matcher = difflib.SequenceMatcher(None, a, b, autojunk=False)
    if matcher.real_quick_ratio() < echo_guard.ECHO_SIMILARITY or matcher.quick_ratio() < echo_guard.ECHO_SIMILARITY:
        return matcher.quick_ratio()
    return matcher.ratio()


def _pairs(seed: int, count: int):
    rng = random.Random(seed)
    words = ["casa", "mare", "sole", "the", "river", "light", "again", "notte", "verde", "plan"]
    for _ in range(count):
        first = " ".join(rng.choice(words) for _ in range(rng.randint(5, 120)))
        keep = rng.choice([0.8, 0.9, 0.95, 0.98])               # around the 0.9 threshold too
        second = first if rng.random() < 0.2 else " ".join(
            word if rng.random() < keep else rng.choice(words) for word in first.split())
        yield first, second


def test_similarity_verdicts_are_unchanged_and_values_above_the_threshold_too():
    """I218 P1-3: below the threshold the value may be the LCS upper bound (still below it), never another verdict."""
    threshold, bounded = echo_guard.ECHO_SIMILARITY, 0
    for first, second in _pairs(3, 400):
        new, old = echo_guard.similarity(first, second), _reference(first, second)
        assert (new >= threshold) == (old >= threshold)
        if old >= threshold:
            assert new == old
        else:
            assert old <= new + 1e-12 and new < threshold
            bounded += new != old
    assert bounded > 0                                         # the bound did decide some of them


def test_lcs_length_matches_the_dynamic_programming_reference():
    def reference(a: str, b: str) -> int:
        row = [0] * (len(b) + 1)
        for x in a:
            previous = 0
            for j, y in enumerate(b, 1):
                previous, row[j] = row[j], previous + 1 if x == y else max(row[j], row[j - 1])
        return row[-1]

    rng = random.Random(11)
    for _ in range(300):
        a = "".join(rng.choice("abcde ") for _ in range(rng.randint(0, 70)))
        b = "".join(rng.choice("abcdef") for _ in range(rng.randint(0, 70)))
        assert echo_guard.lcs_length(a, b) == reference(a, b)
    assert echo_guard.lcs_length("", "abc") == 0 and echo_guard.lcs_length("città è", "citta e") == 5


def test_a_long_comparison_does_not_block_the_event_loop():
    first = " ".join(f"word{i % 97} text{i % 13}" for i in range(700))       # ~8000 chars
    second = first[:4000] + " inserted " + first[4000:]

    async def main():
        gaps, last = [], time.monotonic()

        async def heartbeat():
            nonlocal last
            while True:
                await asyncio.sleep(0.01)
                now = time.monotonic()
                gaps.append(now - last)
                last = now

        beat = asyncio.create_task(heartbeat())
        verdict = await echo_guard.check(first, second, "")
        beat.cancel()
        return verdict, max(gaps or [0])

    verdict, worst_gap = asyncio.run(main())
    assert verdict is echo_guard.is_echo(first, second, "") is True
    assert worst_gap < 0.15                       # the ratio ran in a worker thread, the loop kept ticking


def test_the_exact_matcher_is_counted_and_timed_never_changing_the_value():
    """PERF-9: how often a comparison reaches the exact matcher (phase echo_guard.exact) among those that reach the
    quick ratios (echo_guard.compare); identical or empty texts are decided before either."""
    from engine.core.perf import PHASES

    def counts():
        summary = PHASES.summary()
        return [summary.get(name, {}).get("count", 0) for name in (echo_guard.COMPARE_PHASE, echo_guard.EXACT_PHASE)]

    before = counts()
    near = FIRST + " Ancora una riga."
    assert echo_guard.similarity(FIRST, near) == difflib.SequenceMatcher(
        None, echo_guard.normalised(FIRST), echo_guard.normalised(near), autojunk=False).ratio()
    assert counts() == [before[0] + 1, before[1] + 1]
    echo_guard.similarity(FIRST, NEW)                                  # decided by the quick ratios
    echo_guard.similarity(FIRST, FIRST)                                # identical: 1.0 at once
    assert counts() == [before[0] + 2, before[1] + 1]
