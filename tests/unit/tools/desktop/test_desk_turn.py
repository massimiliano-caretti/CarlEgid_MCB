"""
DESK-TURN: a desktop request of several steps through the REAL chat turn (ChatRunner, a scripted model that counts
every call), the fixture app of DESK-01 behind the real desktop session, gate, modes and cards, and DESK-11's
streaming planner with a recording driver. No display, no model, no live app.

The live failure (2026-12-22, qwen3.5:4b, Guide mode): "Apri Brawler. Apri Firefox. Clicca sul Bottone Web. Apri
Progetti." got the full tool set and the complex-task procedure; the model wrote its ```desk block into a file, gave
an empty answer, was asked again and answered with one step of four. Now:
  - the four steps in order: "Brawler" answered "intendevi Brave Web Browser?" (never run), Firefox shown in Guide
    mode at once, the last two handed to ONE model call that writes them as one ```desk block, in order
  - that call offers only the desktop tools: no write_file, git, forge, browser or working memory; a non-desktop tool
    called by name is refused; a ```desk block inside a tool call is refused
  - an empty final answer names the steps not done: no second round
  - every step done at once: zero model calls; a step that does not go through ends the list
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from engine.tools.desktop import app_lookup, desk_turn
from engine.tools.desktop.plan_run import Prepared, Ran
from tests.support.desktop_platform import fake_platform
from tests.unit.agents.chat import test_turn_characterisation as turns
from tests.unit.tools.desktop.test_instant_commands import chip, desk_env, reply, say   # noqa: F401 (fixture)

UTTERANCE = "Apri Brawler. Apri Firefox. Clicca sul Bottone Web. Apri Progetti."
PLAN = "```desk\nclick \"Bottone Web\"\nclick \"Progetti\"\ndone\n```"
NON_DESKTOP = {"write_file", "update_working_memory", "git_commit_plan", "git_commit_changes", "git_push", "forge_pr",
               "browser", "run_python", "delegate_task", "find_tools", "load_instructions", "read_file"}


class RecordingDriver:
    """DESK-11's driver, recording the steps it is handed; every step comes back as Guide mode's "not sent"."""

    def __init__(self, steps: list):
        self.steps = steps

    async def start(self):
        return None

    def stopped(self) -> bool:
        return False

    def journal(self, kind: str, **fields):
        return None

    async def seen(self, text, seconds):
        return 0.0

    async def prepare(self, step):
        self.steps.append(step.words())
        return Prepared(step)

    async def witness(self, prepared):
        return None

    async def run(self, prepared):
        return Ran("guided", detail="point at it")

    async def check(self, run):
        return True, "checked"


def _apps(data_home: Path) -> None:
    applications = data_home / "applications"
    for stem, name in (("firefox_firefox", "Firefox Web Browser"), ("brave-browser", "Brave Web Browser")):
        (applications / f"{stem}.desktop").write_text(f"[Desktop Entry]\nType=Application\nName={name}\n"
                                                      f"Exec={stem}\n", encoding="utf-8")


@pytest.fixture
def desk(desk_env, monkeypatch):
    from engine.tools.desktop import plan_turn

    _apps(Path(os.environ["XDG_DATA_HOME"]))
    monkeypatch.setattr(desk_env.section, "streaming_planner", True)
    desk_env.planned = []
    monkeypatch.setattr(plan_turn, "DRIVER", lambda context: RecordingDriver(desk_env.planned))
    with fake_platform("linux-x11"):
        yield desk_env


def _script(env, *replies, tools=("read_file", "write_file", "update_working_memory", "take_screenshot")):
    """The model's replies (a text, or a list of chunks); the selector offers these tools, as a full set would."""
    services = env.services
    scripted = turns.ScriptedModel([[turns.text(item)] if isinstance(item, str) else item for item in replies])
    services.ollama.chat_stream = scripted.chat_stream
    env.calls.streamed = scripted.requests

    async def select(*args, **kwargs):
        return [tool for tool in (services.tools.get(name) for name in tools) if tool is not None]
    services.tool_selector.select = select
    return scripted


# --------------------------------------------------------------------------- #
# The live utterance, replayed
# --------------------------------------------------------------------------- #

def test_the_live_utterance_gives_four_ordered_steps_and_one_planning_call(desk):
    chip(desk, "guide")
    scripted = _script(desk, PLAN, "Ti ho indicato dove cliccare.")
    say(desk, UTTERANCE)
    first = scripted.requests[0]
    assert set(first["tools"]) <= set(desk_turn.DESK_TOOLS) and not set(first["tools"]) & NON_DESKTOP
    note = "\n".join(str(message.get("content")) for message in first["messages"])
    assert "Your steps, exactly these and in this order:\n3. Clicca sul Bottone Web\n4. Apri Progetti" in note
    assert "1. \"Apri Brawler\": NOT done" in note and "2. \"Apri Firefox\": shown to the owner in Guide mode" in note
    assert "Complex task mode" not in note                  # no working-memory plan, no reviewer
    assert "Specialised instructions for this job" not in note   # no pack (live: git-pr-flow)
    assert desk.planned == ['click "Bottone Web"', 'click "Progetti"']           # the model's steps, in order
    assert len(scripted.requests) == 2               # the one planning call, then the answer after its result
    assert desk.calls.other == []                    # no other model call (no reviewer, no analysis)
    assert desk.launched == [] and desk.counter.calls == [] and desk.app.inputs == 0   # Guide: nothing sent
    answer = reply(desk)
    assert answer.startswith("1. Non fatto: nessuna app installata si chiama “Brawler”. Intendevi Brave Web Browser?\n"
                             "2. Modalità Guida, non è stato inviato nulla: apri l'app Firefox Web Browser.")
    assert answer.endswith("Ti ho indicato dove cliccare.")


def test_a_non_desktop_tool_or_a_desk_block_in_a_file_is_refused(desk, tmp_path):
    chip(desk, "guide")
    target = tmp_path / "desk_plan.txt"
    scripted = _script(desk, [turns.tool_call("write_file", {"path": str(target), "content": PLAN})],
                       [turns.tool_call("keyboard_type", {"text": PLAN})], PLAN, "Fatto.")
    say(desk, "Clicca sul Bottone Web. Apri Progetti.")
    results = [message["content"] for request in scripted.requests for message in request["messages"]
               if message.get("role") == "tool"]
    assert not target.exists()
    assert any("tool 'write_file' not available" in text and "desktop request" in text for text in results)
    assert any("Not run: a ```desk block runs only as the text of your reply" in text for text in results)
    assert desk.planned == ['click "Bottone Web"', 'click "Progetti"']
    assert all(set(request["tools"]) <= set(desk_turn.DESK_TOOLS) for request in scripted.requests)


def test_an_empty_answer_names_the_steps_not_done_without_a_second_round(desk):
    chip(desk, "guide")
    scripted = _script(desk, "")
    say(desk, "Apri Firefox. Clicca sul Bottone Web. Apri Progetti.")
    assert len(scripted.requests) == 1
    assert reply(desk) == ("1. Modalità Guida, non è stato inviato nulla: apri l'app Firefox Web Browser. Fallo tu, "
                           "oppure scegli un'altra modalità accanto a Desktop.\n\n"
                           "Questi passi non sono stati fatti: 2. Clicca sul Bottone Web; 3. Apri Progetti.")


# --------------------------------------------------------------------------- #
# Every step at once: no model
# --------------------------------------------------------------------------- #

def test_every_step_instant_makes_no_model_call(desk):
    chip(desk, "direct")
    say(desk, "Apri Firefox. Scorri in basso.")
    assert desk.calls.count() == 0
    assert desk.launched == [["gtk-launch", "firefox_firefox"]]
    assert ("mousemove", "200", "150", "click", "--repeat", "5", "5") in desk.counter.calls
    assert reply(desk).startswith("1. Fatto: apri l'app Firefox Web Browser.\n2. Fatto: scorri in basso (5 scatti).")


def test_an_unknown_app_alone_is_asked_about_never_guessed(desk):
    chip(desk, "direct")
    say(desk, "Apri Brawler")
    assert desk.calls.count() == 0 and desk.launched == []
    assert reply(desk) == "1. Non fatto: nessuna app installata si chiama “Brawler”. Intendevi Brave Web Browser?"


def test_a_step_that_does_not_go_through_ends_the_list(desk):
    chip(desk, "direct")
    say(desk, "Apri keepassxc. Apri Firefox. Clicca sul Bottone Web.")
    assert desk.calls.count() == 0 and desk.launched == []
    answer = reply(desk)
    assert "programma privato" in answer
    assert answer.endswith("Questi passi non sono stati fatti: 2. Apri Firefox; 3. Clicca sul Bottone Web.")


def test_a_message_that_is_not_a_desktop_request_keeps_every_tool(desk):
    chip(desk, "guide")
    scripted = _script(desk, "Domani sole.")
    say(desk, "Che tempo fa domani a Lucca?")
    assert "read_file" in scripted.requests[0]["tools"] and len(scripted.requests) == 1


# --------------------------------------------------------------------------- #
# The words
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("text,expected", [
    (UTTERANCE, ["Apri Brawler", "Apri Firefox", "Clicca sul Bottone Web", "Apri Progetti"]),
    ("apri firefox e poi clicca su Nuova scheda", ["apri firefox", "clicca su Nuova scheda"]),
    ("open Firefox, then press enter", ["open Firefox", "press enter"]),
    ("scrivi: ciao. come stai", ["scrivi: ciao. come stai"]),            # a dictation keeps the rest
    ('Clicca su "OK. Avanti". premi invio', ['Clicca su "OK. Avanti"', "premi invio"]),
    ("vai su example.com. scorri in basso", ["vai su example.com", "scorri in basso"]),
])
def test_steps_keep_the_owners_order(text, expected):
    assert desk_turn.steps(text) == expected


@pytest.mark.parametrize("text", ["Che tempo fa domani?", "non aprire firefox", "esegui i test", "avvia l'analisi",
                                  "apri il report di ieri e dimmi cosa pensi delle vendite di marzo"])
def test_not_a_desktop_step(text):
    assert not desk_turn.desk_step(text)


def test_app_lookup_names_one_app_or_suggests_one(tmp_path):
    folder = tmp_path / "applications"
    folder.mkdir()
    for stem, name in (("firefox", "Firefox Web Browser"), ("brave", "Brave Web Browser"), ("calc", "Calculator")):
        (folder / f"{stem}.desktop").write_text(f"[Desktop Entry]\nType=Application\nName={name}\n", encoding="utf-8")
    assert app_lookup.named("firefox", folders=[folder]) == "Firefox Web Browser"
    assert app_lookup.named("browser", folders=[folder]) == ""                     # two apps: never a pick
    assert app_lookup.suggestion("Brawler", folders=[folder]) == "Brave Web Browser"
    assert app_lookup.suggestion("Progetti", folders=[folder]) == ""
