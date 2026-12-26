"""
Classes compared with their version before the turn (probes/class_probe.py, agent.kept_behaviour_check). The shape is
the one of the recorded refactors: three classes with the same checks moved to a base class, whose constructors then
raised another error type with green visible tests. A correct refactor must stay silent: every trap below is one.
"""

from __future__ import annotations

import asyncio
import textwrap
from types import SimpleNamespace

import pytest

from engine.coding.assist.probes import class_probe, kept_behaviour
from engine.coding.assist.probes.report import BEHAVIOUR_CHANGE, ProbeFinding, ProbeReport
from engine.coding.assist.probes.runner import local_executor

REQUEST = "Refactor the shapes: the public API must not change (same error type and messages)."
OLD = textwrap.dedent('''\
    class Circle:
        def __init__(self, radius):
            if not isinstance(radius, (int, float)) or isinstance(radius, bool):
                raise TypeError("radius must be a number")
            if radius <= 0:
                raise ValueError("radius must be positive")
            self.radius = radius

        def area(self):
            return 3 * self.radius ** 2

        def __eq__(self, other):
            return isinstance(other, Circle) and self.area() == other.area()

        def __lt__(self, other):
            return self.area() < other.area()
    ''')
BASE = textwrap.dedent('''\
    class Shape:
        def __eq__(self, other):
            return type(self) is type(other) and self.area() == other.area()

        def __lt__(self, other):
            return self.area() < other.area()


    def positive(value, name):
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            raise TypeError(f"{name} must be a number")
        if value <= 0:
            raise ValueError(f"{name} must be positive")
        return value
    ''')
NEW = textwrap.dedent('''\
    from shapes.base import Shape, positive


    class Circle(Shape):
        def __init__(self, radius):
            self.radius = positive(radius, "radius")

        def area(self):
            return 3 * self.radius ** 2
    ''')


def compare(tmp_path, old, new, request=REQUEST):
    """old, new: {relative path: text or None}."""
    root = tmp_path / "proj"
    for name, text in new.items():
        if text is not None:
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_text(textwrap.dedent(text), encoding="utf-8")
    changes = [(root / name, textwrap.dedent(old[name]) if old.get(name) is not None else None)
               for name in {**old, **new} if old.get(name) != new.get(name)]
    return asyncio.run(class_probe.compare(None, root, changes, request, executor=local_executor,
                                           work_dir=tmp_path / "job"))


def shapes(tmp_path, base=BASE, new=NEW, request=REQUEST):
    return compare(tmp_path, {"shapes/__init__.py": "", "shapes/circle.py": OLD},
                   {"shapes/__init__.py": "", "shapes/circle.py": new, "shapes/base.py": base}, request)


def one(tmp_path, old, new, request=REQUEST):
    return compare(tmp_path, {"m.py": old}, {"m.py": new}, request)


def test_a_correct_refactor_is_silent(tmp_path):
    report = shapes(tmp_path)
    assert report.not_run == "" and report.probed == ["shapes/circle.py:Circle"] and report.findings == []


@pytest.mark.parametrize("was, now, expected", [
    ("raise ValueError(", "raise TypeError(", "raises ValueError -> raises TypeError"),
    ("value <= 0", "value < 0", "raises ValueError -> "),
    ("must be positive", "must be > 0", "must be positive"),
    ("self.area() < other", "self.area() > other", "False -> True"),
])
def test_what_changed_is_found(tmp_path, was, now, expected):
    finding, = shapes(tmp_path, BASE.replace(was, now)).findings
    assert finding.kind == BEHAVIOUR_CHANGE and expected in finding.text


def test_a_message_counts_only_when_the_request_speaks_of_messages(tmp_path):
    other = BASE.replace("must be positive", "must be > 0")
    assert shapes(tmp_path, other, request="Refactor it, same results.").findings == []


def test_a_class_that_cannot_be_imported_any_more_is_a_change(tmp_path):
    finding, = shapes(tmp_path, new=NEW.replace("import Shape, positive", "import positive")).findings
    assert "can no longer be used" in finding.text and "Shape" in finding.text


def test_a_subclass_of_the_old_error_is_the_same_promise(tmp_path):
    base = BASE.replace("raise ValueError(", "raise BadValue(") + "\n\nclass BadValue(ValueError):\n    pass\n"
    assert shapes(tmp_path, base, request="Refactor it, same results.").findings == []


@pytest.mark.parametrize("old, new", [
    # an attribute that became a property
    ("class A:\n    def __init__(self, size: int):\n        self.size = size\n",
     "class A:\n    def __init__(self, size: int):\n        self._size = size\n    @property\n    def size(self):\n"
     "        return self._size\n"),
    # floats summed in another order
    ("class A:\n    def __init__(self, x: float):\n        self.x = x\n    def total(self):\n        return self.x + 0.1 + 0.2\n",
     "class A:\n    def __init__(self, x: float):\n        self.x = x\n    def total(self):\n        return self.x + (0.1 + 0.2)\n"),
    # an accident of the old code, refused on purpose now
    ("class A:\n    def __init__(self, x: int):\n        self.y = 1 / x\n",
     "class A:\n    def __init__(self, x: int):\n        if not x:\n            raise ValueError('x')\n        self.y = 1 / x\n"),
    # not deterministic
    ("import random\nclass A:\n    def draw(self):\n        return random.random()\n",
     "import random\nclass A:\n    def draw(self):\n        return random.random() * 2\n"),
    # objects printed with their address
    ("class A:\n    def me(self):\n        return self\n", "class A:\n    def me(self):\n        me = self\n        return me\n"),
    # a method that returns such an object, which has a text of its own now
    ("class A:\n    def me(self):\n        return [self]\n",
     "class A:\n    def me(self):\n        return [self]\n    def __repr__(self):\n        return 'A()'\n"),
    # a set of texts, whose order follows the process
    ("class A:\n    def names(self):\n        return {'b', 'a', 'c'}\n",
     "class A:\n    def names(self):\n        return set(['c', 'a', 'b'])\n"),
    # a dataclass instead of a constructor
    ("class A:\n    def __init__(self, n: int, name: str = 'x'):\n        self.n = n\n        self.name = name\n",
     "from dataclasses import dataclass\n@dataclass(eq=False)\nclass A:\n    n: int\n    name: str = 'x'\n"),
])
def test_what_is_not_a_change_is_silent(tmp_path, old, new):
    report = one(tmp_path, old, new)
    assert report.probed == ["m.py:A"], report
    assert [f.text for f in report.findings] == []


def test_the_old_side_sees_the_whole_project_as_it_was(tmp_path):
    """The value comes from a neighbour file changed in the same turn: old code beside the new neighbour hides it."""
    report = compare(tmp_path, {"rates.py": "VAT = 20\n", "bill.py": "from rates import VAT\nclass Bill:\n"
                                "    def __init__(self, net: int):\n        self.net = net\n"
                                "    def total(self):\n        return self.net * (100 + VAT)\n"},
                     {"rates.py": "VAT = 22\n", "bill.py": "from rates import VAT\nclass Bill:\n"
                      "    def __init__(self, net: int):\n        self.net = net\n"
                      "    def total(self):\n        return (100 + VAT) * self.net\n"})
    assert "Bill" in report.findings[0].text


@pytest.mark.parametrize("source, reason", [
    ("import enum\nclass A(enum.Enum):\n    X = 1\n", "from a library"),
    ("class A(metaclass=type):\n    x = 1\n", "metaclass"),
    ("import os\nclass A:\n    def __init__(self, p: str):\n        os.remove(p)\n", "side effects"),
])
def test_what_cannot_be_compared_is_said(tmp_path, source, reason):
    report = one(tmp_path, source, source + "    Y = 2\n")
    assert report.findings == [] and report.probed == [] and reason in " ".join(report.skipped), report


def test_nothing_runs_without_an_isolated_sandbox(tmp_path):
    (tmp_path / "m.py").write_text("class A:\n    x = 2\n", encoding="utf-8")
    report = asyncio.run(class_probe.compare(None, tmp_path, [(tmp_path / "m.py", "class A:\n    x = 1\n")]))
    assert "no isolated sandbox" in report.not_run


# --------------------------------------------------------------------------- #
# The end of the turn
# --------------------------------------------------------------------------- #

def _loop(mode="on"):
    agent = SimpleNamespace(kept_behaviour_check=mode)
    return SimpleNamespace(_services=SimpleNamespace(settings=SimpleNamespace(agent=agent)), _ctx=None,
                           _config=SimpleNamespace(model="qwen3.5:9b"), _request_text=REQUEST,
                           _trace=SimpleNamespace(event=lambda *a, **k: None))


def _settle(monkeypatch, loop, session, *texts):
    async def found(*_args, **_kwargs):
        return ProbeReport(probed=["m.py:A"],
                           findings=[ProbeFinding(BEHAVIOUR_CHANGE, "info", "m.py:A", text) for text in texts])
    monkeypatch.setattr(class_probe, "compare", found)
    session.probed = True
    return asyncio.run(kept_behaviour.settle(loop, session, [], ProbeReport()))


def test_a_change_blocks_and_is_looked_at_once_more(monkeypatch):
    loop, session = _loop(), SimpleNamespace(root=None, probed=True)
    blocking, _ = _settle(monkeypatch, loop, session, "A(0): raises ValueError -> 0")
    assert blocking and session.probed is False                    # the fix will be checked
    assert _settle(monkeypatch, loop, session) == ([], [])         # fixed
    assert session.probed is True


def test_the_same_change_never_blocks_twice_and_a_new_one_does(monkeypatch):
    loop, session = _loop(), SimpleNamespace(root=None, probed=True)
    _settle(monkeypatch, loop, session, "one")
    blocking, info = _settle(monkeypatch, loop, session, "one")
    assert blocking == [] and info
    blocking, _ = _settle(monkeypatch, loop, session, "two")
    assert blocking and session.probed is True                     # and no third look


def test_off_the_classes_are_not_compared(monkeypatch):
    session = SimpleNamespace(root=None, probed=True)
    assert _settle(monkeypatch, _loop("off"), session, "one") == ([], [])
    assert session.probed is True
