"""
The request's requirements as deterministic checks (engine/coding/verification/request_checks.py, plan 2026-12-13
G2.2): rename, move, symbol move, delete, protected paths untouched (write tools and commands), the named failing
test; each result says what was read or run, None never counts as done; the final gate sends the findings back.
"""

from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.coding.verification import final_gate
from engine.coding.verification import request_checks as rc
from engine.coding.workspace.request_protections import TESTS, globs_from_request

V2 = Path(__file__).resolve().parents[4] / "bench" / "suite_v2"


def write(root: Path, files: dict) -> None:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)


def prompt(task: str) -> str:
    import yaml
    return yaml.safe_load((V2 / task / "task.yaml").read_text(encoding="utf-8"))["prompt"]


# --------------------------------------------------------------------------- #
# From the request (the real v2 prompts)
# --------------------------------------------------------------------------- #

def test_checks_of_the_v2_prompts():
    checks = rc.checks_from_request(prompt("07_rename_customer_client"))
    assert rc.RequestCheck(rc.RENAME, "Customer", "Client") in checks
    assert rc.RequestCheck(rc.MOVE, "crm/customer.py", "crm/client.py") in checks
    assert rc.RequestCheck(rc.RENAME, "load_customers", "load_clients") in checks
    assert rc.RequestCheck(rc.DELETE, "utils.py") in rc.checks_from_request(prompt("08_split_utils_module"))
    text = prompt("11_failing_test_slug")
    checks = rc.checks_from_request(text, globs_from_request(text))
    assert rc.RequestCheck(rc.NAMED_TEST, "tests/test_slug.py::test_accented_titles") in checks
    assert any(check.kind == rc.UNTOUCHED for check in checks)
    text = prompt("12_failing_test_recurrence")
    checks = rc.checks_from_request(text, globs_from_request(text))
    assert rc.RequestCheck(rc.NAMED_TEST, "tests/test_recurrence.py::test_monthly_end_of_month") in checks
    assert rc.RequestCheck(rc.UNTOUCHED, TESTS) in checks
    # "every returned date is UTC" has no deterministic check: only the probes and the tests can tell
    assert rc.checks_from_request(prompt("10_utcnow_migration")) == []


@pytest.mark.parametrize("text, expected", [
    ("Move parse_date to utils/dates.py", [rc.RequestCheck(rc.MOVE_SYMBOL, "parse_date", "utils/dates.py")]),
    ("Move Config to config.toml", []),                        # not a code file: nothing checkable
    ("Do not delete legacy.py, fix the bug", []),              # a prohibition is not a delete
    ("rimuovi il file old_api.py", [rc.RequestCheck(rc.DELETE, "old_api.py")]),
    ("il test test_due_on_sunday fallisce", [rc.RequestCheck(rc.NAMED_TEST, "test_due_on_sunday")]),
    ("add test_due_on_sunday to the suite", []),               # a test to write, not a failing one
])
def test_checks_from_short_requests(text, expected):
    assert rc.checks_from_request(text) == expected


# --------------------------------------------------------------------------- #
# The checks on a project
# --------------------------------------------------------------------------- #

def test_rename_ignores_history_vendored_and_protected_files(tmp_path):
    write(tmp_path, {"crm/client.py": "class Client:\n    pass\n", "CHANGELOG.md": "- Customer added\n",
                     "vendor/lib/x.py": "Customer = 1\n", "migrations/0001.py": "Customer\n",
                     "tests/test_a.py": "from crm.customer import Customer\n"})
    check = rc.RequestCheck(rc.RENAME, "Customer", "Client")
    result = rc.run_checks(tmp_path, [check], protected=(TESTS,))[0]
    assert result.ok is True and "project files read" in result.evidence
    write(tmp_path, {"README.md": "Use Customer.\n"})
    result = rc.run_checks(tmp_path, [check], protected=(TESTS,))[0]
    assert result.ok is False and "README.md:1" in result.finding


def test_a_rename_not_done_is_unmet_without_a_gate_line(tmp_path):
    write(tmp_path, {"a.py": "class Customer: pass\n"})
    result = rc.run_checks(tmp_path, [rc.RequestCheck(rc.RENAME, "Customer", "Client")])[0]
    assert result.ok is False and "none of the" in result.evidence and result.finding == ""
    assert rc.finding_lines([result]) == []


def test_move_delete_and_symbol_move(tmp_path):
    move = rc.RequestCheck(rc.MOVE, "crm/customer.py", "crm/client.py")
    write(tmp_path, {"crm/customer.py": "x = 1\n"})
    result = rc.run_checks(tmp_path, [move])[0]
    assert result.ok is False and "crm/client.py does not exist" in result.finding
    write(tmp_path, {"crm/client.py": "x = 1\n", "main.py": "import crm.customer\n"})
    result = rc.run_checks(tmp_path, [move])[0]
    assert "is still there" in result.finding and "main.py:1" in result.finding
    (tmp_path / "crm/customer.py").unlink()
    write(tmp_path, {"main.py": "import crm.client\n"})
    assert rc.run_checks(tmp_path, [move])[0].ok is True
    delete = rc.RequestCheck(rc.DELETE, "main.py")
    assert rc.run_checks(tmp_path, [delete])[0].finding == "the request deletes main.py, but it is still there"
    symbol = rc.RequestCheck(rc.MOVE_SYMBOL, "parse_date", "crm/client.py")
    assert rc.run_checks(tmp_path, [symbol])[0].ok is False
    write(tmp_path, {"crm/client.py": "def parse_date(text):\n    return text\n"})
    assert rc.run_checks(tmp_path, [symbol])[0].ok is True


def test_untouched_needs_every_change_read(tmp_path):
    check = rc.RequestCheck(rc.UNTOUCHED, TESTS)
    touched = rc.run_checks(tmp_path, [check], changed=["tests/test_a.py", "a.py"], complete=False)[0]
    assert touched.ok is False and "tests/test_a.py" in touched.finding          # a change found is proof enough
    unknown = rc.run_checks(tmp_path, [check], changed=["a.py"], complete=False)[0]
    assert unknown.ok is None                                                     # no change found is not
    assert rc.run_checks(tmp_path, [check], changed=["a.py"])[0].ok is True
    lines = rc.finding_lines([touched])
    assert lines == ["the request says not to change these files, but they changed: tests/test_a.py "
                     "(the tests (test files and tests folders))"]


def test_named_test_from_the_runs_after_the_last_edit(tmp_path):
    check = rc.RequestCheck(rc.NAMED_TEST, "tests/test_slug.py::test_accented_titles")
    assert rc.run_checks(tmp_path, [check], status=None)[0].ok is None
    failing = rc.run_checks(tmp_path, [check], status={"tests/test_slug.py::test_accented_titles": "failed"})[0]
    assert failing.ok is False and "still fails" in failing.finding
    passed = rc.run_checks(tmp_path, [check], status={"tests/test_slug.py::test_accented_titles[a]": "passed"})[0]
    assert passed.ok is True and "after the last edit" in passed.evidence
    missing = rc.run_checks(tmp_path, [check], status={"tests/test_other.py::test_x": "passed"})[0]
    assert missing.ok is None and "has not run since your last edit" in missing.finding
    bare = rc.RequestCheck(rc.NAMED_TEST, "test_due_on_sunday")
    assert rc.run_checks(tmp_path, [bare], status={"t/test_d.py::test_due_on_sunday": "passed"})[0].ok is True


def test_a_crashing_check_is_not_checked(tmp_path, monkeypatch):
    monkeypatch.setattr(rc, "_delete", lambda check, root: 1 / 0)
    result = rc.run_checks(tmp_path, [rc.RequestCheck(rc.DELETE, "x.py")])[0]
    assert result.ok is None and "ZeroDivisionError" in result.evidence


# --------------------------------------------------------------------------- #
# A coding turn: the command snapshot and the final gate
# --------------------------------------------------------------------------- #

def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True,
                   env={"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                        "GIT_COMMITTER_EMAIL": "t@t", "PATH": "/usr/bin:/bin", "HOME": str(root)})


class Store:
    def __init__(self, snapshot=None, changes=()):
        self.snapshot, self.changes = snapshot, list(changes)

    def turn_changes(self, _conversation_id):
        return self.changes

    def snapshots(self, _conversation_id):
        return [self.snapshot] if self.snapshot else []

    def turn_token(self, _conversation_id):
        return "tok"

    def turn_number(self, _conversation_id):
        return 3


def make_loop(root: Path, request: str, store: Store, status=None):
    agent = SimpleNamespace(coding_final_gate="auto", coding_final_gate_rounds=2)
    evidence = SimpleNamespace(latest_status=lambda: dict(status or {}))
    loop = SimpleNamespace(
        _config=SimpleNamespace(coding=True, model=SimpleNamespace(name="qwen3.5:9b", details={})),
        _ctx=SimpleNamespace(project_root=str(root), conversation_id="c1",
                             request_protected=globs_from_request(request), plan_mode=False, restricted=False,
                             delegation_depth=0),
        _services=SimpleNamespace(settings=SimpleNamespace(agent=agent), checkpoints=store),
        _trace=None, echo_request=request, modified_files=[root / "slugkit/core.py"], tool_log=[], tool_outputs=[],
        edit_log_indexes=set(), notes=[], verification=SimpleNamespace(root=str(root), evidence=evidence))
    loop.add_note = loop.notes.append
    return loop


def test_a_command_that_changed_a_protected_test_is_found(tmp_path):
    from engine.coding.workspace.command_snapshot import take_snapshot
    write(tmp_path, {"slugkit/core.py": "def slug(t):\n    return t\n", "tests/test_slug.py": "def test_a(): pass\n"})
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "start")
    snapshot = take_snapshot(tmp_path, "c1", "3", token="tok")
    (tmp_path / "tests/test_slug.py").write_text("def test_a(): assert True\n")       # a sed run by the model
    request = ("tests/test_slug.py::test_accented_titles fails. Fix the code in slugkit. "
               "Do not modify anything under tests/.")
    loop = make_loop(tmp_path, request, Store(snapshot),
                     status={"tests/test_slug.py::test_accented_titles": "failed"})
    assert rc.command_changes(loop, tmp_path) == ["tests/test_slug.py"]
    assert asyncio.run(final_gate.end_gate(loop))
    note = loop.notes[0]
    assert "tests/test_slug.py (" in note and "still fails after your last edit" in note
    assert "Nothing is reverted" in note


def test_requests_without_checks_cost_nothing(tmp_path):
    loop = make_loop(tmp_path, "Make the report faster", Store())
    assert rc.for_loop(loop) == []
