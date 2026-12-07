"""A finished run with nothing to show is DONE BUT NOT ACCEPTED (engine/agents/delegation/no_work.py). The reports are
the real ones of 2026-10-23/24 (chat seq in the names), and the real reports that must pass."""

from __future__ import annotations

import pytest

from engine.agents.delegation.acceptance import accepted_value, deterministic_problems
from engine.agents.delegation.brief import context_section
from engine.agents.delegation.no_work import needs_tools, no_work_problems
from engine.agents.delegation.outcome import QUESTION, SpecialistOutcome
from engine.agents.delegation.turn import DelegationTurn, FileRef

R9623 = ("I cannot answer your request because I do not have access to the `self_recall` tool or any introspection "
         "functionality that would allow me to explore your personal experiences.")
R9872 = ("I understand you're asking in Italian about whether I found the meanings of certain acronyms online or "
         "through specialized agents. However, I don't see any specific acronyms. Could you please tell me:\n1. Which specific "
         "acronyms you'd like me to research?")
R9882 = ("So sorry for the confusion; I will search for any recent papers or technical documents that mention 'JEV' or "
         "'EOG'. I'll use web_search to find relevant sources.")
R9614 = ("I see you're dealing with a task involving acronyms (JEV, EOG, 6_T). Could you clarify which task you'd like "
         "me to focus on: 1. The acronym analysis 2. The introspection?")
R9631 = ("The files with the `.jpeg` extension (1.jpeg and 2.jpeg) are not present in the workspace directory. The "
         "images mentioned in the user's request are not accessible from this location. Would you like me to search?")
R5947 = "Le ore attuali sono **17:20**. Vuoi che ti aiuti con qualcosa di specifico legato al tuo progetto?"
R8131 = ("Raccogliendo i dati disponibili per scrivere a Alex. Le informazioni sono limitate perché il diario "
         "non è attivo, quindi non ho accesso alle tue riflessioni. " + "Ecco la riflessione per te, calda e breve. " * 50)
LONG_ANSWER = ("La differenza tra le due è che la prima conserva l'energia e la seconda no. " * 12
               + "Se vuoi, puoi dirmi quale caso ti interessa di più.") * 3


@pytest.mark.parametrize("report", [R9623, R9872, R9882, R9614])
def test_no_tools_and_no_result(report):
    problems = no_work_problems(report, 0, "Alex ha disegnato un flusso con sigle JEV e EOG")
    assert problems and "no tool call" in problems[0] and "confirmed" in problems[0]


@pytest.mark.parametrize("report", [R9631, R5947])
def test_tools_used_and_no_result(report):
    assert no_work_problems(report, 4, "analizza i file del progetto")


@pytest.mark.parametrize("task", ["Spiega la differenza tra energia e potenza", "Compare CRF and HMM taggers",
                                  "Che cosa ne pensi di questa idea?"])
def test_reasoning_needs_no_tool(task):
    report = "L'energia è il lavoro, la potenza è il lavoro nel tempo: " + "e così via. " * 40
    assert no_work_problems(report, 0, task) == []


def test_a_long_answer_is_not_judged_by_its_closing_question():
    assert no_work_problems(LONG_ANSWER, 0, "spiegami") == []


def test_a_long_report_with_tools_may_say_what_it_could_not_do():
    assert no_work_problems(R8131, 3, "scrivi una riflessione") == []


@pytest.mark.parametrize("task", ["Cerca informazioni su JEV", "search the web for FTIR papers", "guarda in rete",
                                  "leggi le immagini che ti ho dato"])
def test_no_tools_on_a_task_that_needs_them(task):
    problems = no_work_problems("JEV è una variabile di esecuzione usata nei grafi. " * 10, 0, task)
    assert problems and "needs its tools" in problems[0]


def test_not_searching_is_not_a_search():
    assert not needs_tools("non cerca nulla: rispondi a mente")


def test_attachments_need_a_tool_unless_the_brief_already_read_them():
    pictures = [FileRef("1.jpeg", "/data/files/1.jpeg")]
    assert needs_tools("spiega lo schema", pictures)
    assert not needs_tools("spiega lo schema", pictures, read=True)
    assert not needs_tools("spiega la differenza tra energia e potenza", pictures)


def test_the_outcome_says_done_but_not_accepted():
    outcome = SpecialistOutcome("bioinformatics", R9623, tool_calls=0)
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
    """Staging 2026-12-01: a denied read of a missing file, then these reports, were accepted as COMPLETE."""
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
    turn = DelegationTurn(request_text="leggi", attachments=[FileRef("1.jpeg", "/data/files/b86/1.jpeg")])
    section = context_section("analizza", turn)
    assert "use these exact paths" in section and "- 1.jpeg: /data/files/b86/1.jpeg" in section
