"""
PERF-1: a summary request byte-identical to one already sent is not sent again (ShortTermMemory._reply_once).

Golden long chats (facts, dates, open tasks, limits) run through the real summary paths (summary_for after a turn,
prepare_next, the adoption at the next turn start), as the offline harness saw them repeat: two updates of the same
chat side by side, a reply the check rejects, a request stopped for a chat turn. With the reuse and without it
(reuse_replies False = the code before) every turn's summary, the stored one and the dated one are byte-identical, no
fact is lost, and the only requests left out are repeats of a request sent before. No real model.
"""

from __future__ import annotations

import asyncio
import functools
import re
from types import SimpleNamespace

import pytest

from engine.llm.residency.side_calls import SideCalls, SideCallYielded
from engine.memory import short_term_memory
from engine.memory.short_term_memory import ShortTermMemory

FACTS = ("Fact: the flight to Bologna leaves on 2027-03-14 at 09:30.",
         "Fact: the hotel booking number is 48213 at Hotel Roma.",
         "Task: finish report.md before 20 March, still open.",
         "Task: call the plumber about the kitchen leak, still open.",
         "Limit: the budget for the trip is 300 euro at most.",
         "Limit: no meetings before 10:00, never on Fridays.",
         "Date: the exam is on 2027-04-02 in Milan.",
         "Fact: the cat Tobia takes his pill every 12 hours.")
FILLER = "we talked about the weather, the garden and some music while the kettle boiled " * 12
INVENTED = "- Invented: ghost.pdf"          # a file the chat never named: the check takes the whole line away


def chat_texts() -> list[tuple[str, str]]:
    """(role, text) of a long chat: a fact, date, open task or limit every few messages, filler between."""
    texts = []
    for index in range(72):
        role = "user" if index % 2 == 0 else "assistant"
        fact = FACTS[(index // 6) % len(FACTS)] if index % 6 == 0 else ""
        texts.append((role, f"{fact} Message {index}: {FILLER}".strip()))
    return texts


class FoldingModel:
    """
    A deterministic summary model: keeps every line of the previous summary and adds the fact, task, limit and date
    sentences of the new messages. `reject`: replies naming a file that never existed for requests holding that word.
    `pause`: each reply waits this many loop rounds (so two updates of one chat interleave as with a real model).
    """

    def __init__(self, reject: str = "", pause: int = 2):
        self.requests: list[tuple[str, str, str]] = []
        self.reject, self.pause = reject, pause

    async def chat(self, model, messages, think=None, options=None, **_):
        prompt = messages[0]["content"]
        self.requests.append((model, repr(sorted((options or {}).items())), prompt))
        for _ in range(self.pause):
            await asyncio.sleep(0)
        if self.reject and self.reject in prompt.split("NEW MESSAGES TO INTEGRATE:", 1)[1]:
            return {"content": INVENTED}
        previous, new = prompt.split("PREVIOUS SUMMARY:\n", 1)[1].split("\n\nNEW MESSAGES TO INTEGRATE:\n", 1)
        lines = [line for line in previous.splitlines() if line.startswith("- ")]
        lines += [f"- {sentence}" for sentence in re.findall(r"(?:Fact|Task|Limit|Date): [^\n]*?\.(?= Message)", new)
                  if f"- {sentence}" not in lines]
        return {"content": "<think>folding</think>\n" + "\n".join(lines)}

    async def context_for(self, model, options=None):
        return 4096


def make_chat(services, texts) -> str:
    chat = services.conversations.create_conversation(model="main")["id"]
    for role, text in texts:
        services.conversations.add_message(chat, role, text)
    return chat


async def turns(memory: ShortTermMemory, services, chat: str, residency=None) -> list[str]:
    """
    The summary each of six turns would put in its prompt, with the work between them as the chat runner does it:
    after a turn the update of what left the window (twice side by side, as when the previous turn's update was
    still folding) and the summary prepared for the next cut; at the next turn start its adoption.
    """
    memory.residency = residency
    history = services.conversations.list_messages(chat)
    used = []
    for turn, cut in enumerate((20, 34, 34, 50, 58, 66)):
        dropped = [m for m in history if m["seq"] < history[cut]["seq"]]
        used.append(memory.dated(chat, memory.current_summary(chat, dropped)))
        if memory.needs_update(chat, dropped):
            await asyncio.gather(memory.summary_for(chat, dropped, "main", wait=True),
                                 memory.summary_for(chat, dropped, "main", wait=True))
        will_drop = [m for m in history if m["seq"] < history[min(cut + 8, len(history) - 1)]["seq"]]
        if memory.needs_update(chat, will_drop):
            await memory.prepare_next(chat, will_drop, "main")
    used.append(memory.get_summary(chat)[0])
    return used


def run_both(services, model_of, residency_of=lambda: None):
    """(summaries, requests) without the reuse and with it, each on its own copy of the same chat."""
    results = {}
    for reuse in (False, True):
        model = model_of()
        memory = ShortTermMemory(services.database, model, "summariser")
        memory.reuse_replies = reuse
        chat = make_chat(services, chat_texts())
        results[reuse] = (asyncio.run(turns(memory, services, chat, residency_of())), model.requests, memory)
    return results


def assert_identical_and_fewer(results) -> None:
    (before, sent_before, _), (after, sent_after, memory) = results[False], results[True]
    assert after == before                                         # every turn's summary, byte for byte
    assert set(sent_after) == set(sent_before)                     # nothing new asked, nothing distinct left out
    assert len(sent_after) == len(set(sent_after)) < len(sent_before)     # only the repeats went
    assert memory.reused == len(sent_before) - len(sent_after)


def test_golden_long_chat_same_summaries_fewer_requests(services):
    results = run_both(services, FoldingModel)
    assert_identical_and_fewer(results)
    final = results[True][0][-1]
    for fact in FACTS:                                             # never a fact, date, open task or limit lost
        assert fact in final


def test_a_rejected_reply_falls_back_to_the_same_summary(services):
    """The check empties a reply (an invented file): reused or asked again, the previous summary stays the same."""
    results = run_both(services, lambda: FoldingModel(reject="Message 40:"))
    assert_identical_and_fewer(results)
    assert all("ghost.pdf" not in summary for summary in results[True][0])
    assert not any("ghost.pdf" in prompt.split("NEW MESSAGES")[0] for _, _, prompt in results[True][1])   # never fed back


def test_requests_stopped_for_a_chat_turn_end_alike(services):
    """With the side calls yielding: a turn stops the updates at the same request, with or without the reuse."""
    made = []

    def residency():
        calls = SideCalls()
        made.append(calls)
        count = {"n": 0}

        async def choose(model, use, main_model):
            return SimpleNamespace(runnable=True, model=model, options={})

        original = calls.run

        async def run(model, job):
            count["n"] += 1
            if count["n"] == 7:                                    # a chat turn comes during the 7th request
                asyncio.get_running_loop().call_soon(calls.give_way, model)
            return await original(model, job)

        calls.run = run
        return SimpleNamespace(choose=choose, side_calls=calls)

    results = run_both(services, FoldingModel, residency)
    assert [calls.yielded for calls in made] == [1, 1]
    assert results[True][0] == results[False][0]
    assert set(results[True][1]) <= set(results[False][1]) and len(results[True][1]) < len(results[False][1])


# --------------------------------------------------------------------------- #
# The single request in flight
# --------------------------------------------------------------------------- #

MESSAGES = [{"role": "user", "content": "Fact: the exam is on 2027-04-02.", "created_at": "2026-12-21T10:00:00"}]


class Gate:
    """chat() waits for `release`; `fail` raises instead of answering (the first request only)."""

    def __init__(self, fail: bool = False):
        self.calls, self.fail, self.release = 0, fail, None

    async def chat(self, model, messages, think=None, options=None, **_):
        self.calls += 1
        call = self.calls
        if self.release is None:
            self.release = asyncio.Event()
        await self.release.wait()
        if self.fail and call == 1:
            raise RuntimeError("the model went away")
        return {"content": "- Fact: the exam is on 2027-04-02."}


def test_an_identical_request_in_flight_is_waited_for_not_sent_again():
    model = Gate()
    memory = ShortTermMemory(None, model, "m")

    async def go():
        first = asyncio.ensure_future(memory._summarize("", MESSAGES))
        second = asyncio.ensure_future(memory._summarize("", MESSAGES))
        await asyncio.sleep(0.01)
        model.release.set()
        return await first, await second, await memory._summarize("", MESSAGES)

    assert asyncio.run(go()) == ("- Fact: the exam is on 2027-04-02.",) * 3
    assert model.calls == 1 and memory.reused == 2


def test_a_failed_request_is_forgotten_and_its_waiter_asks_the_model():
    model = Gate(fail=True)
    memory = ShortTermMemory(None, model, "m")

    async def go():
        first = asyncio.ensure_future(memory._summarize("", MESSAGES))
        second = asyncio.ensure_future(memory._summarize("", MESSAGES))
        await asyncio.sleep(0.01)
        model.release.set()
        with pytest.raises(RuntimeError):
            await first
        return await second

    assert asyncio.run(go()) == "- Fact: the exam is on 2027-04-02."
    assert model.calls == 2 and memory.reused == 0


def test_a_stopped_first_request_lets_its_waiter_ask_and_a_stopped_waiter_stops():
    model = Gate()
    memory = ShortTermMemory(None, model, "m")
    calls = SideCalls()

    async def go():
        first = asyncio.ensure_future(calls.run("m", lambda: memory._summarize("", MESSAGES)))
        await asyncio.sleep(0.01)                                  # the side call's request is the one in flight
        second = asyncio.ensure_future(memory._summarize("", MESSAGES))       # not a side call: never stopped
        await asyncio.sleep(0.01)
        calls.give_way("m")
        with pytest.raises(SideCallYielded):
            await first
        await asyncio.sleep(0.01)
        model.release.set()
        result = await second
        # a waiter stopped itself stops (its request is not sent in its place)
        model.release.clear()
        third = asyncio.ensure_future(calls.run("m", lambda: memory._summarize("x", MESSAGES)))
        fourth = asyncio.ensure_future(calls.run("m", lambda: memory._summarize("x", MESSAGES)))
        await asyncio.sleep(0.01)
        calls.give_way("m")
        for task in (third, fourth):
            with pytest.raises(SideCallYielded):
                await task
        return result

    assert asyncio.run(go()) == "- Fact: the exam is on 2027-04-02."
    assert model.calls == 3                                        # first, second (asked itself), third


def test_a_stopped_waiter_stops_and_the_request_in_flight_goes_on():
    model = Gate()
    memory = ShortTermMemory(None, model, "m")
    calls = SideCalls()

    async def go():
        first = asyncio.ensure_future(memory._summarize("", MESSAGES))       # not a side call: never stopped
        await asyncio.sleep(0.01)
        waiter = asyncio.ensure_future(calls.run("m", lambda: memory._summarize("", MESSAGES)))
        await asyncio.sleep(0.01)
        calls.give_way("m")
        with pytest.raises(SideCallYielded):
            await waiter
        model.release.set()
        return await first

    assert asyncio.run(go()) == "- Fact: the exam is on 2027-04-02."
    assert model.calls == 1 and memory._replies


def test_what_changes_the_request_asks_the_model_again():
    model = FoldingModel(pause=0)
    memory = ShortTermMemory(None, model, "m")

    async def go():
        await memory._summarize("", MESSAGES)
        await memory._summarize("", MESSAGES, "other-model")
        await memory._summarize("", MESSAGES, None, {"num_ctx": 8192})
        await memory._summarize("- before", MESSAGES)
        await memory._summarize("", [{**MESSAGES[0], "content": "Fact: the exam is on 2027-04-03."}])

    asyncio.run(go())
    assert len(model.requests) == 5 and memory.reused == 0


def test_compaction_and_the_api_compactor_always_ask_and_off_is_the_code_before(monkeypatch):
    model = FoldingModel(pause=0)
    memory = ShortTermMemory(None, model, "m")

    async def go():
        for _ in range(2):
            await memory.summarize_messages(MESSAGES)
            await memory._summary_reply("", MESSAGES, "m")            # the /compact path
        memory.reuse_replies = False
        await memory._summarize("", MESSAGES)
        await memory._summarize("", MESSAGES)

    asyncio.run(go())
    assert len(model.requests) == 6 and memory.reused == 0


def test_the_reused_replies_are_bounded(monkeypatch):
    monkeypatch.setattr(short_term_memory, "MAX_REUSED_REPLIES", 3)
    model = FoldingModel(pause=0)
    memory = ShortTermMemory(None, model, "m")

    async def go():
        for previous in ("- a", "- b", "- c", "- d", "- a"):
            await memory._summarize(previous, MESSAGES)

    asyncio.run(go())
    assert len(memory._replies) == 3 and len(model.requests) == 5   # "- a" was forgotten: asked again


# --------------------------------------------------------------------------- #
# PERF-1b: the updates after a turn, one at a time per chat
# --------------------------------------------------------------------------- #

# (live cut, messages the turn's history holds) of each turn: the updates read the cut when they run (the runner's
# window state) and predict the next cut from their own turn's history
RUNNER_TURNS = ((20, 22), (34, 36), (34, 38), (50, 52), (58, 60), (66, 68), (66, 70))
APART = 400                                       # loop rounds between two turn starts: every update is done by then


class SpanModel(FoldingModel):
    """FoldingModel whose summary also names the messages of each request: two foldings of the same messages in other
    chunks (or from another previous summary) give another text, as with a real model."""

    async def chat(self, model, messages, think=None, options=None, **_):
        reply = await super().chat(model, messages, think, options)
        seen = re.findall(r"Message (\d+):", messages[0]["content"].split("NEW MESSAGES TO INTEGRATE:", 1)[1])
        return {"content": f"{reply['content']}\n- Folded messages {seen[0]} to {seen[-1]}."}


async def runner_turns(memory: ShortTermMemory, services, chat: str, serial: bool, spacing: int,
                       burst: int = 1, twins: bool = False) -> dict:
    """
    The summary each turn start uses while the updates after the turns run in the background as the chat runner spawns
    them (post_turn._update_summary): `spacing` loop rounds between two turn starts (few: the update of a turn is still
    folding when the next turn's comes); `burst` requests per turn, the older ones from earlier histories as when turns
    came faster than the updates (twins: all from the same history). serial: through serial_update (else side by side,
    the code before). Returns the summaries, the covered message of each and the most updates that ran at once.
    """
    history = services.conversations.list_messages(chat)
    live = {"cut": 0, "running": 0, "most": 0}

    async def update(seen: int) -> None:                  # _fold_and_prepare
        live["running"] += 1
        live["most"] = max(live["most"], live["running"])
        try:
            snapshot = history[:seen]
            dropped = [m for m in snapshot if m["seq"] < history[live["cut"]]["seq"]]
            if memory.needs_update(chat, dropped):
                await memory.summary_for(chat, dropped, "main", wait=True)
            ahead = history[min(live["cut"] + 8, seen - 1)]["seq"]
            will_drop = [m for m in snapshot if m["seq"] < ahead]
            if memory.needs_update(chat, will_drop):
                await memory.prepare_next(chat, will_drop, "main")
        finally:
            live["running"] -= 1

    used, covered, tasks = [], [], []
    for cut, seen in RUNNER_TURNS:
        live["cut"] = cut
        dropped = [m for m in history if m["seq"] < history[cut]["seq"]]
        used.append(memory.dated(chat, memory.current_summary(chat, dropped)))
        covered.append(next((index for index, m in enumerate(history) if m["seq"] == memory.get_summary(chat)[1]), -1))
        for back in reversed(range(burst)):
            job = functools.partial(update, seen if twins else max(seen - 2 * back, cut + 1))
            tasks.append(asyncio.ensure_future(memory.serial_update(chat, "main", job) if serial else job()))
        for _ in range(spacing):
            await asyncio.sleep(0)
    await asyncio.gather(*tasks)
    used.append(memory.get_summary(chat)[0])
    return {"used": used, "covered": covered, "most": live["most"]}


def run_runner(services, serial: bool, spacing: int, burst: int = 1, twins: bool = False):
    model = SpanModel()
    memory = ShortTermMemory(services.database, model, "summariser")
    chat = make_chat(services, chat_texts())
    run = asyncio.run(runner_turns(memory, services, chat, serial, spacing, burst, twins))
    return run, model.requests, memory


def facts_up_to(index: int) -> list[str]:
    """The facts, dates, open tasks and limits told in the messages up to `index` (chat_texts)."""
    return [FACTS[(position // 6) % len(FACTS)] for position in range(index + 1) if position % 6 == 0]


def test_updates_that_do_not_overlap_run_exactly_as_before(services):
    """Each update done before the next turn (the common case): the serial updates change nothing, request for
    request, with a model whose summary changes with the chunks."""
    before, sent_before, _ = run_runner(services, False, APART)
    after, sent_after, memory = run_runner(services, True, APART)
    assert after == before and sent_after == sent_before
    assert before["most"] == 1 and not memory._updates.waited and not memory._updates.superseded
    for fact in FACTS:
        assert fact in after["used"][-1]


def test_twin_updates_side_by_side_give_the_same_summaries_with_fewer_attempts(services):
    """The same update asked twice while the first is folding (PERF-1's case): one after the other, every turn's
    summary, stored and dated, is byte-identical and nothing new is asked."""
    before, sent_before, _ = run_runner(services, False, APART, burst=2, twins=True)
    after, sent_after, memory = run_runner(services, True, APART, burst=2, twins=True)
    assert after["used"] == before["used"] and before["most"] == 2 and after["most"] == 1
    assert sent_after == sent_before and memory._updates.waited


@pytest.mark.parametrize("burst", [1, 3])
@pytest.mark.parametrize("spacing", [0, 3, 6])
def test_overlapping_updates_run_one_at_a_time_and_lose_nothing(services, spacing, burst):
    """
    A turn's update still folding when the next turns come (the offline harness, 2026-12-21: the first update of a long
    chat): side by side they folded the same messages in other chunks and wrote the stored summary in turn, the last
    writer winning. One at a time (a waiting one gives way to a newer one, which folds what it would have folded), every
    turn's summary holds every fact, date, open task and limit of the messages it covers and never goes back. (Its text
    is not the side-by-side one, which depended on which update wrote last; the requests: 10 against 16 at spacing 0,
    19 against 18 at 6.)
    """
    before, _, _ = run_runner(services, False, spacing, burst)
    after, _, memory = run_runner(services, True, spacing, burst)
    assert after["most"] == 1 and before["most"] > 1
    for summary, index in zip(after["used"], after["covered"]):
        assert all(fact in summary for fact in facts_up_to(index))
    assert all(fact in after["used"][-1] for fact in FACTS)
    assert after["covered"] == sorted(after["covered"])          # never back
    if burst > 1:
        assert memory._updates.superseded
