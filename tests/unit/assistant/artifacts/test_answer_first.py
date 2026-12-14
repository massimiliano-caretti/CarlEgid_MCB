"""
The parts of "Answer now, AppliCE later" (engine/assistant/artifacts/answer_first.py): the gist's guard (nothing the
request does not say), the template line per kind, when the short answer applies, the phone's announcement. The
turns themselves: tests/unit/agents/chat/test_answer_first_turns.py.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from engine.assistant.artifacts import answer_first
from engine.core.i18n import localized

REQUEST = "Scrivi una relazione dettagliata sull'energia solare in Italia, con introduzione, dati e conclusioni"


@pytest.mark.parametrize("gist", [
    "La relazione avrà un'introduzione, una parte sui dati dell'energia solare in Italia e le conclusioni.",
    "Conterrà l'introduzione, i dati principali e una sintesi finale.",
    "It will have an introduction, a part on the data and the conclusions, as the AppliCE of CarlEgid.",
])
def test_a_gist_in_general_terms_is_shown(gist):
    assert answer_first.gist_problem(gist, REQUEST) == ""


@pytest.mark.parametrize("gist, why", [
    ("", "empty"),
    ("Nel 2024 il solare ha prodotto 36 TWh.", "a number"),
    ("La relazione cita gli studi di Enea e Terna.", "a name"),
    ("Conterrà la frase «il sole è il futuro» come titolo.", "a quote"),
    ("Le parti:\n- introduzione\n- dati", "a list"),
    ("## Introduzione\nI dati.", "a list, heading"),
    ("Vuoi anche una parte sui costi?", "a question"),
    ("I dati vengono da https://example.org/solare.", "a link"),
    ("x" * 401, "too long"),
])
def test_a_gist_that_says_more_than_the_request_is_refused(gist, why):
    assert answer_first.gist_problem(gist, REQUEST).startswith(why)


def test_numbers_and_names_of_the_request_itself_are_allowed():
    asked = "Prepara delle slide per la classe 3B sul Monte Bianco e i suoi 4808 metri"
    assert answer_first.gist_problem("Le slide parlano del Monte Bianco e dei suoi 4808 metri per la 3B.", asked) == ""


def test_the_template_names_what_is_made():
    shown = {kind: localized(answer_first.template(kind), "en") for kind in ("slides", "document", "mermaid", "code",
                                                                            "svg", None)}
    assert shown["slides"].startswith("I am making the AppliCE now") and shown[None] == shown["slides"]
    assert shown["document"].startswith("I am writing the document now")
    assert shown["mermaid"].startswith("I am drawing the diagram now")
    assert shown["code"].startswith("I am writing the code now")
    assert shown["svg"].startswith("I am drawing the SVG image now")
    assert all("keep writing" in text and "\n" not in text for text in shown.values())
    assert localized(answer_first.template("slides"), "it") != shown["slides"]          # translated


def _turn(**changes) -> SimpleNamespace:
    request = SimpleNamespace(autonomous=False, resume_state=None, resume_note="", callback=None, chat_message=None,
                              background_task=None)
    turn = SimpleNamespace(artifact_intent={"kind": "document"}, artifact_context=None, coding_task=False,
                           plan_turn=False, cpu_lane=False, transcript=object(), model=object(), request=request)
    for name, value in changes.items():
        if name in vars(request):
            setattr(request, name, value)
        else:
            setattr(turn, name, value)
    return turn


def test_it_applies_to_a_persons_turn_that_makes_a_new_applice_only():
    assert answer_first.applies(_turn())
    for changes in ({"artifact_intent": None}, {"artifact_context": {"id": "x"}}, {"coding_task": True},
                    {"plan_turn": True}, {"cpu_lane": True}, {"autonomous": True}, {"resume_note": "go on"},
                    {"resume_state": {"step": 2}}, {"callback": {"id": "c"}}, {"chat_message": {"id": "m"}},
                    {"background_task": {"id": "t"}}):
        assert not answer_first.applies(_turn(**changes)), changes


def test_the_switch_is_off_by_default():
    from engine.core.settings.root import InterfaceSettings

    assert InterfaceSettings().artifact_answer_first is False
    assert not answer_first.enabled(SimpleNamespace(interface=InterfaceSettings()))
    assert answer_first.enabled(SimpleNamespace(interface=SimpleNamespace(artifact_answer_first=True)))


def test_the_phone_announcement_names_each_applice():
    cards = [{"kind": "artifact", "artifact_kind": "slides", "title": "Water"},
             {"kind": "sources", "items": []}, {"kind": "artifact", "artifact_kind": "document", "title": "Notes"}]
    assert answer_first.ready_lines(cards, "en") == ['✅ I made the AppliCE "Water".', '✅ I made the document "Notes".']
    assert answer_first.ready_lines([], "en") == []
