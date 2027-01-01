"""
Instruction packs on a coding turn (engine/agents/prompts/instruction_packs.py matches_coding, bench 2026-12-25): the
words of a request about code ("report", "summary", "find out") do not bring the procedure of a document; a named file
type, a pack for code and the user's own packs still count. Any other turn is as before.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from engine.agents.prompts.instruction_packs import InstructionPackLibrary

BUILT_IN = Path(__file__).resolve().parents[4] / "config" / "instruction_packs"


def _names(library: InstructionPackLibrary, text: str, coding: bool) -> list[str]:
    return [pack.name for pack in library.match(text, coding=coding)]


@pytest.fixture
def library(tmp_path) -> InstructionPackLibrary:
    return InstructionPackLibrary(BUILT_IN, tmp_path)


@pytest.mark.parametrize("text, elsewhere", [
    ("The monthly report puts some rows in the wrong month: fix it", "documents"),
    ("the summary() helper returns the wrong total", "summaries"),
    ("find out why the cache never expires", "web-research"),
    ("validate the email field of the form", "email"),
])
def test_words_about_code_bring_no_document_pack(library, text, elsewhere):
    assert _names(library, text, coding=True) == []
    assert _names(library, text, coding=False) == [elsewhere]


def test_a_named_file_type_still_brings_its_pack(library):
    assert _names(library, "write the results to report.docx", coding=True) == ["documents"]
    assert _names(library, "crea budget.xlsx con i totali", coding=True) == ["spreadsheets"]
    assert _names(library, "export_report.py prints nothing", coding=True) == []
    assert _names(library, "the code is in src/text.rs and src/report.rs", coding=True) == []


@pytest.mark.parametrize("text, name", [
    ("the pytest suite needs a virtualenv", "python"),
    ("refactor this module", "code-review"),
    ("too slow: find a better algorithm", "algorithms"),
])
def test_a_pack_for_code_counts_as_before(library, text, name):
    assert _names(library, text, coding=True) == _names(library, text, coding=False) == [name]


def test_a_code_pack_is_not_hidden_by_a_document_pack(library):
    text = "the report, the monthly report and the report header are wrong: run pytest"
    assert _names(library, text, coding=False) == ["documents"]
    assert _names(library, text, coding=True) == ["python"]


def test_the_users_own_pack_always_counts(tmp_path):
    (tmp_path / "mine.md").write_text("---\nname: mine\ndescription: d\ntriggers: ledger\n---\nbody\n", encoding="utf-8")
    assert _names(InstructionPackLibrary(BUILT_IN, tmp_path), "fix the ledger", coding=True) == ["mine"]
