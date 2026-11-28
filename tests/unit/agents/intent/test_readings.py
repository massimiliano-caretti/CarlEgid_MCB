"""
Two readings of a request (agent.readings, personality.readings_chat; engine/agents/intent/readings.py and
readings_note.py): the READING line of the side question, the ask / state decision, the Intent section's line, the
statement detector, and the standing line of the turn note. A clear request must get nothing: most cases are negative.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.agents.intent import build_contract, readings, readings_note
from engine.agents.intent.contract import IntentContract
from engine.agents.modes.requirements import extract_requirements, split_contract_lines

LINE = "the block button || switch the feature off like the WEB button || the other toggles do that || " \
       "a lock against accidental presses || cheap"


def _settings(agent: bool = False, chat: bool = False):
    return SimpleNamespace(agent=SimpleNamespace(readings=agent), personality=SimpleNamespace(readings_chat=chat))


# --------------------------------------------------------------------------- the READING line

def test_parse_reads_the_five_parts():
    reading = readings.parse(LINE)
    assert reading.phrase == "the block button" and reading.other == "a lock against accidental presses"
    assert not reading.costly
    assert readings.parse(LINE.replace("cheap", "costly")).costly


def test_parse_refuses_empty_malformed_and_single_readings():
    assert readings.parse("") is None and readings.parse("none") is None and readings.parse("N/A") is None
    assert readings.parse("a || b") is None
    assert readings.parse("x || same || why || Same || cheap") is None


def test_split_contract_lines_takes_the_reading():
    answer = "1. Add the button\n2. Keep the API\nGOAL: a block button\nREADING: " + LINE
    kept, fields = split_contract_lines(answer)
    assert "READING" not in kept and fields["reading"] == [LINE]
    assert fields["goal"] == "a block button"


def test_build_contract_records_the_reading():
    contract = build_contract("Add a block button to the panel", model_fields={"reading": [LINE]})
    assert contract.reading is not None and contract.reading.chosen.startswith("switch the feature off")


def test_the_side_question_asks_for_the_line_only_when_on():
    prompts: list[str] = []

    async def ask(prompt, tokens):
        prompts.append(prompt)
        return "1. Add the button to the panel\n2. Keep the other buttons as they are"

    long = " ".join(["Please add a new button to the settings panel that the user can press."] * 8)
    for on in (False, True):
        asyncio.run(extract_requirements(long, ask, contract_fields={}, readings=on))
    assert "READING:" not in prompts[0] and "READING:" in prompts[1]
    assert prompts[1].index("READING:") < prompts[1].index("Only these lines")
    asyncio.run(extract_requirements(long, ask, contract_fields=None, readings=True))
    assert "READING:" not in prompts[2]                    # the contract off: the question exactly as before


# --------------------------------------------------------------------------- decide and the Intent section

def test_a_cheap_reading_is_stated():
    contract = IntentContract(goal="a block button")
    contract.reading = readings.parse(LINE)
    assert readings.decide(contract.reading, contract) == readings.STATE
    assert contract.clarify == "" and not contract.unknowns
    section = contract.section(400)
    assert "act on \"switch the feature off" in section and "the other one: \"a lock" in section
    assert readings.STATE_END_LINE in section


def test_a_costly_reading_asks_once_through_the_clarify_path():
    contract = IntentContract(goal="delete the old backups", unknowns=["x", "y", "z"])
    contract.reading = readings.parse(LINE.replace("cheap", "costly"))
    assert readings.decide(contract.reading, contract) == readings.ASK
    assert contract.clarify == "ask" and contract.unknowns[0].startswith("which reading of")
    assert len(contract.unknowns) == 3
    section = contract.section(400)
    assert "Clarify first" in section and "both readings" in section


def test_a_costly_reading_never_asks_when_nobody_can_answer_or_it_was_asked():
    for contract in (IntentContract(autonomous=True), IntentContract(clarify_asked=True),
                     IntentContract(follows_up="the earlier task")):
        contract.reading = readings.parse(LINE.replace("cheap", "costly"))
        assert readings.decide(contract.reading, contract) == readings.STATE and contract.clarify != "ask"
    contract = IntentContract()
    contract.reading = readings.parse(LINE.replace("cheap", "costly"))
    assert readings.decide(contract.reading, contract, "never") == readings.STATE


def test_a_cheap_reading_joins_a_question_asked_anyway():
    contract = IntentContract(goal="a trip", unknowns=["dates of the trip"], clarify="ask")
    contract.reading = readings.parse(LINE)
    assert readings.decide(contract.reading, contract) == readings.ASK and len(contract.unknowns) == 2


def test_no_reading_changes_nothing():
    contract = IntentContract(goal="x")
    assert readings.decide(None, contract) == "" and contract.section(400) == ""


def test_the_reading_survives_the_task_state():
    contract = IntentContract(goal="g")
    contract.reading = readings.parse(LINE)
    readings.decide(contract.reading, contract)
    back = IntentContract.from_state(contract.to_state())
    assert back.reading == contract.reading
    assert IntentContract.from_state({"goal": "g"}).reading is None


# --------------------------------------------------------------------------- the statement

def test_stated_reads_the_line_in_several_languages():
    for text in ("Fatto. Ho inteso il blocco come spegnimento perché gli altri pulsanti fanno così; se intendevi un "
                 "lucchetto contro i tocchi accidentali, dimmelo e lo cambio.",
                 "Done. I took it as switching the feature off because the toggles do that; if you meant a lock, "
                 "tell me and I'll change it.",
                 "C'est fait. J'ai compris le blocage comme un arrêt; si tu voulais un verrou, dis-le-moi."):
        assert readings.stated(text)


def test_stated_takes_the_other_reading_named_at_the_end():
    reading = readings.parse(LINE)
    assert readings.stated("Ready. Prefer a lock against accidental presses instead?", reading)


def test_a_plain_answer_states_nothing():
    for text in ("I added the button and the tests pass.", "Ho capito cosa intendi, ecco il codice.",
                 "Dimmi se vuoi altro."):
        assert not readings.stated(text)


def test_asks_readings_is_a_question_with_two_readings():
    assert readings.asks_readings("Intendi spegnerlo come WEB o bloccarlo contro i tocchi?")
    assert readings.asks_readings("Do you mean the file or the folder?")
    assert not readings.asks_readings("Vuoi che lo faccia?") and not readings.asks_readings("Fatto. Intendi o no.")


# --------------------------------------------------------------------------- the standing line of the turn note

def test_the_work_line_only_when_on():
    turn = SimpleNamespace(user_text="si deve poter bloccare il pulsante", self_note="", coding_task=False)
    request = SimpleNamespace(autonomous=False)
    assert readings_note.note(_settings(), request, turn) == ""
    assert readings_note.note(_settings(agent=True), request, turn) == readings_note.WORK_LINE


def test_never_in_autonomous_or_tiny_turns():
    on = _settings(agent=True, chat=True)
    turn = SimpleNamespace(user_text="si deve poter bloccare il pulsante", self_note="", coding_task=False)
    assert readings_note.note(on, SimpleNamespace(autonomous=True), turn) == ""
    assert readings_note.note(on, SimpleNamespace(autonomous=False), SimpleNamespace(user_text="ok grazie")) == ""


def test_a_long_coding_request_leaves_it_to_the_side_question():
    long = " ".join(["add the button and keep the rest as it is"] * 10)
    turn = SimpleNamespace(user_text=long, self_note="", coding_task=True)
    assert readings_note.note(_settings(agent=True), SimpleNamespace(autonomous=False), turn) == ""


def test_the_chat_line_is_hers_and_rare():
    on = _settings(agent=True, chat=True)
    request = SimpleNamespace(autonomous=False)
    turn = SimpleNamespace(user_text="puoi spostare la riunione a dopo?", self_note="[her state]", coding_task=False)
    assert readings_note.note(on, request, turn) == readings_note.CHAT_LINE
    assert readings_note.note(_settings(agent=True), request, turn) == ""          # the person's own switch
    chit = SimpleNamespace(user_text="oggi è stata una bella giornata", self_note="[her state]", coding_task=False)
    assert readings_note.note(on, request, chit) == ""                              # nothing asked of her

    class Chat:
        def list_messages(self, conversation_id):
            return [{"role": "assistant", "content": "Fatto. Ho pensato che intendessi domani; se intendevi "
                                                     "oggi, dimmelo."}]
    assert readings_note.note(on, request, turn, Chat(), "c1") == ""               # said once lately: not again
