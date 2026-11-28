"""
The built-in specialists as one Markdown file each (I173, D44): engine/agents/specialists/builtin/<name>.md read with
the domain agents' frontmatter reader; a malformed file fails loudly, naming the file and the field.
"""

from __future__ import annotations

import pytest

from engine.agents.specialists import specialists
from engine.domains.framework.agent_files import AgentSpecError

GOOD = "---\nname: helper\ndescription: does one thing\ntools:\n  - read_file\n  - web_search\n---\nYou help.\n"


def _write(tmp_path, text, name="helper"):
    path = tmp_path / f"{name}.md"
    path.write_text(text, encoding="utf-8")
    return path


def test_every_file_is_a_listed_specialist():
    files = sorted(path.stem for path in specialists.FOLDER.glob("*.md"))
    assert files == sorted(specialists.ORDER)
    assert tuple(specialists.SPECIALISTS) == specialists.ORDER


def test_a_good_file(tmp_path):
    spec = specialists.load_specialist(_write(tmp_path, GOOD))
    assert spec == specialists.SpecialistSpec("helper", "does one thing", "You help.", ("read_file", "web_search"))


@pytest.mark.parametrize("text, field", [
    (GOOD.replace("description: does one thing\n", ""), "description"),
    (GOOD.replace("name: helper\n", "name: other\n"), "name"),
    (GOOD.replace("tools:\n  - read_file\n  - web_search\n", "tools: read_file\n"), "tools"),
    (GOOD.replace("---\nYou help.\n", "model: x\n---\nYou help.\n"), "model"),
    (GOOD.replace("You help.\n", ""), ""),
    ("no frontmatter\n", ""),
])
def test_a_malformed_file_names_the_field(tmp_path, text, field):
    with pytest.raises(AgentSpecError) as caught:
        specialists.load_specialist(_write(tmp_path, text))
    assert caught.value.field == field and "helper.md" in str(caught.value)


def test_a_file_not_in_the_order_is_refused(tmp_path):
    _write(tmp_path, GOOD)
    with pytest.raises(AgentSpecError, match="helper"):
        specialists.load_all(tmp_path)


def test_the_explorer_tools_come_from_its_file():
    assert specialists.EXPLORER_TOOLS == specialists.EXPLORER.tool_names
    assert specialists.EXPLORER.name == "explorer" and "code EXPLORER" in specialists.EXPLORER.role_prompt


def test_the_explorer_is_not_a_specialist():
    """D49: delegate_task no longer offers the explorer; the explore tool keeps it."""
    from engine.tools.orchestration.delegation import AGENT_PROPERTY, DelegateParallelTool

    assert "explorer" not in specialists.SPECIALISTS and "explorer" not in specialists.specialist_summaries()
    assert "explorer" not in AGENT_PROPERTY["description"] and "explorer" not in DelegateParallelTool.description
