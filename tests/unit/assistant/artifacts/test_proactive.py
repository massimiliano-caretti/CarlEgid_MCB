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
