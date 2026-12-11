"""
Live chats of 23-24 November 2026 (G:001.0466-0469), replayed with invented text of the same shape:

  - a photo chat: "Attivo ora un agente specializzato" (capability_check.review_claim reads it), its own bold
    heading with a typo taken for a method and searched (named_methods.label), the reading of a seen image
    (attachments.IMAGE_READING_NOTE);
  - a report rewrite that turned "diversi casi" into "due casi" and the impersonal into "ho sviluppato"
    (rewrite_fidelity);
  - a message never answered: its answer was withdrawn for a rewrite and the next message interrupted it
    (chat/unanswered).
"""

from __future__ import annotations

import time
from types import SimpleNamespace

from engine.agents.chat import unanswered
from engine.agents.loop import capability_check, named_methods, rewrite_fidelity
from engine.llm.context.context_builder import attachments

SOURCE = ("Il progetto aziendale è attualmente all'inizio del terzo e ultimo anno di attività e si trova in una fase "
          "avanzata di sviluppo sperimentale. La relazione esplora l'applicazione di metodi di apprendimento "
          "automatico a dati di traffico urbano, con un focus sulla qualità delle rilevazioni e sulla validazione "
          "rigorosa. Ad oggi, il percorso si articola su diversi casi applicativi distinti per dati e obiettivi, già "
          "in gran parte completati. È stata sviluppata un'applicazione basata su intelligenza artificiale per la "
          "stima dei flussi di veicoli, su un dataset di oltre tre milioni di passaggi.")
REQUEST = "ecco una parte della mia relazione, mi serve una riscrittura originale di questo pezzo: " + SOURCE


def _loop(request: str = "", tools: list | None = None, **switches):
    return SimpleNamespace(_services=SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(**switches))),
                           _config=SimpleNamespace(coding=False, stream_to_user=True), echo_request=request,
                           tool_log=tools or [], _ctx=SimpleNamespace(plan_mode=False, restricted=False,
                                                                     delegation_depth=0))


# -- an agent announced and never called (the existing review_claim reads the live sentence) ------------------------
def test_the_live_announcement_is_read_as_an_agent_claim():
    live = "Attivo ora un agente specializzato in analisi delle immagini per esaminare la foto con maggior precisione."
    assert capability_check.claimed_sentences(live)


# -- its own headings are no named methods -----------------------------------------------------------------------------
def test_a_bold_heading_of_the_answer_is_no_method_name():
    answer = "Ecco cosa osservo:\n\n**Facciata e Grondaia:**\n- integra\n\n**Tetto (lato nord):**\n- una crepa"
    assert named_methods.named(answer) == []
    assert named_methods.named("**Equitable GNN:** un nuovo approccio") == ["Equitable GNN"]
    assert named_methods.named("Uso il metodo **Graph Attention Networks** per questo.") == ["Graph Attention Networks"]


def test_a_seen_image_carries_how_to_read_it():
    note = attachments.IMAGE_READING_NOTE
    assert "labels" in note and "no diagnosis" in note and "once" in note


# -- a rewrite keeps the text's numbers and voice ----------------------------------------------------------------------
def test_a_rewrite_that_adds_a_count_and_a_first_person_is_noted():
    answer = ("Ecco una riscrittura più fluida:\n\nIl progetto aziendale si trova nella fase avanzata del terzo e "
              "ultimo anno di sviluppo sperimentale. Il lavoro si articola attorno a due principali casi applicativi, "
              "già completati. Ho sviluppato un'applicazione basata su intelligenza artificiale per la stima dei "
              "flussi di veicoli, su oltre tre milioni di passaggi.")
    found = rewrite_fidelity.changes(answer, REQUEST)
    assert any('"due"' in item for item in found) and any("first person" in item for item in found)
    assert "keep its claims, its counts and its voice" in rewrite_fidelity.note(_loop(REQUEST), answer)
    assert rewrite_fidelity.note(_loop(REQUEST, answer_rewrite_fidelity_check=False), answer) == ""


def test_a_faithful_rewrite_and_no_rewrite_pass():
    faithful = ("Ecco la riscrittura:\n\nIl progetto aziendale è nella fase avanzata del terzo e ultimo anno di "
                "sviluppo sperimentale. Si articola su diversi casi applicativi, già in gran parte completati. È stata "
                "sviluppata un'applicazione basata su intelligenza artificiale per la stima dei flussi di veicoli, su "
                "oltre tre milioni di passaggi.")
    assert rewrite_fidelity.changes(faithful, REQUEST) == []
    assert rewrite_fidelity.changes("Ho sviluppato due idee.", "dimmi cosa ne pensi: " + SOURCE) == []
    assert rewrite_fidelity.changes(faithful.replace("È stata sviluppata", "Ho sviluppato"),
                                    REQUEST + " Scrivilo in prima persona.") == []        # the voice asked


# -- a message no answer reached ---------------------------------------------------------------------------------------
class _Store:
    def __init__(self, rows):
        self.rows = rows

    def last_turns(self, conversation_id, count=12):
        return self.rows[-count:]


def test_a_number_with_a_decimal_or_thousands_dot_is_one_number():
    # F009 corpus 2026-12-01: "1.250" and "91.4%" were cut at the dot by the sentence split, so a faithful rewrite
    # of a text holding them "said 1" / "said 91" and was asked again
    source_it = ("Nel corso dello studio sono stati raccolti 1.250 campioni in 14 mesi presso 3 stabilimenti "
                 "produttivi. L'analisi è stata condotta su 980 campioni validi, poiché 270 sono stati scartati per "
                 "errori di etichettatura. Il modello finale ha raggiunto un'accuratezza del 91,4% sul set di test, "
                 "contro l'86,2% del modello di riferimento.")
    source_en = ("We collected 1,250 samples over 14 months at 3 plants. We discarded 270 of them because of labelling "
                 "errors, so our analysis covers 980 samples. Our final model reached 91.4% accuracy on the test set, "
                 "against 86.2% for our baseline, and we found the difference to be statistically significant.")
    for source in (source_it, source_en):
        request = "Riformula questo paragrafo: " + source
        assert rewrite_fidelity.changes(source, request) == []
        assert rewrite_fidelity.changes(source.replace("14", "16"), request) == [
            'says "16" where the text gives no such number']


def test_a_message_whose_answer_was_interrupted_is_carried_into_the_next_turn():
    rows = [("user", "ciao, stavi dormendo?"), ("assistant", "Mi hai svegliata un minuto fa."),
            ("user", "sono stanco, stavo finendo la relazione, ti scrivo domani"), ("user", "buona notte, a domani")]
    note = unanswered.for_turn(_Store(rows), "c1", "buona notte, a domani")
    assert "stavo finendo la relazione" in note and "buona notte" not in note
    assert unanswered.for_turn(_Store(rows[:3]), "c1", rows[2][1]) == ""                    # every message answered
    assert unanswered.for_turn(None, "c1", "x") == ""
