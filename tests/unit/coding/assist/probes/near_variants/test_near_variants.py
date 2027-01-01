"""
agent.near_variant_checks (OFF until a GPU run): neighbours of the examples of the request and of the tests, run on the
code before and after the turn (engine/coding/assist/probes/near_variants/). The first case is the class of the dev
nights 2026-12-23/24: a text function fixed for the letters of the visible test only. Most of the others are correct
code on which the check must stay silent.
"""

from __future__ import annotations

import ast
import asyncio
import datetime
import sys
import textwrap
from decimal import Decimal
from types import SimpleNamespace

import pytest

from engine.coding.assist import loop_hooks
from engine.coding.assist.probes import near_variants
from engine.coding.assist.probes.near_variants import letters, neighbours
from engine.coding.assist.probes.near_variants import run as near_run
from engine.coding.assist.probes.near_variants.examples import UNKNOWN, from_request, from_tests
from engine.coding.assist.probes.near_variants.judge import LETTERS, NEW_FAULT, NO_RETURN, SAME_FAULT, falls_off_the_end
from engine.coding.assist.probes.near_variants.values import Unsupported, evaluate, show, to_spec
from engine.coding.assist.probes.runner import local_executor

SAME_TEXT = "def f(s):\n    return s\n"
NFKD = """\
    import unicodedata
    def f(s):
        return unicodedata.normalize('NFKD', s).encode('ascii', 'ignore').decode()
    """


def suite(*asserts: str, head: str = "") -> str:
    return f"{head}\nfrom mod import f\n\ndef test_f():\n" + "".join(f"    {line}\n" for line in asserts)


def look(tmp_path, old, new, test="", request=""):
    """The check on one module, run without the sandbox."""
    root = tmp_path / "project"
    (root / "tests").mkdir(parents=True)
    old, new = (textwrap.dedent(text) if text else text for text in (old, new))
    (root / "mod.py").write_text(new, encoding="utf-8")
    (root / "tests" / "test_mod.py").write_text(textwrap.dedent(test), encoding="utf-8")
    report = asyncio.run(near_run.check(None, root, [(root / "mod.py", old)], request, budget_s=20,
                                        executor=local_executor, work_dir=root / "job"))
    assert not report.not_run.startswith("internal"), report.not_run
    return report


def only(report):
    assert len(report.observations) == 1, report.observations
    return report.observations[0]


# --------------------------------------------------------------------------- #
# What it must see
# --------------------------------------------------------------------------- #

def test_a_fix_for_the_letters_of_the_example_only(tmp_path):
    old = "import re\ndef f(s):\n    return re.sub('[^a-z]+', '-', s.lower()).strip('-')\n"
    new = """\
        import re, unicodedata
        TABLE = {'æ': 'ae', 'ø': 'o', 'ß': 'ss'}
        def plain(s):
            s = ''.join(TABLE.get(c, c) for c in s.lower())
            return unicodedata.normalize('NFKD', s).encode('ascii', 'ignore').decode()
        def f(s):
            return re.sub('[^a-z]+', '-', plain(s)).strip('-')
        """
    test = suite("assert f('Ærøskøbing straße') == 'aeroskobing-strasse'", "assert f('Perché no') == 'perche-no'")
    found = only(look(tmp_path, old, new, test))
    assert found.kind == LETTERS and found.function == "mod.py:f"
    assert "is lost" in found.text and "ł" in found.text and "œ" in found.text
    assert "æ" not in found.text.split("The same for")[1]            # never a letter the example already holds


@pytest.mark.parametrize("new, asserts, words", [
    ("def f(s):\n    return s.replace('é', 'e').replace('è', 'e')\n", "assert f('Café crème') == 'Cafe creme'",
     "stays as it is"),
    ("import re\ndef f(s):\n    return re.findall('[a-zé]+', s)\n", "assert f('perché no') == ['perché', 'no']",
     "is lost"),
    ("import re\ndef f(s):\n    return bool(re.fullmatch('[A-Za-zé]+', s))\n", "assert f('José') == True",
     "counts as 'e'"),
])
def test_other_results_of_a_partial_letter_fix(tmp_path, new, asserts, words):
    old = {"stays as it is": SAME_TEXT, "is lost": "import re\ndef f(s):\n    return re.findall('[a-z]+', s)\n",
           "counts as 'e'": "import re\ndef f(s):\n    return bool(re.fullmatch('[A-Za-z]+', s))\n"}[words]
    assert words in only(look(tmp_path, old, new, suite(asserts))).text


def test_the_request_alone_gives_the_example(tmp_path):
    report = look(tmp_path, SAME_TEXT, "def f(s):\n    return s.replace('é', 'e')\n",
                  request="f('Café') should return 'Cafe' but it keeps the accent")
    assert only(report).kind == LETTERS and "'Cafe'" in report.note()


NEXT_MONTH = """\
    from datetime import date
    def f(d):
        {fix}
        return d.replace(month=d.month % 12 + 1, year=d.year + d.month // 12)
    """


def test_the_same_fault_on_another_month_end(tmp_path):
    test = suite("assert f(date(2024, 1, 31)) == date(2024, 2, 29)", head="from datetime import date")
    old = NEXT_MONTH.format(fix="pass")
    new = NEXT_MONTH.format(fix="if d == date(2024, 1, 31): return date(2024, 2, 29)")
    found = only(look(tmp_path, old, new, test))
    assert found.kind == SAME_FAULT and "date(2024, 1, 30)" in found.text and "ValueError" in found.text
    right = NEXT_MONTH.format(fix="while (d.day > 28 and d.month == 1): d = date(d.year, 1, d.day - 1)")
    right = right.replace("pass", "").replace("> 28", "> (29 if d.year % 4 == 0 else 28)")
    assert "date(2024, 1, 30)" not in look(tmp_path / "right", old, right, test).note()


def test_a_neighbour_that_worked_before_the_turn(tmp_path):
    old = "def f(v):\n    v = sorted(v)\n    n = len(v)\n    return (v[(n - 1) // 2] + v[n // 2]) / 2\n"
    new = "def f(v):\n    v = sorted(v)\n    n = len(v)\n    return v[n // 2] if n % 2 else (v[n // 2] + v[n]) / 2\n"
    found = only(look(tmp_path, old, new, suite("assert f([3, 1, 2]) == 2")))
    assert found.kind == NEW_FAULT and "IndexError" in found.text and "before this turn it gave" in found.text


def test_a_neighbour_that_falls_off_the_end(tmp_path):
    new = "def f(n):\n    if n == 10:\n        return 'A'\n    elif n == 9:\n        return 'B'\n"
    assert only(look(tmp_path, None, new, suite("assert f(10) == 'A'"))).kind == NO_RETURN


# --------------------------------------------------------------------------- #
# Correct code: silence
# --------------------------------------------------------------------------- #

GERMAN = "def f(s):\n    return s.replace('ü', 'ue').replace('ö', 'oe').replace('ä', 'ae').replace('ß', 'ss')\n"
VOWELS = ("import unicodedata\ndef f(s):\n"
          "    return sum(unicodedata.normalize('NFD', c)[0] in 'aeiou' for c in s)\n")

SILENT = {
    "accents removed for the whole class": (SAME_TEXT, NFKD, suite("assert f('Café crème') == 'Cafe creme'"), ""),
    "one alphabet, its own spelling": (SAME_TEXT, GERMAN, suite("assert f('Müller') == 'Mueller'"), ""),
    "one alphabet, named": (SAME_TEXT, "def f(s):\n    return s.replace('é', 'e')\n",
                            suite("assert f('Café') == 'Cafe'"), "Only the French accents of f"),
    "letters listed": (SAME_TEXT, "def f(s):\n    return s.replace('é', 'e').replace('à', 'a')\n",
                       suite("assert f('Café') == 'Cafe'"), "In f replace é -> e and à -> a"),
    "a dictionary of words": (None, "D = {'été': 'summer', 'parenthèse': '('}\ndef f(s):\n    return D.get(s, s)\n",
                              suite("assert f('été') == 'summer'", "assert f('parenthèse') == '('"), ""),
    "keywords found in a text": (None, "K = {'lago': 'lake', 'bosque': 'forest', 'montaña': 'mountains'}\ndef f(s):\n"
                                 "    return [v for k, v in K.items() if k in s]\n",
                                 suite("assert f('un lago, un bosque, una montaña') == ['lake', 'forest', 'mountains']"), ""),
    "vowels are not consonants": ("def f(s):\n    return sum(c in 'aeiou' for c in s)\n", VOWELS,
                                  suite("assert f('perché') == 2", "assert f('señor') == 2"), ""),
    "a palindrome stays one": ("def f(s):\n    return s.isascii() and s == s[::-1]\n",
                               "def f(s):\n    return s == s[::-1]\n", suite("assert f('été') == True"), ""),
    "a letter cut away": ("def f(s, n):\n    return s[:n].encode('ascii', 'replace').decode()\n",
                          "def f(s, n):\n    return s[:n]\n",
                          suite("assert f('così è', 4) == 'così'", "assert f('così è', 2) == 'co'"), ""),
    "a letter this turn did not touch": ("def f(s):\n    return s.strip()\n",
                                         "import re\ndef f(s):\n    return re.sub('[^a-zé ]', '', s.strip())\n",
                                         suite("assert f(' café1') == 'café'"), ""),
    "an unknown key": ("N = {1: 'jan'}\ndef f(n):\n    return N[n]\n", "N = {1: 'jan', 2: 'feb'}\ndef f(n):\n    return N[n]\n",
                       suite("assert f(2) == 'feb'"), ""),
    "an index past the end": ("def f(v, n):\n    return v[n + 1]\n", "def f(v, n):\n    return v[n]\n",
                              suite("assert f([1, 2, 3], 2) == 3"), ""),
    "an error on purpose": ("def f(v):\n    return sum(v) / len(v) if v else 0\n",
                            "def f(v):\n    if not v:\n        raise ValueError('empty')\n    return sum(v) / len(v)\n",
                            suite("assert f([1, 3]) == 2.0"), ""),
    "an error a test asks for": ("def f(v):\n    return sum(v) / len(v) if v else 0\n",
                                 "def f(v):\n    return sum(v) / len(v)\n",
                                 suite("assert f([1, 3]) == 2.0", "with pytest.raises(ZeroDivisionError):",
                                        "    f([])", head="import pytest"), ""),
    "None written": (None, "def f(n):\n    if n > 9:\n        return 'A'\n    return None\n",
                     suite("assert f(10) == 'A'"), ""),
    "another result every time": ("def f(n):\n    return n\n",
                                  "import random\ndef f(n):\n    if n == 3:\n        return 3\n    if random.random() < 2:\n"
                                  "        return n / random.choice([1, 2, 3, 4, 5, 6, 7])\n",
                                  suite("assert f(3) == 3"), ""),
    "the example is not met yet": (SAME_TEXT, "def f(s):\n    return s.replace('é', 'E')\n",
                                   suite("assert f('Café') == 'Cafe'"), ""),
}


@pytest.mark.parametrize("name", SILENT)
def test_correct_code_gets_no_line(tmp_path, name):
    old, new, test, request = SILENT[name]
    report = look(tmp_path, old, new, test, request)
    assert report.calls > 0 and report.note() == "", report.observations


def test_functions_with_side_effects_are_not_run(tmp_path):
    new = "import os\ndef clean(p):\n    os.remove(p)\n    return p\ndef f(s):\n    return clean(s).upper()\n"
    report = look(tmp_path, None, new, suite("assert f('a') == 'A'"))
    assert report.calls == 0 and report.not_run == "no changed function with an example"


# --------------------------------------------------------------------------- #
# The parts
# --------------------------------------------------------------------------- #

def test_examples_are_read_from_the_tests():
    text = textwrap.dedent('''\
        import pytest
        import pkg.mod as m
        from pkg import f as g
        ROWS = [("a", 1), ("b", 2)]
        @pytest.mark.parametrize("text, wanted", [("x", 1), pytest.param("y", 2, id="y"), (object(), 3)])
        def test_rows(text, wanted):
            assert g(text) == wanted
        def test_loop(tmp_path):
            word = "ab" * 2
            for text, wanted in ROWS:
                assert m.f(text, n=-1) == wanted
            assert m.f(word)
            m.f(tmp_path)
            word = tmp_path.name
            m.f(word)
        def test_fails():
            with pytest.raises(ValueError):
                g("bad")
        class TestMore:
            def test_equal(self):
                self.assertEqual([1], list(m.f("z")))
        def helper():
            g("not a test")
        ''')
    found = from_tests({"f": "pkg.mod"}, [("tests/test_f.py", text)])
    assert [e.label for e in found if not e.raises] == ["f('x')", "f('y')", "f('a', n=-1)", "f('b', n=-1)", "f('abab')",
                                                        "f('z')"]
    assert [e.expected for e in found if not e.raises] == [1, 2, 1, 2, UNKNOWN, [1]]
    assert [e.label for e in found if e.raises] == ["f('bad')"]
    assert from_tests({"f": "other.mod"}, [("tests/test_f.py", text)]) == []


def test_examples_are_read_from_the_request():
    text = "slug.f('Perché') = 'perche'. With input 'è' it returns 'e'. g(1) = 2."
    found = from_request({"f": "pkg.slug"}, text, {"f": True})
    assert ("f('Perché')", "perche") in [(e.label, e.expected) for e in found]
    assert all(e.function == "f" for e in found)


def test_values_go_to_the_script_and_back():
    value = evaluate(ast.parse("[date(2024, 1, 31), Decimal('1.20'), {'a': (1, -2.5)}, 'ab' * 2]", mode="eval").body)
    assert value == [datetime.date(2024, 1, 31), Decimal("1.20"), {"a": (1, -2.5)}, "abab"]
    assert to_spec(value)["items"][0] == {"k": "new", "module": "datetime", "name": "date", "args": [2024, 1, 31]}
    assert show(datetime.date(2024, 1, 31)) == "date(2024, 1, 31)"
    for text in ("open('x')", "fixture", "'a' * 10**9", "date(2024, 2, 31)"):
        with pytest.raises(Unsupported):
            evaluate(ast.parse(text, mode="eval").body)


def test_letter_classes_come_from_unicode():
    assert [letters.kind_of(c) for c in "eéñßπд漢1"] == ["", "accented vowel", "accented consonant", "special letter",
                                                         "GREEK", "CYRILLIC", "", ""]
    near = letters.members("é", {"é", "è"})
    assert "è" not in near and "á" in near and {letters.plain(c) for c in near} == set("aeiou")
    assert {"ł", "œ", "đ"} <= set(letters.members("ß", {"ß", "æ", "ø"})) and "Ł" in letters.members("Ø", {"Ø"})
    assert not letters.restricted("strip the accents (é, è, à, ...)") and letters.restricted("replace ä, ö and ü")


def test_neighbours_are_close_and_typed():
    near = dict((repr(v), kind) for kind, v in neighbours.values_near(3))
    assert near["4"] == near["2"] == neighbours.NUMBER and near["0"] == neighbours.ZERO and near["-3"] == neighbours.NEGATIVE
    days = [v for _kind, v in neighbours.values_near(datetime.date(2023, 1, 31))]
    assert datetime.date(2023, 1, 30) in days and datetime.date(2023, 2, 28) in days
    assert [v for _kind, v in neighbours.values_near("2h30m")] == ["", "12h30m"]
    assert [v for _kind, v in neighbours.values_near("2024-01-31")] == [""]          # a date in a text is not varied
    assert len(neighbours.variants([3, [1, 2], "a", 2.5], {"n": 1})) == neighbours.MAX_PER_EXAMPLE


@pytest.mark.parametrize("body, expected", [
    ("if x:\n        return 1", True), ("return x", False), ("if x:\n        return 1\n    return None", False),
    ("if x:\n        return 1\n    else:\n        raise ValueError", False), ("print(x)", False),
    ("while True:\n        return 1", False), ("for i in x:\n        yield i", False),
])
def test_falls_off_the_end(body, expected):
    assert falls_off_the_end(ast.parse(f"def f(x):\n    {body}\n").body[0]) is expected


# --------------------------------------------------------------------------- #
# The turn
# --------------------------------------------------------------------------- #

def _loop(mode="on", left=None, **context):
    events: list = []
    budget = None if left is None else SimpleNamespace(budget_source="request", budget_s=300.0, remaining=lambda: left)
    settings = SimpleNamespace(agent=SimpleNamespace(near_variant_checks=mode))
    return SimpleNamespace(
        _services=SimpleNamespace(settings=settings), _config=SimpleNamespace(model=SimpleNamespace(name="m")),
        _request_text="fix f", strategy_budget=budget, _trace=SimpleNamespace(event=lambda *a, **k: events.append(a)),
        _ctx=SimpleNamespace(**{"computer_access": True, "verification_level": "standard", **context}), events=events)


def test_told_once_and_only_when_on(monkeypatch, tmp_path):
    runs = []

    async def check(*_args, **_kwargs):
        runs.append(1)
        found = [near_run.judge.Observation(LETTERS, "m.py:f", "f('ł') gives ''")] if len(runs) > 1 else []
        return near_run.Report(found, ["m.py:f"], 1, 9)
    monkeypatch.setattr(near_run, "check", check)
    session, changes = SimpleNamespace(root=tmp_path), [(tmp_path / "m.py", "")]

    def end(loop):
        return asyncio.run(near_variants.end_note(loop, session, changes))
    for silent in (_loop("off"), _loop(computer_access=False), _loop(verification_level="off"), _loop(left=40.0)):
        assert end(silent) == [] and not runs
    loop = _loop(left=200.0)
    assert end(loop) == [] and len(runs) == 1                         # nothing stands out: looked at again after new edits
    note, = end(loop)
    assert "f('ł') gives ''" in note and "not verdicts" in note and loop.events[-1][0] == "near_variants"
    assert end(loop) == [] and len(runs) == 2                         # once per turn


def test_the_end_of_the_turn_sends_the_note_to_the_model(monkeypatch, tmp_path):
    async def end_note(_loop, _session, changes):
        return [f"NEAR {len(changes)}"]

    async def nothing(*_args):
        return []

    async def no_probe(*_args):
        return [], []
    monkeypatch.setattr(near_variants, "end_note", end_note)
    monkeypatch.setattr(loop_hooks, "_turn_changes", lambda _loop: [(tmp_path / "m.py", "")])
    monkeypatch.setattr(loop_hooks, "_format_turn", nothing)
    monkeypatch.setattr(loop_hooks, "_scope_notes", nothing)
    monkeypatch.setattr(loop_hooks, "_probe_turn", no_probe)
    monkeypatch.setattr(loop_hooks, "_written_code_problems", lambda *_args: [])
    notes: list[str] = []
    session = SimpleNamespace(edits_at_gate=0, gate_rounds=0, constraints=[], root=tmp_path, _call_sites=None)
    loop = SimpleNamespace(assist=session, modified_files=["m.py"], _edits_done=1, add_note=notes.append)
    assert asyncio.run(loop_hooks.turn_end_gate(loop)) is True
    assert "NEAR 1" in notes[0] and session.gate_rounds == 1


def test_the_check_runs_in_the_chats_sandbox(services):
    from engine.coding.assist.api_cards import sandbox_isolated
    from engine.tools.framework.base import ToolContext

    async def emit(_event):
        return None
    services.settings.agent.python_executable = sys.executable
    context = ToolContext(conversation_id="near-chat", model_name="m", services=services, emit=emit)
    root = context.workspace
    (root / "mod.py").write_text("def f(s):\n    return s.replace('é', 'e')\n", encoding="utf-8")
    report = asyncio.run(near_run.check(context, root, [(root / "mod.py", SAME_TEXT)], "f('Café') = 'Cafe'"))
    if sandbox_isolated(context):
        assert only(report).kind == LETTERS
    else:                                                 # the project's code never runs without isolation
        assert report.calls == 0 and "no isolated sandbox" in report.not_run
