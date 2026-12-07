"""
The situation model of a personal conversation (TODO_PERSONALITY R15.1; engine/agents/virtual_context/situation.py,
situation_words.py; virtual_context.situation_model, off by default). Pure rules, no model:

  - key facts told by the person are kept in their own words (the wedding of the Wave 0 pilot, a pet's medicine, an
    allergy, a job interview) in several languages, small talk is not;
  - goals, promises (kept until said done), questions left open (closed by a later answer);
  - event segmentation: a pause, an explicit change of topic, a new goal, a lexical shift after a long part;
  - the pinned record is bounded, deterministic and in the stable prompt's words; the turn block only when it changed;
  - the self gets numbers only; nothing on coding / plan / unattended / network turns; off = nothing runs.
"""

from __future__ import annotations

import types

from engine.agents.virtual_context import situation
from engine.llm.context.context_builder import estimate_text_tokens

WEDDING = ("Prima di tutto ti segno una cosa importante: il matrimonio di mia sorella Giulia è il 14 giugno a Lecce, "
           "e tocca a me fare il discorso.")
FILLER = [
    ("Oggi al supermercato c'era una fila lunghissima, ho aspettato venti minuti.", "Capita spesso il sabato."),
    ("Sto pensando di ridipingere la cucina di verde salvia.", "Il verde salvia è accogliente."),
    ("Il browser ultimamente è lentissimo quando apro tante schede.", "Prova a chiudere le estensioni."),
    ("Ho visto un documentario sulle balene ieri sera.", "Le balene cantano canzoni lunghissime."),
]


def _user(text, at=""):
    return {"role": "user", "content": text, "created_at": at}


def _assistant(text, at=""):
    return {"role": "assistant", "content": text, "created_at": at}


def _long_chat(turns=60, head=None):
    messages = list(head or [_user(WEDDING), _assistant("Che bello! Me lo segno: 14 giugno, a Lecce, e il discorso "
                                                        "lo fai tu.")])
    for index in range(turns):
        user, answer = FILLER[index % len(FILLER)]
        messages += [_user(user), _assistant(answer)]
    return [{**message, "seq": index + 1} for index, message in enumerate(messages)]


# -- key facts ------------------------------------------------------------------------------------------------------

def test_the_wedding_fact_is_kept_in_the_persons_words():
    found = situation.build(_long_chat())
    assert [fact.text for fact in found.facts()] == [WEDDING]
    pins = situation.pinned(_long_chat())
    assert pins.startswith(situation.PINNED_TITLE) and WEDDING in pins and "14 giugno" in pins and "Lecce" in pins


def test_key_facts_in_other_languages_and_small_talk_is_not_one():
    told = {
        "en": "One important thing: my daughter is allergic to sesame.",
        "de": "Bevor ich es vergesse: Mein Vorstellungsgespräch ist am Donnerstag um 10 Uhr bei der Firma Lindner.",
        "it": "Ti dico una cosa che mi serve ricordare: la mia gatta Briciola prende mezza compressa di Vetmedin "
              "ogni mattina alle 8.",
        "es": "Recuerda que la boda de mi hermano es el 3 de mayo en Sevilla.",
        "fr": "N'oublie pas: le mariage de ma sœur est le 12 juin à Lyon.",
        "pt": "Importante: o casamento da minha irmã é dia 5 de junho em Lisboa.",
        "ru": "Запомни: свадьба моей сестры 14 июня.",
        "ja": "覚えておいて：妹の結婚式は6月14日です。",
        "zh": "记住：我妹妹的婚礼是6月14日。",
    }
    for lang, text in told.items():
        assert situation.score(text) >= situation.FACT_MIN_SCORE, lang
    for user, _ in FILLER:
        assert situation.score(user) < situation.FACT_MIN_SCORE, user


def test_facts_are_ranked_and_bounded_by_the_pinned_room():
    head = []
    for index in range(40):
        head += [_user(f"Ricorda: il compleanno di mia cugina numero {index} è il {index % 28 + 1} marzo a Bari."),
                 _assistant("Segnato.")]
    pins = situation.pinned(_long_chat(head=head), max_tokens=situation.PIN_TOKENS)
    assert estimate_text_tokens(pins) <= situation.PIN_TOKENS + 8
    assert pins.count("compleanno") >= 3
    assert pins == situation.pinned(_long_chat(head=head))           # deterministic: same messages, same words


# -- goals, promises, open questions ------------------------------------------------------------------------------

def test_a_promise_stays_open_until_it_is_said_done():
    messages = [_user("Ricordami di chiamare il dentista per l'appuntamento di lunedì."),
                _assistant("Certo, te lo ricordo io: chiamare il dentista lunedì.")]
    opened = situation.build(messages).open(("promise", "asked"))
    assert len(opened) == 2
    done = messages + [_user("Fatto, ho chiamato il dentista, grazie!")]
    assert situation.build(done).open(("promise", "asked")) == []


def test_a_question_put_off_stays_open_and_a_later_answer_closes_it():
    asked = [_user("Quale treno conviene prendere per Lecce il 13 giugno?"),
             _assistant("Non sono sicuro degli orari, ci penso e ti faccio sapere.")]
    assert [item.kind for item in situation.build(asked).open(("question",))] == ["question"]
    answered = asked + [_user("ok"), _assistant("Per Lecce il 13 giugno conviene il Frecciarossa delle 7: treno "
                                                "diretto, arrivo nel primo pomeriggio.")]
    assert situation.build(answered).open(("question",)) == []
    left = [_user("Che regalo faccio a Giulia? Pensaci con calma.")]
    assert situation.build(left).open(("question",))


def test_goals_are_the_latest_and_a_fact_is_not_a_goal():
    messages = [_user(WEDDING), _user("Devo prenotare il treno."), _user("Vorrei anche comprare un vestito nuovo.")]
    goals = situation.build(messages).goals()
    assert goals == ["Devo prenotare il treno.", "Vorrei anche comprare un vestito nuovo."]


# -- event segmentation ---------------------------------------------------------------------------------------------

def test_a_topic_shift_opens_a_segment():
    messages = [_user("Parliamo della cucina da ridipingere."), _assistant("Va bene."),
                _user("A proposito, com'è andata la partita di ieri?")]
    found = situation.build(messages)
    assert [segment.shift for segment in found.segments] == ["start", "topic"]


def test_a_pause_and_a_new_goal_open_segments():
    messages = [_user("Voglio imparare a fare il pane.", "2026-10-01T10:00:00+00:00"),
                _assistant("Ottima idea.", "2026-10-01T10:00:05+00:00"),
                _user("Per il pane serve il lievito madre?", "2026-10-01T10:01:00+00:00"),
                _assistant("Non per forza.", "2026-10-01T10:01:05+00:00"),
                _user("Eccomi di nuovo.", "2026-10-01T18:00:00+00:00"),
                _user("Il lievito madre lo prendo da un'amica.", "2026-10-01T18:01:00+00:00"),
                _user("Devo anche organizzare il trasloco a novembre.", "2026-10-01T18:02:00+00:00")]
    shifts = [segment.shift for segment in situation.build(messages).segments]
    assert shifts == ["start", "time", "goal"]
    line = situation.record_line(situation.build(messages).segments[1])
    assert line.startswith("- Part 2 (2026-10-01, ") and "they came back after a pause" in line


def test_a_long_part_with_no_shared_word_is_a_new_topic():
    messages = _long_chat(turns=12)
    assert len(situation.build(messages).segments) > 1
    assert situation.counts(situation.build(messages))["segments"] == len(situation.build(messages).segments)


def test_tool_messages_step_notes_and_empty_ones_are_not_the_situation():
    messages = [_user(WEDDING), {"role": "tool", "content": "Ricorda: il 1 marzo a Roma"},
                {"role": "user", "content": "Ricorda: il 2 marzo a Roma, mia zia", "step_note": True},
                _assistant(""), {"role": "system", "content": "x"}]
    assert [fact.text for fact in situation.build(messages).facts()] == [WEDDING]


# -- the turn block and the self's numbers --------------------------------------------------------------------------

def test_the_turn_block_says_what_is_open_and_is_bounded():
    messages = _long_chat() + [_user("Devo prenotare il treno, dove era il matrimonio?")]
    block = situation.turn_block(messages)
    assert block.startswith(situation.TURN_TITLE) and len(block) <= situation.TURN_NOTE_CHARS
    assert "Still open, your promise" in block and "Me lo segno" in block and "Devo prenotare il treno" in block
    assert situation.turn_block([]) == "" and situation.turn_block([_user("ciao")]) == ""


def test_the_self_gets_numbers_only():
    found = situation.counts(situation.build(_long_chat()))
    assert set(found) == {"segments", "shift", "facts", "promises", "questions"}
    assert all(isinstance(value, (int, str)) for value in found.values()) and found["facts"] == 1
    assert "Lecce" not in str(found) and found["promises"] == 1


# -- the product's gates ----------------------------------------------------------------------------------------------

def _settings(on=True):
    return types.SimpleNamespace(virtual_context=types.SimpleNamespace(situation_model=on))


def test_only_personal_turns_with_the_setting_on():
    owner = types.SimpleNamespace(restricted=False, autonomous=False)
    assert situation.applies(_settings(), owner, coding=False, plan=False)
    assert not situation.applies(_settings(False), owner, coding=False, plan=False)
    assert not situation.applies(_settings(), owner, coding=True, plan=False)
    assert not situation.applies(_settings(), owner, coding=False, plan=True)
    assert not situation.applies(_settings(), types.SimpleNamespace(restricted=True), coding=False, plan=False)
    assert not situation.applies(_settings(), types.SimpleNamespace(autonomous=True), coding=False, plan=False)
    assert situation.applies(_settings(), types.SimpleNamespace(autonomous=True, callback="x"), False, False)
    assert situation.applies(_settings(), types.SimpleNamespace(restricted=True, self_owner=True), False, False)


class _Conversations:
    def __init__(self, messages):
        self.messages = messages

    def list_messages(self, conversation_id):
        return [dict(message) for message in self.messages]


def test_the_turn_note_only_when_the_situation_changed():
    messages = [{**message, "id": f"m{message['seq']}"} for message in _long_chat(turns=0)]
    messages.append({"role": "user", "content": "Ho visto un documentario.", "seq": 3, "id": "m3"})
    services = types.SimpleNamespace(settings=_settings(), conversations=_Conversations(messages))
    owner = types.SimpleNamespace(restricted=False)
    first = situation.for_turn(services, owner, "c1", False, False)
    assert "Me lo segno" in first                                    # the promise is new since the last message
    services.conversations.messages = messages + [{"role": "assistant", "content": "Bello!", "seq": 4, "id": "m4"},
                                                  {"role": "user", "content": "Sulle balene.", "seq": 5, "id": "m5"}]
    assert situation.for_turn(services, owner, "c1", False, False) == ""       # unchanged: the earlier note says it
    assert situation.for_turn(services, owner, "c1", True, False) == ""        # a coding turn: never
    assert situation.counts_for(services, "c1")["promises"] == 1
    services.settings = _settings(False)
    assert situation.for_turn(services, owner, "c1", False, False) == "" and situation.counts_for(services, "c1") is None


def test_a_failure_never_breaks_the_turn():
    broken = types.SimpleNamespace(settings=_settings(), conversations=None)
    assert situation.for_turn(broken, types.SimpleNamespace(), "c1", False, False) == ""
    assert situation.counts_for(broken, "c1") is None


def test_dates_are_the_local_day(monkeypatch):
    # Review 2026-10-29: 23:30 UTC is already the next day in Rome (UTC+1/+2): the record says the local day
    import time

    monkeypatch.setenv("TZ", "Europe/Rome")
    time.tzset()
    try:
        assert situation._date("2026-10-28T23:30:00+00:00") == "2026-10-29"
        assert situation._date("") == "" and situation._date("garbage") == ""
    finally:
        monkeypatch.undo()
        time.tzset()


def test_the_previous_turns_block_comes_from_the_cache_and_the_notes_are_the_same(monkeypatch):
    """PERF1: for_turn (in a worker thread) reuses the block of the previous turn when it was made on the same
    messages; turn after turn the notes are those of a cold cache, with one turn_block per turn instead of two."""
    chat = [{**message, "id": f"m{message['seq']}"} for message in _long_chat(turns=12)]
    services = types.SimpleNamespace(settings=_settings(), conversations=_Conversations([]))
    owner = types.SimpleNamespace(restricted=False)
    ends = [index + 1 for index, message in enumerate(chat) if message["role"] == "user"]
    cold = []
    for end in ends:
        services.conversations.messages = chat[:end]
        situation._cache.clear()
        cold.append(situation.for_turn(services, owner, "c9", False, False))
    calls = []
    real = situation.turn_block
    monkeypatch.setattr(situation, "turn_block", lambda messages: calls.append(len(messages)) or real(messages))
    situation._cache.clear()
    warm = []
    for end in ends:
        services.conversations.messages = chat[:end]
        warm.append(situation.for_turn(services, owner, "c9", False, False))
    assert warm == cold and any(cold)
    assert len(calls) == len(ends)                                   # the previous block was never made again


def test_each_message_is_read_once_and_the_model_is_the_same():
    """PERF1: a message's reading (its cue and fact expressions) is kept: the next turn reads only its new messages,
    and the turn block and the pinned record are those of a cold reading."""
    chat = _long_chat(turns=20, head=[_user(WEDDING), _assistant("Me lo segno, te lo ricordo la settimana prima."),
                                      _user("Mi dici poi come si scrive un discorso?"),
                                      _assistant("Ci penso e te lo dico domani.")])
    chat += [{**_user("Domani provo la torta di mele della nonna."), "seq": len(chat) + 1},
             {**_assistant("Buona idea, con la cannella."), "seq": len(chat) + 2}]
    ends = range(2, len(chat) + 1, 7)
    situation.clear_caches()
    cold = []
    for end in ends:
        situation.clear_caches()
        cold.append((situation.turn_block(chat[:end]), situation.pinned(chat[:end])))
    situation.clear_caches()
    situation.build(chat[:-2])
    before = situation._read.cache_info().misses
    situation.build(chat)
    assert situation._read.cache_info().misses - before == 2                # the two new messages only
    assert [(situation.turn_block(chat[:end]), situation.pinned(chat[:end])) for end in ends] == cold
    assert any(block for block, _ in cold) and any(pins for _, pins in cold)
