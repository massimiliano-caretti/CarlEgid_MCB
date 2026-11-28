"""
An irony read from its context (TODO_LIST R29.1-R29.4; presence/irony_context.py, irony_words.py; settings
personality.irony_context, irony_expectation, irony_sarcasm, irony_echo, all off by default):

  - R29.1 a positive / insincere remark on an expectation that failed (Utsumi 2000): the expectation in the message
    or told earlier, the failure, the insincerity; never without all three;
  - R29.2 positive words on a negative situation of the message or of today (Riloff et al. 2013), in every language;
    sincere lines shaped like the persons' real talks are no sarcasm;
  - R29.3 an echo of something said earlier, to distance from it (Sperber & Wilson); a plain report is no echo;
  - R29.4 one reading with a confidence per rule, never on a loss; the question only when the answer depends on it
    and the confidence is middling; the "here and now" note of a real chat with its history; off = as before.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from engine.core.settings import PersonalitySettings, PresenceSettings
from engine.domains.everyday.presence import cue_words, here_now, irony_context, irony_words, pragmatics

ALL = irony_context.RULES
# Sincere lines shaped like the false alarms measured on the persons' real talks (3553 lines, 14 November: 157 read
# as irony before the rules were tightened, 0 after); paraphrased, never copied: the talks never leave the machine
REAL_SINCERE = [
    "È perfetto, Anna: la brina copre il prato come se nulla fosse mai stato disegnato o cancellato.",
    "Oggi sono un po' stanca per il caldo. Forse la nuova cartella in cantina è perfetta per tutte e due.",
    "Ti capisco benissimo, quella partita mi ha lasciato un sapore strano, come una torta tolta presto dal forno.",
    "Vorrei cucinare con te come dicevi; il lavoro di oggi mi ha lasciato un po' stanca ma contenta.",
    "È un gioco meraviglioso vedere come trasformi quel \"vuoto\" in una stanza piena di luce.",
    "Mi piace come hai detto \"senza fretta\", perché oggi imparo proprio da te.",
]


def _read(text, earlier=(), day=(), rules=ALL):
    return irony_context.reading(text, list(earlier), list(day), rules)


# -- R29.1 the failed expectation -------------------------------------------------------------------------------------

def test_a_positive_remark_on_a_failed_expectation_of_the_same_message():
    found = _read("Doveva essere facile, invece il treno è in ritardo. Perfetto.")
    assert found["rules"]["expectation"] == irony_context.EXPECTATION_C + irony_context.ALLUSION_BONUS


def test_an_expectation_told_earlier_and_its_failure():
    earlier = [("user", "Domani vado a Milano, sarà una passeggiata."), ("assistant", "Buon viaggio!")]
    told = _read("Fantastico, il treno per Milano è stato cancellato.", earlier)["rules"]["expectation"]
    unrelated = _read("Fantastico, il volo è stato cancellato.", earlier)["rules"]["expectation"]
    assert told == irony_context.EXPECTATION_C + irony_context.ALLUSION_BONUS      # it alludes to it (Milano)
    assert unrelated == irony_context.EXPECTATION_C                                # no allusion
    hoped = _read("Great, it's raining.", [("user", "I hope it stays sunny for the picnic.")])["rules"]
    assert hoped["expectation"] == irony_context.EXPECTATION_C                     # a hope is an expectation


@pytest.mark.parametrize("text, earlier", [
    ("Il treno è in ritardo.", [("user", "Sarà una passeggiata.")]),               # no insincerity: a plain report
    ("Perfetto, è andato tutto bene.", [("user", "Sarà una passeggiata.")]),       # no failure
    ("Fantastico, il treno è in ritardo.", [("assistant", "Sarà una passeggiata.")]),   # not THEIR expectation
])
def test_no_expectation_irony_without_all_three(text, earlier):
    assert "expectation" not in _read(text, earlier)["rules"]


# -- R29.2 sarcasm ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text", [
    "che bello, il treno di nuovo in ritardo", "Great, my flight got cancelled.", "Génial, encore en retard",
    "Genial, otra vez atasco y llego tarde", "Super, schon wieder Stau", "Ótimo, o comboio está atrasado",
    "Отлично, опять пробка", "太好了，又堵车了", "最高、また電車が遅延だ",
])
def test_positive_words_on_a_negative_situation_in_every_language(text):
    assert _read(text)["rules"].get("sarcasm", 0) >= irony_context.SARCASM_C, text


def test_the_order_and_a_good_outcome_weigh():
    first = _read("Che bello, il treno è in ritardo.")["rules"]["sarcasm"]
    after = _read("Il treno è in ritardo, che bello.")["rules"]["sarcasm"]
    assert first == irony_context.SARCASM_C + irony_context.ORDER_BONUS and after == irony_context.SARCASM_C
    mixed = _read("Great, the train was delayed but I got the job!")
    assert mixed["rules"]["sarcasm"] < irony_context.SARCASM_C and mixed["confidence"] < irony_context.MIN_READING


def test_a_short_remark_on_a_nuisance_of_today():
    assert _read("Che bello.", day=["Il treno è di nuovo in ritardo"])["rules"]["sarcasm"] == irony_context.DAY_C
    assert "sarcasm" not in _read("Che bello, ho finito il libro e mi è piaciuto molto davvero tanto",
                                  day=["Il treno è in ritardo"])["rules"]           # a long sincere message


@pytest.mark.parametrize("text", REAL_SINCERE + [
    "Grazie, funziona", "That's great, thanks!", "Perfetto, ci vediamo alle otto", "Non è fantastico, il treno è in ritardo",
    "The train is late.", "Merci, c'est parfait", "Das ist toll, danke", "完美，谢谢",
])
def test_sincere_lines_are_no_irony(text):
    assert _read(text)["confidence"] < irony_context.MIN_READING, text


# -- R29.3 the echo ---------------------------------------------------------------------------------------------------

def test_an_echo_of_a_line_said_earlier():
    earlier = [("user", "Il trasloco sarà una passeggiata, vedrai."), ("assistant", "Lo spero!")]
    found = _read("«Sarà una passeggiata», dicevi.", earlier)
    assert found["rules"]["echo"] == irony_context.ECHO_C + irony_context.ECHO_BONUS
    attributed = _read("«Sarà una passeggiata», dicevi.")
    assert attributed["rules"]["echo"] == irony_context.ATTRIBUTED_C                 # remembered, not in this chat
    hers = _read("\"Nothing to worry about\", you said. The server crashed.",
                 [("assistant", "Nothing to worry about, the server is stable.")])
    assert hers["rules"]["echo"] == irony_context.ECHO_C                              # her own words echoed back


def test_a_plain_report_is_no_echo():
    earlier = [("assistant", "I'll remind you of the dentist at five.")]
    assert "echo" not in _read("You said you'd remind me of the dentist.", earlier)["rules"]
    assert "echo" not in _read("«Ciao», mi ha detto.")["rules"]


# -- R29.4 the reading ------------------------------------------------------------------------------------------------

def test_the_rules_fuse_into_one_reading():
    found = _read("Oh great, my flight got cancelled again")
    assert set(found["rules"]) == {"fixed", "sarcasm"}
    assert found["confidence"] == round(1 - (1 - irony_context.FIXED_C) * (1 - found["rules"]["sarcasm"]), 2)
    assert _read("Oh great, my flight got cancelled again", rules=("fixed",))["confidence"] == irony_context.FIXED_C


def test_never_an_irony_on_a_loss():
    assert _read("Che bello, è morto il nonno, il treno era pure in ritardo")["confidence"] == 0.0
    assert _read("Oh great, my dog passed away")["confidence"] == 0.0


def test_the_question_only_when_middling_and_the_answer_depends_on_it():
    assert _read("Che bello, il treno è in ritardo. Procedi con la prenotazione?")["ask"]
    assert not _read("Che bello, il treno è in ritardo.")["ask"]                      # nothing depends on it
    high = _read("Oh great, my flight got cancelled again. Go ahead and book the hotel")
    assert high["confidence"] >= irony_context.ASK_HIGH and not high["ask"]           # sure enough: no question


def test_the_reading_replaces_the_fixed_cue():
    analysis = irony_context.revise(pragmatics.analyse("sì, come no"), _read("sì, come no"))
    cue = analysis.cues[0]
    assert cue.kind == pragmatics.IRONY and cue.confidence == irony_context.FIXED_C and cue.data == {"rules": {"fixed": 0.45}}
    assert not analysis.ask and analysis.questions == []                              # middling, nothing depends on it
    unfinished = irony_context.revise(pragmatics.analyse("sì, come no, e"), _read("sì, come no, e"))
    assert unfinished.ask and pragmatics.IRONY_QUESTION not in unfinished.questions   # its own question stays
    sarcasm = irony_context.revise(pragmatics.analyse("che bello, il treno è in ritardo"),
                                   _read("che bello, il treno è in ritardo"))
    assert [cue.kind for cue in sarcasm.cues] == [pragmatics.IRONY] and "nice words about a nuisance" in sarcasm.cues[0].hint


# -- the turn: settings, context, note --------------------------------------------------------------------------------

def _services(**switches):
    return SimpleNamespace(settings=SimpleNamespace(presence=PresenceSettings(),
                                                    personality=PersonalitySettings(**switches)))


def test_the_rules_follow_their_switches_and_are_off_by_default():
    assert irony_context.rules_of(_services()) == ()
    assert irony_context.rules_of(_services(irony_expectation=True, irony_sarcasm=True)) == ()   # needs irony_context
    assert irony_context.rules_of(_services(irony_context=True)) == ("fixed",)
    assert irony_context.rules_of(_services(irony_context=True, irony_echo=True)) == ("fixed", "echo")


def test_off_the_note_is_as_before():
    moment = datetime(2026, 11, 14, 18, 0, tzinfo=timezone(timedelta(hours=1)))
    for text in ("sì, come no", "che bello, il treno di nuovo in ritardo", "«sarà una passeggiata», dicevi"):
        analysis = pragmatics.analyse(text)
        assert irony_context.revised(_services(), analysis, None, "c1", text, moment) is analysis
        assert here_now.note(_services(), None, text, now=moment) == here_now.note(_services(), None, text, now=moment,
                                                                                    conversation="c1")


def test_the_note_of_a_real_chat_reads_its_history(services):
    services.settings.presence.here_and_now = "conversation"
    for name in ("irony_context", "irony_expectation", "irony_sarcasm", "irony_echo"):
        setattr(services.settings.personality, name, True)
    chat = services.conversations.create_conversation(model="m")["id"]
    services.conversations.add_message(chat, "user", "Il trasloco sarà una passeggiata, vedrai.")
    services.conversations.add_message(chat, "assistant", "Lo spero!")
    services.conversations.add_message(chat, "user", "«Sarà una passeggiata», dicevi.")
    request = SimpleNamespace(voice_mode=False, restricted=False, user_id=None, conversation_id=chat)
    note = here_now.for_turn(services, request, "«Sarà una passeggiata», dicevi.", coding=False, plan=False)
    assert "it echoes something said earlier" in note and "confidence 0.60" in note
    assert "Are you being ironic" not in note
    services.settings.personality.irony_context = False
    before = here_now.for_turn(services, request, "sì, come no", coding=False, plan=False)
    assert "Possibly ironic: the literal meaning may be the opposite" in before and "Are you being ironic" in before


def test_every_list_is_translated_in_every_catalog():
    for key in irony_words.LISTS.values():
        assert set(cue_words.by_language(key)) >= set(cue_words.codes()), key[:40]


def test_the_real_chat_runner_reads_it_off_the_event_loop(services, tmp_path, monkeypatch):
    """The turn's "here and now" with irony_context on is built in a thread (context._presence_note) and reaches the
    model; the same chat with it off gets the fixed cue of before."""
    from tests.unit.agents.chat.test_agents_turns import setup
    from tests.unit.agents.chat.test_workflow_examples import MODEL
    from tests.unit.domains.framework.test_framework_on_demand import _requests, _turn

    _project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.settings.agent.domain_agents = False
    services.settings.presence.here_and_now = "conversation"
    chat = services.conversations.create_conversation(model=MODEL)
    start = len(seen)
    _turn(runner, fake, chat, "che bello, il treno di nuovo in ritardo")
    assert "nice words about a nuisance" not in json.dumps(_requests(seen, start), ensure_ascii=False)
    for name in ("irony_context", "irony_sarcasm"):
        setattr(services.settings.personality, name, True)
    start = len(seen)
    _turn(runner, fake, chat, "che bello, il treno di nuovo in ritardo")
    assert "nice words about a nuisance; confidence 0.65" in json.dumps(_requests(seen, start), ensure_ascii=False)
