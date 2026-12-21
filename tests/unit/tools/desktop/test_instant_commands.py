"""
DESK-09's instant desktop commands through the REAL chat turn (ChatRunner, a scripted model that counts every call)
and the in-memory fixture app of DESK-01 (demo.py) behind the real desktop session, gate, modes and cards. No
display, no reader program, no model: every input program is a counter.

  - "scorri in basso" in a chat with the chip on: ZERO model calls, one wheel input in Direct, the reply saved
  - every mode: Guida and Simulazione send nothing, In background only what AT-SPI can do, Diretta acts
  - dictation types only its text; a negation does nothing (the model's turn); a repeat halves the last scroll
  - a risky combination waits for the trusted card; a private program is refused; Stop and Escape twice stop it
  - only the owner's own turn: a network user, another host, an automation, a channel go to the model as before
  - chip off or switch off: the turn exactly as before (the golden turn digests), nothing of it imported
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

SEND = (48, 65)
PANEL = (200, 150)


class FocusedReader(demo.FixtureReader):
    """The fixture app with its search field holding the keyboard focus (where a dictation goes)."""

    def call(self, request: dict) -> dict:
        if request.get("op") == "focus":
            node = next(node for node in self.app.nodes if node["name"] == "Search")
            record = self.app.record(node)
            return {"title": demo.TITLE, "nodes": [{**record, "states": [*record["states"], "focused"]}]}
        return super().call(request)


class Calls:
    """Every model call of the turn (streamed or not)."""

    def __init__(self, services, scripted):
        self.streamed, self.other = scripted.requests, []
        inner = services.ollama.chat

        async def chat(*args, **kwargs):
            self.other.append(args)
            return await inner(*args, **kwargs)
        services.ollama.chat = chat

    def count(self) -> int:
        return len(self.streamed) + len(self.other)


@pytest.fixture
def desk_env(monkeypatch, services, tmp_path):
    from engine.tools.desktop import backends, chat_desktop, confirm, control, instant, instant_steps, modes, targets

    for name in ("DISPLAY", "WAYLAND_DISPLAY", "AT_SPI_BUS_ADDRESS"):
        monkeypatch.delenv(name, raising=False)
    app = demo.FixtureApp()
    reader = FocusedReader(app)
    resolver = demo._resolver(reader)
    monkeypatch.setattr(targets, "shared", lambda: resolver)
    counter, launched = Counter(), []

    async def launch(argv):
        launched.append(argv)
        return 0, "started"
    # test_chat_desktop.py pops chat_desktop from sys.modules: the copy patched here must be the one instant_steps uses
    monkeypatch.setattr(instant_steps, "chat_desktop", chat_desktop)
    monkeypatch.setattr(chat_desktop, "executor_run", counter.run)
    monkeypatch.setattr(chat_desktop, "executor_launch", launch)
    monkeypatch.setattr(chat_desktop, "ENV", {"DISPLAY": ":carlegid-instant-test"})
    monkeypatch.setattr(control, "run_xdotool", counter.run)
    for name in ("click", "type_text", "press_keys"):
        monkeypatch.setattr(backends, name, counter.backend(name))
    monkeypatch.setattr(modes, "takeover_detectable", lambda env=None, xinput2=None: (True, ""))
    where = {"point": PANEL}
    monkeypatch.setattr(instant_steps, "POINTER", lambda: where["point"])
    monkeypatch.setattr(instant, "FOCUS", lambda: "firefox Example - Mozilla Firefox")
    section = services.settings.desktop_agent
    for key, value in dict(enabled=True, watchdog_s=0, double_escape=False, direct_control=True, ask_per_app=False,
                           claim_wait_s=0, confirm_seconds=5).items():
        monkeypatch.setattr(section, key, value)
    permissions = Permissions()
    monkeypatch.setattr(services.permissions, "confirm_destructive", permissions.confirm_destructive)
    scripted = turns.offline(services, [])
    calls = Calls(services, scripted)
    applications = tmp_path / "xdg" / "applications"
    applications.mkdir(parents=True)
    (applications / "calc.desktop").write_text("[Desktop Entry]\nType=Application\nName=Calculator\n"
                                               "Name[it]=Calcolatrice\nExec=calc\n", encoding="utf-8")
    (applications / "keepassxc.desktop").write_text("[Desktop Entry]\nType=Application\nName=KeePassXC\n"
                                                    "Exec=keepassxc\n", encoding="utf-8")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("XDG_DATA_DIRS", str(tmp_path / "none"))
    from engine.agents.chat.runner import ChatRunner

    env = SimpleNamespace(app=app, counter=counter, launched=launched, permissions=permissions, calls=calls,
                          services=services, runner=ChatRunner(services), where=where, section=section,
                          chat=services.conversations.create_conversation(model=turns.MODEL)["id"])
    yield env
    desk.stop_all("test end")
    desk._LEASES.clear()
    chat_mode.forget_all()
    instant._LAST.clear()
    confirm.BROKER.cards.clear()


def chip(env, mode: str = "direct", on: bool = True):
    desk.set_chat(env.chat, on)
    if on:
        chat_mode.set_mode(env.chat, mode, env.section)


def say(env, message: str, **extra) -> list[dict]:
    return asyncio.run(turns.drain(env.runner.stream_turn(turns.request(env.chat, message=message, **extra))))


def reply(env) -> str:
    saved = env.services.conversations.list_messages(env.chat)
    return saved[-1]["content"] if saved and saved[-1]["role"] == "assistant" else ""


def journal(env) -> list[str]:
    from engine.tools.desktop.session_journal import read

    folder = desk.agent_folder(env.services.settings) / "journal"
    return [record.get("status") for path in sorted(folder.glob("*.jsonl")) for record in read(path)]


# --------------------------------------------------------------------------- #
# Acceptance: no model call
# --------------------------------------------------------------------------- #

def test_scorri_in_basso_makes_no_model_call_and_scrolls_once(desk_env):
    from engine.tools.desktop import instant

    chip(desk_env, "direct")
    events = say(desk_env, "scorri in basso")
    assert desk_env.calls.count() == 0                                   # the blocking acceptance: no model call
    assert desk_env.counter.calls == [("mousemove", "200", "150", "click", "--repeat", "5", "5")]
    assert reply(desk_env).startswith("Fatto: scorri in basso (5 scatti).")
    assert [event["type"] for event in events if event["type"] in ("message_start", "token", "message_end")] == \
        ["message_end"]
    assert "intent" in journal(desk_env) and "instant_command" in journal(desk_env)
    timing = instant.TIMINGS[-1]
    assert timing["status"] == "done" and timing["mode"] == "direct" and timing["parse_ms"] < 5
    assert 0 < timing["to_action_ms"] < timing["total_ms"]


def test_the_reply_follows_the_owners_language(desk_env):
    chip(desk_env, "direct")
    say(desk_env, "scroll down a bit")
    assert reply(desk_env).startswith("Done: scroll down (2 steps).")
    assert desk_env.calls.count() == 0


# --------------------------------------------------------------------------- #
# Every mode
# --------------------------------------------------------------------------- #

def test_guide_says_what_it_would_do_and_sends_nothing(desk_env):
    chip(desk_env, "guide")
    say(desk_env, "scorri in basso")
    say(desk_env, "premi alt f4")
    assert desk_env.counter.calls == [] and desk_env.app.inputs == 0 and desk_env.calls.count() == 0
    assert "guided" in journal(desk_env)
    saved = [m["content"] for m in desk_env.services.conversations.list_messages(desk_env.chat) if m["role"] == "assistant"]
    assert saved[0].startswith("Modalità Guida, non è stato inviato nulla: scorri in basso")
    assert "conferma esplicita" in saved[1]                             # alt+F4 would need the owner's card
    assert desk_env.permissions.asked == []


def test_simulation_shows_the_plan_and_the_verdict_and_sends_nothing(desk_env):
    chip(desk_env, "simulation")
    say(desk_env, "nuova scheda")
    first = reply(desk_env)
    say(desk_env, "chiudi la scheda")
    assert desk_env.counter.calls == [] and desk_env.app.inputs == 0 and desk_env.calls.count() == 0
    assert first.startswith("Simulazione, non è stato inviato nulla: apri una nuova scheda")
    assert "conferma esplicita" in reply(desk_env)                      # ctrl+w closes: confirm
    assert journal(desk_env).count("simulated") == 2


def test_background_does_only_what_accessibility_can_do(desk_env):
    chip(desk_env, "background")
    say(desk_env, "scorri in basso")
    assert reply(desk_env).startswith("Non è possibile in background")
    say(desk_env, "nuova scheda")
    assert reply(desk_env).startswith("Non è possibile in background")
    say(desk_env, "scrivi la frase fattura di marzo")
    assert desk_env.app.search == "fattura di marzo"                    # through the field's own text interface
    desk_env.where["point"] = SEND
    say(desk_env, "clicca qui")                                        # Send commits: the trusted card first
    assert desk_env.app.sent == 1 and len(desk_env.permissions.asked) == 1
    assert desk_env.counter.calls == []                                 # never the pointer nor the keyboard
    assert desk_env.calls.count() == 0


def test_direct_acts_and_dictation_types_only_its_text(desk_env):
    chip(desk_env, "direct")
    say(desk_env, "scrivi la frase scorri in basso")
    typed = [call for call in desk_env.counter.calls if call[0] == "type"]
    assert [call[-1] for call in typed] == ["scorri in basso"]           # typed, never scrolled
    assert not any("click" in call for call in desk_env.counter.calls)
    say(desk_env, "zoom avanti")
    assert ("key", "--", "ctrl+plus") in desk_env.counter.calls
    say(desk_env, "clicca")
    assert ("mousemove", "200", "150", "click", "--repeat", "1", "1") in desk_env.counter.calls
    say(desk_env, "apri la calcolatrice")
    assert desk_env.launched == [["gtk-launch", "calc"]]
    assert desk_env.calls.count() == 0


def test_a_repeat_halves_the_last_scroll(desk_env):
    chip(desk_env, "direct")
    say(desk_env, "scorri in basso")
    say(desk_env, "ancora un po'")
    say(desk_env, "ancora")
    repeats = [call[5] for call in desk_env.counter.calls if call[:1] == ("mousemove",)]
    assert repeats == ["5", "3", "3"] and desk_env.calls.count() == 0


# --------------------------------------------------------------------------- #
# Safety
# --------------------------------------------------------------------------- #

def test_a_negation_does_nothing_and_goes_to_the_model(desk_env):
    chip(desk_env, "direct")
    say(desk_env, "non scorrere in basso")
    assert desk_env.counter.calls == [] and desk_env.calls.count() == 1  # the model's turn, as before


def test_a_risky_combination_waits_for_the_trusted_card(desk_env):
    chip(desk_env, "direct")
    desk_env.permissions.answer = "denied"
    say(desk_env, "premi alt f4")
    assert desk_env.counter.calls == [] and len(desk_env.permissions.asked) == 1
    assert reply(desk_env).startswith("Non inviato: premi alt+F4 non è stato confermato.")
    desk_env.permissions.answer = "confirmed"
    say(desk_env, "premi alt f4")
    assert desk_env.counter.calls == [("key", "--", "alt+F4")] and len(desk_env.permissions.asked) == 2
    say(desk_env, "premi ctrl+alt+canc")                                # never sent, not even asked
    assert len(desk_env.counter.calls) == 1 and len(desk_env.permissions.asked) == 2
    assert "bloccherebbe" in reply(desk_env)


def test_a_private_program_is_never_opened_nor_used(desk_env):
    chip(desk_env, "direct")
    say(desk_env, "apri keepassxc")
    assert desk_env.launched == [] and "programma privato" in reply(desk_env)


@pytest.mark.parametrize("source", ["button", "double_escape"])
def test_stop_and_escape_twice_stop_a_running_command(desk_env, monkeypatch, source):
    from engine.tools.desktop import chat_desktop

    chip(desk_env, "direct")
    started = {}

    async def hanging(*args, timeout_s: float = 0.0):
        started["yes"] = True
        await asyncio.Event().wait()
    monkeypatch.setattr(chat_desktop, "executor_run", hanging)

    async def run():
        task = asyncio.ensure_future(turns.drain(desk_env.runner.stream_turn(turns.request(desk_env.chat,
                                                                                            message="scorri in basso"))))
        for _ in range(1000):                                         # 5 s at most, never a hang
            if started or task.done():
                break
            await asyncio.sleep(0.005)
        assert started, f"the scroll never reached the input: {task.done() and reply(desk_env)}"
        if source == "button":
            desk.stop_chat(desk_env.chat)
        else:
            desk._SESSIONS[desk_env.chat].stop("double_escape")
        return await asyncio.wait_for(task, 5)
    asyncio.run(run())
    assert reply(desk_env).startswith("Fermato: non è stato inviato altro.")
    assert desk_env.chat not in desk._SESSIONS and desk_env.calls.count() == 0


@pytest.mark.parametrize("who", [dict(restricted=True, computer_access=False), dict(remote=True),
                                 dict(autonomous=True), dict(channel="telegram"), dict(client="vscode")])
def test_only_the_owners_own_turn_is_instant(desk_env, who):
    chip(desk_env, "direct")
    say(desk_env, "scorri in basso", **who)
    assert desk_env.counter.calls == [] and desk_env.app.inputs == 0
    assert desk_env.calls.count() == 1                                  # the model's turn, as before


def test_a_turn_in_plan_mode_or_with_attachments_is_never_instant(desk_env):
    chip(desk_env, "direct")
    say(desk_env, "scorri in basso", plan_mode=True)
    assert desk_env.counter.calls == [] and desk_env.calls.count() == 1


def test_instant_commands_switched_off_alone_leave_every_message_to_the_model(desk_env, monkeypatch):
    chip(desk_env, "direct")
    monkeypatch.setattr(desk_env.section, "instant_commands", False)
    say(desk_env, "scorri in basso")
    assert desk_env.counter.calls == [] and desk_env.calls.count() == 1


# --------------------------------------------------------------------------- #
# Chip off, switch off: exactly as before
# --------------------------------------------------------------------------- #

def _normal(services, monkeypatch, enabled: bool) -> dict:
    monkeypatch.setattr(services.settings.desktop_agent, "enabled", enabled)
    return json.loads(json.dumps(turns.scenario_normal(services)))


def test_switch_off_the_turn_is_the_golden_one_and_nothing_is_imported(services, tmp_path, monkeypatch):
    for name in ("engine.tools.desktop.instant", "engine.tools.desktop.instant_grammar"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    monkeypatch.chdir(tmp_path)
    golden = json.loads(turns.GOLDEN.read_text(encoding="utf-8"))["normal"]
    assert _normal(services, monkeypatch, enabled=False) == golden
    assert "engine.tools.desktop.instant" not in sys.modules
    assert "engine.tools.desktop.instant_grammar" not in sys.modules


def test_chip_off_the_turn_is_the_golden_one(services, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    golden = json.loads(turns.GOLDEN.read_text(encoding="utf-8"))["normal"]
    assert _normal(services, monkeypatch, enabled=True) == golden


def test_chip_off_a_command_goes_to_the_model_exactly_as_with_the_switch_off(desk_env, monkeypatch):
    def sent(enabled: bool) -> list:
        monkeypatch.setattr(desk_env.section, "enabled", enabled)
        desk_env.chat = desk_env.services.conversations.create_conversation(model=turns.MODEL)["id"]   # a new chat,
        before = len(desk_env.calls.streamed)                                                      # chip off
        say(desk_env, "scorri in basso", effort="fast")
        return [turns.digest(json.dumps(request, ensure_ascii=False, sort_keys=True))
                for request in desk_env.calls.streamed[before:]]
    off, chip_off = sent(False), sent(True)
    assert len(off) == len(chip_off) == 1 and off == chip_off
    assert desk_env.counter.calls == []
