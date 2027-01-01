"""
A step announced as being done when nothing more is done (the turn's time ran out after a failed script and
the closing answer ended by announcing the fix): at the limit the step is asked, never promised; an
ordinary final answer announcing it without "ora" gets the loop's nudge.
"""

from __future__ import annotations

from engine.agents.loop import closing_promise, common

CLOSING = ("Ho scritto lo script per il cartellone del museo, ma si è fermato perché mancava il modulo `csv_tools`.\n\n"
           "Riprendo con ordine: sistemo il percorso e rilancio lo script.\n\n"
           "Nota: run_python non è riuscito, quindi quel passo non è stato fatto.")


def test_at_the_limit_the_announced_step_is_asked_in_the_persons_language():
    text = closing_promise.as_question(CLOSING, "it")
    assert "rilancio lo script." not in text.split("\n\n")[1]            # the promise left the body
    assert text.endswith("Il passo che resta: sistemo il percorso e rilancio lo script. Vuoi che continui?")
    assert "mancava il modulo" in text and "non è stato fatto" in text
    plain = "Ecco il cartellone: spero ti piaccia."
    assert closing_promise.as_question(plain, "it") == plain


def test_offers_questions_negations_and_past_steps_are_no_promise():
    for text in ("Se vuoi lo rifaccio più grande.", "Ho sistemato tutto.", "Posso rifarlo?", "Non correggo nulla.",
                 "Glielo dirò quando passa in negozio.", "Indicamela e proverò ad analizzare quella piastrella.",
                 "Se lo sai, dimmi pure e cercherò subito gli orari.", "If you want, I'll redo it.",
                 "Sono stanco, ma contento."):
        assert closing_promise.promised(text) == [], text
    for text in ("Sistemo il percorso e rilancio lo script.", "Lo rifaccio con più colonne.",
                 "Va bene, proverò di nuovo con un altro modulo.", "I'll fix the import and run it again."):
        assert closing_promise.promised(text), text


def test_a_final_answer_announcing_a_tool_step_without_now_is_named_for_the_nudge():
    step = common.announced_step("Lo script è fallito. Sistemo il percorso e rilancio lo script.")
    assert step == "Sistemo il percorso e rilancio lo script."
    assert common.announced_step("Lo script è fallito. Vuoi che lo corregga?") == ""
    assert common.announced_step("Lo rifaccio più tardi con calma.") == ""                  # nothing of a tool's work
