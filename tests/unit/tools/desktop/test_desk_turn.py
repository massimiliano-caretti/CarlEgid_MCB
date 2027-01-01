"""
DESK-TURN: a desktop request of several steps through the REAL chat turn (ChatRunner, a scripted model that counts
every call), the fixture app of DESK-01 behind the real desktop session, gate, modes and cards, and DESK-11's
streaming planner with a recording driver. No display, no model, no live app.

With the full tool set and the complex-task procedure a small model (qwen3.5:4b, Guide mode) writes its ```desk block
into a file, gives an empty answer, is asked again and answers with one step of four. So, for a request of four short
steps:
  - the four steps in order: an unknown program answered with a near name (never run), the editor shown in Guide
    mode at once, the last two handed to ONE model call that writes them as one ```desk block, in order
  - that call offers only the desktop tools: no write_file, git, forge, browser or working memory; a non-desktop tool
    called by name is refused; a ```desk block inside a tool call is refused
  - an empty final answer names the steps not done: no second round
  - every step done at once: zero model calls; a step that does not go through ends the list
The speed (before: 17 s of preparation, thinking on every call, a full round after the plan, an own-name rewrite):
  - a first plan that does all the model's steps and goes through (Guide: nothing sent; Direct: checked done) is
    answered from the steps: ONE model call (was two); a failed step, a short plan or an unverified one asks again
  - no embedding, no tool selector, no memories, no documents, no agent offers; a plain turn keeps them all
  - a small thinking model writes the steps without thinking and thinks again to re-plan; a large one as before
  - the plan's reply is never withdrawn for a rewrite; "di CarlEgid" in a desktop answer is no own-name rewrite
"""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.tools.desktop import app_lookup, desk_turn
from engine.tools.desktop.plan_run import Prepared, Ran
from tests.support.desktop_platform import fake_platform
from tests.unit.agents.chat import test_turn_characterisation as turns
from tests.unit.tools.desktop.test_instant_commands import chip, desk_env, reply, say   # noqa: F401 (fixture)

UTTERANCE = "Apri Documenter. Apri Editor. Clicca sul Pulsante Salva. Apri Registro."
PLAN = "```desk\nclick \"Pulsante Salva\"\nclick \"Registro\"\ndone\n```"
GUIDE = "Modalità Guida, non è stato inviato nulla"
YOURSELF = "Fallo tu, oppure scegli un'altra modalità accanto a Desktop."
NON_DESKTOP = {"write_file", "update_working_memory", "git_commit_plan", "git_commit_changes", "git_push", "forge_pr",
               "browser", "run_python", "delegate_task", "find_tools", "load_instructions", "read_file"}


class RecordingDriver:
    """DESK-11's driver, recording the steps it is handed; every step comes back as Guide mode's "not sent", or as
    outcome(step) says."""

    def __init__(self, steps: list, outcome=None):
        self.steps, self.outcome = steps, outcome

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
        return self.outcome(prepared.step) if self.outcome is not None else Ran("guided", detail="point at it")

    async def check(self, run):
        return True, "checked"


def _apps(data_home: Path) -> None:
    applications = data_home / "applications"
    for stem, name in (("text-editor", "Text Editor"), ("document-viewer", "Document Viewer")):
        (applications / f"{stem}.desktop").write_text(f"[Desktop Entry]\nType=Application\nName={name}\n"
                                                      f"Exec={stem}\n", encoding="utf-8")


@pytest.fixture
def desk(desk_env, monkeypatch):
    from engine.tools.desktop import plan_turn

    _apps(Path(os.environ["XDG_DATA_HOME"]))
    monkeypatch.setattr(desk_env.section, "streaming_planner", True)
    desk_env.planned, desk_env.outcome = [], None
    monkeypatch.setattr(plan_turn, "DRIVER", lambda context: RecordingDriver(desk_env.planned, desk_env.outcome))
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
# A request of four steps
# --------------------------------------------------------------------------- #

def test_a_request_of_four_steps_gives_them_in_order_and_one_planning_call(desk):
    chip(desk, "guide")
    scripted = _script(desk, PLAN, "Ti ho indicato dove cliccare.")
    say(desk, UTTERANCE)
    first = scripted.requests[0]
    assert set(first["tools"]) <= set(desk_turn.DESK_TOOLS) and not set(first["tools"]) & NON_DESKTOP
    note = "\n".join(str(message.get("content")) for message in first["messages"])
    assert "Your steps, exactly these and in this order:\n3. Clicca sul Pulsante Salva\n4. Apri Registro" in note
    assert "1. \"Apri Documenter\": NOT done" in note and "2. \"Apri Editor\": shown to the owner in Guide mode" in note
    assert "Complex task mode" not in note                  # no working-memory plan, no reviewer
    assert "Specialised instructions for this job" not in note   # no pack
    assert desk.planned == ['click "Pulsante Salva"', 'click "Registro"']           # the model's steps, in order
    assert len(scripted.requests) == 1               # the one planning call; the answer is written from the steps
    assert desk.calls.other == []                    # no other model call (no reviewer, no analysis)
    assert desk.launched == [] and desk.counter.calls == [] and desk.app.inputs == 0   # Guide: nothing sent
    answer = reply(desk)
    assert answer == ("1. Non fatto: nessuna app installata si chiama “Documenter”. Intendevi Document Viewer?\n"
                      f"2. {GUIDE}: apri l'app Text Editor. {YOURSELF}\n"
                      f"3. {GUIDE}: clicca sul Pulsante Salva. {YOURSELF}\n"
                      f"4. {GUIDE}: apri Registro. {YOURSELF}")


def test_a_non_desktop_tool_or_a_desk_block_in_a_file_is_refused(desk, tmp_path):
    chip(desk, "guide")
    target = tmp_path / "desk_plan.txt"
    scripted = _script(desk, [turns.tool_call("write_file", {"path": str(target), "content": PLAN})],
                       [turns.tool_call("keyboard_type", {"text": PLAN})], PLAN, "Fatto.")
    say(desk, "Clicca sul Pulsante Salva. Apri Registro.")
    results = [message["content"] for request in scripted.requests for message in request["messages"]
               if message.get("role") == "tool"]
    assert not target.exists()
    assert any("tool 'write_file' not available" in text and "desktop request" in text for text in results)
    assert any("Not run: a ```desk block runs only as the text of your reply" in text for text in results)
    assert desk.planned == ['click "Pulsante Salva"', 'click "Registro"']
    assert all(set(request["tools"]) <= set(desk_turn.DESK_TOOLS) for request in scripted.requests)


def test_an_empty_answer_names_the_steps_not_done_without_a_second_round(desk):
    chip(desk, "guide")
    scripted = _script(desk, "")
    say(desk, "Apri Editor. Clicca sul Pulsante Salva. Apri Registro.")
    assert len(scripted.requests) == 1
    assert reply(desk) == ("1. Modalità Guida, non è stato inviato nulla: apri l'app Text Editor. Fallo tu, "
                           "oppure scegli un'altra modalità accanto a Desktop.\n\n"
                           "Questi passi non sono stati fatti: 2. Clicca sul Pulsante Salva; 3. Apri Registro.")


# --------------------------------------------------------------------------- #
# The speed: model calls, thinking, the preparation
# --------------------------------------------------------------------------- #

def _phases(desk, monkeypatch) -> SimpleNamespace:
    """The preparation's lookups a desktop request does not need, counted."""
    from engine.domains.framework import on_demand
    from engine.memory import turn_recall

    seen = SimpleNamespace(embed=0, offers=0, memories=0, documents=0, selector=0)
    runner = desk.runner

    def counted(name, inner):
        async def wrapper(*args, **kwargs):
            setattr(seen, name, getattr(seen, name) + 1)
            return await inner(*args, **kwargs)
        return wrapper
    monkeypatch.setattr(runner, "_embed_turn_text", counted("embed", runner._embed_turn_text))
    monkeypatch.setattr(runner, "_relevant_document_hits", counted("documents", runner._relevant_document_hits))
    monkeypatch.setattr(on_demand, "for_turn", counted("offers", on_demand.for_turn))
    monkeypatch.setattr(turn_recall, "recall", counted("memories", turn_recall.recall))
    seen.wrap_selector = lambda: monkeypatch.setattr(
        desk.services.tool_selector, "select", counted("selector", desk.services.tool_selector.select))
    return seen


def _thinking(desk, monkeypatch, scripted, size: str = "4.0B") -> list:
    """A thinking model of this size; the think flag of every streamed call."""
    from engine.llm.catalogue.model_registry import ModelInfo
    from tests.unit.agents.chat.test_turn_characterisation import MODEL

    info = ModelInfo(name=MODEL, capabilities=["tools", "thinking"], context_length=16384, parameter_size=size)

    async def get_model(name):
        return info if name == MODEL else None

    async def models(*args, **kwargs):
        return [info]
    monkeypatch.setattr(desk.services.models, "get", get_model)
    monkeypatch.setattr(desk.services.models, "list_models", models)
    flags, inner = [], scripted.chat_stream

    def chat_stream(model, messages, tools=None, think=None, options=None, **kwargs):
        flags.append(think)
        return inner(model, messages, tools=tools, think=think, options=options, **kwargs)
    desk.services.ollama.chat_stream = chat_stream
    return flags


def _fails(label: str):
    return lambda step: Ran("failed", detail=f"no \"{label}\" on the screen") if step.label == label \
        else Ran("guided", detail="point at it")


def test_a_desktop_request_skips_every_lookup_it_does_not_need(desk, monkeypatch):
    chip(desk, "guide")
    seen = _phases(desk, monkeypatch)
    _script(desk, PLAN)
    seen.wrap_selector()
    say(desk, UTTERANCE)
    assert (seen.embed, seen.offers, seen.memories, seen.documents, seen.selector) == (0, 0, 0, 0, 0)


def test_a_plain_turn_keeps_every_lookup(desk, monkeypatch):
    chip(desk, "guide")
    seen = _phases(desk, monkeypatch)
    _script(desk, "Apre alle nove.")
    seen.wrap_selector()
    say(desk, "A che ora apre il museo di Siena?")
    assert (seen.embed, seen.offers, seen.memories, seen.documents, seen.selector) == (1, 1, 1, 1, 1)


def test_a_checked_direct_plan_is_answered_from_its_steps(desk):
    chip(desk, "direct")
    desk.outcome = lambda step: Ran("done", ok=True, inputs=1, verified=True, detail="clicked")
    scripted = _script(desk, PLAN)
    say(desk, "Clicca sul Pulsante Salva. Apri Registro.")
    assert len(scripted.requests) == 1
    assert reply(desk) == "1. Fatto: clicca sul Pulsante Salva.\n2. Fatto: apri Registro."


def test_a_failed_step_asks_the_model_to_re_plan(desk):
    chip(desk, "guide")
    desk.outcome = _fails("Registro")
    scripted = _script(desk, PLAN, "Non trovo Registro sullo schermo.")
    say(desk, "Clicca sul Pulsante Salva. Apri Registro.")
    assert len(scripted.requests) == 2
    assert "STOPPED at a step" in str(scripted.requests[1]["messages"])
    assert reply(desk) == "Non trovo Registro sullo schermo."


def test_a_plan_short_of_the_steps_asks_the_model_again(desk):
    chip(desk, "guide")
    scripted = _script(desk, "```desk\nclick \"Pulsante Salva\"\ndone\n```", "Ti ho indicato il primo passo.")
    say(desk, "Clicca sul Pulsante Salva. Apri Registro.")
    assert len(scripted.requests) == 2 and reply(desk) == "Ti ho indicato il primo passo."


def test_a_small_model_writes_the_steps_without_thinking_and_thinks_to_re_plan(desk, monkeypatch):
    chip(desk, "guide")
    desk.outcome = _fails("Registro")
    scripted = _script(desk, PLAN, "Non trovo Registro sullo schermo.")
    flags = _thinking(desk, monkeypatch, scripted)
    say(desk, "Clicca sul Pulsante Salva. Apri Registro.", think=True)
    assert flags == [False, True]


def test_a_small_model_that_goes_through_makes_one_call_without_thinking(desk, monkeypatch):
    chip(desk, "guide")
    scripted = _script(desk, PLAN)
    flags = _thinking(desk, monkeypatch, scripted)
    say(desk, "Clicca sul Pulsante Salva. Apri Registro.", think=True)
    assert flags == [False]


def test_the_plan_reply_is_never_withdrawn_while_its_result_is_unread():
    from engine.tools.desktop.plan_run import TurnPlan

    plan = TurnPlan()
    loop = SimpleNamespace(desk_turn=desk_turn.DeskTurn([desk_turn.Step("Clicca su OK")]), _desk_plan=plan)
    assert not desk_turn.plan_reply(loop)                # no plan ran in this reply
    plan.new_run()
    assert desk_turn.plan_reply(loop)
    assert not desk_turn.plan_reply(SimpleNamespace(_desk_plan=plan))    # not a desktop request: the checks as before


def test_a_large_model_keeps_its_thinking(desk, monkeypatch):
    chip(desk, "guide")
    scripted = _script(desk, PLAN)
    flags = _thinking(desk, monkeypatch, scripted, size="32.0B")
    say(desk, "Clicca sul Pulsante Salva. Apri Registro.", think=True)
    assert flags == [True]


def test_own_name_in_a_desktop_answer_is_no_rewrite(desk, monkeypatch):
    chip(desk, "guide")
    monkeypatch.setattr(desk.services.settings.agent, "answer_own_name_check", True)
    desk.outcome = _fails("Registro")
    scripted = _script(desk, PLAN, "Non trovo Registro nella finestra di CarlEgid.")
    say(desk, "Clicca sul Pulsante Salva. Apri Registro.")
    assert len(scripted.requests) == 2 and reply(desk) == "Non trovo Registro nella finestra di CarlEgid."


# --------------------------------------------------------------------------- #
# Every step at once: no model
# --------------------------------------------------------------------------- #

def test_every_step_instant_makes_no_model_call(desk):
    chip(desk, "direct")
    say(desk, "Apri Editor. Scorri in basso.")
    assert desk.calls.count() == 0
    assert desk.launched == [["gtk-launch", "text-editor"]]
    assert ("mousemove", "200", "150", "click", "--repeat", "5", "5") in desk.counter.calls
    assert reply(desk).startswith("1. Fatto: apri l'app Text Editor.\n2. Fatto: scorri in basso (5 scatti).")


def test_an_unknown_app_alone_is_asked_about_never_guessed(desk):
    chip(desk, "direct")
    say(desk, "Apri Documenter")
    assert desk.calls.count() == 0 and desk.launched == []
    assert reply(desk) == "1. Non fatto: nessuna app installata si chiama “Documenter”. Intendevi Document Viewer?"


def test_a_step_that_does_not_go_through_ends_the_list(desk):
    chip(desk, "direct")
    say(desk, "Apri keepassxc. Apri Editor. Clicca sul Pulsante Salva.")
    assert desk.calls.count() == 0 and desk.launched == []
    answer = reply(desk)
    assert "programma privato" in answer
    assert answer.endswith("Questi passi non sono stati fatti: 2. Apri Editor; 3. Clicca sul Pulsante Salva.")


def test_a_message_that_is_not_a_desktop_request_keeps_every_tool(desk):
    chip(desk, "guide")
    scripted = _script(desk, "Apre alle nove.")
    say(desk, "A che ora apre il museo di Siena?")
    assert "read_file" in scripted.requests[0]["tools"] and len(scripted.requests) == 1


# --------------------------------------------------------------------------- #
# The words
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("text,expected", [
    (UTTERANCE, ["Apri Documenter", "Apri Editor", "Clicca sul Pulsante Salva", "Apri Registro"]),
    ("apri editor e poi clicca su Nuova scheda", ["apri editor", "clicca su Nuova scheda"]),
    ("open Editor, then press enter", ["open Editor", "press enter"]),
    ("scrivi: grazie. a lunedì", ["scrivi: grazie. a lunedì"]),            # a dictation keeps the rest
    ('Clicca su "OK. Avanti". premi invio', ['Clicca su "OK. Avanti"', "premi invio"]),
    ("vai su example.com. scorri in basso", ["vai su example.com", "scorri in basso"]),
])
def test_steps_keep_the_owners_order(text, expected):
    assert desk_turn.steps(text) == expected


@pytest.mark.parametrize("text", ["Che tempo fa domani?", "non aprire editor", "esegui i test", "avvia l'analisi",
                                  "apri il registro di ieri e dimmi cosa pensi dei prestiti di marzo"])
def test_not_a_desktop_step(text):
    assert not desk_turn.desk_step(text)


def test_app_lookup_names_one_app_or_suggests_one(tmp_path):
    folder = tmp_path / "applications"
    folder.mkdir()
    for stem, name in (("editor", "Text Editor"), ("papers", "Document Viewer"), ("images", "Image Viewer")):
        (folder / f"{stem}.desktop").write_text(f"[Desktop Entry]\nType=Application\nName={name}\n", encoding="utf-8")
    assert app_lookup.named("editor", folders=[folder]) == "Text Editor"
    assert app_lookup.named("viewer", folders=[folder]) == ""                     # two apps: never a pick
    assert app_lookup.suggestion("Documenter", folders=[folder]) == "Document Viewer"
    assert app_lookup.suggestion("Registro", folders=[folder]) == ""


def test_tool_steps_of_a_small_model_think_only_to_judge(desk, monkeypatch):
    chip(desk, "guide")
    monkeypatch.setattr(desk.section, "streaming_planner", False)
    scripted = _script(desk, [turns.tool_call("keyboard_key", {"keys": "ctrl+t"})],
                       [turns.tool_call("take_screenshot", {})], "Fatto.")
    flags = _thinking(desk, monkeypatch, scripted)
    say(desk, "Premi ctrl+t sulla finestra giusta. Clicca su Nuova scheda.", think=True)
    assert flags[:3] == [False, False, True]         # the first step, after a key: none; the screen to read: thinks
