"""
The agent descriptor (engine/domains/framework/descriptor.py): one structure per agent, every view rendered from it,
cuts at sentence boundaries. Every built-in agent has a complete, non-truncated descriptor; its descriptions make no
claim the code does not support in the forms that were found (results "exact", an unconditional GPU); its delegated
runs are told about the tools that do its work.
"""

from __future__ import annotations

import logging
import re
from types import SimpleNamespace

import pytest

from engine.domains.framework import descriptor, registry

logging.getLogger("engine.domains.framework.registry").setLevel(logging.ERROR)
DOMAIN_AGENTS = sorted(registry.all_agents(), key=lambda agent: agent.name)
SNAKE_CASE = re.compile(r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b")
# Tools every agent may have whose own description is enough (no playbook line needed)
GENERIC_TOOLS = {"read_file", "write_file", "list_directory", "find_files", "inspect_file", "ask_user", "edit_file",
                 "summarize_document", "create_document", "create_spreadsheet", "web_search", "fetch_webpage",
                 "extract_archive", "ocr_document", "download_file", "show_to_user", "install_package"}


# --------------------------------------------------------------------------- #
# Cuts
# --------------------------------------------------------------------------- #

def test_cut_keeps_a_text_that_fits_and_prefers_a_whole_sentence():
    assert descriptor.cut("Short text.", 160) == "Short text."
    text = "First sentence is here. " + "Second one goes on and on with many words " * 5
    assert descriptor.cut(text, 60) == "First sentence is here."


def test_cut_never_breaks_a_word_and_marks_a_cut_inside_a_sentence():
    text = "alpha beta gamma, delta epsilon zeta, eta theta iota kappa lambda mu nu xi omicron pi rho sigma"
    cut = descriptor.cut(text, 50)
    assert len(cut) <= 50 and cut.endswith("…")
    assert text.startswith(cut[:-1]) and text[len(cut) - 1] in " ,"


def test_first_sentence_and_summary_rule():
    assert descriptor.first_sentence("Does things. And more.") == "Does things."
    assert descriptor.summary_ok("Does one useful thing.")
    assert not descriptor.summary_ok("Does one thing. And another.")
    assert not descriptor.summary_ok("No final stop")
    assert not descriptor.summary_ok("x" * 160 + ".")


# --------------------------------------------------------------------------- #
# Every built-in agent
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("agent", DOMAIN_AGENTS, ids=lambda agent: agent.name)
def test_every_domain_agent_has_a_complete_descriptor(agent):
    item = descriptor.for_domain(agent)
    assert item.missing_parts() == []
    assert descriptor.summary_ok(agent.summary), agent.summary
    assert not SNAKE_CASE.search(agent.summary), "a summary names no CarlEgid tool (it is exported to MCP clients)"
    for text in (item.list_line(), item.menu_line(), item.details()):
        assert agent.summary in text and "…" not in text


@pytest.mark.parametrize("agent", DOMAIN_AGENTS, ids=lambda agent: agent.name)
def test_descriptions_claim_no_exact_numbers_and_no_unconditional_gpu(agent):
    texts = " ".join((agent.summary, agent.description, agent.boundary, agent.inputs, agent.produces, agent.limits))
    assert not re.search(r"\bexact(ly)?\b", texts, re.IGNORECASE), "numeric results are computed, not exact"
    assert not re.search(r"\bon the GPU\b", texts), "the hardware is optional: say when it is used"


@pytest.mark.parametrize("agent", DOMAIN_AGENTS, ids=lambda agent: agent.name)
def test_the_playbook_names_every_tool_that_exists_only_in_its_runs(agent):
    playbook = registry.playbook_text(agent)
    own = {factory.name for factory in agent.agent_tools if isinstance(getattr(factory, "name", None), str)}
    assert not sorted(name for name in own - GENERIC_TOOLS if name not in playbook)


def test_specialists_have_their_descriptor_and_name_their_key_tools():
    from engine.agents.specialists.specialists import SPECIALISTS

    for spec in SPECIALISTS.values():
        item = descriptor.for_specialist(spec)
        assert [part for part in descriptor.REQUIRED_PARTS if not getattr(item, part)] == [], spec.name
        assert len(item.summary) <= descriptor.SUMMARY_CHARS and "…" not in item.summary
        unnamed = [name for name in spec.tool_names if name not in GENERIC_TOOLS | {"run_python", "python_session",
                   "run_shell", "list_fonts", "git_log", "lookup_api", "show_to_user",
                   # the coding method chooses the edit tools by the model's edit format (prompts.py), not the role
                   "multi_edit", "apply_patch"} and name not in spec.role_prompt]
        assert not unnamed, (spec.name, unnamed)


def test_the_role_prompt_carries_the_descriptor():
    agent = registry.get("electronics")
    prompt = registry.role_prompt(agent, None)
    assert f"What a task gives you: {descriptor.one_line(agent.inputs)}" in prompt
    assert f"What you return: {descriptor.one_line(agent.produces)}" in prompt
    assert descriptor.one_line(agent.limits) in prompt


def test_changes_and_network_are_read_from_the_tools_and_services():
    from engine.agents.specialists.specialists import SPECIALISTS

    email = descriptor.for_specialist(SPECIALISTS["email"])
    assert "send_email" in email.write_tools and email.network and not email.reads_only
    health = descriptor.for_domain(registry.get("health"))
    assert not health.online and not health.network
    electronics = descriptor.for_domain(registry.get("electronics"))
    assert electronics.online and "Network: online services" in electronics.details()
    assert "dependency check" in electronics.details()            # availability is never static text


def test_offer_lines_are_unchanged_by_the_descriptor():
    """The Agent Gate keeps its measured offer line: label + scope description."""
    for agent in DOMAIN_AGENTS:
        assert descriptor.for_domain(agent).offer_line == agent.offer_line == \
            f"domain agent ({agent.label}): {agent.description}"


# --------------------------------------------------------------------------- #
# Custom agents (the user's file is only read)
# --------------------------------------------------------------------------- #

def test_custom_agent_descriptor_from_its_definition():
    from engine.agents.custom.definition import parse_agent_file
    from engine.agents.custom.turn import delegate_summary

    text = "---\nname: tester\ndescription: Writes unit tests. Also reviews them carefully.\ntools: Read, Grep\n---\nBody"
    definition = parse_agent_file(text)
    item = descriptor.for_custom(definition)
    assert item.summary == "Writes unit tests." and item.reads_only
    assert delegate_summary(definition) == "custom agent: Writes unit tests. Also reviews them carefully."
    open_ended = descriptor.for_custom(parse_agent_file("---\nname: free\ndescription: anything\n---\nBody"))
    assert not open_ended.reads_only and "no tool allowlist" in open_ended.details()


# --------------------------------------------------------------------------- #
# list_agents
# --------------------------------------------------------------------------- #

def _context(services):
    return SimpleNamespace(services=services, restricted=False, user_id=None, project_root=None)


def test_list_agents_shows_whole_summaries_and_describes_one_agent(services):
    import asyncio

    from engine.tools.orchestration.agent_list import ListAgentsTool

    tool = ListAgentsTool()
    listing = asyncio.run(tool.run({"kind": "domain"}, _context(services))).output
    for agent in registry.active_agents(services.settings, restricted=False):
        assert f"- {agent.name} ({agent.label}): {agent.summary} [" in listing
    assert "…" not in listing
    details = asyncio.run(tool.run({"describe": "electronics"}, _context(services)))
    assert details.ok and details.output.startswith("electronics (") and "Limits:" in details.output
    assert asyncio.run(tool.run({"describe": "coder"}, _context(services))).output.startswith("coder")
    assert not asyncio.run(tool.run({"describe": "nobody"}, _context(services))).ok


def test_inventory_covers_every_agent():
    from pathlib import Path

    from scripts.dev import agent_descriptor_inventory as inventory

    rows = inventory.rows()
    assert [row["name"] for row in rows if not row["missing"]] == [row["name"] for row in rows]
    text = (Path(inventory.ROOT) / "docs" / "inventory" / "AGENT_DESCRIPTORS.md").read_text(encoding="utf-8")
    for row in rows:
        assert f"[{row['name']}](" in text
