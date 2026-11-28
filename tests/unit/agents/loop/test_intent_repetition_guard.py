"""
Repetition guard across the steps of a turn (agent.repetition_guard, engine/agents/loop/narration_repeats.py):
  - similarity of narrations on short anonymised excerpts of a real chat (an apology repeated at every step) and of a
    research turn that was progressing (similar openings, different content: not a repeat);
  - the same read-type call with the same result counts, an edit / command in between makes it new again;
  - ChatRunner, multi-turn: a scripted model that repeats itself gets one step note (appended after the last message:
    every request extends the previous one), then the turn ends with a clear message and the best narration; the next
    turn starts clean;
  - without repetitions, the requests are byte-identical with the guard on and off.
"""

from __future__ import annotations

import asyncio

from engine.agents.loop import narration_repeats as nr
from engine.agents.loop.narration_repeats import NOTE, REPETITION_NOTE, STOP, NarrationRepeats, similar

APOLOGY_1 = ("Mi scuso profondamente - ho allucinato sul clustering Thunderbolt invece di analizzare il codice reale "
             "del progetto! L'utente ha ragione: bastano 3 cavi. Devo leggere i file specifici indicati.")
APOLOGY_2 = ("Mi scuso profondamente - ho allucinato sul clustering Thunderbolt invece di analizzare il codice del "
             "progetto! Ora devo capire cosa l'utente vuole fare con questo sistema. Devo leggere i test menzionati:")
APOLOGY_3 = ("Mi scuso profondamente - ho allucinato sul clustering Thunderbolt invece di analizzare il codice del "
             "progetto! Ora devo capire cosa l'utente vuole fare con questo sistema. Devo leggere i test menzionati "
             "per capire il contesto reale:")
RESEARCH_1 = "Ho trovato informazioni cruciali! Ora cerco dettagli specifici su Thunderbolt Switch e cavi necessari:"
RESEARCH_2 = "Ho trovato informazioni cruciali! Ora cerco dettagli specifici su cluster networking e alimentazione:"


def test_similarity_on_real_narrations():
    assert similar(APOLOGY_1, APOLOGY_2) and similar(APOLOGY_2, APOLOGY_3)
    assert not similar(RESEARCH_1, RESEARCH_2)                 # a progressing research turn is not a repeat
    assert not similar("Ok.", "Ok.")                           # too short to count
    assert similar("Now I read the tests to understand the context.", "now i read the tests, to understand the context!")


def test_note_then_stop_on_narration():
    guard = NarrationRepeats()
    guard.observe_text(APOLOGY_1)
    assert guard.after_step() is None
    guard.observe_text(RESEARCH_1)
    assert guard.after_step() is None
    guard.observe_text(APOLOGY_2)
    assert guard.after_step() == NOTE
    guard.observe_text(APOLOGY_3)
    assert guard.after_step() == STOP
    assert guard.best_answer() == APOLOGY_3 and APOLOGY_3 in guard.stop_text()


def test_calls_with_nothing_new():
    guard = NarrationRepeats()
    guard.observe_call("read_file:a", "same", True, changes_state=False, noted=False)
    guard.observe_call("read_file:a", "same", True, changes_state=False, noted=True)
    assert guard.after_step() is None and guard.warned           # REPEATED_CALL_NOTE was the warning
    guard.observe_call("edit_file:a", "ok", True, changes_state=True, noted=False)
    guard.observe_call("read_file:a", "same", True, changes_state=False, noted=False)
    assert guard.after_step() is None                            # after an edit the same read is new again
    guard.observe_call("read_file:a", "other", True, changes_state=False, noted=False)
    assert guard.after_step() is None                            # a different result is something new
    guard.observe_call("read_file:a", "other", True, changes_state=False, noted=False)
    assert guard.after_step() == STOP


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def setup(services, tmp_path, guard=True):
    from tests.unit.agents.chat.test_workflow_examples import make_project, runner_with_small_model

    project = make_project(tmp_path)
    # 9216: the headroom of a long chat folder path (its home's media folder in a test's data folder): no compaction
    runner, fake, _ = runner_with_small_model(services, project, enabled=False, context_length=9216)
    services.settings.agent.repetition_guard = guard
    return project, runner, fake


def chat(services, project):
    from tests.unit.agents.chat.test_workflow_examples import MODEL

    conversation = services.conversations.create_conversation(model=MODEL)
    services.conversations.update_conversation(conversation["id"], code_folder=str(project))
    services.permissions.set_full_access(conversation["id"], True)
    return conversation


def step(text, name, **arguments):
    return {"message": {"content": text, "tool_calls": [{"function": {"name": name, "arguments": arguments}}]},
            "done": True}


def turn(runner, fake, conversation, message, script):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL

    fake.scripts = list(script)
    start = len(fake.calls)
    asyncio.run(drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message=message,
                                                         model=MODEL, language="en", verification="off"))))
    return fake.calls[start:]


REPEATING = [step(APOLOGY_1, "search_code", pattern="average"),
             step(APOLOGY_2, "search_code", pattern="median"),
             step(APOLOGY_3, "search_code", pattern="mean"),
             step("Should never be reached: the turn has ended.", "search_code", pattern="sum")]


def test_chat_repeating_model_gets_a_note_then_the_turn_ends(services, tmp_path):
    services.settings.agent.investigation_suggest = False    # a wall's /investigate line comes after the notice (test_investigation.py)
    from tests.unit.agents.chat.test_workflow_examples import call

    project, runner, fake = setup(services, tmp_path)
    conversation = chat(services, project)
    calls = turn(runner, fake, conversation, "Explain how average() in calc.py works", REPEATING)
    assert len(calls) == 3                                       # stopped after the third repetitive step
    notes = [i for i, messages in enumerate(calls) if any(m.get("content") == REPETITION_NOTE for m in messages)]
    assert notes == [2]                                          # one note, before the third request
    assert calls[2][-1]["content"] == REPETITION_NOTE            # appended after the last message
    for before, after in zip(calls, calls[1:]):                  # each request extends the previous one
        assert after[:len(before)] == before
    final = services.conversations.list_messages(conversation["id"])[-1]
    assert final["role"] == "assistant" and final["content"].startswith("I stopped because I was repeating myself")
    assert APOLOGY_3 in final["content"]
    runs = runner.task_store.runs(conversation["id"])
    assert runs[-1]["status"] == "stuck"
    fake.scripts.clear()

    # Next turn: a clean state, a normal answer
    second = turn(runner, fake, conversation, "Now read calc.py",
                  [call("read_file", path="calc.py"), {"message": {"content": "calc.py has average()."}, "done": True}])
    assert len(second) == 2 and not any(m.get("content") == REPETITION_NOTE for m in second[-1][-2:])
    assert services.conversations.list_messages(conversation["id"])[-1]["content"] == "calc.py has average()."


def test_chat_same_call_same_result_twice_after_the_warning(services, tmp_path):
    services.settings.agent.investigation_suggest = False    # a wall's /investigate line comes after the notice (test_investigation.py)
    project, runner, fake = setup(services, tmp_path)
    conversation = chat(services, project)
    script = [step("Reading calc.py.", "read_file", path="calc.py"),
              step("Reading calc.py again.", "read_file", path="calc.py"),      # REPEATED_CALL_NOTE: the warning
              step("Checking the tests file.", "read_file", path="tests/test_calc.py"),
              step("And calc.py once more.", "read_file", path="calc.py"),      # same result, nothing new: stop
              step("Should never be reached.", "read_file", path="calc.py")]
    calls = turn(runner, fake, conversation, "Explain calc.py", script)
    assert len(calls) == 4
    assert not any(m.get("content") == REPETITION_NOTE for messages in calls for m in messages)
    assert services.conversations.list_messages(conversation["id"])[-1]["content"].startswith(
        "I stopped because I was repeating myself")


def test_without_repetition_on_and_off_are_byte_identical(services, tmp_path):
    from tests.unit.memory.test_coding_agent_skills import stable
    from tests.unit.agents.chat.test_workflow_examples import call, system_text

    script = [call("search_code", pattern="average"), step(RESEARCH_1, "read_file", path="calc.py"),
              step(RESEARCH_2, "read_file", path="tests/test_calc.py"),
              {"message": {"content": "average() divides the sum by the length."}, "done": True}]
    project, runner, fake = setup(services, tmp_path, guard=True)
    on_chat = chat(services, project)
    on = turn(runner, fake, on_chat, "Explain how average() in calc.py works", script)
    services.settings.agent.repetition_guard = False
    off_chat = chat(services, project)
    off = turn(runner, fake, off_chat, "Explain how average() in calc.py works", script)
    ids = (on_chat["id"], off_chat["id"])
    assert len(on) == 4 and [stable(system_text(m), *ids) for m in on] == [stable(system_text(m), *ids) for m in off]


def test_enabled_reads_the_setting():
    from types import SimpleNamespace
    assert nr.enabled(SimpleNamespace(agent=SimpleNamespace(repetition_guard=True)))
    assert not nr.enabled(SimpleNamespace(agent=SimpleNamespace(repetition_guard=False)))
