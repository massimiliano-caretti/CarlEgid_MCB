"""
DESK-10's acceptance (blocking) with the recorded audio fixtures (tests/fixtures/desktop_voice/, synthetic, through the
REAL endpointer and recogniser), a scripted speech-to-text that replays what a model hears in them, the REAL chat turn
(ChatRunner, a scripted model counting every call) and the REAL desktop path (session, gate, modes, cards, journal,
stop switch, the streaming planner) on demo.py's in-memory fixture app. No display, no microphone, no speakers, no
model, no GPU: every input program is a counter.

  - a correction mid-work: the old plan is dropped (ZERO of its actions after the owner spoke), the new goal is planned
  - within one utterance: "scorri in basso, anzi in alto" scrolls up only; "premi invio, no anzi premi esc" never Enter
  - nothing is sent before the utterance ends, though its partials name a complete (and risky) command
  - barge-in pauses the actions within a bounded time (measured), "continua" resumes them
  - "fermati" stops (the desktop's priority stop, source voice) with no model call; a cough or CarlEgid's own echo
    never command
  - a spoken instant command runs with no model call once the utterance ends (measured from the end to the input)
  - every mode: Guida and Simulazione never act
  - the switch off: nothing of the voice imported, the turn the golden one
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time

import pytest

from engine.tools.desktop import session as desk
from tests.support import fake_desktop_voice as fixtures
from tests.unit.agents.chat import test_turn_characterisation as turns
from tests.unit.tools.desktop.test_instant_commands import chip, desk_env, reply, say  # noqa: F401  (fixture)
from tests.unit.tools.desktop.test_plan_turn import journal, plan_env, streamed  # noqa: F401  (fixture)

VOICE_MODULES = ("engine.tools.desktop.voice_control", "engine.tools.desktop.voice_stream",
                 "engine.tools.desktop.voice_endpoint", "engine.tools.desktop.voice_hold",
                 "engine.tools.desktop.voice_words")


def measured(kind: str, **values) -> None:
    """One measurement for scripts/bench/desktop_voice_bench.py (only when it runs the suite: CARLEGID_VOICE_BENCH)."""
    path = os.environ.get("CARLEGID_VOICE_BENCH")
    if path:
        with open(path, "a", encoding="utf-8") as out:
            out.write(json.dumps({"kind": kind, **values}) + "\n")


class Timed(list):
    """The input counter's calls, each with when it was sent."""

    def __init__(self):
        super().__init__()
        self.at: list[float] = []

    def append(self, item) -> None:
        self.at.append(time.monotonic())
        super().append(item)


class Voice:
    """The owner's microphone: a VoiceChat for the env's chat and what it told the interface."""

    def __init__(self, env):
        from engine.tools.desktop import voice_control

        self.events: list[dict] = []
        self.env = env

        async def emit(event: dict) -> None:
            self.events.append({**event, "at": time.monotonic()})
        self.chat = voice_control.VoiceChat(env.services.settings, env.runner, env.chat, emit, language="it")

    def finals(self) -> list[dict]:
        return [event for event in self.events if event["event"] == "final"]

    def first(self, kind: str) -> dict | None:
        return next((event for event in self.events if event["event"] == kind), None)

    async def play(self, script: str, *, ptt: bool = False, speed: float = 10.0, delay_s: float = 0.0):
        """The fixture as a live microphone (chunks of 20 ms, `speed` times faster than real time)."""
        from engine.tools.desktop import voice_stream

        stt = fixtures.ScriptedSTT(script, delay_s)
        recogniser = self.chat.recogniser(stt, voice_stream.PTT if ptt else voice_stream.CONTINUOUS)
        if ptt:
            await recogniser.press()
        for chunk in fixtures.pcm_chunks(fixtures.SCRIPTS[script][0]):
            from engine.tools.desktop.voice_endpoint import pcm16_to_float

            await recogniser.feed(pcm16_to_float(chunk))
            await asyncio.sleep(0.02 / speed)
        if recogniser.active:
            await recogniser.release()
        return stt

    def heard(self, script: str, **options) -> dict:
        asyncio.run(self.play(script, **options))
        return self.finals()[-1]


@pytest.fixture(autouse=True)
def _clean():
    yield
    hold = sys.modules.get("engine.tools.desktop.voice_hold")
    if hold is not None:
        hold.forget()


def slow_acts(env, monkeypatch, seconds: float) -> None:
    """Every element action of the fixture app takes `seconds` to return (in the reader's thread, as a real program):
    reader.at records its start, the input is in flight until it returns."""
    original = type(env.reader).call

    def call(self, request):
        answer = original(self, request)
        if request.get("op") == "act":
            time.sleep(seconds)
        return answer
    monkeypatch.setattr(type(env.reader), "call", call)


async def until(check, limit_s: float = 5.0) -> None:
    deadline = time.monotonic() + limit_s
    while not check() and time.monotonic() < deadline:
        await asyncio.sleep(0.002)


# --------------------------------------------------------------------------- #
# A change of goal mid-work: the old plan never acts again (blocking acceptance)
# --------------------------------------------------------------------------- #

def test_a_correction_mid_work_drops_the_old_plan_and_the_new_goal_is_planned(plan_env):
    env = plan_env
    chip(env, "background")
    voice = Voice(env)
    spoke: dict = {}

    async def owner_talks():                         # the first step ran; the model is about to write "click Send"
        await until(lambda: env.app.inputs >= 1)
        spoke["task"] = asyncio.ensure_future(voice.play("mail_correction"))
        await until(lambda: voice.first("speech_start") is not None)
        spoke["at"] = voice.first("speech_start")["at"]

    old = streamed(["Ecco il piano:", "```desk", 'type "fattura" into "Search"', 'click "Send" -> "Sent: 1"',
                    'expect "Sent: 1"', "done", "```"], gap=0.02, hooks={3: owner_talks})
    new = streamed(["```desk", 'type "bolletta" into "Search"', "done", "```"])
    env.model = turns.offline(env.services, [old, new, [turns.text("Cerco 'bolletta'.")]])

    async def scenario():
        first = await turns.drain(env.runner.stream_turn(turns.request(env.chat, message="Invia la fattura")))
        await spoke["task"]
        final = voice.finals()[-1]
        second = await turns.drain(env.runner.stream_turn(turns.request(env.chat, message=final["text"])))
        return first, final, second
    _first, final, _second = asyncio.run(scenario())
    assert final["decision"] == "goal" and final["invalidated"] is True and final["corrected"] is True
    assert final["text"] == "invia la fattura, anzi cerca bolletta"          # the model reads the correction whole
    # ZERO actions of the old plan after the owner spoke: Send never went, the only old input is the typing before it
    assert env.app.sent == 0
    old_acts = [at for at in env.reader.at if at < final["at"]]
    assert len(old_acts) == 1 and old_acts[0] < spoke["at"]
    from engine.tools.desktop import voice_hold

    assert voice_hold.hold_for(env.chat).dropped_steps == 1                # "click Send" was refused, never sent
    statuses = [record["status"] for record in journal(env)]
    assert {"voice_paused", "voice_superseded", "voice_utterance"} <= set(statuses)
    assert [r["kind"] for r in journal(env) if r["status"] == "intent"] == ["type", "type"]   # fattura, then bolletta
    assert env.app.search == "fatturabolletta"         # the new goal was planned and run (typed at the caret)
    assert voice_hold.state(env.chat) == voice_hold.RUNNING


def test_a_correction_inside_one_utterance_runs_only_the_corrected_command(desk_env):
    chip(desk_env, "direct")
    desk_env.counter.calls = Timed()
    final = Voice(desk_env).heard("scroll_correction")
    assert final["decision"] == "goal" and final["text"] == "scorri in alto" and final["instant"] is True
    say(desk_env, final["text"])
    assert desk_env.counter.calls == [("mousemove", "200", "150", "click", "--repeat", "5", "4")]     # up only
    assert desk_env.calls.count() == 0


# --------------------------------------------------------------------------- #
# Nothing is sent before the utterance ends (blocking acceptance)
# --------------------------------------------------------------------------- #

def test_nothing_is_sent_before_the_utterance_ends_and_a_risky_partial_never_runs(desk_env):
    chip(desk_env, "direct")
    desk_env.counter.calls = Timed()
    voice = Voice(desk_env)
    final = voice.heard("sensitive")
    partials = [event for event in voice.events if event["event"] == "partial"]
    assert [event["text"] for event in partials][:2] == ["premi", "premi invio"]
    assert partials[1]["command"] == "key"                     # a complete command already: a hint, never run
    assert desk_env.counter.calls == [] and desk_env.app.inputs == 0 and desk_env.calls.count() == 0
    assert desk.chat_state(desk_env.chat)["session"] is None   # not even a session was opened by a partial
    assert final["text"] == "premi esc" and final["instant"] is True
    say(desk_env, final["text"])
    assert desk_env.counter.calls == [("key", "--", "Escape")]                  # never Return
    assert min(desk_env.counter.calls.at) > final["at"]


def test_a_spoken_scroll_runs_without_a_model_once_the_utterance_ends(desk_env):
    from engine.tools.desktop import voice_control

    chip(desk_env, "direct")
    desk_env.counter.calls = Timed()
    voice = Voice(desk_env)
    final = voice.heard("scroll")
    assert final["decision"] == "goal" and final["instant"] is True and final["text"] == "Scorri in basso."
    ended = voice_control.UTTERANCES[-1]["ended"]
    assert final["timing"]["tail_used"] is True and final["timing"]["final_wait_ms"] < 50   # the text was ready
    say(desk_env, final["text"])                               # what the interface sends as the owner's message
    assert desk_env.calls.count() == 0                         # no model call
    assert desk_env.counter.calls == [("mousemove", "200", "150", "click", "--repeat", "5", "5")]
    to_input_ms = (desk_env.counter.calls.at[0] - ended) * 1000
    measured("end_to_input", stt="scripted", to_final_ms=final["timing"]["final_wait_ms"], to_input_ms=to_input_ms)
    assert 0 < to_input_ms < 2000                              # measured by scripts/bench/desktop_voice_bench.py


@pytest.mark.parametrize("mode", ["guide", "simulation"])
def test_guide_and_simulation_never_act_by_voice(desk_env, mode):
    chip(desk_env, mode)
    for script in ("scroll", "sensitive", "scroll_correction"):
        say(desk_env, Voice(desk_env).heard(script)["text"])
    assert desk_env.counter.calls == [] and desk_env.app.inputs == 0 and desk_env.calls.count() == 0
    assert desk_env.permissions.asked == []


# --------------------------------------------------------------------------- #
# Barge-in: talking pauses the actions within a bounded time
# --------------------------------------------------------------------------- #

def test_barge_in_pauses_the_actions_within_the_running_input_and_continua_resumes(plan_env, monkeypatch):
    from engine.tools.desktop import voice_control

    env = plan_env
    chip(env, "background")
    act_s = 0.15
    slow_acts(env, monkeypatch, act_s)
    voice = Voice(env)
    marks: dict = {}

    async def owner_presses():                       # the first typing is being sent right now
        await until(lambda: len(env.reader.at) >= 1)
        marks["task"] = asyncio.ensure_future(voice.play("resume", ptt=True, speed=2.0))
        await until(lambda: voice.first("speech_start") is not None)

    lines = ["```desk", 'type "a" into "Search"', 'type "ab" into "Search"', 'type "abc" into "Search"', "done", "```"]
    env.model = turns.offline(env.services, [streamed(lines, hooks={2: owner_presses}), [turns.text("Fatto.")]])

    async def scenario():
        events = await turns.drain(env.runner.stream_turn(turns.request(env.chat, message="Scrivi abc")))
        await marks["task"]
        return events
    asyncio.run(scenario())
    barge = voice_control.BARGE_INS[-1]
    start, final = voice.first("speech_start")["at"], voice.finals()[-1]
    measured("barge_in", act_ms=act_s * 1000, hold_ms=barge["hold_ms"], quiet_ms=barge["quiet_ms"],
             in_flight=barge.get("in_flight"))
    assert barge["busy"] is True and barge["source"] == "ptt"
    assert barge["hold_ms"] < 10                                         # no new step from here on
    assert barge["in_flight"] == 1                                       # pressed while the first typing was sent
    assert 0 < barge["quiet_ms"] <= act_s * 1000 + 120                   # the input in flight ended: the real pause
    assert final["decision"] == "resume"
    during = [at for at in env.reader.at if start < at < final["at"]]
    assert during == []                                                  # nothing started while the owner talked
    assert env.app.search == "aababc" and len(env.reader.at) == 3           # resumed: the rest ran after "continua"


def test_a_cough_while_working_pauses_then_resumes_and_never_commands(plan_env):
    env = plan_env
    chip(env, "background")
    voice = Voice(env)
    marks: dict = {}

    async def cough():
        await until(lambda: env.app.inputs >= 1)
        marks["task"] = asyncio.ensure_future(voice.play("cough"))
        await until(lambda: voice.first("speech_start") is not None)

    lines = ["```desk", 'type "a" into "Search"', 'type "ab" into "Search"', "done", "```"]
    env.model = turns.offline(env.services, [streamed(lines, gap=0.02, hooks={2: cough}), [turns.text("Fatto.")]])

    async def scenario():
        await turns.drain(env.runner.stream_turn(turns.request(env.chat, message="Scrivi ab")))
        await marks["task"]
    asyncio.run(scenario())
    assert voice.finals()[-1]["decision"] == "noise" and env.app.search == "aab"   # typed at the caret


def test_carlegids_own_voice_heard_back_is_never_a_command(desk_env):
    chip(desk_env, "direct")
    voice = Voice(desk_env)
    voice.chat.said("Scorro in basso di cinque scatti.")
    final = voice.heard("echo")
    assert final["decision"] == "echo" and final["text"] == ""
    assert desk_env.counter.calls == [] and desk_env.calls.count() == 0


# --------------------------------------------------------------------------- #
# "Fermati": the priority stop, no model call
# --------------------------------------------------------------------------- #

def test_the_stop_word_stops_the_plan_and_the_turn_with_no_model_call(plan_env, monkeypatch):
    from engine.tools.desktop import stop

    env = plan_env
    chip(env, "background")
    slow_acts(env, monkeypatch, 0.05)
    voice = Voice(env)
    marks: dict = {}

    async def fermati():
        await until(lambda: env.app.inputs >= 1)
        marks["task"] = asyncio.ensure_future(voice.play("stop", ptt=True))
        await until(lambda: voice.first("speech_start") is not None)

    lines = ["```desk", 'type "a" into "Search"', 'type "ab" into "Search"', 'click "Send"', "done", "```"]
    env.model = turns.offline(env.services, [streamed(lines, hooks={2: fermati}), [turns.text("Fatto.")]])

    async def scenario():
        await turns.drain(env.runner.stream_turn(turns.request(env.chat, message="Scrivi e invia")))
        await marks["task"]
    asyncio.run(scenario())
    final = voice.finals()[-1]
    assert final["decision"] == "stop" and final["turn_stopped"] is True
    assert stop.last_stop().source == "voice" and final["stop"]["real_stop_ms"] is not None
    assert len(env.model.requests) == 1                                  # no model call after (nor for) the word
    assert env.app.inputs == 1 and env.app.sent == 0
    assert desk.chat_state(env.chat)["session"] is None                  # stopped: the owner resumes with the chip


def test_the_stop_word_with_nothing_running_calls_no_model_and_sends_nothing(desk_env):
    chip(desk_env, "direct")
    final = Voice(desk_env).heard("stop")
    assert final["decision"] == "stop" and final["text"] == "" and final["turn_stopped"] is False
    assert desk_env.calls.count() == 0 and desk_env.counter.calls == []


# --------------------------------------------------------------------------- #
# Switch off: nothing of it
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("switches", [dict(enabled=True, voice=False), dict(enabled=False, voice=True)])
def test_switch_off_nothing_of_the_voice_is_imported_and_the_turn_is_the_golden_one(services, tmp_path, monkeypatch,
                                                                                   switches):
    for name in VOICE_MODULES:
        monkeypatch.delitem(sys.modules, name, raising=False)
    monkeypatch.chdir(tmp_path)
    for key, value in switches.items():
        monkeypatch.setattr(services.settings.desktop_agent, key, value)
    golden = json.loads(turns.GOLDEN.read_text(encoding="utf-8"))["normal"]
    assert json.loads(json.dumps(turns.scenario_normal(services))) == golden
    assert not [name for name in VOICE_MODULES if name in sys.modules]
