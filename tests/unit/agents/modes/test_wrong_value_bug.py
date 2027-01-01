"""A bug reported as a wrong value (actual against expected) is a bug task; a change asked the same way is not."""

import pytest

from engine.agents.modes.debug_mode import is_bug_task
from engine.agents.modes.debug_mode.wrong_value import reports_wrong_value


@pytest.mark.parametrize("text", [
    "apply_discount(200, 10) returns 190, it should be 180. Fix it.",                   # proof trial 2026-12-12
    "clamp(5, 10, 0) returns 10 instead of 5. Fix rangeutil/clamp.py.",
    "is_valid('') returns True, it should return False",
    "format_price(3) prints '3.0' but should print '3.00'",
    "total() gives 46.40 instead of 50.90",
    "a 50.00 € cart (plus 5.90 € shipping) is charged 46.40 € instead of 50.90 €",
    "parse(\"XIV\") returns Some(16) instead of Some(14)",
    "a row dated 04/03/2024 is counted under 2024-04 instead of 2024-03",
    "slugify('A B') returns 'a-b-' instead of 'a-b'",
    "expected 180 got 190",
    "expected 180, but got 190 from apply_discount",
    "got 190, expected 180",
    "assertion: expected:<5> but was:<3>",
    "apply_discount(200, 10) restituisce 190, dovrebbe essere 180. Correggilo.",
    "restituisce 190, dovrebbe essere 180",
    "il totale viene 190 invece di 180",
    "calcola 2,25 € anziché 2,26 €",
    "atteso 180, ottenuto 190",
    "mi aspettavo 180 ma ottengo 190",
    "imponibile 10,25 € con IVA al 22% deve dare\nIVA 2,26 € (arrotondamento commerciale) ma il programma\ncalcola 2,25 €.",
])
def test_wrong_value_is_a_bug_task(text):
    assert reports_wrong_value(text)
    assert is_bug_task(text)


@pytest.mark.parametrize("text", [
    "Use pathlib instead of os.path in utils.py",
    "Change the default port to 8080 instead of 8000",
    "Make total() return 0 instead of None for an empty cart",
    "Add a function that returns 5 instead of raising",
    "Write a function that returns 1 if x > 0, it should be fast",
    "Set the timeout to 30 s instead of 10 s",
    "Get the first 5 items instead of 3",
    "Make sure the limit is 20 instead of 10",
    "Add a field that is 0 by default; it must be 0 to 100",
    "Write a test: expected 5 when x is 2",
    "The function should return 5 for input 2 and 7 for input 3",
    "Sort the list in descending order rather than ascending",
    "Return 'ok' instead of 'OK' from status()",
    "Add an optional `discount_pct` field to orders.model.Order (default 0, a percentage from 0 to 100) and apply it",
    "Rename the function `dist_km` to `distance_km` everywhere in the project. No alias for the old name.",
    "Usa 4 spazi invece di 2 per l'indentazione",
    "Imposta il timeout a 30 invece di 10",
    "Fai in modo che restituisca 0 invece di None",
    "Aggiungi una funzione che restituisce la somma di una lista",
    "",
])
def test_a_change_or_a_feature_is_not_a_wrong_value(text):
    assert not reports_wrong_value(text)
    assert not is_bug_task(text)
