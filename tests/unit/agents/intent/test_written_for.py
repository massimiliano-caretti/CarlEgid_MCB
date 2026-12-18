"""
"Written for" (SG-10, engine/agents/intent/written_for/): the detector of a piece made for other people, Italian and
English positives and false positives, a correction and a revision of the previous piece, the line in every language
CarlEgid speaks, the turn note, and the cost of a message that does not fire.
"""

from __future__ import annotations

import time

import pytest

from engine.agents.intent.written_for import cues, line as written_line, turn as written_turn
from engine.agents.intent.written_for.detect import WrittenFor, detect
from engine.core.i18n import catalog_codes, cue_list, localized, msg

POSITIVES = [
    ("Scrivi una mail al mio capo per chiedere due giorni di ferie", "it", "il tuo capo"),
    ("Prepara un post su LinkedIn per annunciare il lancio del prodotto", "it", "LinkedIn"),
    ("scrivimi una relazione per il team di marketing sui risultati del trimestre", "it", "il team di marketing"),
    ("Riassumi questo documento per il mio capo", "it", "il tuo capo"),
    ("Una mail ai clienti per avvisarli del ritardo", "it", "i clienti"),
    ("Scrivi due righe per i colleghi", "it", "i colleghi"),
    ("crea una presentazione sul progetto", "it", ""),
    ("Scrivimi il comunicato per la stampa", "it", "la stampa"),
    ("Write the PR description for this change", "en", ""),
    ("Draft an announcement for the whole company about the new office", "en", "the whole company"),
    ("Write an email to my boss asking for Friday off", "en", "your boss"),
    ("Prepare slides for the board meeting", "en", "the board meeting"),
]
FALSE_POSITIVES = [
    ("Come si scrive un comunicato stampa?", "it"),                   # a question about the kind
    ("Scrivi una funzione python per i clienti", "it"),               # code
    ("Prepara la cena per la famiglia", "it"),                        # nothing written
    ("Cosa ne pensi della presentazione per il cliente?", "it"),      # an opinion asked
    ("fammi sapere com'è andata la presentazione", "it"),
    ("scrivimi degli appunti per me stesso sulla riunione", "it"),    # notes for the person himself
    ("Spiegami il report del team", "it"),                            # a chat answer
    ("Ho letto la mail del capo", "it"),
    ("Che tempo fa domani?", "it"),
    ("write a python script that sends the report", "en"),
    ("How do I write a cover letter?", "en"),
    ("Make sure the presentation is ready", "en"),
    ("Fix the failing test in pkg/lib.py", "en"),
]
PIECE = "Scritto per: il team.\n\nCiao a tutti,\nvi scrivo per ..."


@pytest.mark.parametrize("text,language,audience", POSITIVES)
def test_a_piece_for_others_is_seen_with_its_audience(text, language, audience):
    found = detect(text, language)
    assert found is not None and found.mode == "new" and found.audience == audience
    assert found.shown                                   # always someone: named, else the kind's default


@pytest.mark.parametrize("text,language", FALSE_POSITIVES)
def test_notes_code_questions_and_chat_answers_are_not_pieces(text, language):
    assert detect(text, language, lambda: "") is None


def test_the_default_audience_follows_the_kind_in_the_persons_language():
    assert detect("Write the PR description for this change", "en").shown == "the reviewers"
    assert detect("crea una presentazione sul progetto", "it").shown == "il pubblico della presentazione"
    assert detect("scrivi una mail di auguri", "it").shown == "il destinatario"


def test_a_correction_of_the_previous_piece_holds_for_it_and_its_revisions():
    previous = lambda: PIECE                                                    # noqa: E731
    corrected = detect("è per i clienti, non per il team", "it", previous)
    assert (corrected.mode, corrected.audience, corrected.standing) == ("correction", "i clienti", False)
    standing = detect("No, è per i clienti, non per il team. D'ora in poi sempre per i clienti.", "it", previous)
    assert (standing.mode, standing.audience, standing.standing) == ("correction", "i clienti", True)
    assert detect("It's for the clients, not the team. Remember that.", "en",
                  lambda: "Written for: the team.\n\nHi all").standing
    revised = detect("accorciala", "it", lambda: "Scritto per: i clienti.\n\nGentili clienti, ...")
    assert (revised.mode, revised.audience) == ("revision", "i clienti")
    new = detect("ora scrivi una mail ai clienti per annunciarlo", "it", previous)    # a new piece, not a correction
    assert (new.mode, new.audience) == ("new", "i clienti")
    assert detect("accorciala", "it", lambda: "Ecco la risposta.") is None            # no piece before: nothing
    assert detect("grazie!", "it", previous) is None


def test_the_previous_answer_is_read_only_past_the_gate():
    reads = []

    def previous():
        reads.append(1)
        return PIECE

    assert detect("Che tempo fa domani a Roma?", "it", previous) is None and reads == []


def test_the_line_in_every_language_is_found_and_its_prefix_list_is_the_lines_own():
    for code in ("en", *catalog_codes()):
        made = written_line.line("X", code)
        assert written_line.found(f"{made}\n\nbody") == (0, "X"), (code, made)
        if code != "en":
            prefixes = [p.strip() for p in cue_list(code, cues.LINE_PREFIXES).split("|")]
            assert any(made.startswith(p.rstrip(" :：")) for p in prefixes), (code, made, prefixes)
    assert written_line.found("**Scritto per:** il team\n\nCiao") == (0, "il team")
    assert written_line.found("> Written for: the board.") == (0, "the board")
    assert written_line.first_audience("Ciao\n\nScritto per: il team.") == ""   # not the opening line: no piece


def test_the_turn_note_by_mode_and_its_size():
    new = written_turn.note(WrittenFor("il tuo capo", "il destinatario", "an email or a letter", "it"))
    assert "\"Scritto per: il tuo capo.\"" in new and "Never put that line inside the piece" in new
    unnamed = written_turn.note(WrittenFor("", "il destinatario", "an email or a letter", "it"))
    assert "Scritto per: <audience>." in unnamed and "\"il destinatario\"" in unnamed
    correction = written_turn.note(WrittenFor("i clienti", "", "x", "it", "correction", True))
    assert "this piece and its revisions only" in correction and "do not save it yourself" in correction
    assert "keep that audience" in written_turn.note(WrittenFor("il team", "", "x", "it", "revision"))
    assert written_turn.note(None) == ""
    assert max(len(text) for text in (new, unnamed, correction)) < 600         # about 90-130 tokens, when it fires


def test_the_rule_and_defaults_are_translated():
    assert localized(msg(cues.LINE, audience="il team"), "it") == "Scritto per: il team."
    assert localized(msg(cues.RULE, audience="i clienti"), "it").startswith("Quando scrivi qualcosa per altre persone")


def test_a_message_that_does_not_fire_costs_microseconds():
    cues.warm()
    texts = ["Che tempo fa domani a Roma? Mi serve sapere se piove nel pomeriggio.",
             "Quanto fa 17 per 23?", "Raccontami una storia breve su un gatto"]
    for text in texts:
        assert detect(text, "it") is None
    runs = 300
    started = time.perf_counter()
    for _ in range(runs):
        for text in texts:
            detect(text, "it")
    per_message = (time.perf_counter() - started) / (runs * len(texts))
    assert per_message < 0.0005, per_message                    # measured about 3 us; a loaded machine stays far below
