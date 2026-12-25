"""
In a coding turn a need, a rule or a malfunction stated about the code asks for a change
(engine/agents/intent/code_action.py, detectors.action_of(..., coding=True)); real questions stay questions, and outside
coding turns nothing changes.
"""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from engine.agents.intent import detectors as D
from engine.agents.intent.builder import build_contract
from engine.agents.intent.code_action import code_action
from engine.coding.verification import no_change

CHANGES = [
    "Serve una funzione che calcoli la media mobile in stats.py",
    "I need a CLI flag --json for report.py",
    "We need pagination on GET /items",
    "mean() should ignore None",
    "La funzione media deve ignorare i None",
    "Non funziona il pulsante salva",
    "Rifattorizza orders.py",
    "Send an email when an order ships: implement it in notify.py",
    "Post comments must be sorted by date, fix list_comments",
    "Pubblica un evento quando l'ordine viene creato (events.py)",
    "Send an email when an order ships",
    "Manda una mail quando l'ordine parte",
    "How do I run it? Also fix the off by one in pager.py",
    "Vorrei un comando per esportare in CSV",
    "Il totale delle fatture è sbagliato",
    "Users see duplicated rows",
    "L'export CSV perde l'ultima riga",
    "Serve la paginazione su GET /items",
    "Ci vorrebbe un indice sulla tabella ordini",
    "Ho bisogno di un filtro per data in orders.py",
    "The parser must accept empty input",
    "Le date vanno ordinate dalla più recente",
    "Il login non deve accettare password vuote",
    "There should be a retry on timeouts",
    "I'd like the report sorted by name",
    "Use pathlib instead of os.path in paths.py",
    "Usa pathlib in paths.py",
    "Return None from get() for a missing key",
    "Fix the parser and push",
    "Email validation should reject addresses without a domain",
    "When the list is empty, mean() should return 0",
    "Se la lista è vuota mean() deve restituire 0",
    "We need to support Python 3.13",
    "Manca il test per la valuta",
    "Puoi correggerlo?",
    "Can you add a cache?",
    "Il bottone va spostato a destra",
    "Move the helpers to utils.py",
    "Non torna il totale del carrello",
    "Non toccare config.py, il resto va rifattorizzato",
    "Vorrei che total() ignorasse i None",
    "Document the retry policy in README.md",
    "Il codice è corretto ma lento, rendilo più veloce",
    "The queue breaks: with size 2, push 1 2 3, then read them all. Fix it.",
    "- I need an index on orders.date\n- the export must include the header",
]
NO_CHANGES = [
    "What does mean() do?",
    "Do we need pagination?",
    "Dovrei usare redis?",
    "Should I use redis?",
    "Serve davvero un indice qui?",
    "A cosa serve questa funzione",
    "A cosa serve questa funzione?",
    "Ho bisogno di capire come funziona il parser",
    "I need to understand the parser",
    "I need help",
    "I need you to explain the parser",
    "Vorrei sapere cosa fa total()",
    "Vorrei un consiglio sulla struttura del progetto",
    "I think we should use redis",
    "Forse dovremmo usare redis",
    "Send an email to Bob with the report",
    "Send me an email when you are done",
    "Push the branch to origin",
    "Deploy the app when the tests pass",
    "Pubblica la release su GitHub",
    "Upload dist/app.js to the server",
    "Explain how the cache layer works",
    "The answer should be short",
    "La risposta deve essere breve",
    "Non serve una cache",
    "Thanks, it works",
    "Ok grazie",
    "Why should mean() ignore None?",
    "Perché media deve ignorare i None?",
    "Cosa deve fare la funzione media",
    "Does the parser need a lock?",
    "Is the total wrong?",
    "Propose a design: the parser must accept empty input",
    "Tell me which tests must pass",
    "Mostrami i test che devono passare",
    "Use short sentences",
    "Usa l'italiano",
    "Mi chiedo se serve un indice",
    "I wonder if we need an index",
    "This should work",
    "I need to know which tests must pass",
    "Controlla se il totale è sbagliato",
    "Check if users see duplicated rows",
    "Dimmi perché il totale è sbagliato",
    "Dimmi se il totale è sbagliato",
    "What is the purpose of the flag --json?",
    "Hello",
]


@pytest.mark.parametrize("text", CHANGES)
def test_a_change_of_the_code(text):
    assert D.action_of(text, coding=True) in (D.MODIFY, D.CREATE)


@pytest.mark.parametrize("text", NO_CHANGES)
def test_a_question_an_explanation_or_a_real_outside_act_stays_what_it_was(text):
    assert D.action_of(text, coding=True) == D.action_of(text)
    assert D.action_of(text, coding=True) not in (D.MODIFY, D.CREATE)


@pytest.mark.parametrize("text, action", [
    ("I need a table for four on Friday", D.ANSWER), ("Serve una giacca per stasera", D.ANSWER),
    ("Send an email when the parcel ships", D.ACT_OUTSIDE), ("Il totale delle fatture è sbagliato", D.ANSWER),
])
def test_outside_a_coding_turn_nothing_changes(text, action):
    assert D.action_of(text) == action
    assert build_contract(text, coding=False).action == action


def test_the_contract_of_a_coding_turn_and_the_empty_diff_check_read_it():
    text = "mean() should ignore None"
    assert build_contract(text, coding=True).action == D.MODIFY
    context = SimpleNamespace(plan_mode=False, read_only_request=False, project_root="/x")
    for intent in (build_contract(text, coding=True), None):
        assert no_change.change_requested(SimpleNamespace(_ctx=context, intent=intent, echo_request=text))
    question = SimpleNamespace(_ctx=context, intent=None, echo_request="What does mean() do?")
    assert not no_change.change_requested(question)


@pytest.mark.parametrize("unit", ["send ", "send, ", "i need ", "a should ", "a ", "x() ", "in a ", "va ", "serve ",
                                  "word, ", "a", "post a b ", "\n", "in a.b/", "- ", "email in x.py "])
def test_long_requests_are_read_in_linear_time(unit):
    text = unit * (50000 // len(unit))
    started = time.perf_counter()
    code_action(text)
    assert time.perf_counter() - started < 3.0
