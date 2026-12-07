"""The chat of 3 November, 23:06: the asker set against someone answered as the assistant, English words left in
Italian (agent.answer_comparison_swap_check; agent.answer_person_swap_check retired 2026-12-07)."""

from __future__ import annotations

from types import SimpleNamespace

from engine.agents.loop import person_swap
from engine.agents.loop.person_swap import other_of, swapped
from engine.agents.loop.stray_english import strays

ASKED = "io voglio sapere se ti sto più simpatico io o lui ?"


def test_the_asker_set_against_someone_is_not_the_assistant():
    assert other_of(ASKED) == "lui"
    assert other_of("chi preferisci, lei o me?") == "lei"
    assert other_of("io o te andiamo?") == ""                         # no comparison
    assert swapped("Lui è più simpatico di me.", ASKED) == "lui"
    assert swapped("Io percepisco la mia disponibilità come più equilibrata rispetto a me", ASKED) == "lui"
    assert swapped("Mi stai più simpatico tu, anche se lui è più simpatico di te.", ASKED) == ""
    assert swapped("Lui è più simpatico di me.", "che tipo è lui?") == ""


def test_the_comparison_check_has_its_own_switch_and_the_persons_form_is_gone(isolated_settings, monkeypatch):
    agent = isolated_settings.agent                                     # config/settings.yaml
    assert agent.answer_comparison_swap_check is True and agent.answer_person_swap_check is False
    assert not hasattr(person_swap, "deed_swapped") and not hasattr(person_swap, "DEED_NOTE")
    from engine.agents.loop import delivery_check, harness_announced

    monkeypatch.setattr(delivery_check, "applies", lambda loop: True)
    monkeypatch.setattr(harness_announced, "request_of", lambda loop: ASKED)

    def loop(**switches):
        return SimpleNamespace(_services=SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(**switches))))
    assert "lui" in person_swap.note(loop(answer_comparison_swap_check=True), "Lui è più simpatico di me.")
    assert person_swap.note(loop(answer_comparison_swap_check=False, answer_person_swap_check=True),
                            "Lui è più simpatico di me.") == ""


def test_english_words_left_in_an_italian_answer():
    assert strays("Lui è più simpatico perché la descrizione lo presenta come una persona gentile che offre una "
                  "compagnia calorosa; io resto steady e curioso. Non so spiegare meglio il suo fascino.") == ["steady"]
    assert strays("Le integrazioni via LangSmith lo rendono production-ready immediato e la pipeline è pronta.") == []
    assert strays("Ho salvato lo script nella cartella e ti mando il feedback sulla chat di oggi.") == []
    assert strays("Il comando `git status --short` mostra i file, poi \"the end\" chiude la scena del libro.") == []
    assert strays("I am steady and curious, and this is my answer.") == []      # an English answer
