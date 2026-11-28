"""
list_agents: the agents that really exist, from the registries (built-in specialists, domain agents with the
settings and the network-user rules, custom agents), offered only by keyword ("quanti agenti hai?"), never as a
semantic extra; an unrelated turn's tools stay unchanged.
"""

from __future__ import annotations

import asyncio
import re

import pytest

from engine.domains.framework import dependencies as deps
from engine.domains.framework import registry as domain_registry
from engine.agents.specialists.specialists import SPECIALISTS
from engine.tools.orchestration.agent_list import ListAgentsTool
from tests.unit.security.permissions.test_sandbox_and_impact import tool_context


def keyword_tools(text: str) -> set[str]:
    from engine.agents.tool_choice.tool_selector import KEYWORD_TOOLS
    return {name for pattern, names in KEYWORD_TOOLS if re.search(pattern, text.lower()) for name in names}


def listing(services, context=None, **arguments) -> str:
    context = context or tool_context(services)
    result = asyncio.run(ListAgentsTool().run(arguments, context))
    assert result.ok
    return result.output


def test_lists_every_real_agent_and_nothing_else(services):
    text = listing(services)
    for name in SPECIALISTS:
        assert f"- {name}:" in text and f'delegate_task(agent="{name}")' in text
    active = domain_registry.active_agents(services.settings, False, None)
    assert active
    for agent in active:
        assert f"- {agent.name} ({agent.label}):" in text and f"@{agent.name}" in text
    assert f"{len(SPECIALISTS)} built-in specialists, {len(active)} domain agents" in text
    for invented in ("- images:", "- presentations:", "- video:"):
        assert invented not in text


def test_disabled_and_off_domain_agents_are_not_listed(services):
    name = domain_registry.active_agents(services.settings, False, None)[0].name
    services.settings.agent.domain_agents_disabled = [name]
    assert f"- {name} (" not in listing(services)
    services.settings.agent.domain_agents = False
    assert "## Domain agents (0)" in listing(services, kind="domain")


def test_owner_only_agents_hidden_from_network_users(services):
    owner_only = [a for a in domain_registry.all_agents() if a.owner_only and a.network_access is None]
    if not owner_only:
        pytest.skip("no owner-only domain agent registered")
    agent = owner_only[0]
    owner = listing(services, tool_context(services))
    network = tool_context(services, user_id="lan-user")
    network.restricted = True
    assert f"- {agent.name} (" in owner and f"- {agent.name} (" not in listing(services, network)


def test_custom_agents_listed_when_enabled(services, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    project = tmp_path / "proj"
    (project / ".claude" / "agents").mkdir(parents=True)
    (project / ".claude" / "agents" / "reviewer.md").write_text(
        "---\nname: reviewer\ndescription: reviews code for bugs\n---\nLook for bugs only.\n", encoding="utf-8")
    context = tool_context(services, project)
    services.settings.agent.custom_agents_delegate = False             # the default is true (2026-11-06)
    text = listing(services, context, kind="custom")
    assert "- reviewer: reviews code for bugs" in text and "@reviewer" in text and "delegate_task" not in text
    services.settings.agent.custom_agents_delegate = True
    assert 'delegate_task(agent="reviewer")' in listing(services, context, kind="custom")
    network = tool_context(services, project, user_id="lan-user")
    network.restricted = True
    assert "reviewer" not in listing(services, network, kind="custom")          # never the owner's agent files
    services.settings.agent.custom_agents = False
    assert "## Custom agents of the user (0)" in listing(services, context, kind="custom")


def test_missing_programs_only_from_the_cache(services, monkeypatch):
    agent = next(a for a in domain_registry.active_agents(services.settings, False, None)
                 if any(d.kind == "python" for d in a.dependencies))
    deps.clear_cache()
    probes = []
    monkeypatch.setattr("engine.domains.framework.playbooks.probe_modules",
                        lambda python, names: probes.append(names) or frozenset())
    text = listing(services, kind="domain")
    assert probes == []                                                           # never a probe
    line = next(line for line in text.splitlines() if line.startswith(f"- {agent.name} ("))
    assert "not checked yet" in line or "not installed here" in line
    deps.check(agent.dependencies, services.settings)                             # the agent's own check fills it
    probes.clear()
    line = next(line for line in listing(services, kind="domain").splitlines() if line.startswith(f"- {agent.name} ("))
    labels = [d.label for d in agent.dependencies if d.kind == "python" and deps.applies(d)]
    assert probes == [] and "not installed here:" in line and labels[0] in line
    deps.clear_cache()


@pytest.mark.parametrize("text", [
    "quanti agenti hai a tua disposizione da interrogare?", "Quali agenti hai?", "che agenti ci sono?",
    "elenco agenti", "lista agenti disponibili", "Which agents do you have?", "what agents can you call",
    "list your agents", "tell me about your specialists", "how many agents are available?",
])
def test_keyword_offers_list_agents(text):
    assert "list_agents" in keyword_tools(text)


@pytest.mark.parametrize("text", [
    "cerco un agente immobiliare a Milano", "set the user agent of the request", "quali agenti immobiliari conosci?",
    "che agenti chimici sono pericolosi?", "write an agent-based model in python", "what is the temperature?",
])
def test_near_misses_do_not_offer_it(text):
    assert "list_agents" not in keyword_tools(text)


def test_keyword_only_and_auto_policy():
    from engine.agents.tool_choice.tool_selector import KEYWORD_ONLY_TOOLS
    from engine.core.settings import get_settings
    from engine.tools.framework.registry import ToolRegistry

    tool = ToolRegistry().get("list_agents")
    assert tool is not None and tool.read_only and tool.group == "agents"
    assert "list_agents" in KEYWORD_ONLY_TOOLS
    assert get_settings().agent.permissions["list_agents"] == "auto"


def test_selector_offers_it_only_by_keyword(services):
    """The real selector: offered for the question, never as a semantic extra of an unrelated request."""
    from engine.agents.tool_choice.tool_selector import ToolSelector

    class Client:
        async def embed(self, model, texts):
            return [[1.0] + [0.0] * 7 for _ in texts]            # every description "similar" to every request

    selector = ToolSelector(services.tools, Client(), "embed")

    async def names(text):
        return [t.name for t in await selector.select(text, True, conversation_id=None)]

    assert "list_agents" in asyncio.run(names("quanti agenti hai?"))
    assert "list_agents" not in asyncio.run(names("scrivi una poesia sul mare"))
