"""
Knowledge proposals splice only the target section (engine/coding/knowledge/proposals.py, review 2026-10-29): the
user's own ## sections and ### sub-headings survive an entry and a regeneration.
"""

from __future__ import annotations

from engine.coding.knowledge.base import parse_sections
from engine.coding.knowledge.proposals import build_generation, with_entry

FILE = ("# Engineering knowledge\n\n## Architecture\nold layout\n\n### Storage\nSQLite, one file per user\n\n"
        "## Team notes\nask Ada before touching billing\n\n## Decisions\n- (none yet)\n\n## Incidents\n- one\n")


def _project(tmp_path):
    (tmp_path / ".carlegid").mkdir()
    (tmp_path / ".carlegid" / "knowledge.md").write_text(FILE, encoding="utf-8")
    return tmp_path


def test_an_entry_keeps_unknown_sections_and_sub_headings(tmp_path):
    current, updated = with_entry(_project(tmp_path), "file", "Decisions", "2026-10-29: keep YAML")
    assert current == FILE
    assert "## Team notes\nask Ada" in updated and "### Storage\nSQLite" in updated
    assert parse_sections(updated)["Decisions"] == "- 2026-10-29: keep YAML"
    _, again = with_entry(tmp_path, "file", "Incidents", "two")
    assert parse_sections(again)["Incidents"] == "- one\n- two"


def test_a_generation_replaces_only_the_generated_bodies(tmp_path):
    _, updated = build_generation(_project(tmp_path), "file", {"Architecture": "new layout", "Commands": "make test"})
    sections = parse_sections(updated)
    assert sections["Architecture"] == "new layout" and sections["Commands"] == "make test"
    assert "### Storage\nSQLite" in updated and "## Team notes\nask Ada" in updated and "- one" in updated
    _, fresh = build_generation(tmp_path / "missing", "file", {"Architecture": "a"})
    assert parse_sections(fresh)["Architecture"] == "a" and parse_sections(fresh)["Decisions"] == "- (none yet)"
