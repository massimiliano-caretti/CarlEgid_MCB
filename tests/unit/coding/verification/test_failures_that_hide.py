"""
New failures that used to pass for old or random ones: a test broken only when it runs after another (called flaky),
and a new failure inside a command that was already failing (called pre-existing).
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

from engine.coding.verification.opaque_failures import failing_lines, new_lines
from engine.coding.verification.session import VerificationSession

CART = """class Cart:
    def __init__(self, items=None):
        self.items = list(items or [])

    def add(self, item):
        self.items.append(item)
"""
SHARED = CART.replace("items=None", "items=[]").replace("list(items or [])", "items")
TEST_CART = """from cart import Cart


def test_add():
    cart = Cart()
    cart.add(1)
    assert cart.items == [1]


def test_add_again():
    cart = Cart()
    cart.add(2)
    assert cart.items == [2]
"""
RANDOM = """from pathlib import Path


def test_sometimes():
    marker = Path(__file__).with_name("seen.marker")
    if marker.exists() and marker.read_text() == "baseline":
        marker.write_text("done")
        assert False, "one run only"
    if not marker.exists():
        marker.write_text("baseline")
"""
CHECKS = """import app
failed = 0
for name, wanted in (("a", 2), ("b", 1), ("c", 1)):
    got = getattr(app, name)()
    print(f"{name} ok" if got == wanted else f"{name} FAILED after 0.{wanted}3s at 0x7f{wanted}a")
    failed += got != wanted
raise SystemExit(1 if failed else 0)
"""
APP = "def a():\n    return 1\n\n\ndef b():\n    return 1\n\n\ndef c():\n    return 1\n"


def project(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    return root


def turn(root: Path, tmp_path: Path, name: str, text: str, impact: bool = False, **options):
    """The final report of a turn that writes one file, after a real baseline."""
    session = VerificationSession(root, level="standard", python=sys.executable, store_dir=tmp_path / "store",
                                  work_dir=tmp_path / "work", **options)

    async def go():
        await session.before_edit([root / name])
        (root / name).write_text(text)
        session.note_edit(root / name)
        if impact:
            await session.run_impact()
        return await session.finalize()

    report = asyncio.run(go())
    session.cleanup()
    return session, report, {f.kind: f for f in report.findings}


@pytest.mark.parametrize("impact", [False, True])
def test_state_shared_between_tests_is_a_regression(tmp_path, impact):
    root = project(tmp_path / "p", {"cart.py": CART, "tests/test_cart.py": TEST_CART, "conftest.py": ""})
    session, report, found = turn(root, tmp_path, "cart.py", SHARED, impact)
    assert not report.ok and "flaky" not in found
    assert found["regression"].test_ids == ["tests/test_cart.py::test_add_again"]
    assert "passes when run alone" in found["regression"].details
    assert session.evidence.summary()["tests_status"] == "failed"


def test_a_new_test_that_fails_only_with_the_others_is_not_flaky(tmp_path):
    first = TEST_CART.split("\n\ndef test_add_again")[0]
    root = project(tmp_path / "p", {"cart.py": CART, "tests/test_cart.py": first, "conftest.py": ""})
    session = VerificationSession(root, level="standard", python=sys.executable, work_dir=tmp_path / "work")

    async def go():
        await session.before_edit([root / "cart.py", root / "tests/test_cart.py"])
        project(root, {"cart.py": SHARED, "tests/test_cart.py": TEST_CART})
        session.note_edit(root / "cart.py")
        session.note_edit(root / "tests/test_cart.py")
        return await session.finalize()

    found = {f.kind: f for f in asyncio.run(go()).findings}
    session.cleanup()
    assert "flaky" not in found and "passes when run alone" in found["not_yet_green"].details


def test_a_random_failure_is_still_flaky(tmp_path):
    root = project(tmp_path / "p", {"cart.py": CART, "tests/test_cart.py": TEST_CART, "conftest.py": "",
                                    "tests/test_random.py": RANDOM})
    session, report, found = turn(root, tmp_path, "cart.py", CART + "\nLIMIT = 1\n")
    assert report.ok and found["flaky"].test_ids == ["tests/test_random.py::test_sometimes"]
    assert session.evidence.summary()["tests_status"] == "passed"


def test_a_new_failure_in_a_command_already_failing(tmp_path):
    root = project(tmp_path / "p", {"app.py": APP, "checks.py": CHECKS})
    command = f"'{sys.executable}' checks.py"
    session, report, found = turn(root, tmp_path, "app.py", APP.replace("def b():\n    return 1", "def b():\n    return 9"),
                                  configured_command=command)
    assert not report.ok and "pre_existing" not in found
    assert not found["regression"].confirmed and "b FAILED" in found["regression"].details
    assert session.evidence.summary()["tests_status"] == "failed"


@pytest.mark.parametrize("edit", [APP + "\n# nothing\n", APP.replace("def a():\n    return 1", "def a():\n    return 7")])
def test_the_same_failure_of_a_command_stays_pre_existing(tmp_path, edit):
    root = project(tmp_path / "p", {"app.py": APP, "checks.py": CHECKS})
    session, report, found = turn(root, tmp_path, "app.py", edit, configured_command=f"'{sys.executable}' checks.py")
    assert report.ok and "pre_existing" in found and "regression" not in found
    assert session.evidence.summary()["tests_status"] == "only_pre_existing_failures"


@pytest.mark.parametrize("before, now", [
    ("a FAILED in 0.12s\n2 failed, 3 passed in 1.2s", "a FAILED in 3.4s\n1 failed, 4 passed in 9s"),
    ("Error: x at lib.js:12:4", "Error: x at lib.js:15:9"),
    ("\x1b[31mFAIL\x1b[0m one\nok two", "FAIL one\nok two\nok error_handling"),
    ("error in /tmp/abc1/x.py line 3", "error in /tmp/zz9/x.py line 8"),
    ("make: *** [Makefile:3: test] Error 1\nx FAILED", "make: *** [Makefile:3: test] Error 2\nx FAILED"),
    ("a FAILED\nb FAILED", "b FAILED"),
])
def test_the_same_failure_or_less_has_no_new_lines(before, now):
    assert new_lines(failing_lines(before, 1), failing_lines(now, 1)) == []


@pytest.mark.parametrize("before, now, line", [
    ("a FAILED", "a FAILED\nb FAILED", "b FAILED"),
    ("test 3 failed: sum", "test 4 failed: sum", "test 4 failed: sum"),
    ("silent", "TypeError: x is not a function", "TypeError: x is not a function"),
    ("not ok 1 - reads", "not ok 1 - reads\nnot ok 2 - writes", "not ok 2 - writes"),
])
def test_a_new_failure_is_a_new_line(before, now, line):
    assert new_lines(failing_lines(before, 1), failing_lines(now, 1)) == [line]


def test_a_baseline_without_the_lines_changes_nothing():
    assert new_lines(None, ["b FAILED"]) == [] and new_lines(["a"], None) == []
