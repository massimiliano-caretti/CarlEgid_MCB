"""
Agent review I181 (history, medium finding): a revaluation keeps the table's note that says the currency (lire or
euro) even when the table has more than six notes.
"""

from __future__ import annotations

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
