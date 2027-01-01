"""English words left in an Italian answer (agent.answer_stray_english_check)."""

from __future__ import annotations

from engine.agents.loop.stray_english import strays


def test_english_words_left_in_an_italian_answer():
    assert strays("La ricetta è più facile perché il libro la descrive come una torta rustica che cuoce in un "
                  "forno molto basso; io la trovo lovely e leggera. Non so dire meglio quel sapore.") == ["lovely"]
    assert strays("Le integrazioni via LangSmith lo rendono production-ready immediato e la pipeline è pronta.") == []
    assert strays("Ho salvato lo script nella cartella e ti mando il feedback sulla chat di oggi.") == []
    assert strays("Il comando `git status --short` mostra i file, poi \"the end\" chiude la scena del libro.") == []
    assert strays("I am steady and curious, and this is my answer.") == []      # an English answer
