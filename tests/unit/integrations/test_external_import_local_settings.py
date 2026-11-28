"""
agent.permission_rules written into config/settings.local.yaml (engine/integrations/external_import/
local_settings.py): a text edit that keeps every other line and comment, checked by parsing the result again; a
shape it cannot edit safely is refused and the file left as it was.
"""

from __future__ import annotations

import pytest
import yaml

from engine.integrations.external_import.local_settings import merged_rules, with_rules, write_permission_rules

RULES = {"allow": ["Bash(npm test:*)"], "deny": ["Bash(rm -rf:*)"], "ask": []}


def test_a_missing_file_is_created_with_the_section(tmp_path):
    path = write_permission_rules(RULES, tmp_path / "settings.local.yaml")
    assert yaml.safe_load(path.read_text()) == {"agent": {"permission_rules": RULES}}


def test_a_file_without_the_agent_section_gets_it_appended_and_keeps_its_comments(tmp_path):
    path = tmp_path / "settings.local.yaml"
    path.write_text("# my machine\nollama:\n  base_url: http://127.0.0.1:11434   # local\n", encoding="utf-8")
    write_permission_rules(RULES, path)
    text = path.read_text()
    assert text.startswith("# my machine\nollama:\n  base_url: http://127.0.0.1:11434   # local\n")
    assert yaml.safe_load(text) == {"ollama": {"base_url": "http://127.0.0.1:11434"}, "agent": {"permission_rules": RULES}}


def test_an_agent_section_without_rules_gets_the_block_first_with_its_indent(tmp_path):
    path = tmp_path / "settings.local.yaml"
    path.write_text("agent:   # mine\n    python_executable: /opt/py   # env\nmemory:\n  x: 1\n", encoding="utf-8")
    write_permission_rules(RULES, path)
    text = path.read_text()
    assert "    python_executable: /opt/py   # env\n" in text and "agent:   # mine\n    permission_rules:\n" in text
    assert yaml.safe_load(text) == {"agent": {"python_executable": "/opt/py", "permission_rules": RULES},
                                    "memory": {"x": 1}}


def test_existing_rules_are_replaced_and_the_lines_around_them_stay(tmp_path):
    path = tmp_path / "settings.local.yaml"
    original = ("agent:\n  hooks: {}\n  permission_rules:          # old\n    allow:\n      - Read\n    deny: []\n"
                "\n  # keep this comment\n  effort: deep\nmemory:\n  y: 2\n")
    path.write_text(original, encoding="utf-8")
    write_permission_rules(RULES, path)
    text = path.read_text()
    assert "  # keep this comment\n  effort: deep\n" in text and "- Read" not in text
    assert yaml.safe_load(text) == {"agent": {"hooks": {}, "permission_rules": RULES, "effort": "deep"},
                                    "memory": {"y": 2}}


def test_an_inline_value_is_replaced_too():
    text = with_rules("agent:\n  permission_rules: {allow: [Read]}\n  effort: fast\n", RULES)
    assert yaml.safe_load(text) == {"agent": {"permission_rules": RULES, "effort": "fast"}}


@pytest.mark.parametrize("original", ["agent: {effort: fast}\n", "- a list\n", "agent: [1]\n"])
def test_a_shape_that_cannot_be_edited_safely_is_refused_and_left_untouched(tmp_path, original):
    path = tmp_path / "settings.local.yaml"
    path.write_text(original, encoding="utf-8")
    with pytest.raises(ValueError):
        write_permission_rules(RULES, path)
    assert path.read_text() == original


def test_the_merge_keeps_the_current_rules_first_without_repeats():
    current = {"allow": ["Read", "Bash(npm test:*)"], "deny": "WebFetch", "ask": {"not": "a list"}}
    assert merged_rules(current, RULES) == {"allow": ["Read", "Bash(npm test:*)"],
                                            "deny": ["WebFetch", "Bash(rm -rf:*)"], "ask": []}
    assert merged_rules(None, {}) == {"allow": [], "deny": [], "ask": []}
