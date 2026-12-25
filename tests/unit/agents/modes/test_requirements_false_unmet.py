"""
Requirements reported "not met" although they were (rematch traces of 2026-12-23..25: 23 false lines, each one a fix
round of the final gate): a class that only gained a base, a folder nothing may change in read as "change nothing",
a test or a docstring that quotes round(2.255, 2) read as a float conversion. The true ones stay unmet.
"""

from __future__ import annotations

from engine.agents.modes import requirements as R
from engine.agents.modes.requirements_check import TurnFacts, added_code, check_deterministic, removed_signatures


def status(text, **facts):
    requirements = R.deterministic_requirements(text)
    item = requirements.items[-1]
    assert check_deterministic(item, TurnFacts(**facts), requirements)
    return item


def diff_of(path, *lines):
    return f"--- a/{path}\n+++ b/{path}\n@@ -1,9 +1,9 @@\n" + "\n".join(lines) + "\n"


def test_a_class_that_gains_a_base_keeps_its_api():
    diff = diff_of("shapes/models.py", "-class Circle:", "+class Circle(Shape):", "-    def area(self):",
                   "+    def area(self) -> float:", "-class Box(object):", "+class Box:")
    assert removed_signatures(diff) == []
    item = status("The public API must not change.", changed_files=["shapes/models.py"], diff=diff)
    assert item.kind == R.KEEP_API and item.status == R.MET


def test_a_lost_base_a_renamed_class_and_a_new_parameter_change_the_api():
    diff = diff_of("m.py", "-class Circle(Shape):", "+class Circle:", "-class Box:", "+class Crate:",
                   "-def area(x):", "+def area(x, unit):")
    assert removed_signatures(diff) == ["Circle", "Box", "area"]


def test_a_folder_not_to_modify_protects_that_folder_only():
    text = "Fix the code in slugkit. Do not modify anything under tests/."
    fine = status(text, changed_files=["slugkit/slug.py"])
    assert fine.kind == R.PROTECTED and fine.files == ["tests/"] and fine.status == R.MET
    assert status(text, changed_files=["slugkit/slug.py", "tests/test_slug.py"]).status == R.UNMET
    assert status(text, changed_files=["./tests/data/a.json"]).status == R.UNMET
    assert status("Non modificare nulla in tests/.", changed_files=["tests/test_a.py"]).status == R.UNMET


def test_a_folder_outside_which_nothing_may_change_is_the_allowed_one():
    text = "Do not change anything outside src/api/."
    assert R.classify(text) == R.SCOPE
    assert status(text, changed_files=["src/api/routes.py"]).status == R.MET
    assert status(text, changed_files=["src/api/routes.py", "src/db.py"]).status == R.UNMET
    assert R.classify("Do not touch any other file in tests/.") == R.SCOPE
    only = "Do not edit files other than a.py."
    assert R.classify(only) == R.SCOPE and status(only, changed_files=["a.py"]).status == R.MET
    assert status(only, changed_files=["a.py", "b.py"]).status == R.UNMET


def test_a_float_conversion_counts_in_the_code_of_the_sources_only():
    text = "The amounts must stay Decimal."
    source = diff_of("inv/totals.py", "-    return Decimal(round(x, 2))", "+    # was round(x, 2)",
                     '+    """round(2.255, 2) gives 2.25', '+    with float(x)."""', "+    return Decimal(x).quantize(CENT)")
    test = diff_of("tests/test_totals.py", "+    assert float(vat) == 2.26  # Decimal")
    assert status(text, changed_files=["inv/totals.py"], diff=source + test).status == R.MET
    lossy = diff_of("inv/totals.py", "+    return Decimal(float(x))")
    assert status(text, changed_files=["inv/totals.py"], diff=lossy).status == R.UNMET


def test_a_hunk_that_starts_inside_a_docstring_hides_no_code():
    diff = diff_of("inv/totals.py", " the end of the docstring", '     """', "+    return Decimal(round(x, 2))")
    assert any("round(" in line for line in added_code(diff))
