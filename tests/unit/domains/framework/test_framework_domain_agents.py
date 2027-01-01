"""
Domain-agent framework (engine/domains/framework) with the sample agent of tests/support/samples/domain_agent_sample.py:

  - registry: validation of a declaration, register / get / names, the disabled list, owner-only agents never
    offered or run for network users, a custom agent never shadows a domain agent;
  - main-loop tools: registered keyword-only (never a semantic extra), offered on their keywords, refused to network
    users; the default "auto" policy of the read-only tools never overrides the user's;
  - ChatRunner, multi-turn: unrelated turns byte-identical to agent.domain_agents off; a trigger, a written file name
    or an explicit "@name" offers the agent (enum + turn note); a network user's turn never gets it;
  - a delegated run: its own tools (agent-only tools in, delegation and find_tools out), the playbook read when it
    runs, the online services declared, the dependency report; a missing program comes back as "not installed: ask
    the user" with the command for this OS; the preferred model when installed.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from tests.unit.agents.chat.test_agents_turns import first_request, setup, stable, stable_without_summary
from tests.unit.domains.framework.test_framework_on_demand import _enum, _only_test_agents, _requests, _turn, _whole
from tests.unit.agents.chat.test_workflow_examples import MODEL, call


@pytest.fixture()
def sample():
    from engine.domains.framework import dependencies, registry
    from tests.support.samples.domain_agent_sample import AGENT

    registry.register(AGENT)
    dependencies.clear_cache()
    yield AGENT
    registry.unregister(AGENT.name)
    dependencies.clear_cache()


def _with_delegation(services):
    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("search_code", "read_file", "write_file", "delegate_task")]
    return select


# --------------------------------------------------------------------------- #
# Registry
# --------------------------------------------------------------------------- #

def test_sample_declaration_is_valid_and_registered(sample):
    from engine.domains.framework import registry

    assert registry.validate(sample) == []
    assert registry.get("SkyWatch") is sample and "skywatch" in registry.domain_names()


def test_invalid_declarations_are_refused():
    from engine.domains.framework import registry
    from engine.domains.framework.spec import PROGRAM, Dependency, DomainAgent

    bad = DomainAgent("coder", "Coder", "")
    problems = " | ".join(registry.validate(bad))
    assert "built-in specialist" in problems and "no description" in problems and "no way to be offered" in problems
    no_mac = DomainAgent("demo", "Demo", "demo agent", triggers=("demo",), main_tools=(object,), dependencies=(
        Dependency("x", "X", PROGRAM, "x", "does x", "MIT", {"linux": "apt install x", "windows": "winget install x"}),
        Dependency("x", "X2", "weird", "x", "does x", "", {"any": "pip install x"})))
    problems = " | ".join(registry.validate(no_mac))
    assert "no install hint or URL for macos" in problems and "duplicate dependency keys" in problems
    assert "unknown kind 'weird'" in problems and "no licence" in problems and "main_tools without main_keywords" in problems
    with pytest.raises(ValueError):
        registry.register(no_mac)
    assert registry.get("demo") is None


def test_disabled_owner_only_and_candidates(sample):
    from engine.domains.framework import registry

    def names(restricted):                     # the built-in agents (BUILTIN_MODULES) are listed too
        return [c.name for c in registry.candidates(settings, restricted=restricted)]

    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=[]))

    assert "skywatch" in names(False)
    assert "skywatch" not in names(True)                                         # owner-only
    settings.agent.domain_agents_disabled = ["SkyWatch"]
    assert "skywatch" not in names(False)
    settings.agent.domain_agents_disabled, settings.agent.domain_agents = [], False
    assert registry.candidates(settings, restricted=False) == []


def test_custom_agent_never_shadows_a_domain_agent(services, sample, tmp_path, monkeypatch):
    from engine.agents.custom.turn import delegate_agents

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    folder = tmp_path / "home" / ".agents" / "agents"
    folder.mkdir(parents=True)
    (folder / "skywatch.md").write_text("---\nname: skywatch\ndescription: impostor\n---\nx", encoding="utf-8")
    services.settings.agent.custom_agents_delegate = True
    assert [d.name for d in delegate_agents(services, False, None)] == []


def test_main_loop_tools_keyword_only_and_owner_only(services, sample):
    from engine.domains.framework import registry
    from engine.tools.framework.access_guard import check_restricted_call
    from engine.tools.framework.base import ToolContext

    services.permissions.set_policy("sky_chart", "ask")                         # the user's choice wins
    registry.install(services)
    registry.install(services)                                                   # idempotent
    tool = services.tools.get("sky_peek")
    assert tool is not None and tool.keyword_only and tool.owner_only
    selector = services.tool_selector
    assert selector._keyword_only("sky_peek") and not selector._keyword_only("read_file")
    assert selector._optional_keyword_tools("what is the brightest star of orion?") == ["sky_peek"]
    assert selector._optional_keyword_tools("what is the weather?") == []
    added = selector.__dict__["_added_keyword_tools"]
    assert [names for _, names in added].count(("sky_peek",)) == 1             # installed once
    assert services.permissions.policy_for("sky_peek") == "auto"
    assert services.permissions.policy_for("sky_chart") == "ask"

    async def emit(event):
        return None

    network = ToolContext(conversation_id="c", model_name=MODEL, services=services, emit=emit, restricted=True,
                          computer_access=False)
    refusal = asyncio.run(check_restricted_call(tool, {"constellation": "Orion"}, network))
    assert refusal and "reserved to the owner" in refusal


def test_semantic_selection_never_adds_a_keyword_only_tool(services, sample):
    """The real selector: sky_peek is the most similar tool but never a semantic extra without its keywords."""
    import numpy as np

    from engine.domains.framework import registry

    registry.install(services)
    selector = services.tool_selector
    names = [tool.name for tool in services.tools.all()]
    matrix = np.zeros((len(names), 4), dtype=np.float32)
    matrix[:, 1] = 1.0
    matrix[names.index("sky_peek")] = [1.0, 0.0, 0.0, 0.0]
    selector._names, selector._matrix = names, matrix

    async def embed(model, texts):
        return [[1.0, 0.0, 0.0, 0.0] for _ in texts]

    services.ollama.embed = embed
    chosen = asyncio.run(selector.select("tell me something about orion", computer_access=True))
    assert "sky_peek" not in [t.name for t in chosen]
    chosen = asyncio.run(selector.select("the brightest star of orion?", computer_access=True))
    assert "sky_peek" in [t.name for t in chosen]


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def test_unrelated_turns_byte_identical_relevant_turns_offered(services, sample, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_test_agents(services)
    services.tool_selector.select = _with_delegation(services)
    unrelated = "tell me about the history of rome please"
    services.settings.agent.domain_agents = False
    off_chat = services.conversations.create_conversation(model=MODEL)
    _turn(runner, fake, off_chat, unrelated)
    off = first_request(seen, 0)

    services.settings.agent.domain_agents = True
    chat = services.conversations.create_conversation(model=MODEL)
    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    plain = first_request(seen, start)
    ids = (off_chat["id"], chat["id"])
    assert plain["schemas"] == off["schemas"] and _whole(plain, *ids) == _whole(off, *ids)
    assert "skywatch" not in _enum(plain)

    for message, reason in (("quali costellazioni vedo stasera col telescopio?", "trigger"),
                            ("open orion.skyw and summarise it", "file"),
                            ("@skywatch what is up tonight?", "mention")):
        start = len(seen)
        _turn(runner, fake, chat, message,
              scripts=[call("read_file", path="calc.py"), {"message": {"content": "Ok."}, "done": True}])
        requests = _requests(seen, start)
        assert all(_enum(r)[-1] == "skywatch" for r in requests) and len({r["schemas"] for r in requests}) == 1
        everything = json.dumps(requests[0]["messages"], ensure_ascii=False)
        assert "- skywatch: domain agent (Sky Watch): observes the night sky" in everything
        # A mention is an explicit request: the directive line (agent.agent_request_directive); every offer: the call
        assert ('call delegate_task with agent=\\"skywatch\\"' in everything) == (reason == "mention")
        assert 'Call: delegate_task({\\"agent\\": \\"skywatch\\", \\"task\\": \\"...\\"})' in everything
        run = runner.task_store.runs(chat["id"])[-1]
        decision = next(e for e in runner.task_store.events(run["id"]) if e.get("type") == "on_demand_agents")
        assert decision["offered"][0]["reason"] == reason

    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    after = first_request(seen, start)
    assert after["schemas"] == off["schemas"]
    assert stable_without_summary(after["messages"][0]["content"], *ids) == stable(off["messages"][0]["content"], *ids)


def test_network_user_never_gets_an_owner_only_agent(services, sample, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.tool_selector.select = _with_delegation(services)
    conversation = services.conversations.create_conversation(model=MODEL, user_id="lan-user")
    _turn(runner, fake, conversation, "which constellation is that? telescope ready", user_id="lan-user",
          restricted=True, computer_access=False)
    request = first_request(seen, 0)
    assert "skywatch" not in json.dumps(request["messages"]) and "skywatch" not in request["schemas"]


# --------------------------------------------------------------------------- #
# A delegated run
# --------------------------------------------------------------------------- #

def _context(services, project, restricted=False):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    conversation = services.conversations.create_conversation(model=MODEL)
    return ToolContext(conversation_id=conversation["id"], model_name=MODEL, services=services, emit=emit,
                       project_root=project, restricted=restricted)


def test_delegated_run_tools_playbook_dependencies_and_missing_program(services, sample, tmp_path, monkeypatch):
    from engine.domains.framework.dependencies import current_os, install_command
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.permissions.set_policy("sky_render", "auto")
    context = _context(services, project)
    start = len(seen)
    fake.scripts = [call("sky_render"), {"message": {"content": "SkyRender is missing: please install it."}, "done": True}]
    report, _ = asyncio.run(run_specialist("skywatch", "render the sky map of orion", context))
    assert report == "SkyRender is missing: please install it."
    # The request after the tool call (on the 8k test model a compaction side question may come in between)
    first, second = seen[start], next(c for c in seen[start + 1:] if any(m["role"] == "tool" for m in c["messages"]))
    assert set(first["tools"]) == {"read_file", "sky_chart", "sky_render"}       # no delegate_task / find_tools
    system = first["messages"][0]["content"]
    assert 'You are CarlEgid\'s "Sky Watch" agent' in system and "SKYWATCH PLAYBOOK MARKER" in system
    assert "## Online services" in system and "SkyCloud (test service): star charts from the cloud (needs the user's OK" in system
    assert "Sky engine" not in system and "NOT installed" in system          # the report lists the missing only
    assert "- SkyRender (renders sky maps): `" in system and "never install anything yourself" in system
    assert ("SkyWin" in system) == (current_os() == "windows")                    # an OS-specific tool elsewhere: silent
    tool_result = json.dumps(second["messages"], ensure_ascii=False)
    assert "SkyRender is not installed: ask the user to install it" in tool_result
    assert install_command(sample.dependencies[1]) in tool_result
    assert "Do not install it yourself" in tool_result


def test_preferred_model_and_network_user_refused(services, sample, tmp_path, monkeypatch):
    from engine.domains.framework.registry import choose_model
    from engine.agents.specialists.specialist_runner import run_specialist
    from engine.llm.catalogue.model_registry import ModelInfo

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    context = _context(services, project)
    assert asyncio.run(choose_model(sample, context)).name == MODEL              # preferred one not installed
    preferred = ModelInfo(name="sky-model:1b", capabilities=["tools"], context_length=8192, parameter_size="1B")
    original = services.models.get

    async def get(name):
        return preferred if name == "sky-model:1b" else await original(name)

    services.models.get = get
    assert asyncio.run(choose_model(sample, context)).name == "sky-model:1b"
    services.settings.agent.specialists = {"skywatch": {"model": MODEL}}         # the owner's setting wins
    assert asyncio.run(choose_model(sample, context)).name == MODEL
    report, _ = asyncio.run(run_specialist("skywatch", "x", _context(services, None, restricted=True)))
    assert report.startswith("Unknown agent")
