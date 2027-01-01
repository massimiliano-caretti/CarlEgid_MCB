"""
Dated plans keep their dates and are never the present before they start (engine/memory/plan_dates.py,
memory.plan_dates / memory.skip_answer_names). The cases: a stay months ahead stored as "the user works at <the place>"
from the
assistant's own question, a plan whose description lost its dates, an index that showed descriptions only.
"""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

from engine.agents.prompts.prompts import memories_section
from engine.memory import plan_dates
from tests.unit.memory.test_self_statements import consolidate

TOLD = date(2026, 11, 17)
MESSAGE = ("l'esame del corso di cucina riguarda i dolci al cucchiaio, mentre ad aprile dovrei "
           "andare a Bergen in un ristorante e preparare i menu di pesce")
PLAN = {"type": "project", "name": "user-bergen-stay", "description": "Stagione a Bergen in un ristorante",
        "content": "Dal 1 aprile al 30 giugno 2027 l'utente andrà a Bergen in un ristorante.",
        "created_at": "2026-10-25T12:00:00+00:00"}


def test_a_month_said_alone_is_a_date_and_an_ambiguous_word_needs_its_year():
    found = [day for day, _ in plan_dates.months("a marzo, in May, mai più, May 2027, marzo 2028", TOLD)]
    assert found == [date(2027, 3, 1), date(2027, 5, 1), date(2028, 3, 1)]


def test_a_plan_is_labelled_with_its_dates_and_its_state():
    assert plan_dates.plan_label(PLAN, date(2026, 11, 24)) == "a plan, 1 Apr 2027 to 30 Jun 2027: not begun yet"
    assert plan_dates.plan_label(PLAN, date(2027, 5, 2)).endswith("in progress")
    assert plan_dates.plan_label(PLAN, date(2027, 7, 2)).endswith("over")
    birthday = {**PLAN, "type": "user", "content": "Il compleanno dell'utente è il 14 settembre."}
    assert plan_dates.plan_label(birthday, date(2026, 11, 24)) == ""          # a fact about him is no plan


def test_an_item_that_lost_its_plans_dates_gets_them_back_only_where_they_belong():
    stay = {"type": "project", "description": "Cucina a Bergen, i menu di pesce",
            "content": "L'utente andrà a Bergen per preparare i menu di pesce."}
    lost = plan_dates.dropped(stay, MESSAGE, TOLD)
    assert lost == [date(2027, 4, 1)]
    fixed = plan_dates.restore(stay, lost, MESSAGE, TOLD)
    assert fixed["description"].endswith("(Apr 2027)") and "When: Apr 2027 (said on 2026-11-17)." in fixed["content"]
    exam = {"type": "project", "description": "Esame del corso di cucina",
            "content": "L'esame del corso di cucina riguarda i dolci al cucchiaio."}
    assert plan_dates.dropped(exam, MESSAGE, TOLD) == []                    # another clause: no date of his plan
    assert plan_dates.dropped(PLAN, MESSAGE, TOLD) == []                      # it keeps its own dates


def test_a_fact_whose_name_only_the_answers_question_said_is_not_the_users():
    item = {"type": "user", "description": "User works at Bergen.", "content": "The user runs a kitchen at Bergen."}
    asked_for = "giovedi possiamo provare altre due ricette con il merluzzo"
    answered = "Ti preparo un elenco di fornitori per la cucina di Bergen?"
    assert plan_dates.names_from_answer(item, asked_for, answered) == "names only the assistant said, not the user"
    assert plan_dates.names_from_answer(item, MESSAGE, answered) == ""            # the user named it
    assert plan_dates.names_from_answer(item, "sì, esatto, proprio lì", answered) == ""   # a confirmation
    rule = {"type": "user", "description": "Answers for Robin", "content": "Robin prefers short answers."}
    asked = "d'ora in avanti usa risposte corte, di due righe al massimo"
    assert plan_dates.names_from_answer(rule, asked, "Certo, Robin! Due righe al massimo.") == ""   # how the assistant calls the user


def test_the_extractor_restores_the_dates_and_refuses_the_assistants_words(services):
    stay = {"name": "user-bergen-project", "type": "project", "description": "Cucina a Bergen, i menu",
            "content": "L'utente andrà a Bergen per preparare i menu di pesce."}
    saved, prompts = consolidate(services, [stay], user=MESSAGE, reply="Che bello!")
    assert plan_dates.PLAN_RULE.strip() in prompts[0]
    assert len(saved) == 1 and "When: Apr 2027" in saved[0]["content"]
    works = {"name": "user-workplace", "type": "user", "description": "User works at Bergen.",
             "content": "The user runs a kitchen at Bergen."}
    saved, _ = consolidate(services, [works], user="giovedi possiamo provare altre due ricette con il merluzzo",
                           reply="Ti preparo un elenco di fornitori per la cucina di Bergen?")
    assert saved == []
    off = SimpleNamespace(plan_dates=False, skip_answer_names=False)
    saved, prompts = consolidate(services, [{**stay, "name": "other-stay"}], user=MESSAGE, reply="Bene", settings=off)
    assert "When:" not in saved[0]["content"] and plan_dates.PLAN_RULE.strip() not in prompts[0]


def test_the_index_and_a_turns_memories_carry_the_plan_and_leave_a_superseded_one_out(services):
    memory = services.long_term_memory
    memory.plan_labels = True
    for name, description, content in (
            ("user-bergen-stay", PLAN["description"], PLAN["content"]),
            ("user-works-there", f"{plan_dates.SUPERSEDED} User works at Bergen.", "The user works at Bergen.")):
        with memory._db.transaction() as conn:
            conn.execute("INSERT INTO memories (id, name, type, description, content, created_at, updated_at, "
                         "user_id) VALUES (?, ?, 'project', ?, ?, '2026-10-25T12:00:00+00:00', "
                         "'2026-10-25T12:00:00+00:00', NULL)", (name, name, description, content))
    index = memory.index_text(None)
    assert "user-bergen-stay - Stagione a Bergen in un ristorante [a plan, 1 Apr 2027 to 30 Jun 2027:" in index
    assert "user-works-there" not in index
    memory.plan_labels = False
    assert "user-works-there" in memory.index_text(None) and "[a plan" not in memory.index_text(None)
    rows = [{**PLAN, "updated_at": PLAN["created_at"]},
            {**PLAN, "name": "gone", "description": f"{plan_dates.SUPERSEDED} x", "updated_at": PLAN["created_at"]}]
    section = memories_section(rows, today=date(2026, 11, 24), plans=True)
    assert "a plan, 1 Apr 2027 to 30 Jun 2027: not begun yet" in section and "### gone" not in section
    assert "a plan" not in memories_section(rows, today=date(2026, 11, 24))
