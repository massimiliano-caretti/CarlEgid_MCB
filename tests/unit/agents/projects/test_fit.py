"""The parts of a combined change must fit together (engine/agents/projects/fit.py)."""

import time

from engine.agents.projects import checks, fit
from tests.unit.agents.projects.test_patch_checks import FakeTests, Writer, folder, run_project  # noqa: F401


def tree(root, files):
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def broken(root, base, change):
    tree(root, base)
    files = fit.candidates(root, list(change))
    before = fit.problems(root, files, list(change))
    for name, text in change.items():
        if text is None:
            (root / name).unlink()
        else:
            tree(root, {name: text})
    return fit.new_problems(before, fit.problems(root, files, list(change)))


BASE = {"prices.py": "def total(rows, tax):\n    return sum(rows) + tax\n",
        "report.py": "from prices import total\n\n\ndef show(rows):\n    return total(rows, 1)\n",
        "other.py": "x = 1\n"}


def test_a_caller_left_behind_by_another_task(tmp_path):
    found = broken(tmp_path, BASE, {"prices.py": "def grand_total(rows, tax):\n    return sum(rows) + tax\n",
                                    "other.py": "from prices import grand_total\n\ny = grand_total([1], 2)\n"})
    assert len(found) == 1 and found[0].startswith("report.py:1 ") and "total" in found[0]


def test_a_new_file_written_for_the_old_parameters(tmp_path):
    found = broken(tmp_path, BASE, {"prices.py": "def total(rows, tax, currency):\n    return rows, tax, currency\n",
                                    "report.py": "from prices import total\n\n\ndef show(r):\n    return total(r, 1, 'EUR')\n",
                                    "page.py": "from prices import total\n\nz = total([1], 2)\n"})
    assert len(found) == 1 and found[0].startswith("page.py:3 ")


def test_an_import_of_a_module_that_moved(tmp_path):
    found = broken(tmp_path, {**BASE, "pkg/__init__.py": "", "pkg/a.py": "V = 1\n", "pkg/b.py": "from .a import V\n",
                              "pkg/c.py": "from . import a\n"}, {"pkg/a.py": None, "pkg/z.py": "V = 1\n"})
    assert {line.split(":")[0] for line in found} == {"pkg/b.py", "pkg/c.py"}


def test_what_fits_and_what_was_already_wrong_are_not_reported(tmp_path):
    assert broken(tmp_path, {**BASE, "old.py": "from prices import nothing\n"},
                  {"prices.py": "def total(rows, tax, currency='EUR'):\n    return rows, tax, currency\n"}) == []


def test_a_module_that_became_a_package_is_still_there(tmp_path):
    assert broken(tmp_path, BASE, {"prices.py": None, "prices/__init__.py": BASE["prices.py"]}) == []


def test_other_languages_and_broken_syntax_cost_nothing(tmp_path):
    assert broken(tmp_path, {"a.js": "let x\n"}, {"a.js": "let y\n"}) == []
    assert broken(tmp_path, BASE, {"prices.py": "def total(:\n"}) == []


def test_a_patch_whose_parts_do_not_fit_is_not_verified(services, folder):  # noqa: F811
    tree(folder, {"report.py": "from calc import add\n\nr = add(1, 2)\n"})

    class Renames(Writer):
        async def __call__(self, brief, run):
            execution = await super().__call__(brief, run)
            for change in execution.changes or []:
                if change.path == "calc.py":
                    change.after = change.after.replace("def add(", "def plus(")
            return execution
    _, project = run_project(services, folder, Renames(), FakeTests())
    found = project.integration["checks"]
    assert found["state"] == checks.UNVERIFIED and "report.py:1" in found["why"], found
    assert found["broken"]


def test_a_large_project_is_read_in_little_time(tmp_path):
    many = {f"m{n}.py": f"from core import f\n\n\ndef g{n}():\n    return f({n})\n" for n in range(280)}
    started = time.perf_counter()
    found = broken(tmp_path, {**many, "core.py": "def f(a):\n    return a\n"}, {"core.py": "def f(a, b):\n    return a\n"})
    assert len(found) == 280 and time.perf_counter() - started < 20
    assert len(fit.why(found)) < 1200
