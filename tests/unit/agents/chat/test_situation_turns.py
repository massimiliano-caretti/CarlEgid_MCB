"""
The situation model through the real ChatRunner (TODO_PERSONALITY R15.1; engine/agents/virtual_context/situation.py,
transcripts.prepare_summary, turn_phases/context.py; virtual_context.situation_model, off by default), with a fake model
and a FAKE SUMMARISER THAT DROPS the key fact, as the product's qwen3.5:4b summary did in the Wave 0 pilot
(2026-10-19: a 466-turn chat, the sister's wedding date and place told at the start were lost, the model answered
that they were never mentioned):

  - on: a 60-turn chat over a small num_ctx keeps the wedding fact (date and place), its promise and its open
    question in the stable prompt next to the lossy summary; the turn note says what is still open; the next turn
    keeps the same system prompt (the record changes only when the window's cut moves);
  - off (the default): the record is never built, the prompt carries only the lossy summary (the pilot's failure)
    and the turn note has no situation;
  - a network user's turn: nothing.
"""

from __future__ import annotations

import asyncio

from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
from engine.agents.virtual_context import situation
from engine.llm.catalogue.model_registry import ModelInfo
from tests.unit.llm.context.test_turn_prefix_extension import MODEL, RecordingModel, drain, offline

WEDDING = ("Prima di tutto ti segno una cosa importante: il matrimonio di mia sorella Giulia è il 14 giugno a Lecce, "
           "e tocca a me fare il discorso.")
PROMISE = "Che bello! Me lo segno: 14 giugno, a Lecce, e il discorso lo fai tu."
QUESTION = "Secondo te quanto deve durare un discorso di nozze?"
DEFERRAL = "Non sono sicuro, ci penso e ti faccio sapere con qualche esempio."
LOSSY_SUMMARY = "- Hanno parlato del supermercato, della cucina da ridipingere e del browser lento."
FILLER = [
    "Oggi al supermercato c'era una fila lunghissima, ho aspettato quasi venti minuti alla cassa con il carrello pieno "
    "e una signora davanti a me che pagava tutto in monetine, una per una, senza nessuna fretta.",
    "Sto pensando di ridipingere la cucina, ma non so se scegliere un verde salvia o un bianco caldo; il legno dei "
    "mobili è chiaro e la finestra dà a nord, quindi entra poca luce diretta anche d'estate.",
    "Il browser ultimamente è lentissimo quando apro tante schede, soprattutto con le pagine piene di video e "
    "pubblicità; ho provato a riavviare ma dopo mezz'ora torna tutto come prima.",
]
ANSWER = ("Capisco, sono cose che capitano spesso; con un po' di pazienza e qualche piccolo accorgimento di solito si "
          "trova una soluzione comoda senza spendere troppo tempo.")


def _chat(services, monkeypatch, on: bool, turns: int = 60):
    services.settings.virtual_context.situation_model = on
    recorder = RecordingModel([])
    offline(services, ModelInfo(name=MODEL, capabilities=["tools"], context_length=65536), recorder, num_ctx=8192)
    summaries: list[int] = []

    async def lossy_summary(conversation_id, dropped, *args, **kwargs):      # drops the key fact, as the pilot's
        if not kwargs.get("wait"):                                         # the turn start (not post_turn's update)
            summaries.append(len(dropped))
        return LOSSY_SUMMARY if dropped else ""

    async def no_summary(*args, **kwargs):
        return False

    monkeypatch.setattr(services.short_term_memory, "summary_for", lossy_summary)
    monkeypatch.setattr(services.short_term_memory, "prepare_next", no_summary)
    cid = services.conversations.create_conversation()["id"]
    for role, text in (("user", WEDDING), ("assistant", PROMISE), ("user", QUESTION), ("assistant", DEFERRAL)):
        services.conversations.add_message(cid, role, text)
    for index in range(turns):
        services.conversations.add_message(cid, "user", FILLER[index % len(FILLER)])
        services.conversations.add_message(cid, "assistant", ANSWER)
    return recorder, cid, ChatRunner(services), summaries


def _turn(runner, cid, text, **kwargs):
    events = asyncio.run(drain(runner.stream_turn(ChatTurnRequest(conversation_id=cid, message=text, model=MODEL,
                                                                  language="it", verification="off", **kwargs))))
    assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "error"]
    return events


def _step(recorder) -> list[dict]:
    return recorder.of("step")[-1]["messages"]


def _request(messages: list[dict], text: str) -> str:
    """The person's message of the turn with its turn note (a recall step note may follow it)."""
    return next(str(m["content"]) for m in reversed(messages)
                if text in str(m["content"]) and not str(m["content"]).startswith("[Recalled"))


def _calls(monkeypatch) -> list[int]:
    built: list[int] = []
    original = situation.build

    def counting(messages):
        built.append(len(messages))
        return original(messages)

    monkeypatch.setattr(situation, "build", counting)
    return built


def test_on_the_wedding_fact_survives_the_lossy_summary(services, monkeypatch):
    recorder, cid, runner, summaries = _chat(services, monkeypatch, on=True)
    _turn(runner, cid, "Ok, torniamo alla cosa importante: dove e quando è il matrimonio? Devo prenotare il treno.")
    messages = _step(recorder)
    system = messages[0]["content"]
    assert summaries and summaries[-1] > 4                           # the start of the chat left the window
    assert WEDDING not in [m["content"] for m in messages[1:]]       # ...and is not among the kept messages
    assert LOSSY_SUMMARY in system and situation.PINNED_TITLE in system
    assert system.index(situation.PINNED_TITLE) > system.index(LOSSY_SUMMARY)   # after the summary, its heading
    assert WEDDING in system and "14 giugno" in system and "Lecce" in system
    assert PROMISE[12:] in system and QUESTION in system             # the promise and the open question kept
    note = _request(messages, "Ok, torniamo")             # the turn note rides on the person's message
    assert situation.TURN_TITLE in note and "Me lo segno" in note and QUESTION[:40] in note
    assert situation.TURN_TITLE not in system                        # per-turn content never in the stable part


def test_on_the_stable_prompt_changes_only_when_the_cut_moves(services, monkeypatch):
    recorder, cid, runner, summaries = _chat(services, monkeypatch, on=True)
    asked = ["Ok, dove e quando è il matrimonio?", "E il vestito, secondo te, meglio blu o grigio?",
             "Va bene, grazie.", "Domani ti racconto come è andata la prova del vestito.", "Ciao.", "Ancora una cosa."]
    systems, notes = [], []
    for text in asked:
        _turn(runner, cid, text)
        systems.append(_step(recorder)[0]["content"])
        notes.append(_request(_step(recorder), text))
    pairs = list(zip(summaries, systems))
    same_cut = [index for index in range(1, len(pairs)) if pairs[index][0] == pairs[index - 1][0]]
    assert same_cut                                                  # at least two turns with the same cut
    for index in same_cut:                                           # same dropped part = byte-identical prefix
        assert systems[index] == systems[index - 1]
    assert all(WEDDING in system for system in systems)
    blocks = [note[note.index(situation.TURN_TITLE):] for note in notes if situation.TURN_TITLE in note]
    assert 1 <= len(blocks) < len(notes)                             # a situation note only when it changed...
    assert all(before != after for before, after in zip(blocks, blocks[1:]))   # ...never the same one twice


def test_off_the_record_is_never_built_and_the_fact_is_lost(services, monkeypatch):
    built = _calls(monkeypatch)
    recorder, cid, runner, summaries = _chat(services, monkeypatch, on=False)
    # (worded so the virtual context's automatic recall finds no rare word of the archive: the pilot's case)
    _turn(runner, cid, "Ok, dove e quando è il matrimonio? Devo prenotare il treno.")
    messages = _step(recorder)
    system = messages[0]["content"]
    assert built == [] and summaries                                 # nothing of the situation model ran
    assert LOSSY_SUMMARY in system and situation.PINNED_TITLE not in system
    assert "14 giugno" not in "\n".join(str(m["content"]) for m in messages)   # the pilot's failure, reproduced
    assert situation.TURN_TITLE not in _request(messages, "Ok, dove")


def test_on_the_same_question_now_has_the_fact(services, monkeypatch):
    recorder, cid, runner, _ = _chat(services, monkeypatch, on=True)
    _turn(runner, cid, "Ok, dove e quando è il matrimonio? Devo prenotare il treno.")
    assert "14 giugno" in _step(recorder)[0]["content"]


def test_a_closed_gate_gets_nothing(services, monkeypatch):
    built = _calls(monkeypatch)
    recorder, cid, runner, _ = _chat(services, monkeypatch, on=True, turns=4)
    monkeypatch.setattr(situation, "applies", lambda *args: False)   # coding / plan / network: test_situation.py
    _turn(runner, cid, "Dove è il matrimonio?")
    assert built == [] and situation.TURN_TITLE not in _request(_step(recorder), "Dove")
