"""
PC-8.7, targeted checks on complex changes (engine/coding/verification/contract_diff.py, targeted_checks.py,
tests_edited.py): the kind of change (API, migration, refactor), public signatures that no longer accept the old calls,
callers broken by the change (checked against the modules before and after the turn, so an old problem is not this
turn's), endpoints that lost their permission check, a migration without a way back or never tried on old data, a
refactor whose tests pass on the old code and not on the new one; the edited pre-existing tests with the reason in
the agent's own words, asked once at the end of the turn only with the targeted checks on. Real pytest processes on
tiny projects; no model.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

from engine.coding.verification import (VerificationSession, contract_diff, delivery_evidence, targeted_checks,
                                         tests_edited)


def _write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)


def _turn(tmp_path: Path, before: dict[str, str], after: dict[str, str]) -> VerificationSession:
    root = tmp_path / "proj"
    _write(root, {"pytest.ini": "[pytest]\n", **before})
    session = VerificationSession(root, python=sys.executable, store_dir=tmp_path / "store",
                                  work_dir=tmp_path / "work", level="standard")
    for relative, text in after.items():
        asyncio.run(session.before_edit([root / relative]))
        _write(root, {relative: text})
        session.note_edit(root / relative)
    return session


def _check(result: dict, name: str) -> dict:
    return next(row for row in result["checks"] if row["check"] == name)


# --------------------------------------------------------------------------- #
# Pure readings
# --------------------------------------------------------------------------- #

def test_signature_changes_name_what_no_longer_accepts_the_old_calls():
    old = ("def total(items, tax=0.2):\n    pass\n\n\ndef keep(a):\n    pass\n\n\nclass Cart:\n"
           "    def add(self, item, qty=1):\n        pass\n\n\ndef _private(x):\n    pass\n")
    new = ("def total(items, tax):\n    pass\n\n\ndef keep(a, b=1):\n    pass\n\n\nclass Cart:\n"
           "    def add(self, product, qty=1):\n        pass\n\n\ndef _private():\n    pass\n")
    details = {c["symbol"]: c["detail"] for c in contract_diff.signature_changes(old, new)}
    assert details == {"total": "total: parameter 'tax' no longer has a default",
                       "Cart.add": "Cart.add: parameter 'item' renamed or moved (now 'product')"}
    assert contract_diff.signature_changes(old, "def keep(a):\n    pass\n")[0]["change"] == "removed"
    assert contract_diff.signature_changes(None, new) == []                            # a new module


def test_kinds_of_change():
    assert contract_diff.change_kinds("add a field", ["app/api/users.py", "db/migrations/0002_add.py"]) == [
        "api", "migration"]
    texts = {"svc.py": "@router.get('/x')\ndef x():\n    pass\n"}
    assert contract_diff.change_kinds("", ["svc.py"], texts) == ["api"]
    assert "refactor" in contract_diff.change_kinds("refactor the parser into two modules", ["parser.py"])


def test_a_permission_check_removed_or_missing_on_a_new_endpoint_is_found():
    old = ("@app.get('/users')\n@login_required\ndef users():\n    pass\n\n\n"
           "@app.get('/items')\n@login_required\ndef items():\n    pass\n")
    new = ("@app.get('/users')\ndef users():\n    pass\n\n\n@app.get('/items')\n@login_required\ndef items():\n"
           "    pass\n\n\n@app.delete('/items/{i}')\ndef drop(i):\n    pass\n")
    changes = {c["symbol"]: c["change"] for c in contract_diff.permission_changes("api.py", old, new)}
    assert changes == {"users": "guard_removed", "drop": "unguarded_new"}
    js_old = "router.post('/pay', requireAuth, pay)\n"
    js_new = "router.post('/pay', pay)\n"
    assert contract_diff.permission_changes("routes.js", js_old, js_new)[0]["symbol"] == "POST /pay"


def test_a_migration_needs_a_way_back():
    alembic = "def upgrade():\n    op.add_column('t', 'c')\n\n\ndef downgrade():\n    pass\n"
    assert contract_diff.recovery("alembic/versions/1_a.py", alembic) == (False, "downgrade() does nothing")
    django = ("class Migration(migrations.Migration):\n    operations = [migrations.RunPython(forwards)]\n")
    assert contract_diff.recovery("app/migrations/0002.py", django) == (False, "RunPython without reverse_code")
    assert contract_diff.recovery("db/1.sql", "ALTER TABLE t ADD c int;\n-- down\nALTER TABLE t DROP c;")[0]
    assert contract_diff.recovery("db/2.sql", "ALTER TABLE t ADD c int;", ["2.down.sql"])[0]
    assert contract_diff.recovery("notes.py", "x = 1\n") == (None, "")


# --------------------------------------------------------------------------- #
# The checks on a project
# --------------------------------------------------------------------------- #

LIB = "def total(items, tax=0.2):\n    return sum(items) * (1 + tax)\n"
CALLER = "from lib import total\n\n\ndef invoice(items):\n    return total(items)\n"
CALLER_TEST = "from report import invoice\n\n\ndef test_invoice():\n    assert invoice([10]) == 12.0\n"


def test_a_caller_broken_by_the_new_signature_fails_compatibility(tmp_path):
    session = _turn(tmp_path, {"lib.py": LIB, "report.py": CALLER, "tests/test_report.py": CALLER_TEST},
                    {"lib.py": "def total(items, tax):\n    return sum(items) * (1 + tax)\n"})
    try:
        result = asyncio.run(targeted_checks.run(session, "make tax explicit"))
    finally:
        session.cleanup()
    assert result["callers"] == ["report.py"]
    compatibility = _check(result, "compatibility")
    assert compatibility["status"] == "failed" and compatibility["items"][0].startswith("report.py:5")
    callers = _check(result, "callers_tests")
    assert callers["status"] == "failed" and callers["items"]                 # the caller's test fails now
    assert "compatibility" in targeted_checks.note(result)


def test_a_compatible_change_passes_and_a_contract_change_without_broken_callers_is_a_warning(tmp_path):
    session = _turn(tmp_path, {"lib.py": LIB, "report.py": CALLER, "tests/test_report.py": CALLER_TEST},
                    {"lib.py": LIB + "\n\ndef unused(a):\n    return a\n"})
    try:
        result = asyncio.run(targeted_checks.run(session, ""))
        assert _check(result, "compatibility")["status"] == "passed"
        assert _check(result, "callers_tests")["status"] == "passed"
        assert targeted_checks.note(result) == ""
    finally:
        session.cleanup()
    session = _turn(tmp_path / "b", {"lib.py": LIB + "\n\ndef old(a):\n    return a\n", "report.py": CALLER},
                    {"lib.py": LIB})
    try:
        result = asyncio.run(targeted_checks.run(session, ""))
    finally:
        session.cleanup()
    row = _check(result, "compatibility")
    assert row["status"] == "warning" and row["items"] == ["old removed"]


def test_a_refactor_that_changes_behaviour_is_caught_on_the_old_and_new_code(tmp_path):
    session = _turn(tmp_path, {"lib.py": LIB, "report.py": CALLER, "tests/test_report.py": CALLER_TEST},
                    {"lib.py": "def total(items, tax=0.25):\n    return sum(items) * (1 + tax)\n"})
    try:
        result = asyncio.run(targeted_checks.run(session, "refactor the tax computation"))
    finally:
        session.cleanup()
    assert result["kinds"] == ["refactor"]
    row = _check(result, "behaviour")
    assert row["status"] == "failed" and row["items"] == ["tests/test_report.py::test_invoice"] and row["count"] == 1


def test_an_api_change_checks_permissions_and_a_migration_its_way_back_and_old_data(tmp_path):
    api_old = "@app.get('/a')\n@login_required\ndef a():\n    pass\n"
    migration = "def upgrade():\n    pass\n"
    session = _turn(tmp_path, {"api/views.py": api_old}, {"api/views.py": "@app.get('/a')\ndef a():\n    pass\n",
                                                           "migrations/0002_prices.py": migration})
    try:
        result = asyncio.run(targeted_checks.run(session, "add the prices table"))
    finally:
        session.cleanup()
    assert result["kinds"] == ["api", "migration"]
    assert _check(result, "permissions")["status"] == "failed"
    assert _check(result, "recovery")["items"] == ["migrations/0002_prices.py: upgrade() without downgrade()"]
    old = _check(result, "old_data")
    assert old["status"] == "not_run" and "not tried on old data" in old["reason"]


# --------------------------------------------------------------------------- #
# Existing tests edited, and why
# --------------------------------------------------------------------------- #

def test_edited_existing_tests_are_listed_with_the_agents_own_reason(tmp_path):
    old_test = "def test_a():\n    assert 1 == 1\n\n\ndef test_b():\n    assert 2 == 2\n"
    session = _turn(tmp_path, {"lib.py": LIB, "tests/test_lib.py": old_test},
                    {"tests/test_lib.py": old_test.replace("2 == 2", "3 == 3"),
                     "tests/test_new.py": "def test_c():\n    assert True\n"})
    try:
        texts = ["I fixed it. I changed test_b in tests/test_lib.py because the expected total includes tax now."]
        found = tests_edited.rows(session, texts, "fix the totals")
        assert [row["file"] for row in found] == ["tests/test_lib.py"]           # a new test file is not an edit
        assert found[0]["tests"] == ["test_b"] and found[0]["reason_source"] == "answer"
        assert "expected total includes tax" in found[0]["reason"] and tests_edited.question(found) == ""
        silent = tests_edited.rows(session, ["Done."], "fix the totals")
        assert silent[0]["reason"] == "" and "tests/test_lib.py" in tests_edited.question(silent)
        asked = tests_edited.rows(session, ["Done."], "update the tests for the new totals")
        assert asked[0]["requested"] and tests_edited.question(asked) == ""
    finally:
        session.cleanup()


class _Recorder:
    def __init__(self):
        self.parts = {}

    def set_part(self, name, value):
        self.parts[name] = value

    def decision(self, *args, **kwargs):
        pass


def _loop(session, *, targeted: bool, notice: bool = True, messages: list | None = None):
    agent = SimpleNamespace(targeted_checks=targeted, tests_edited_notice=notice, bug_reproducer_first=False)
    conversations = SimpleNamespace(list_messages=lambda _cid: messages or [])
    services = SimpleNamespace(settings=SimpleNamespace(agent=agent), conversations=conversations)
    context = SimpleNamespace(project_root=str(session.root), services=services, conversation_id="c1")
    notes: list[str] = []
    loop = SimpleNamespace(_services=services, _ctx=context, verification=session, add_note=notes.append,
                           task_recorder=_Recorder(), echo_request="make tax explicit")
    return loop, context, notes


def test_the_end_gate_gives_the_problems_and_the_question_once_then_the_card_shows_them(tmp_path):
    old_test = "from lib import total\n\n\ndef test_total():\n    assert total([10]) == 12.0\n"
    session = _turn(tmp_path, {"lib.py": LIB, "report.py": CALLER, "tests/test_lib.py": old_test},
                    {"lib.py": "def total(items, tax):\n    return sum(items) * (1 + tax)\n",
                     "tests/test_lib.py": old_test.replace("total([10])", "total([10], 0.2)")})
    loop, context, notes = _loop(session, targeted=True, messages=[{"role": "user", "content": "go"},
                                                                    {"role": "assistant", "content": "Done."}])
    try:
        assert asyncio.run(delivery_evidence.end_gate(loop, session)) is True
        assert "[Targeted checks]" in notes[0] and "[Existing tests edited]" in notes[0]
        assert asyncio.run(delivery_evidence.end_gate(loop, session)) is False         # once per turn
        card = {"proof": {}}
        asyncio.run(delivery_evidence.attach(card, session, context, loop))
    finally:
        session.cleanup()
    proof = card["proof"]
    assert _check(proof["targeted_checks"], "compatibility")["status"] == "failed"
    assert proof["tests_edited"][0]["file"] == "tests/test_lib.py" and proof["tests_edited"][0]["asked"]
    assert loop.task_recorder.parts["proof"] is proof


def test_off_by_default_only_the_notice_reports(tmp_path):
    old_test = "def test_a():\n    assert 1 == 1\n"
    session = _turn(tmp_path, {"lib.py": LIB, "tests/test_a.py": old_test},
                    {"tests/test_a.py": old_test.replace("1 == 1", "2 == 2"), "lib.py": LIB + "\nX = 1\n"})
    loop, context, notes = _loop(session, targeted=False)
    try:
        assert asyncio.run(delivery_evidence.end_gate(loop, session)) is False and not notes
        card = {"proof": {}}
        asyncio.run(delivery_evidence.attach(card, session, context, loop))
    finally:
        session.cleanup()
    assert "targeted_checks" not in card["proof"]
    assert card["proof"]["tests_edited"][0]["reason_source"] == "none"
    from engine.core.settings.agent_coding import CodingReviewSettings
    defaults = CodingReviewSettings()
    assert defaults.targeted_checks is False and defaults.tests_edited_notice is True
