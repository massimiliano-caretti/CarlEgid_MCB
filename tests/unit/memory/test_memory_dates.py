"""Weekdays in the memories (live 2026-10-24, a Saturday: "sabato prossimo" saved as Saturday October 25, a Sunday)."""

from __future__ import annotations

from datetime import date

from engine.memory.memory_dates import calendar, fix_weekdays, today_line

TODAY = date(2026, 10, 24)


def test_the_prompt_gets_the_weekday_and_the_next_days():
    assert today_line(TODAY) == "Saturday 24 October 2026 (2026-10-24)"
    assert calendar(TODAY).startswith("Sun 25 Oct, Mon 26 Oct") and "Sat 31 Oct" in calendar(TODAY)


def test_a_weekday_that_contradicts_its_date_moves_the_date():
    fixed, changes = fix_weekdays("User will leave Oxford on Saturday (October 25, 2026).", TODAY)
    assert fixed == "User will leave Oxford on Saturday (October 31, 2026)." and len(changes) == 1
    assert fix_weekdays("Partirà sabato 25 ottobre 2026", TODAY)[0] == "Partirà sabato 31 ottobre 2026"


def test_agreeing_past_and_far_dates_are_kept():
    for text in ("Documentation due Wednesday, October 28, 2026.", "riunione lunedi 26 ottobre", "Sunday 25 October",
                 "on Friday, 3 January", "Friday 23 October 2026"):
        assert fix_weekdays(text, TODAY) == (text, [])
