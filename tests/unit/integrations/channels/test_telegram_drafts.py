"""
Streamed answers on Telegram (integrations.telegram.stream_drafts, engine/integrations/channels/telegram_drafts.py):
the throttle measured with a fake clock (first draft within 1 s of the first text), the drafts of a turn with Stop,
Stop from the paired chat only, a draft error that falls back to today's behaviour, and the switch off identical to
today. Everything against a fake Bot API (httpx.MockTransport): nothing reaches Telegram.
"""

from __future__ import annotations

import asyncio
import json

import httpx

from engine.integrations.channels.telegram_drafts import DraftStream, TelegramDrafts
from tests.unit.integrations.test_sharing_bridge_batch import OWNER_CHAT, OWNER_TG, STRANGER_TG, FakeRunner, FakeTelegram, _paired, _update


class DraftTelegram(FakeTelegram):
    """Records every call in order; sendMessageDraft can be refused (an older Bot API server)."""

    def __init__(self, refuse_drafts: bool = False):
        super().__init__()
        self.calls: list[tuple[str, dict]] = []
        self.refuse_drafts = refuse_drafts

    def handler(self, request: httpx.Request) -> httpx.Response:
        method = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content or b"{}") if request.headers.get("content-type", "").startswith("application/json") else {}
        self.calls.append((method, body))
        if method == "sendMessageDraft":
            if self.refuse_drafts:
                return httpx.Response(404, json={"ok": False, "description": "Not Found: method not found"})
            return httpx.Response(200, json={"ok": True, "result": True})
        if method == "getUpdates":
            return httpx.Response(200, json={"ok": True, "result": []})
        return super().handler(request)

    def drafts(self) -> list[dict]:
        return [body for method, body in self.calls if method == "sendMessageDraft"]


class SlowRunner(FakeRunner):
    """Tokens a little apart (the draft loop runs between them); with hold=True it waits for Stop after them."""

    def __init__(self, tokens, hold: bool = False):
        super().__init__([{"type": "message_start"}] + [{"type": "token", "text": t} for t in tokens])
        self.hold, self.stopped = hold, []
        self._released = asyncio.Event()

    def stop(self, conversation_id):
        self.stopped.append(conversation_id)
        self._released.set()
        return True

    async def stream_turn(self, request):
        self.requests.append(request)
        for event in self.events:
            await asyncio.sleep(0.02)
            yield f"data: {json.dumps(event)}\n\n"
        if self.hold:
            await asyncio.wait_for(self._released.wait(), timeout=5)
        yield 'data: {"type": "done"}\n\n'


async def _drafting(services, fake, runner, on=True):
    bridge, code = await _paired(services, fake, runner)
    bridge.config = {**bridge.config, "stream_drafts": on}
    bridge.drafts.every_s = 0.01
    await bridge.process_update(_update(1, OWNER_TG, code))
    return bridge


# --------------------------------------------------------------------------- #
# The throttle, with a fake clock
# --------------------------------------------------------------------------- #

class FakeClock:
    def __init__(self):
        self.now = 100.0

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds
        await asyncio.sleep(0)


def test_the_first_draft_goes_within_a_second_of_the_first_text_and_then_at_most_one_a_second():
    clock, shown = FakeClock(), []

    async def send(text):
        shown.append((clock.now, text))

    async def scenario():
        stream = DraftStream(send, clock=clock, sleep=clock.sleep)
        stream.start()
        for _ in range(3):
            await asyncio.sleep(0)
        clock.now += 0.3                                   # the first text comes 0.3 s after the turn started
        first_delta = clock.now
        text = ""
        for word in ["Hello", " there", ",", " this", " is", " a", " streamed", " answer."]:
            text += word
            stream.feed(text)
            for _ in range(3):
                await asyncio.sleep(0)
            clock.now += 0.1
        for _ in range(10):
            await asyncio.sleep(0)
        await stream.close()
        return first_delta, stream

    first_delta, stream = asyncio.run(scenario())
    assert shown[0][1] == ""                               # "Thinking…" with Stop at once
    first_text = next(at for at, text in shown if text)
    assert first_text - first_delta <= 1.0                 # the measure of the item: < 1 s after the first delta
    gaps = [b - a for (a, _), (b, _) in zip(shown, shown[1:])]
    assert all(gap >= 1.0 - 1e-9 for gap in gaps)           # never more than one update a second
    assert not stream.failed and not stream.stopped


def test_a_failing_or_gated_draft_turns_drafting_off_for_the_turn():
    calls = []

    async def broken(text):
        calls.append(text)
        raise RuntimeError("400 Bad Request")

    async def scenario():
        stream = DraftStream(broken, every_s=0)
        stream.feed("one")
        await asyncio.sleep(0.01)
        stream.feed("one two")
        await asyncio.sleep(0.01)
        await stream.close()
        gated = DraftStream(lambda text: calls.append(("gated", text)), gate=lambda: False, every_s=0)
        gated.feed("confidential")
        await asyncio.sleep(0.01)
        await gated.close()
        return stream, gated

    stream, gated = asyncio.run(scenario())
    assert stream.failed and not stream.active and len(calls) == 1         # one refusal: no more calls
    assert not gated.active and ("gated", "confidential") not in calls


def test_a_long_answer_shows_its_latest_part_within_the_draft_limit():
    shown = []

    async def send(text):
        shown.append(text)

    async def scenario():
        stream = DraftStream(send, every_s=0)
        stream.feed("x" * 5000 + "END")
        await asyncio.sleep(0.01)
        await stream.close()

    asyncio.run(scenario())
    assert len(shown[-1]) == 4096 and shown[-1].startswith("…") and shown[-1].endswith("END")


# --------------------------------------------------------------------------- #
# A Telegram turn
# --------------------------------------------------------------------------- #

def test_a_turn_streams_into_one_draft_with_stop_and_ends_with_the_formatted_answer(services):
    fake = DraftTelegram()
    runner = SlowRunner(["**Done**", ": 3.5", " + 1 = 4.5!"])

    async def scenario():
        bridge = await _drafting(services, fake, runner)
        await bridge.process_update(_update(2, OWNER_TG, "sum"))
        return bridge

    bridge = asyncio.run(scenario())
    drafts = fake.drafts()
    assert drafts and all(d["chat_id"] == OWNER_CHAT and d["can_stop"] is True for d in drafts)
    assert len({d["draft_id"] for d in drafts}) == 1 and drafts[0]["draft_id"] != 0
    assert drafts[-1]["text"].startswith("**Done**")
    methods = [method for method, _ in fake.calls if method in ("sendMessageDraft", "sendMessage")]
    assert methods[-1] == "sendMessage"                    # the final message comes last: it removes the draft
    assert fake.sent[-1]["parse_mode"] == "MarkdownV2" and fake.sent[-1]["text"] == "*Done*: 3\\.5 \\+ 1 \\= 4\\.5\\!"
    assert bridge.drafts._live == {}                       # nothing kept after the turn


def test_stop_on_the_draft_stops_the_turn_and_sends_what_was_written(services):
    fake = DraftTelegram()
    runner = SlowRunner(["The first part", " of the answer"], hold=True)

    async def scenario():
        bridge = await _drafting(services, fake, runner)
        turn = asyncio.create_task(bridge.process_update(_update(2, OWNER_TG, "write a long story")))
        while not fake.drafts() or not bridge.drafts._live:
            await asyncio.sleep(0.01)
        draft_id = fake.drafts()[0]["draft_id"]
        foreign = {"update_id": 3, "stopped_message_generation": {"chat": {"id": STRANGER_TG, "type": "private"},
                                                                  "draft_id": draft_id}}
        await bridge.process_update(foreign)
        unknown = {"update_id": 4, "stopped_message_generation": {"chat": {"id": OWNER_CHAT, "type": "private"},
                                                                  "draft_id": draft_id + 1}}
        await bridge.process_update(unknown)
        assert runner.stopped == []                        # another chat, another draft: ignored
        await asyncio.sleep(0.1)
        stop = {"update_id": 5, "stopped_message_generation": {"chat": {"id": OWNER_CHAT, "type": "private"},
                                                               "draft_id": draft_id}}
        await bridge.process_update(stop)
        await asyncio.wait_for(turn, timeout=5)
        return bridge

    bridge = asyncio.run(scenario())
    assert runner.stopped == [bridge.load_state().conversation_id]          # the runner's own Stop (as on the PC)
    final = fake.sent[-1]["text"]
    assert "The first part of the answer" in final and "Stopped" in final


def test_a_refused_draft_falls_back_and_the_answer_is_never_lost(services):
    fake = DraftTelegram(refuse_drafts=True)
    runner = SlowRunner(["Still", " here"])

    async def scenario():
        bridge = await _drafting(services, fake, runner)
        await bridge.process_update(_update(2, OWNER_TG, "hi"))

    asyncio.run(scenario())
    assert len(fake.drafts()) == 1                         # the first refusal turns drafting off for the turn
    assert fake.sent[-1]["text"] == "Still here"
    assert any(method == "sendChatAction" for method, _ in fake.calls)       # "typing…" as today


def test_switch_off_is_today_s_behaviour(services):
    fake = DraftTelegram()
    runner = SlowRunner(["**Done**", ": 3.5 + 1 = 4.5!"])

    async def scenario():
        bridge = await _drafting(services, fake, runner, on=False)
        assert bridge.update_kinds() == ["message"]
        await bridge._api.get_updates(0, 0, bridge.update_kinds())
        await bridge.process_update({"update_id": 2, "stopped_message_generation": {
            "chat": {"id": OWNER_CHAT, "type": "private"}, "draft_id": 7}})
        await bridge.process_update(_update(3, OWNER_TG, "sum"))
        return bridge

    bridge = asyncio.run(scenario())
    assert fake.drafts() == [] and runner.stopped == []
    poll = next(body for method, body in fake.calls if method == "getUpdates")
    assert poll == {"offset": 0, "timeout": 0, "allowed_updates": ["message"]}
    assert all("reply_markup" not in body for method, body in fake.calls if method == "sendMessage")
    assert fake.sent[-1] == {"chat_id": OWNER_CHAT, "text": "*Done*: 3\\.5 \\+ 1 \\= 4\\.5\\!", "parse_mode": "MarkdownV2",
                             "link_preview_options": {"is_disabled": True}}
    assert bridge.answer_stream(bridge.load_state(), "c1") is None


def test_the_switches_ask_telegram_for_their_updates(services):
    fake = DraftTelegram()

    async def scenario():
        bridge, _ = await _paired(services, fake)
        await bridge.start()
        bridge.config = {**bridge.config, "poll_timeout_s": 0, "stream_drafts": True, "approval_buttons": True}
        kinds = bridge.update_kinds()
        await bridge.fetch(bridge.load_state())
        return kinds

    kinds = ["message", "callback_query", "stopped_message_generation"]
    assert asyncio.run(scenario()) == kinds
    assert [body for method, body in fake.calls if method == "getUpdates"][-1]["allowed_updates"] == kinds


def test_stop_is_ignored_for_an_unpaired_bridge():
    class Bridge:
        config = {"stream_drafts": True}
        _runner = None

    state = type("S", (), {"paired": False, "chat_id": OWNER_CHAT})()
    drafts = TelegramDrafts(Bridge())
    assert drafts.on_stopped({"chat": {"id": OWNER_CHAT}, "draft_id": 1}, state) is False
    assert drafts.on_stopped({"chat": {"id": OWNER_CHAT}, "draft_id": "x"}, type("S", (), {"paired": True,
                                                                                          "chat_id": OWNER_CHAT})()) is False
