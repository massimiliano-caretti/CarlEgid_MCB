"""
Artifacts CarlEgid proposes by itself (engine/assistant/artifacts/proactive.py):
  - the request's words: a verb that makes something + a kind worth keeping, nothing short, no "how do I...?";
    a request that names an artifact, a coding turn or the switch off never routes;
  - the intent joins turn_intent's path (its note says why), the tools hook routes only with the switch on;
  - "Open as artifact": the length rule, and the answer made into the artifact it is (one block that is most of it,
    a table alone, else the whole answer as a document).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from engine.assistant.artifacts import proactive, turn_intent


def _settings(on: bool):
    return SimpleNamespace(interface=SimpleNamespace(artifact_proactive=on))


@pytest.mark.parametrize("text, kind", [
    ("Scrivi una relazione dettagliata sull'energia solare in Italia", "document"),
    ("Write a cover letter for a junior data analyst position", "document"),
    ("Disegna un diagramma di flusso del processo di reso", "mermaid"),
    ("Create a landing page in HTML for a small bakery", "page"),
    ("Fammi una tabella con i pianeti del sistema solare", "spreadsheet"),
    ("Prepara delle slide sul riciclo della plastica", "slides"),
    ("Rédige un rapport sur la qualité de l'air à Paris", "document"),
    ("Scrivi due pagine sulla storia di Roma", "document"),          # "pagine" is a length: a document
])
def test_long_self_contained_requests_route_to_their_kind(text, kind):
    assert proactive.request_kind(text) == kind


@pytest.mark.parametrize("text", [
    "Che ore sono?", "Come si scrive una lettera formale?", "What is a flowchart?",
    "Scrivi un messaggio breve per ringraziare un collega", "Ciao, come stai?", "Quanto fa 17 per 23?",
    "Prepara una presentazione di te stesso",                        # an introduction, not a deck
    "Explain machine learning in simple words", "Write a short summary of the report", "",
    "Fammi un artefatto: una relazione sul Po",                      # named: turn_intent's, never proactive
    "Make a list of three colours",                                  # a list is not one of the kinds
])
def test_short_or_named_requests_stay_in_the_chat(text):
    assert proactive.request_kind(text) is None


def test_the_switch_and_the_coding_turn_decide():
    text = "Write an essay about the history of the printing press"
    assert proactive.for_turn(_settings(False), text, coding=False) is None
    assert proactive.for_turn(SimpleNamespace(), text, coding=False) is None          # no interface block: off
    assert proactive.for_turn(_settings(True), text, coding=True) is None
    intent = proactive.for_turn(_settings(True), text, coding=False, attachments=1)
    assert intent == {"kind": "document", "compute": True, "proactive": True}
    note = turn_intent.turn_note(intent)
    assert "long, self-contained" in note and 'artifact_publish(kind="document"' in note
    assert "The user asks" not in note and len(note) <= turn_intent.MAX_NOTE_CHARS


def test_offerable_follows_the_length_rule():
    assert not proactive.offerable("short answer")
    assert proactive.offerable("x" * proactive.OFFER_MIN_CHARS)
    assert proactive.offerable("\n".join(["line"] * proactive.OFFER_MIN_LINES))
    assert not proactive.offerable("  \n" * 40)


def test_an_answer_becomes_the_artifact_it_is():
    diagram = "Here it is:\n\n```mermaid\nflowchart LR\n" + "\n".join(f"  A{i} --> A{i + 1}" for i in range(30)) + "\n```\n"
    kind, source, _title = proactive.from_answer(diagram, "draw the flow")
    assert kind == "mermaid" and source["content"].startswith("flowchart LR")
    prose = "# Solar energy in Italy\n\n" + "Some text. " * 200 + "\n\n```python\nprint(1)\n```\n"
    kind, source, title = proactive.from_answer(prose)
    assert kind == "document" and source == {"path": "index.md", "content": prose.strip()} and title == "Solar energy in Italy"
    table = "| Planet | Moons |\n|---|---|\n" + "\n".join(f"| P{i} | {i} |" for i in range(8))
    kind, source, _title = proactive.from_answer(table + "\n\nSource: NASA.")
    assert kind == "spreadsheet" and source["path"] == "sheet.csv" and source["content"].startswith("| Planet")
    kind, _source, _title = proactive.from_answer("Intro.\n\n" + table + "\n\n" + "A long comment. " * 80)
    assert kind == "document"                                         # a table inside prose: the whole answer
    assert proactive.from_answer("   ") is None


# interface.artifact_proactive_more_kinds (off until the trial gpu-artifact-proactive-more): the concept map,
# timeline, form and board kinds. Off, the routing of every request of the trial's sets is the one recorded before
# those kinds existed (2026-12-14, the code of 357cf685d): one plan request went to a page then and still does.
_ROUTED_BEFORE = {"Plan the tasks for launching our new website, from design to go-live": "page"}


def _trial():
    from tests.support.script_folders import add_script_folders

    add_script_folders("trials")
    import trial_artifact_proactive

    return trial_artifact_proactive


def _more_settings(more: bool, on: bool = True):
    return SimpleNamespace(interface=SimpleNamespace(artifact_proactive=on, artifact_proactive_more_kinds=more))


def test_the_more_kinds_switch_off_routes_exactly_as_before():
    trial = _trial()
    before = {text: kind for text, kind in trial.LONG_PROMPTS}
    before.update({text: None for text in trial.SHORT_PROMPTS + trial.MORE_SHORT_PROMPTS})
    before.update({text: _ROUTED_BEFORE.get(text) for text, _kind in trial.MORE_LONG_PROMPTS})
    assert len(before) == 10 + 12 + 6 + 12
    for text, kind in before.items():
        assert proactive.request_kind(text) == proactive.request_kind(text, more=False) == kind, text
        intent = proactive.for_turn(_more_settings(False), text, coding=False)
        assert (intent or {}).get("kind") == kind, text
        assert proactive.for_turn(_settings(True), text, coding=False) == intent, text     # no such setting: off


def test_the_more_kinds_switch_on_routes_the_new_kinds_and_keeps_the_rest():
    trial = _trial()
    for text, kind in trial.MORE_LONG_PROMPTS:
        assert proactive.for_turn(_more_settings(True), text, coding=False)["kind"] == kind, text
        assert proactive.for_turn(_more_settings(True), text, coding=True) is None, text
        assert proactive.for_turn(_more_settings(True, on=False), text, coding=False) is None, text
    for text, kind in trial.LONG_PROMPTS:
        assert proactive.request_kind(text, more=True) == kind, text
    for text in trial.SHORT_PROMPTS + trial.MORE_SHORT_PROMPTS:
        assert proactive.request_kind(text, more=True) is None, text
    words = trial.words_check(more=True)
    assert words["long_routed"] == 12 and not words["long_off"] and not words["old_wrong"]


@pytest.mark.parametrize("text, kind", [
    ("Scrivi una relazione sulla storia dell'azienda e le sue tappe principali", "document"),   # a named older kind
    ("Write an essay about the evolution of jazz over the years", "document"),
    ("Write a cover letter for a computer science job, I will reuse it each time", "document"),
    ("Scrivi una relazione sulle attività dell'organizzazione nel 2025", "document"),
    ("Fammi uno schema della rivoluzione industriale", "conceptmap"),
    ("Make a timeline of the Apollo program", "timeline"),
    ("Prepara un modulo per calcolare l'IVA con importi diversi", "form"),
    ("Organizza il mio lavoro della settimana: ho cinque compiti da finire", "board"),
    ("Crea uno schema del database per un negozio online", None),                            # a data schema
    ("Spiegami la storia della seconda guerra mondiale", None),                               # an explanation
    ("Write a blog post about how to plan your tasks better", None),
    ("Compute the area of a circle of radius 3", None),                                       # once, in the chat
    ("Fammi un'AppliCE: una linea del tempo del Novecento", None),                           # named: turn_intent's
])
def test_the_more_kinds_rules_leave_older_kinds_and_plain_turns_alone(text, kind):
    assert proactive.request_kind(text, more=True) == kind


def test_a_request_about_a_live_fact_is_never_proposed_as_an_artifact():
    """Trains, flights, tickets: their values come from a tool or not at all, never from a draft with placeholders
    (2026-12-14: "a table of the trains" became a spreadsheet nudge that pushed past the honest "I do not have them")."""
    for text in ("mi fai una tabella dei treni da pisa a bologna?", "Prepara una tabella degli orari dei voli per Parigi",
                 "Write a table of the ticket fares for the museum"):
        for more in (False, True):
            assert proactive.request_kind(text, more=more) is None, text
    assert proactive.request_kind("Prepara una guida completa per iniziare a fare trekking in montagna") == "document"


def test_a_request_that_also_asks_for_media_keeps_its_media_tools():
    """A picture, a song, a video or a voice in the request: no artifact turn, which would leave generate_image and the
    other media tools out (2026-12-14, "make a picture, a song and a report")."""
    for text in ("Make a picture, a song and a report", "Prepara una relazione con un'immagine del logo",
                 "Write a report and record it as a voice note"):
        for more in (False, True):
            assert proactive.request_kind(text, more=more) is None, text
