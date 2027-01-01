"""
DESK-11's streaming planner through the REAL chat turn (ChatRunner, a scripted model that streams its reply line by
line with pauses) and the REAL desktop path (plan_desktop.DesktopDriver: the chat's desktop session, the gate, the
modes, the cards, the journal, the stop switch) on an in-memory mail fixture (demo.py's app, its status label showing
"Sent: N"). No display, no reader program, no model: every input program is a counter.

  - the overlap through the real turn: the first step runs before the model has written its reply's last line
  - an uncertain simulated send (the helper fails): checked against the program's witness before anything else,
    never sent again (not even when the model re-plans it); the owner is asked
  - "done" only when the independent checker agrees: a done without evidence is refused, an expect read on screen
    that changed during the plan is evidence
  - every mode: Guida and Simulazione send nothing, In background only AT-SPI, Diretta acts
  - Stop (the chat's button) and Escape twice while the model writes: zero inputs after, the stream ends
  - only the owner's own turn: a network user, an automation, a channel write text, nothing runs
  - the switch off, or desktop_agent.enabled off: nothing of it imported, the turn byte-identical (golden digests)
"""

from __future__ import annotations

import asyncio
import json
import sys
from types import SimpleNamespace

import pytest

from engine.tools.desktop import chat_mode, demo
from engine.tools.desktop import session as desk
from tests.unit.agents.chat import test_turn_characterisation as turns
from tests.unit.tools.desktop.test_chat_desktop import Counter, Permissions

PLAN_MODULES = ("engine.tools.desktop.plan_turn", "engine.tools.desktop.plan_run", "engine.tools.desktop.plan_steps",
                "engine.tools.desktop.plan_desktop")


class MailApp(demo.FixtureApp):
    """demo.py's app; its status label reads "Sent: N" once something was sent."""

    def record(self, node: dict) -> dict:
        record = super().record(node)
        if node["name"] == "Ready" and self.sent:
            record["name"] = f"Sent: {self.sent}"
        return record


class MailReader(demo.FixtureReader):
    """send: "ok" | "error_not_sent" (the helper fails, nothing went) | "error_but_sent" (fails, but it went)."""

    def __init__(self, app: MailApp, send: str = "ok"):
        super().__init__(app)
        self.send = send
        self.at: list[float] = []

    def call(self, request: dict) -> dict:
        if request.get("op") == "act":
            import time

            self.at.append(time.monotonic())
            if request.get("name") == "Send" and self.send != "ok":
                self.app.inputs += 1
                if self.send == "error_but_sent":
                    self.app.sent += 1
                return {"ok": False, "error": "timeout", "detail": "the program did not answer in time"}
        return super().call(request)


@pytest.fixture
def plan_env(monkeypatch, services, tmp_path):
    from engine.tools.desktop import backends, chat_desktop, confirm, control, modes, plan_desktop, targets

    for name in ("DISPLAY", "WAYLAND_DISPLAY", "AT_SPI_BUS_ADDRESS"):
        monkeypatch.delenv(name, raising=False)
    app = MailApp()
    reader = MailReader(app)
    resolver = demo._resolver(reader)
    monkeypatch.setattr(targets, "shared", lambda: resolver)
    counter = Counter()
    monkeypatch.setattr(plan_desktop, "chat_desktop", chat_desktop)    # test_chat_desktop.py reloads chat_desktop
    monkeypatch.setattr(chat_desktop, "executor_run", counter.run)
    monkeypatch.setattr(chat_desktop, "ENV", {"DISPLAY": ":carlegid-plan-test"})
    monkeypatch.setattr(control, "run_xdotool", counter.run)
    for name in ("click", "type_text", "press_keys"):
        monkeypatch.setattr(backends, name, counter.backend(name))
    monkeypatch.setattr(modes, "takeover_detectable", lambda env=None, xinput2=None: (True, ""))
    monkeypatch.setattr(plan_desktop, "POLL_S", 0.005)
    from engine.tools.desktop import plan_run

    monkeypatch.setattr(plan_run, "WITNESS_S", 0.1)
    monkeypatch.setitem(plan_desktop.WITNESSES, demo.APP, lambda: _sent(app))
    section = services.settings.desktop_agent
    for key, value in dict(enabled=True, streaming_planner=True, watchdog_s=0, double_escape=False,
                           direct_control=True, ask_per_app=False, claim_wait_s=0, confirm_seconds=5).items():
        monkeypatch.setattr(section, key, value)
    permissions = Permissions()
    monkeypatch.setattr(services.permissions, "confirm_destructive", permissions.confirm_destructive)
    from engine.agents.chat.runner import ChatRunner

    env = SimpleNamespace(app=app, reader=reader, counter=counter, permissions=permissions, services=services,
                          runner=ChatRunner(services), section=section, model=None,
                          chat=services.conversations.create_conversation(model=turns.MODEL)["id"])
    yield env
    desk.stop_all("test end")
    desk._LEASES.clear()
    chat_mode.forget_all()
    confirm.BROKER.cards.clear()


async def _sent(app) -> str:
    return str(app.sent)


def chip(env, mode: str = "background", on: bool = True):
    desk.set_chat(env.chat, on)
    if on:
        chat_mode.set_mode(env.chat, mode, env.section)


def streamed(lines: list[str], gap: float = 0.0, marks: list | None = None, hooks: dict | None = None) -> list:
    """A reply written line by line, `gap` seconds apart; marks gets the time each line left the model."""
    import time

    script = []
    for number, line in enumerate(lines):
        if gap:
            async def pause():
                await asyncio.sleep(gap)
            script.append(pause)
        if hooks and number in hooks:
            script.append(hooks[number])
        if marks is not None:
            async def mark():
                marks.append(time.monotonic())
            script.append(mark)
        script.append({"message": {"content": line + "\n"}, "done": False})
    script.append({"message": {"content": ""}, "done": True, "done_reason": "stop"})
    return script


def turn(env, scripts: list, **extra) -> list[dict]:
    env.model = turns.offline(env.services, scripts)
    request = turns.request(env.chat, message="Invia la ricerca 'fattura' dall'app di prova", **extra)
    return asyncio.run(turns.drain(env.runner.stream_turn(request)))


def notes(env) -> list[str]:
    """The planner's result notes the model received."""
    return [message["content"] for request in env.model.requests for message in request["messages"]
            if message["role"] == "user" and "[Desktop plan" in str(message["content"])]


def journal(env) -> list[dict]:
    from engine.tools.desktop.session_journal import read

    folder = desk.agent_folder(env.services.settings) / "journal"
    return [record for path in sorted(folder.glob("*.jsonl")) for record in read(path)]


PLAN = ["Ecco il piano:", "```desk", 'type "fattura" into "Search"', 'click "Send" -> "Sent: 1"', 'expect "Sent: 1"',
        "done", "```"]


# --------------------------------------------------------------------------- #
# The plan runs as it is written; done only with evidence
# --------------------------------------------------------------------------- #

def test_steps_run_while_the_model_writes_and_done_is_verified(plan_env):
    chip(plan_env, "background")
    marks: list = []
    turn(plan_env, [streamed(PLAN, gap=0.05, marks=marks), [turns.text("Inviata.")]])
    app = plan_env.app
    assert app.search == "fattura" and app.sent == 1 and plan_env.counter.calls == []    # AT-SPI only
    assert plan_env.reader.at[0] < marks[-1]                       # the first input before the reply's last line
    assert len(plan_env.permissions.asked) == 1                    # Send: the trusted card
    assert any("VERIFIED" in note and "Sent: 1" in note for note in notes(plan_env))
    ended = [record for record in journal(plan_env) if record["status"] == "plan_end"]
    assert ended[-1]["end"] == "done" and ended[-1]["overlap_ms"] > 0


def test_done_without_evidence_is_refused(plan_env):
    chip(plan_env, "background")
    turn(plan_env, [streamed(["```desk", 'type "fattura" into "Search"', "done", "```"]), [turns.text("Ok.")]])
    assert plan_env.app.search == "fattura"
    assert any("NOT VERIFIED" in note and "no evidence" in note for note in notes(plan_env))
    assert [r["end"] for r in journal(plan_env) if r["status"] == "plan_end"] == ["unverified"]


def test_an_expectation_already_true_before_the_plan_is_not_evidence(plan_env):
    chip(plan_env, "background")
    turn(plan_env, [streamed(["```desk", 'type "x" into "Search"', 'expect "Delete"', "done", "```"]),
                    [turns.text("Ok.")]])
    assert any("NOT VERIFIED" in note and "already so before the plan" in note for note in notes(plan_env))


# --------------------------------------------------------------------------- #
# An uncertain send is never repeated
# --------------------------------------------------------------------------- #

def test_an_uncertain_send_is_checked_and_never_sent_again(plan_env):
    chip(plan_env, "background")
    plan_env.reader.send = "error_not_sent"
    replan = ["```desk", 'click "Send"', "done", "```"]                     # the model tries again: refused
    turn(plan_env, [streamed(PLAN), streamed(replan), [turns.text("Controlla tu.")]])
    assert plan_env.app.inputs == 2                                         # the text, and ONE Send
    assert len(plan_env.permissions.asked) == 1
    statuses = [record["status"] for record in journal(plan_env)]
    assert statuses.index("send_check") < statuses.index("plan_halt")       # checked before anything else
    assert any("UNCERTAIN OUTCOME" in note and "Never send it again" in note for note in notes(plan_env))
    assert any(note.startswith("[Desktop plan 2") and "NOT RUN" in note for note in notes(plan_env))
    assert len(plan_env.model.requests) == 3                                # the re-plan was written, never run


def test_an_uncertain_send_that_went_is_not_repeated_and_the_task_is_verified(plan_env):
    chip(plan_env, "background")
    plan_env.reader.send = "error_but_sent"
    turn(plan_env, [streamed(PLAN), [turns.text("Inviata.")]])
    assert plan_env.app.sent == 1 and plan_env.app.inputs == 2
    assert any("VERIFIED" in note for note in notes(plan_env))


# --------------------------------------------------------------------------- #
# Every mode
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("mode", ["guide", "simulation"])
def test_guide_and_simulation_send_nothing(plan_env, mode):
    chip(plan_env, mode)
    turn(plan_env, [streamed(PLAN), [turns.text("Ecco come fare.")]])
    assert plan_env.app.inputs == 0 and plan_env.counter.calls == [] and plan_env.permissions.asked == []
    assert any("Nothing was sent" in note for note in notes(plan_env))
    assert {"guided" if mode == "guide" else "simulated"} <= {r["status"] for r in journal(plan_env)}


def test_background_never_escalates_keys_or_the_pointer(plan_env):
    chip(plan_env, "background")
    turn(plan_env, [streamed(["```desk", "key ctrl+s", 'click "Send"', "```"]), [turns.text("Non posso.")]])
    assert plan_env.app.inputs == 0 and plan_env.counter.calls == []
    assert any("not possible in background" in note for note in notes(plan_env))


def test_direct_acts_through_the_session(plan_env):
    chip(plan_env, "direct")
    turn(plan_env, [streamed(["```desk", 'type "fattura" into "Search"', "key ctrl+s", "click 300 150", "```"]),
                    [turns.text("Fatto.")]])
    assert plan_env.app.search == "fattura"
    assert ("key", "--", "ctrl+s") in plan_env.counter.calls
    assert ("mousemove", "300", "150", "click", "--repeat", "1", "1") in plan_env.counter.calls
    assert [r["kind"] for r in journal(plan_env) if r["status"] == "intent"] == ["type", "key", "click"]


def test_a_refused_card_stops_the_plan_without_a_re_plan(plan_env):
    chip(plan_env, "background")
    plan_env.permissions.answer = "denied"
    turn(plan_env, [streamed(PLAN), [turns.text("Non inviato.")]])
    assert plan_env.app.sent == 0 and any("REFUSED" in note for note in notes(plan_env))


# --------------------------------------------------------------------------- #
# Stop while the model writes
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("source", ["button", "double_escape"])
def test_a_stop_while_streaming_sends_nothing_after_it(plan_env, source):
    chip(plan_env, "background")
    written: list = []

    async def stop():                                   # after the first step ran, before the second is written
        for _ in range(400):
            if plan_env.app.inputs:
                break
            await asyncio.sleep(0.005)
        if source == "button":
            desk.stop_chat(plan_env.chat)
        else:
            desk._SESSIONS[plan_env.chat].stop("double_escape")

    async def later():
        written.append("later")
    lines = ["```desk", 'type "fattura" into "Search"', 'click "Send"', 'click "Delete"', "done", "```"]
    turn(plan_env, [streamed(lines, hooks={2: stop, 4: later}), [turns.text("Fermato.")]])
    assert plan_env.app.inputs == 1 and plan_env.app.sent == 0 and plan_env.app.deleted == 0
    assert written == []                                 # the stream ended at the stop: nothing more was read
    assert any("STOPPED" in note for note in notes(plan_env))


# --------------------------------------------------------------------------- #
# Only the owner's own turn
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("who", [dict(restricted=True, computer_access=False), dict(remote=True),
                                 dict(autonomous=True), dict(channel="telegram")])
def test_only_the_owners_own_turn_runs_a_plan(plan_env, who):
    chip(plan_env, "direct")
    turn(plan_env, [streamed(PLAN)], **who)
    assert plan_env.app.inputs == 0 and plan_env.counter.calls == [] and notes(plan_env) == []


def test_chip_off_the_block_stays_text(plan_env):
    chip(plan_env, on=False)
    turn(plan_env, [streamed(PLAN)])
    assert plan_env.app.inputs == 0 and notes(plan_env) == []


# --------------------------------------------------------------------------- #
# Switch off: exactly as before
# --------------------------------------------------------------------------- #

def _normal(services, monkeypatch, **switches) -> dict:
    for key, value in switches.items():
        monkeypatch.setattr(services.settings.desktop_agent, key, value)
    return json.loads(json.dumps(turns.scenario_normal(services)))


@pytest.mark.parametrize("switches", [dict(enabled=False, streaming_planner=True),
                                      dict(enabled=True, streaming_planner=False),
                                      dict(enabled=False, streaming_planner=False)])
def test_switch_off_the_turn_is_the_golden_one_and_nothing_is_imported(services, tmp_path, monkeypatch, switches):
    for name in PLAN_MODULES:
        monkeypatch.delitem(sys.modules, name, raising=False)
    monkeypatch.chdir(tmp_path)
    golden = json.loads(turns.GOLDEN.read_text(encoding="utf-8"))["normal"]
    assert _normal(services, monkeypatch, **switches) == golden
    assert not [name for name in PLAN_MODULES if name in sys.modules]


def test_switch_off_in_a_chip_on_chat_the_requests_are_as_before(plan_env, monkeypatch):
    def sent(planner: bool) -> list:
        monkeypatch.setattr(plan_env.section, "streaming_planner", planner)
        plan_env.chat = plan_env.services.conversations.create_conversation(model=turns.MODEL)["id"]
        chip(plan_env, "direct")
        turn(plan_env, [streamed(PLAN)], effort="fast")
        return [turns.digest(json.dumps(request, ensure_ascii=False, sort_keys=True))
                for request in plan_env.model.requests]
    off = sent(False)
    assert plan_env.app.inputs == 0 and len(off) == 1
    monkeypatch.setattr(plan_env.section, "streaming_planner", True)
    on_requests = sent(True)
    assert on_requests[0] != off[0]                       # on: the turn note carries the step format
