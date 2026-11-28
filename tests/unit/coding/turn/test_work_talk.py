"""
Talk about one's own work in a person's chat (engine/coding/turn/work_talk.py): the live case of 2026-11-22, a
first-person statement about the owner's work with the word "coding" in it, became a coding task (effort
"code_change", complex-task mode, code tools, no self note). In a person's chat such a statement is talk; a request
(a question, an action asked of her, something concrete to work on) stays a coding request exactly as before.
"""

from __future__ import annotations

import pytest

from engine.agents.strategy.difficulty import estimate_difficulty
from engine.coding.turn.task_detection import is_coding_request
from engine.coding.turn.work_talk import coding_request, is_work_talk

# A first-person statement of the speaker's work (neutral rewrite of the live message, and its kind)
STATEMENT = ("in questo momento sto risolvendo alcuni problemi legati alla ai locale per il coding con lora "
             "ed un piccolo modello di huggingface")


@pytest.mark.parametrize("text", [
    STATEMENT,
    "sono ancora impegnato con il debug del mio programma, una giornata lunga",      # a man speaking
    "sono ancora impegnata con il debug del mio programma, una giornata lunga",      # a woman speaking
    "oggi ho passato la giornata a fare refactoring del backend",
    "I'm working on a coding project with a small model all evening",
    "I spent the day debugging my pipeline",
])
def test_a_statement_about_ones_own_work_is_talk(text):
    assert is_coding_request(text) is True                     # the keyword rules alone: a code task
    assert is_work_talk(text) is True
    assert coding_request(text, person=True) is False           # in a person's chat: talk


@pytest.mark.parametrize("text", [
    "sto risolvendo problemi di coding con lora, puoi aiutarmi?",
    "sto facendo debug: guarda il file train.py",
    "sto lavorando al coding, correggi l'errore nel mio script",
    "sto lavorando su ~/progetti/lora/train_lora.py",
    "I'm debugging my code, can you check it",
    "I'm stuck on this coding problem, help me",
    "programmazione: scrivi una funzione che ordina una lista",            # no first-person statement at all
    "```python\nprint(1)\n``` sto provando questo",
])
def test_a_request_stays_a_coding_request(text):
    assert is_work_talk(text) is False
    assert coding_request(text, person=True) == is_coding_request(text)


def test_outside_a_persons_chat_and_with_a_folder_open_nothing_changes():
    assert coding_request(STATEMENT, person=False) is True
    assert coding_request(STATEMENT, project_open=True, person=True) is True     # the folder's own detector decides


def test_the_effort_of_work_talk_in_a_persons_chat_is_a_conversation():
    before = estimate_difficulty(STATEMENT)
    assert before.coding and before.reason == "code_change"     # the live misreading: a complex code task
    decision = estimate_difficulty(STATEMENT, person_chat=True)
    assert not decision.coding and decision.reason not in ("code_change", "code_question", "bug_fix")


def test_an_earlier_work_statement_does_not_make_the_next_message_a_code_task():
    history = [{"role": "user", "content": STATEMENT}, {"role": "assistant", "content": "Che bello, raccontami."}]
    text = "sì, è una cosa lunga ma mi piace parecchio"
    assert estimate_difficulty(text, history=history).coding is True            # the keyword rules: code before
    assert estimate_difficulty(text, history=history, person_chat=True).coding is False
