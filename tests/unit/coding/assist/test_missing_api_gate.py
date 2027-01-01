"""Names the API card found not to exist are an error, and the turn cannot end while the code still uses them
(a removed function wrapped in try/except: the tests are green and nothing is ever computed)."""

from pathlib import Path
from types import SimpleNamespace

from engine.coding.assist.loop_hooks import _written_code_problems, missing_api_names, missing_api_warning

CARD = ("[API card: installed signatures of the names this edit uses]\n"
        "- numpy.product: DOES NOT EXIST in numpy 2.5.3 (removed or renamed in this version: ...)\n"
        "- cv2 5.0.0.93  resize(src, dsize)\n"
        "- lodash.chunkk: NOT FOUND in the type declarations of lodash 4.17 - check the name\n")


def test_the_missing_names_are_read_from_the_card_and_called_an_error():
    assert missing_api_names(CARD) == {"numpy.product", "lodash.chunkk"}
    assert missing_api_names("") == set() and missing_api_names(None) == set()
    warning = missing_api_warning({"numpy.product"})
    assert warning.startswith("ERROR") and "numpy.product" in warning and "try/except" in warning


def test_the_turn_end_gate_blocks_while_the_code_still_uses_them(tmp_path):
    path = tmp_path / "engine.py"
    path.write_text("import numpy\ntry:\n    c = numpy.product([2, 3])\nexcept Exception as e:\n    c = None\n")
    session = SimpleNamespace(missing_api={path: {"numpy.product"}}, root=tmp_path)
    problems = _written_code_problems(session, [(path, None)])
    assert any("product" in p for p in problems)
    assert any("broad except" in p for p in problems)
    # fixed: the name only in a comment, the error handled
    path.write_text("import numpy\n# product was removed in NumPy 2\ntotal = numpy.prod([2, 3])\n")
    assert _written_code_problems(session, [(path, None)]) == []


def test_files_gone_or_unreadable_are_skipped(tmp_path):
    session = SimpleNamespace(missing_api={}, root=tmp_path)
    assert _written_code_problems(session, [(Path(tmp_path / "gone.py"), "x = 1\n")]) == []
