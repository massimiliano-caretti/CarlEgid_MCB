"""
Domain agents as one Markdown file each (I172, D43 hybrid; engine/domains/framework/agent_files.py):

  - every built-in agent's <name>.md parses, is named after its agent, and its auto tools are tools the agent has;
  - a malformed file fails loudly naming the file and the field: no frontmatter, unknown key, a code field in the
    file, a wrong type, a missing or mismatched name, an invalid declaration, a field given twice;
  - the registry raises a malformed built-in file at startup instead of skipping the agent;
  - agent_file_text() writes a file that reads back to the same declaration (long sentences folded, regexes not).
"""

from __future__ import annotations

import sys
import textwrap

import pytest

from engine.domains.framework import registry
from engine.domains.framework.agent_files import (AgentSpecError, agent_file_text, load_agent, parse_agent_file)

GOOD = textwrap.dedent("""\
    ---
    # a comment
    name: tidepool
    label: Tide pool
    description: reads tide tables and plans rock-pool visits
    triggers:
      - tide table
      - re:\\btide pools?\\b
    examples:
      - when is low tide tomorrow?
    owner_only: false
    max_steps: 12
    think: true
    ---
    ## Method

    Compute the tides with the tool.
    """)


def _write(tmp_path, text, name="tidepool"):
    path = tmp_path / f"{name}.md"
    path.write_text(text, encoding="utf-8")
    return path


def test_a_good_file_becomes_a_domain_agent(tmp_path):
    agent = load_agent(_write(tmp_path, GOOD))
    assert agent.name == "tidepool" and agent.triggers == ("tide table", "re:\\btide pools?\\b")
    assert agent.owner_only is False and agent.max_steps == 12 and agent.think is True
    assert agent.playbook == "## Method\n\nCompute the tides with the tool." and registry.playbook_text(agent)
    assert agent.agent_tools == () and agent.models == () and agent.effort == ""


def test_code_fields_come_from_agent_py(tmp_path):
    def factory():
        return None

    agent = load_agent(_write(tmp_path, GOOD), agent_tools=(factory,), main_keywords=r"\btide\b")
    assert agent.agent_tools == (factory,) and agent.main_keywords == r"\btide\b"
    with pytest.raises(TypeError):
        load_agent(_write(tmp_path, GOOD), playbook="x")


@pytest.mark.parametrize("text, field", [
    ("no frontmatter at all\n", ""),
    (GOOD.replace("max_steps: 12\n", "max_step: 12\n"), "max_step"),
    (GOOD.replace("max_steps: 12\n", "agent_tools: [x]\n"), "agent_tools"),
    (GOOD.replace("  - when is low tide tomorrow?\n", "  - when is low tide tomorrow?\n  - yes\n"), "examples"),
    (GOOD.replace("triggers:\n  - tide table\n  - re:\\btide pools?\\b\n", "triggers: tide table\n"), "triggers"),
    (GOOD.replace("owner_only: false", "owner_only: 'no'"), "owner_only"),
    (GOOD.replace("max_steps: 12", "max_steps: true"), "max_steps"),
    (GOOD.replace("think: true", "think: maybe"), "think"),
    (GOOD.replace("label: Tide pool\n", ""), "label"),
    (GOOD.replace("name: tidepool", "name: rockpool"), "name"),
    (GOOD.replace("description: reads tide tables and plans rock-pool visits", "description: [a, b]"), "description"),
])
def test_a_malformed_file_names_the_file_and_the_field(tmp_path, text, field):
    path = _write(tmp_path, text)
    with pytest.raises(AgentSpecError) as caught:
        load_agent(path)
    assert caught.value.path == str(path) and caught.value.field == field
    assert str(path) in str(caught.value) and field in str(caught.value)


def test_an_invalid_declaration_is_refused_with_the_file(tmp_path):
    text = GOOD.replace("triggers:\n  - tide table\n  - re:\\btide pools?\\b\n", "").replace(
        "examples:\n  - when is low tide tomorrow?\n", "")
    path = _write(tmp_path, text)
    with pytest.raises(AgentSpecError, match="no way to be offered") as caught:
        load_agent(path)
    assert str(path) in str(caught.value)
    with pytest.raises(AgentSpecError, match="effort"):
        load_agent(_write(tmp_path, GOOD.replace("think: true", "effort: extreme")))


def test_a_field_in_the_file_and_in_agent_py_is_refused(tmp_path):
    with pytest.raises(AgentSpecError) as caught:
        load_agent(_write(tmp_path, GOOD), max_steps=3)
    assert caught.value.field == "max_steps"


def test_registry_raises_a_malformed_builtin_file(tmp_path, monkeypatch):
    package = tmp_path / "brokenagentpkg"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "agent.py").write_text(
        "from pathlib import Path\nfrom engine.domains.framework.agent_files import load_agent\n"
        "AGENT = load_agent(Path(__file__).with_name('tidepool.md'))\n", encoding="utf-8")
    _write(package, GOOD.replace("max_steps: 12", "max_steps: twelve"))
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setattr(registry, "BUILTIN_MODULES", ("brokenagentpkg.agent",))
    monkeypatch.setattr(registry, "_agents", {})
    monkeypatch.setattr(registry, "_loaded", False)
    try:
        with pytest.raises(AgentSpecError, match="max_steps"):
            registry.all_agents()
    finally:
        sys.modules.pop("brokenagentpkg.agent", None)
        sys.modules.pop("brokenagentpkg", None)


def test_agent_file_text_reads_back_the_same_declaration():
    from tests.support.samples.domain_agent_sample import AGENT

    text = agent_file_text(AGENT, registry.playbook_text(AGENT), header="sample")
    values, body = parse_agent_file(text)
    assert body == registry.playbook_text(AGENT)
    for key, value in values.items():
        assert getattr(AGENT, key) == value, key
    assert "\n# sample\n" in text and "main_keywords: brightest star|stella più luminosa\n" in text
    long = AGENT.__class__(name="longone", label="L", description="word " * 60 + "end", triggers=("re:" + "a " * 80,))
    text = agent_file_text(long, "")
    assert "description: >-\n" in text and "  - 're:" in text
    values, body = parse_agent_file(text)
    assert values["description"] == long.description and values["triggers"] == long.triggers and body == ""


# --------------------------------------------------------------------------- #
# The built-in files
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("agent", registry.all_agents(), ids=lambda agent: agent.name)
def test_builtin_auto_tools_are_tools_of_the_agent(agent):
    own = registry.declared_tool_names(agent) | {getattr(factory, "name", "") for factory in agent.main_tools}
    assert set(agent.auto_tools) <= own, set(agent.auto_tools) - own
