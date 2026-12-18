"""
Agent review I181 (history, medium findings): a revaluation keeps the table's note that says the currency (lire or
euro) even when the table has more than six notes; a date in the gap of the Gregorian reform, or written in the
calendar no longer / not yet in force in a state, is noted; the Tuscan styles of the year (from 25 March).
"""

from __future__ import annotations

import pytest

from engine.domains.humanities.history import calendars as c
from engine.domains.humanities.history import values


def test_the_currency_note_is_never_cut():
    notes = [f"Nota generale numero {n} della tavola ISTAT" for n in range(8)]
    notes.append("I valori fino al 2001 sono espressi in lire")
    kept = values.key_notes(notes)
    assert len(kept) == 6 and kept[0] == "I valori fino al 2001 sono espressi in lire"


def test_revalue_shows_the_currency_note():
    table = values.CoefficientTable()
    table.coefficients[(1990, 2024)] = 2.0
    table.notes += [f"Nota generale numero {n} della tavola ISTAT" for n in range(8)] + ["Importi in euro dal 2002"]
    result = values.revalue(table, 100.0, 1990, 2024)
    assert result["value"] == 200.0 and "Importi in euro dal 2002" in result["notes"]


def test_the_reform_gap_and_the_calendar_in_force_are_noted():
    gap = c.convert("1582-10-10", "gregorian")
    assert any("never existed in the first states of the reform" in note for note in gap["notes"])
    assert c.convert("1582-10-15", "gregorian")["notes"] == []
    france = c.convert("1582-12-15", "gregorian", None, "francia")
    assert any("never existed in france" in note and "1582-12-20" in note for note in france["notes"])
    london = c.convert("1700-01-10", "gregorian", None, "England")
    assert any("still used the Julian calendar" in note and "1752-09-14" in note for note in london["notes"])
    rome = c.convert("1600-01-10", "julian", None, "italia")
    assert rome["in_force"] == "gregorian" and any("no longer used the Julian calendar" in n for n in rome["notes"])
    assert c.convert("1752-09-02", "julian", None, "Inghilterra")["notes"] == []        # the last Julian day


@pytest.mark.parametrize("written, style, modern", [
    ("1500-03-01", "stile fiorentino", "1501-03-01"),     # before 25 March: the Florentine year is one behind
    ("1500-03-25", "florentine", "1500-03-25"),           # from 25 March the numbers agree
    ("1500-05-01", "stile pisano", "1499-05-01"),         # from 25 March the Pisan year is one ahead
    ("1500-03-24", "pisan", "1500-03-24"),
    ("1700-01-10", "fiorentino", "1701-01-10"),           # after 1582 on the Gregorian calendar (Italy)
])
def test_tuscan_styles_of_the_year(written, style, modern):
    calendar = "gregorian" if modern > "1582-10-15" else "julian"
    result = c.convert(written, style, [calendar, style])
    assert result["results"][calendar] == modern
    assert result["results"][c.normalise_calendar(style)].startswith(written)     # and back
    assert c.convert(modern, calendar, [style])["results"][c.normalise_calendar(style)].startswith(written)


def test_a_tuscan_date_in_the_italian_gap_does_not_exist():
    with pytest.raises(c.CalendarError, match="did not exist in Italy"):
        c.convert("1582-10-10", "florentine")
    assert c.show(c.from_jdn(c.julian_to_jdn(1501, 3, 1), "florentine"), "florentine") == "1500-03-01 (stile fiorentino)"
