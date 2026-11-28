"""A question about the work in a coding chat (engine/coding/turn/work_question.py; P2-10 turns30, 2026-10-25)."""

from engine.coding.turn.work_question import is_work_question

# Live follow-ups of the turns30 scenario that got the whole coding turn instead of an answer
LIVE_QUESTIONS = ("Riassumi in tre righe cosa hai cambiato.", "Quale file hai modificato di più?",
                  "C'è un caso limite che non hai coperto?", "Spiegami la modifica principale come a un collega.",
                  "I nomi che hai usato sono coerenti con il resto?", "Ci sono import non più usati?",
                  "What did you change?", "Why did you edit utils.py?", "Are the names you used consistent?")
TASKS = ("Esegui di nuovo i test visibili e dimmi il risultato.", "Rileggi il diff e cerca errori.",
         "Correggi il bug in due.py", "Fix the failing test", "Aggiungi un test e poi spiegami cosa hai fatto?",
         "tests/test_due.py::test_due_on_sunday fallisce. Il test è giusto: correggi billing/due.py",
         "Che ore sono?", "Riassumi cosa hai cambiato\n\ne poi aggiungi i test")


def test_questions_about_the_work_are_recognised():
    assert [text for text in LIVE_QUESTIONS if not is_work_question(text)] == []


def test_requests_to_act_and_other_messages_are_not():
    assert [text for text in TASKS if is_work_question(text)] == []


def test_a_long_message_is_a_task():
    assert not is_work_question("Quale file hai modificato? " + "parola " * 40)
