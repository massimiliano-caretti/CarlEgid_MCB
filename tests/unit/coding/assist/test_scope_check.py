"""
Unrelated hunks at the end of a coding turn (engine/coding/assist/scope_check.py, wired in loop_hooks.turn_end_gate):
on a synthetic diff the files the request names, their tests and package siblings, the files imported by / importing
an anchor and the callers found in the repository index are related; the rest is reported with its hunk count, once,
as information and as rows of the verification card. With the setting off nothing is computed.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.coding.assist import scope_check
from engine.coding.assist.scope_check import ScopeFinding, unrelated_changes
from tests.unit.coding.assist.test_self_review import BIG, answer, run_turn, write

LIB_BEFORE = "def parse(text, strict=False):\n    return text.strip()\n"
LIB_AFTER = "def parse(text, *, strict):\n    return text.strip() if strict else text\n"
UTIL_BEFORE = "".join(f"def u{i}():\n    return {i}\n\n\n" for i in range(6))
UTIL_AFTER = UTIL_BEFORE.replace("return 0", "return 100").replace("return 5", "return 500")   # two distant changes


def change(project: Path, rel: str, before: str | None, after: str) -> tuple[Path, str | None]:
    path = project / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(after)
    return path, before


def paths(findings: list[ScopeFinding]) -> list[str]:
    return [f.path for f in findings]


def test_unrelated_files_with_hunk_counts_related_tests_siblings_and_imports(tmp_path):
    project = tmp_path / "proj"
    changes = [
        change(project, "pkg/lib.py", LIB_BEFORE, LIB_AFTER),                                 # named
        change(project, "pkg/app.py", "x = 1\n", "from pkg.lib import parse\nx = parse('a', strict=True)\n"),  # sibling
        change(project, "tests/test_lib.py", None, "from pkg.lib import parse\n"),             # test of the module
        change(project, "cli/main.py", "run = None\n", "from pkg.lib import parse\nrun = parse\n"),  # imports the anchor
        change(project, "other/util.py", UTIL_BEFORE, UTIL_AFTER),                            # unrelated, 2 hunks
        change(project, "docs/notes.md", None, "# notes\n"),                                   # unrelated, new file
    ]
    (project / "pkg" / "__init__.py").write_text("")
    findings = unrelated_changes(project, changes, ["pkg/lib.py"])
    assert [(f.path, f.hunks) for f in findings] == [("other/util.py", 2), ("docs/notes.md", 1)]


def test_anchor_imported_by_the_changed_file_in_both_directions(tmp_path):
    project = tmp_path / "proj"
    (project / "pkg").mkdir(parents=True)
    (project / "pkg" / "__init__.py").write_text("")
    (project / "pkg" / "lib.py").write_text(LIB_BEFORE)                      # named but NOT changed
    only = [change(project, "cli/main.py", "run = None\n", "from pkg.lib import parse\nrun = parse\n")]
    assert unrelated_changes(project, only, ["pkg/lib.py"]) == []
    # the anchored changed file imports the other changed file (another package)
    changes = [change(project, "pkg/lib.py", LIB_BEFORE, "from other.helpers import clean\n" + LIB_AFTER),
               change(project, "other/helpers.py", "def clean(t):\n    return t\n", "def clean(t):\n    return t.strip()\n")]
    assert unrelated_changes(project, changes, ["pkg/lib.py"]) == []
    # a relative `from . import mod` and a JS relative import resolve too
    changes = [change(project, "pkg/lib.py", LIB_BEFORE, "from . import extra\n" + LIB_AFTER),
               change(project, "pkg/extra/__init__.py", "A = 1\n", "A = 2\n"),
               change(project, "web/app.js", "a;\n", "import { f } from '../shared/util.js';\nf();\n"),
               change(project, "shared/util.js", "export function f() {}\n", "export function f() { return 1; }\n")]
    assert unrelated_changes(project, changes, ["pkg/lib.py", "web/app.js"]) == []


def test_localized_files_anchor_no_anchor_and_files_put_back(tmp_path):
    project = tmp_path / "proj"
    changes = [change(project, "pkg/lib.py", LIB_BEFORE, LIB_AFTER),
               change(project, "other/util.py", UTIL_BEFORE, UTIL_AFTER)]
    assert paths(unrelated_changes(project, changes, [], localized=["pkg/lib.py"])) == ["other/util.py"]
    assert unrelated_changes(project, changes, [], localized=[]) == []           # nothing to judge against
    assert unrelated_changes(project, changes, ["other/util.py"]) and \
        paths(unrelated_changes(project, changes, ["other/util.py"])) == ["pkg/lib.py"]
    (project / "other" / "util.py").write_text(UTIL_BEFORE)                      # reverted before the end of the turn
    assert unrelated_changes(project, changes, ["pkg/lib.py"]) == []
    assert unrelated_changes(project, [], ["pkg/lib.py"]) == []


def test_index_call_graph_relates_a_caller(tmp_path, monkeypatch, services):
    from engine.coding import repo_index

    monkeypatch.setenv("CARLEGID_REPO_INDEX_DIR", str(tmp_path / "index"))
    project = tmp_path / "proj"
    (project / "pkg").mkdir(parents=True)
    (project / "reports").mkdir()
    (project / "pkg" / "__init__.py").write_text("")
    (project / "pkg" / "lib.py").write_text(LIB_BEFORE)
    (project / "reports" / "report.py").write_text("from pkg.lib import parse\n\n\ndef build(raw):\n    return parse(raw)\n")
    index = repo_index.get_index(project)
    assert index is not None
    index.refresh()
    assert repo_index.existing_index(project) is not None
    monkeypatch.setattr(scope_check, "import_targets", lambda root, rel, facts: set())   # the import relations off
    monkeypatch.setattr(scope_check, "_imports", lambda root, facts, target: False)
    changes = [change(project, "pkg/lib.py", LIB_BEFORE, LIB_AFTER),
               change(project, "reports/report.py", (project / "reports" / "report.py").read_text(),
                      "from pkg.lib import parse\n\n\ndef build(raw):\n    return parse(raw, strict=True)\n")]
    assert unrelated_changes(project, changes, ["pkg/lib.py"]) == []            # report.py calls the edited parse
    monkeypatch.setattr(scope_check, "_index", lambda root: None)
    assert paths(unrelated_changes(project, changes, ["pkg/lib.py"])) == ["reports/report.py"]
    repo_index.forget(project)


def test_note_and_card_rows():
    findings = [ScopeFinding("other/util.py", 2), ScopeFinding("docs/notes.md", 1)]
    note = scope_check.scope_note(findings)
    assert note.startswith("[Changes outside the request]") and "- other/util.py: 2 hunks" in note
    assert "- docs/notes.md: 1 hunk\n" in note and "Keep the diff minimal" in note
    assert scope_check.scope_note([]) == ""
    rows = scope_check.card_rows(findings, noted=True)
    assert [r["kind"] for r in rows] == ["scope", "scope"] and not any(r["blocking"] for r in rows)
    assert rows[0]["subject"] == "other/util.py" and rows[0]["params"] == {"path": "other/util.py", "hunks": 2}
    assert rows[0]["key"].startswith("{path}: {hunks} changed hunks") and rows[0]["sent_to_agent"] is True
    many = scope_check.scope_note([ScopeFinding(f"f{i}.py", 1) for i in range(12)])
    assert "... and 4 more files" in many


# --------------------------------------------------------------------------- #
# Agent loop: information note, session findings and card rows
# --------------------------------------------------------------------------- #

def test_turn_end_note_once_findings_on_the_session_and_card_rows(services, tmp_path, monkeypatch):
    from engine.coding.assist.loop_hooks import card_rows

    services.settings.agent.self_review = "off"
    project = tmp_path / "proj"
    final, fake, loop, _ = run_turn(services, project, monkeypatch,
                                    [write("pkg/lib.py", LIB_AFTER), write("other/util.py", UTIL_AFTER), answer("Done.")],
                                    request="Make strict keyword-only in pkg/lib.py", chat="chat-scope")
    assert final == "Done." and len(fake.calls) == 3                            # information only: no extra round
    assert loop.assist.scope_findings == [ScopeFinding("other/util.py", 1)] and loop.assist.scope_noted
    pending = [n for n in loop._pending_notes if "[Changes outside the request]" in n]
    assert len(pending) == 1 and "other/util.py: 1 hunk" in pending[0]
    rows = card_rows(loop)
    assert len(rows) == 1 and rows[0]["kind"] == "scope" and rows[0]["subject"] == "other/util.py"
    assert card_rows(SimpleNamespace(assist=None)) == [] and card_rows(SimpleNamespace()) == []


def test_setting_off_computes_nothing(services, tmp_path, monkeypatch):
    services.settings.agent.self_review = "off"
    services.settings.agent.unrelated_hunks_note = False
    _, fake, loop, _ = run_turn(services, tmp_path / "proj", monkeypatch,
                                [write("pkg/lib.py", LIB_AFTER), write("other/util.py", UTIL_AFTER), answer("Done.")],
                                request="Make strict keyword-only in pkg/lib.py", chat="chat-scope-off")
    assert loop.assist.scope_findings == [] and not loop.assist.scope_noted and loop._pending_notes == []


def test_scope_information_travels_with_the_self_review_note(services, tmp_path, monkeypatch):
    final, fake, loop, _ = run_turn(services, tmp_path / "proj", monkeypatch,
                                    [write("pkg/lib.py", BIG), write("other/util.py", UTIL_AFTER), answer("Done."),
                                     answer("reviewed, nothing to change")],
                                    request="Add the helpers to pkg/lib.py", chat="chat-scope-review")
    assert final == "Done." and len(fake.calls) == 4         # the reply to the review is not the answer
    last = str(fake.calls[3][-1]["content"])
    assert last.startswith("[Checks of this turn (information, no action required)]")
    assert "[Changes outside the request]" in last and "[Self-review before your final answer]" in last
    assert last.index("[Changes outside the request]") < last.index("[Self-review before your final answer]")


@pytest.mark.parametrize("names, expected", [(["pkg/lib.py"], True), (["lib.py"], True), (["pkg"], False), ([], False)])
def test_anchor_matching(names, expected):
    assert scope_check._matches("pkg/lib.py", names) is expected
