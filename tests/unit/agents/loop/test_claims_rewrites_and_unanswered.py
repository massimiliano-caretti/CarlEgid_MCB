"""
Claims about the work done, rewrites and messages without an answer:

  - about pictures: an agent said to be started (capability_check.review_claim), its own bold
    heading with a typo taken for a method and searched (named_methods.label), the reading of a seen image
    (attachments.IMAGE_READING_NOTE);
  - a rewrite that turned "several" into "two" and the impersonal into the first person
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

SOURCE = ("Il nuovo catalogo della biblioteca di quartiere è giunto al terzo e ultimo mese di prova e presto sarà "
          "aperto al pubblico. L'avviso spiega l'uso delle etichette a colori per la ricerca degli scaffali in "
          "sala, con grande cura per la chiarezza dei cartelli e per la comodità dei lettori più piccoli. "
          "Oggi il catalogo si compone di alcune sezioni distinte per argomento ed età, già "
          "quasi tutte complete. È stata disegnata una mappa pieghevole che aiuta nel "
          "giro delle sale, su un elenco di oltre sei mila volumi.")
REQUEST = "questo è l'avviso per i lettori, mi serve una riscrittura originale del testo: " + SOURCE


def _loop(request: str = "", tools: list | None = None, **switches):
    return SimpleNamespace(_services=SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(**switches))),
                           _config=SimpleNamespace(coding=False, stream_to_user=True), echo_request=request,
                           tool_log=tools or [], _ctx=SimpleNamespace(plan_mode=False, restricted=False,
                                                                     delegation_depth=0))


# -- an agent announced and never called (the existing review_claim reads the sentence) -----------------------------
def test_an_announcement_is_read_as_an_agent_claim():
    announced = "Attivo ora un agente specializzato in ricette per controllare le dosi della torta con precisione."
    assert capability_check.claimed_sentences(announced)


# -- its own headings are no named methods -----------------------------------------------------------------------------
def test_a_bold_heading_of_the_answer_is_no_method_name():
    answer = "Ecco cosa noto:\n\n**Telaio e Pedali:**\n- puliti\n\n**Ruota (lato catena):**\n- un raggio storto"
    assert named_methods.named(answer) == []
    assert named_methods.named("**Balanced CNN:** un nuovo approccio") == ["Balanced CNN"]
    assert named_methods.named("Uso il metodo **Graph Attention Networks** per questo.") == ["Graph Attention Networks"]


def test_a_seen_image_carries_how_to_read_it():
    note = attachments.IMAGE_READING_NOTE
    assert "labels" in note and "no diagnosis" in note and "once" in note


# -- a rewrite keeps the text's numbers and voice ----------------------------------------------------------------------
def test_a_rewrite_that_adds_a_count_and_a_first_person_is_noted():
    answer = ("Ecco una riscrittura più fluida:\n\nIl nuovo catalogo della biblioteca di quartiere è nel terzo e "
              "ultimo mese di prova. Il catalogo si compone di due principali sezioni distinte per argomento, "
              "già complete. Ho disegnato una mappa pieghevole che aiuta nel "
              "giro delle sale, su oltre sei mila volumi.")
    found = rewrite_fidelity.changes(answer, REQUEST)
    assert any('"due"' in item for item in found) and any("first person" in item for item in found)
    assert "keep its claims, its counts and its voice" in rewrite_fidelity.note(_loop(REQUEST), answer)
    assert rewrite_fidelity.note(_loop(REQUEST, answer_rewrite_fidelity_check=False), answer) == ""


def test_a_faithful_rewrite_and_no_rewrite_pass():
    faithful = ("Ecco la riscrittura:\n\nIl nuovo catalogo della biblioteca di quartiere è nel terzo e ultimo mese di "
                "prova. Si compone di alcune sezioni distinte per argomento, già quasi tutte complete. È stata "
                "disegnata una mappa pieghevole che aiuta nel giro delle sale, su "
                "oltre sei mila volumi.")
    assert rewrite_fidelity.changes(faithful, REQUEST) == []
    assert rewrite_fidelity.changes("Ho disegnato due idee.", "dimmi se è chiaro: " + SOURCE) == []
    assert rewrite_fidelity.changes(faithful.replace("È stata disegnata", "Ho disegnato"),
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
    rows = [("user", "ciao, hai l'orario del bus?"), ("assistant", "Sì, il prossimo passa tra un minuto."),
            ("user", "aspetta, sto gonfiando la ruota della bici, ti scrivo dopo"), ("user", "ecco, a più tardi")]
    note = unanswered.for_turn(_Store(rows), "c1", "ecco, a più tardi")
    assert "sto gonfiando la ruota della bici" in note and "a più tardi" not in note
    assert unanswered.for_turn(_Store(rows[:3]), "c1", rows[2][1]) == ""                    # every message answered
    assert unanswered.for_turn(None, "c1", "x") == ""
