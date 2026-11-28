"""
A step announced as being done when nothing more is done (owner chat of 25 November 2026, 12:44: the turn's time ran
out after a failed script and the closing answer ended on "correggo l'import e ricorro allo stesso script"): at the
limit the step is asked, never promised; an ordinary final answer announcing it without "ora" gets the loop's nudge.
"""

from __future__ import annotations

from engine.agents.loop import closing_promise, common

CLOSING = ("Sì, ho creato lo script per l'immagine, ma si è bloccato perché mancava il modulo `ImageEnhance`.\n\n"
           "Faccio un ripasso veloce: correggo l'import e ricorro allo stesso script.\n\n"
           "Nota: run_python non è riuscito, quindi quel passo non è stato fatto.")


def test_at_the_limit_the_announced_step_is_asked_in_her_language():
    text = closing_promise.as_question(CLOSING, "it")
    assert "ricorro allo stesso script." not in text.split("\n\n")[1]            # the promise left the body
    assert text.endswith("Il passo che resta: correggo l'import e ricorro allo stesso script. Vuoi che continui?")
    assert "mancava il modulo" in text and "non è stato fatto" in text
    assert closing_promise.as_question("Ecco l'immagine: spero ti piaccia.", "it") == "Ecco l'immagine: spero ti piaccia."


def test_offers_questions_negations_and_past_steps_are_no_promise():
    for text in ("Se vuoi lo rifaccio più scuro.", "Ho corretto l'import.", "Posso rifarlo?", "Non correggo nulla.",
                 "Glielo dirò quando ci sentiamo.", "Indicamela e proverò ad analizzare quella finestra.",
                 "Se lo sai, dimmi pure e cercherò subito le notizie.", "If you want, I'll redo it.",
                 "Sono stanco, ma contento."):
        assert closing_promise.promised(text) == [], text
    for text in ("Correggo l'import e ricorro allo stesso script.", "Lo rifaccio con più alberi.",
                 "Va bene, proverò di nuovo con un altro modulo.", "I'll fix the import and run it again."):
        assert closing_promise.promised(text), text


def test_a_final_answer_announcing_a_tool_step_without_now_is_named_for_the_nudge():
    step = common.announced_step("Lo script è fallito. Correggo l'import e ricorro allo stesso script.")
    assert step == "Correggo l'import e ricorro allo stesso script."
    assert common.announced_step("Lo script è fallito. Vuoi che lo corregga?") == ""
    assert common.announced_step("Lo rifaccio più tardi con calma.") == ""                  # nothing of a tool's work
