"""
Tests written for the code as it is, still red when the time of the turn ends (wrong_new_tests.py): the red ones are
taken out and named; every other turn is left as it is. 20 recorded turns ended with a suite that one to fourteen wrong
expectations made useless.
"""

from __future__ import annotations

import asyncio
import shutil
import sys
from types import SimpleNamespace

import pytest

from engine.coding.verification import wrong_new_tests as W
from engine.coding.verification.session import VerificationSession

SOURCE = "def double(x):\n    if x < 0:\n        raise ValueError('negative')\n    return x * 2\n"
SUITE = '''import pytest

from calc import double


def test_two():
    assert double(2) == 4


@pytest.mark.parametrize("value", [1, 5])
def test_wrong_value(value):
    assert double(value) == 10


class TestErrors:
    def test_negative(self):
        with pytest.raises(ValueError):
            double(-1)

    def test_wrong_error(self):
        with pytest.raises(TypeError):
            double(-1)


def test_zero():
    assert double(0) == 0
'''


@pytest.fixture
def project(tmp_path):
    (tmp_path / "calc.py").write_text(SOURCE)
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_smoke.py").write_text("from calc import double\n\n\ndef test_smoke():\n    assert double(1) == 2\n")
    (tmp_path / "conftest.py").write_text("")
    return tmp_path


async def execute(command, cwd, timeout_s, env):
    import os
    process = await asyncio.create_subprocess_exec(*command, cwd=cwd, env={**os.environ, **env},
                                                   stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    output, _ = await process.communicate()
    return process.returncode, output.decode()


def turn(root, writes: dict[str, str], pinned: bool = True):
    """A loop whose turn wrote these files."""
    session = VerificationSession(root, level="light", python=sys.executable, executor=execute, work_dir=root.parent / "work")
    session.tests_pin_current = pinned
    for name, text in writes.items():
        path = root / name
        path.parent.mkdir(exist_ok=True)
        session.snapshot(path)
        path.write_text(text)
        session.note_edit(path)
    return SimpleNamespace(verification=session, _config=SimpleNamespace(stream_to_user=True), _ctx=None, _trace=None)


def settle(loop) -> list[str]:
    return asyncio.run(W.settle(loop))


def test_the_red_tests_go_and_each_is_named_with_its_reason(project):
    loop = turn(project, {"tests/test_calc.py": SUITE})
    lines = settle(loop)
    text = (project / "tests" / "test_calc.py").read_text()
    assert "test_wrong_value" not in text and "test_wrong_error" not in text and "parametrize" not in text
    assert all(name in text for name in ("test_two", "test_negative", "test_zero"))
    assert "2 of the 5 new tests" in lines[0]
    assert any("test_wrong_value" in line and "assert" in line for line in lines[1:])
    assert any("TestErrors::test_wrong_error" in line and "ValueError" in line for line in lines[1:])
    assert loop.verification.evidence.summary()["tests_status"] == "passed"     # the evidence is of the text left


@pytest.mark.parametrize("why, writes, pinned", [
    ("another request", {"tests/test_calc.py": SUITE}, False),
    ("a source changed", {"tests/test_calc.py": SUITE, "calc.py": SOURCE + "\n\nEXTRA = 1\n"}, True),
    ("more wrong than right", {"tests/test_calc.py": "from calc import double\n\n\ndef test_a():\n    assert double(1) == 3\n\n\n"
                               "def test_b():\n    assert double(1) == 4\n\n\ndef test_c():\n    assert double(1) == 2\n"}, True),
    ("not importable", {"tests/test_calc.py": "from calc import missing\n\n\ndef test_a():\n    assert missing\n"}, True),
    ("all green", {"tests/test_calc.py": "from calc import double\n\n\ndef test_a():\n    assert double(1) == 2\n"}, True),
])
def test_every_other_turn_is_left_as_it_is(project, why, writes, pinned):
    assert settle(turn(project, writes, pinned)) == [], why
    assert {name: (project / name).read_text() for name in writes} == writes


def test_a_test_of_the_project_that_fails_is_never_removed(project):
    broken = "from calc import double\n\n\ndef test_smoke():\n    assert double(1) == 3\n"
    (project / "tests" / "test_smoke.py").write_text(broken)
    added = broken + "\n\ndef test_new():\n    assert double(3) == 6\n\n\ndef test_more():\n    assert double(4) == 8\n"
    assert settle(turn(project, {"tests/test_smoke.py": added})) == []
    assert (project / "tests" / "test_smoke.py").read_text() == added


def test_new_red_cases_in_a_file_that_was_there_go_and_its_own_stay(project):
    old = (project / "tests" / "test_smoke.py").read_text()
    added = old + "\n\ndef test_new():\n    assert double(3) == 6\n\n\ndef test_wrong():\n    assert double(4) == 9\n"
    assert "1 of the" in settle(turn(project, {"tests/test_smoke.py": added}))[0]
    assert (project / "tests" / "test_smoke.py").read_text() == old + "\n\ndef test_new():\n    assert double(3) == 6\n"


def test_the_file_comes_back_when_the_rest_is_not_green(project):
    """test_second passes only after test_first ran: without test_first it fails."""
    suite = ("import calc\n\n\ndef test_first():\n    calc.seen = True\n    assert calc.double(1) == 3\n\n\n"
             "def test_second():\n    assert calc.seen\n\n\ndef test_third():\n    assert calc.double(1) == 2\n")
    assert settle(turn(project, {"tests/test_calc.py": suite})) == []
    assert (project / "tests" / "test_calc.py").read_text() == suite


@pytest.mark.parametrize("kept", [True, False])
def test_the_line_endings_and_the_encoding_of_the_file_stay(project, kept):
    """A Windows file with a byte order mark: cut, or put back byte for byte when the rest is not green."""
    path = project / "tests" / "test_calc.py"
    text = SUITE if kept else ("import calc\n\n\ndef test_first():\n    calc.seen = True\n    assert calc.double(1) == 3\n\n\n"
                               "def test_second():\n    assert calc.seen\n\n\ndef test_third():\n    assert calc.double(1) == 2\n")
    loop = turn(project, {"tests/test_calc.py": ""})
    written = b"\xef\xbb\xbf" + text.replace("\n", "\r\n").encode()
    path.write_bytes(written)
    loop.verification.note_edit(path)
    assert bool(settle(loop)) is kept
    left = path.read_bytes()
    assert left.startswith(b"\xef\xbb\xbf") and left.count(b"\n") == left.count(b"\r\n") > 0
    assert (b"test_wrong_value" not in left) if kept else left == written


def test_a_form_feed_does_not_move_the_lines():
    text = "def test_a():\n    assert '\x0c' == 1\n\n\ndef test_b():\n    pass\n"
    assert W.without_tests("test_x.py", text, {"test_b"}) == "def test_a():\n    assert '\x0c' == 1\n"


def test_the_closing_text_names_them_whatever_the_kind_of_turn(monkeypatch):
    from engine.agents.loop import deadline_close

    async def removed(_loop):
        return ["1 test removed", "- `test_x`"]

    monkeypatch.setattr(W, "settle", removed)
    for coding in (False, True):
        config = SimpleNamespace(stream_to_user=False, coding=coding)
        loop = SimpleNamespace(_config=config, _ctx=None, verification=None, _services=None)
        monkeypatch.setattr(deadline_close.coding_close, "facts", lambda *_a, **_k: ["the facts"])
        assert "1 test removed\n- `test_x`" in asyncio.run(deadline_close.closing_text(loop))


def test_a_failure_of_the_help_leaves_the_tests(project, monkeypatch):
    loop = turn(project, {"tests/test_calc.py": SUITE})

    async def broken(*_args, **_options):
        raise RuntimeError("no sandbox")

    monkeypatch.setattr(loop.verification, "_run", broken)
    assert settle(loop) == [] and (project / "tests" / "test_calc.py").read_text() == SUITE


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_node_cases_inside_and_outside_a_suite(tmp_path):
    (tmp_path / "package.json").write_text('{"name": "x", "type": "module", "scripts": {"test": "node --test"}}')
    (tmp_path / "calc.js").write_text("export const double = (x) => x * 2;\n")
    suite = ('import { describe, it, test } from "node:test";\nimport assert from "node:assert/strict";\n'
             'import { double } from "../calc.js";\n\ntest("two", () => {\n  assert.equal(double(2), 4);\n});\n\n'
             'test("wrong (value)", () => {\n  assert.equal(double(2), 5, ")");   // )\n});\n\n'
             'describe("more", () => {\n  it("three", () => assert.equal(double(3), 6));\n'
             '  it("wrong", () => {\n    assert.equal(double(3), 7);\n  });\n});\n')
    lines = settle(turn(tmp_path, {"test/calc.test.mjs": suite}))
    text = (tmp_path / "test" / "calc.test.mjs").read_text()
    assert "2 of the 4" in lines[0] and "wrong" not in text and text.count("assert.equal") == 2
    assert text.endswith('  it("three", () => assert.equal(double(3), 6));\n});\n')


def test_what_is_not_exact_is_not_cut():
    assert W.without_tests("test_a.py", "def test_a(:\n", {"test_a"}) is None
    assert W.without_tests("test_a.py", "def test_a():\n    pass\n", {"test_b"}) is None
    twice = 'test("a", () => {});\ntest("a", () => {});\n'
    assert W.without_tests("a.test.mjs", twice, {"a"}) is None
    assert W.without_tests("a.test.mjs", '// test("a", () => {});\ntest("b", () => {});\n', {"a"}) is None
