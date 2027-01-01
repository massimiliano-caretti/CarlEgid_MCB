"""A finished run with nothing to show is DONE BUT NOT ACCEPTED (engine/agents/delegation/no_work.py). The reports have
the shape of an empty answer, or of the good reports that must pass."""

from __future__ import annotations

import pytest

from engine.agents.delegation.acceptance import accepted_value, deterministic_problems
from engine.agents.delegation.brief import context_section
from engine.agents.delegation.no_work import needs_tools, no_work_problems
from engine.agents.delegation.outcome import QUESTION, SpecialistOutcome
from engine.agents.delegation.turn import DelegationTurn, FileRef

NO_ACCESS = ("I cannot answer your request because I do not have access to the `printer_status` tool or any device "
         "function that would let me look at the paper tray.")
ASKS_WHICH = ("It seems you want the timetable of some bus lines from the city site. However, I don't see any line "
              "numbers. Could you please tell me:\n1. Which lines you'd like me to check?")
PROMISES = ("My mistake; I will search for a legend of the floor plan that explains 'QRB' or 'TAV'. I'll use "
            "web_search to find it.")
ASKS_TASK = ("I see you have a floor plan with some labels (QRB, TAV, 2_B). Could you clarify which part you'd like "
             "me to start from: 1. The labels 2. The rooms?")
NO_FILES = ("The files with the `.csv` extension (loans.csv and returns.csv) are not present in the workspace "
            "directory. The tables mentioned in the user's request are not accessible from this location. Would you "
            "like me to search?")
ONLY_OFFERS = "Il museo apre alle **9:30**. Vuoi che ti aiuti con qualcosa di preciso per la visita?"
LONG_LABEL = ("Sto preparando l'etichetta per la sala delle mappe. I dati sono pochi perché l'archivio del museo è "
              "chiuso il lunedì, quindi non ho accesso alle schede. "
              + "Ecco l'etichetta per la mappa, chiara e corta. " * 50)
LONG_ANSWER = ("La differenza tra le due è che la prima conserva l'energia e la seconda no. " * 12
               + "Se vuoi, puoi dirmi quale caso ti interessa di più.") * 3


@pytest.mark.parametrize("report", [NO_ACCESS, ASKS_WHICH, PROMISES, ASKS_TASK])
def test_no_tools_and_no_result(report):
    problems = no_work_problems(report, 0, "Paolo ha una pianta del museo con le sigle QRB e TAV")
    assert problems and "no tool call" in problems[0] and "confirmed" in problems[0]


@pytest.mark.parametrize("report", [NO_FILES, ONLY_OFFERS])
def test_tools_used_and_no_result(report):
    assert no_work_problems(report, 4, "analizza i file del progetto")


@pytest.mark.parametrize("task", ["Spiega la differenza tra energia e potenza", "Compare cork and oak floors",
                                  "Che cosa ne pensi di questa idea?"])
def test_reasoning_needs_no_tool(task):
    report = "L'energia è il lavoro, la potenza è il lavoro nel tempo: " + "e così via. " * 40
    assert no_work_problems(report, 0, task) == []


def test_a_long_answer_is_not_judged_by_its_closing_question():
    assert no_work_problems(LONG_ANSWER, 0, "spiegami") == []


def test_a_long_report_with_tools_may_say_what_it_could_not_do():
    assert no_work_problems(LONG_LABEL, 3, "scrivi un'etichetta") == []


@pytest.mark.parametrize("task", ["Cerca informazioni su QRB", "search the web for bicycle papers", "guarda in rete",
                                  "leggi le immagini che ti ho dato"])
def test_no_tools_on_a_task_that_needs_them(task):
    problems = no_work_problems("QRB è il quadro elettrico del piano terra. " * 10, 0, task)
    assert problems and "needs its tools" in problems[0]


def test_not_searching_is_not_a_search():
    assert not needs_tools("non cerca nulla: rispondi a mente")


def test_attachments_need_a_tool_unless_the_brief_already_read_them():
    pictures = [FileRef("pianta.jpeg", "/data/files/pianta.jpeg")]
    assert needs_tools("spiega lo schema", pictures)
    assert not needs_tools("spiega lo schema", pictures, read=True)
    assert not needs_tools("spiega la differenza tra energia e potenza", pictures)


def test_the_outcome_says_done_but_not_accepted():
    outcome = SpecialistOutcome("bioinformatics", NO_ACCESS, tool_calls=0)
    outcome.problems = deterministic_problems(outcome, task="spiega le sigle")
    outcome.accepted = accepted_value(outcome.problems, [])
    assert "status DONE BUT NOT ACCEPTED" in outcome.header() and "Do NOT present this as done" in outcome.header()
    assert "nothing here was found or confirmed" in outcome.header()


@pytest.mark.parametrize("report", [
    "The file could not be read because permission was denied, so there is nothing to summarise.",
    "Unable to read the file. The permission to read it was denied by the user.",
    "Summary: the report describes the quarterly results.",              # made up after the failed read
])
def test_only_failed_calls_on_a_task_that_needs_tools(report):
    """A denied read of a missing file, then one of these reports: never accepted as COMPLETE."""
    task = "Read the file /nonexistent/report.txt and summarise it."
    outcome = SpecialistOutcome("researcher", report, tool_calls=1, failed_calls=1, failed_reads=1)
    problems = deterministic_problems(outcome, task=task)
    assert problems == ["all its 1 tool call(s) failed on a task that needs its tools: nothing here was searched, "
                        "read or confirmed"]
    assert no_work_problems(report, 2, task, failed_reads=1) == []          # one call worked: judged as before
    assert no_work_problems(report, 1, "Explain what a summary is", failed_reads=1) == []   # reasoning: no tool needed


def test_a_failed_test_or_command_run_is_a_result():
    """A failing run_tests / run_shell (ok False) is what the task asked to find out: never "nothing was read"."""
    from types import SimpleNamespace

    from engine.agents.delegation.outcome import from_loop

    loop = SimpleNamespace(tool_log=[("run_tests", False)], stop_reason="finished", steps=2)
    outcome = from_loop("coder", loop, "Two tests fail: test_parse (KeyError on line 40) and test_trim.", [])
    assert (outcome.failed_calls, outcome.failed_reads) == (1, 0)
    assert deterministic_problems(outcome, task="Run the test suite of the project and tell me which tests fail.") == []
    denied = SimpleNamespace(tool_log=[("read_file", False)], stop_reason="finished", steps=2)
    assert from_loop("researcher", denied, "Summary: quarterly results.", []).failed_reads == 1


def test_a_real_question_to_the_user_is_not_judged():
    outcome = SpecialistOutcome("legal", "Could you please tell me the date?", status=QUESTION)
    assert deterministic_problems(outcome, task="calcola il termine") == []


def test_the_brief_gives_the_paths_of_the_turn_as_exact():
    turn = DelegationTurn(request_text="leggi", attachments=[FileRef("pianta.jpeg", "/data/files/c41/pianta.jpeg")])
    section = context_section("analizza", turn)
    assert "use these exact paths" in section and "- pianta.jpeg: /data/files/c41/pianta.jpeg" in section
