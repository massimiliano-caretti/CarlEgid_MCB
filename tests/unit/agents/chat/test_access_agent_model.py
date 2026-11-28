"""
D13: the model of recipes (goose_model) and custom assistants (engine/agents/chat/preparation.py `_route`): a model
chosen in the chat wins; their own model (when installed) applies only when the chat model is "Auto" (or no chat chose
one, e.g. an unattended recipe run). An agent FILE's frontmatter model (owner 2026-11-06) applies over the chat's
choice too, when it is installed, has tool support and fits this computer (engine/agents/custom/model_fit.py);
otherwise the chat's model, with a log line.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.agents.custom.definition import AgentDefinition
from engine.llm.catalogue.model_registry import ModelInfo

CHAT_MODEL, AGENT_MODEL, ASSISTANT_MODEL = "chat-model:4b", "agent-model:8b", "assistant-model:8b"


@pytest.fixture()
def runner(services, monkeypatch):
    from engine.agents.chat.runner import ChatRunner

    installed = {CHAT_MODEL, AGENT_MODEL, ASSISTANT_MODEL}

    async def get(name):
        return ModelInfo(name=name, capabilities=["tools"]) if name in installed else None

    class Router:
        fast_model, agent_model = "fast-model", "big-model"

        async def choose(self, *args):
            return SimpleNamespace(model="routed-model", reason="router")

    services.models.get = get
    services.router = Router()
    built = ChatRunner(services)
    built.profile_model = ""
    monkeypatch.setattr(built, "_turn_profile", lambda request: SimpleNamespace(model=built.profile_model))
    return built


def route(runner, model, definition=None, assistant=""):
    from engine.agents.chat.runner import ChatTurnRequest

    runner.profile_model = assistant
    request = ChatTurnRequest(conversation_id=None, message="hi", model=model, agent_definition=definition)
    chosen, _, part = asyncio.run(runner._route(request, "c", "hi"))
    return chosen, part


AGENT = AgentDefinition(name="reviewer", model=AGENT_MODEL, source="project")
RECIPE = AgentDefinition(name="report", model=AGENT_MODEL, source="recipe")


def test_model_chosen_in_the_chat_wins_over_a_recipe(runner):
    assert route(runner, CHAT_MODEL, RECIPE)[0] == CHAT_MODEL


def test_an_agent_files_model_wins_over_the_chat_choice(runner):
    chosen, part = route(runner, CHAT_MODEL, AGENT)
    assert chosen == AGENT_MODEL and part["reason"] == "custom agent model"
    missing = AgentDefinition(name="x", model="not-installed:1b", source="home")
    assert route(runner, CHAT_MODEL, missing)[0] == CHAT_MODEL           # not installed: the chat's model


def test_an_agent_files_model_without_tools_or_too_big_falls_back(runner, services, caplog):
    from engine.llm.residency.gpu_memory import GpuMemory

    async def no_tools(name):
        return ModelInfo(name=name) if name in {CHAT_MODEL, AGENT_MODEL} else None

    runner._services.models.get = no_tools
    with caplog.at_level("INFO"):
        assert route(runner, CHAT_MODEL, AGENT)[0] == CHAT_MODEL
    assert "no tool support" in caplog.text

    async def big(name):
        known = name in {CHAT_MODEL, AGENT_MODEL}
        return ModelInfo(name=name, capabilities=["tools"], size_bytes=40 * 1024 ** 3) if known else None

    async def estimate(model, context, model_info=None):
        return {"fits": False, "needed_mb": 42000, "available_mb": 1000}

    async def gpu(fresh=False):
        return GpuMemory(total_mb=24000, used_mb=20000, free_mb=4000, available=True)

    runner._services.models.get = big
    services.memory_planner.fit_estimate = estimate
    services.memory_planner.gpu = gpu
    caplog.clear()
    with caplog.at_level("INFO"):
        assert route(runner, CHAT_MODEL, AGENT)[0] == CHAT_MODEL            # 42 GB on a 24 GB GPU: the chat's model
        assert route(runner, "auto", AGENT)[0] == "routed-model"            # on Auto too: the router decides
    assert "does not fit this computer" in caplog.text

    async def fits(model, context, model_info=None):
        return {"fits": False, "needed_mb": 9000, "available_mb": 4000}     # the loaded model holds the GPU now

    services.memory_planner.fit_estimate = fits
    assert route(runner, CHAT_MODEL, AGENT)[0] == AGENT_MODEL               # it fits the GPU once it replaces it


@pytest.mark.parametrize("definition", [AGENT, RECIPE])
def test_agent_model_applies_when_the_chat_is_auto(runner, definition):
    chosen, part = route(runner, "auto", definition)
    assert chosen == AGENT_MODEL
    assert route(runner, None, definition)[0] == AGENT_MODEL         # no chat choice (unattended recipe run)


def test_agent_model_not_installed_falls_back_to_the_router(runner):
    missing = AgentDefinition(name="x", model="not-installed:1b", source="project")
    assert route(runner, "auto", missing)[0] == "routed-model"


def test_assistants_follow_the_same_rule(runner):
    assert route(runner, CHAT_MODEL, assistant=ASSISTANT_MODEL)[0] == CHAT_MODEL
    assert route(runner, "auto", assistant=ASSISTANT_MODEL)[0] == ASSISTANT_MODEL


def test_without_agent_or_assistant_unchanged(runner):
    assert route(runner, CHAT_MODEL)[0] == CHAT_MODEL
    assert route(runner, "auto")[0] == "routed-model"


# --------------------------------------------------------------------------- #
# Multi-turn through the real ChatRunner: an agent file with its own installed model
# --------------------------------------------------------------------------- #

AGENT_FILE = """---
name: reviewer
description: reviews code for bugs
tools: [Read, Grep]
model: {model}
---
Look for bugs only.
"""


def test_agent_file_model_applies_across_turns(services, tmp_path, monkeypatch):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, make_project, runner_with_small_model

    project = make_project(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (project / ".claude" / "agents").mkdir(parents=True)
    (project / ".claude" / "agents" / "reviewer.md").write_text(AGENT_FILE.format(model=AGENT_MODEL), encoding="utf-8")
    runner, fake, _ = runner_with_small_model(services, project)
    services.settings.agent.workflow_examples = False
    small = asyncio.run(services.models.get(MODEL))
    agent_info = ModelInfo(name=AGENT_MODEL, capabilities=["tools"], context_length=8192, parameter_size="8.0B")

    async def get(name):
        return small if name == MODEL else agent_info if name == AGENT_MODEL else None

    services.models.get = get
    used: list[str] = []
    stream = fake.chat_stream

    def chat_stream(model, messages, tools=None, *args, **kwargs):
        used.append(model)
        return stream(model, messages, tools, *args, **kwargs)

    services.ollama.chat_stream = chat_stream
    conversation = services.conversations.create_conversation(model=MODEL)
    services.conversations.update_conversation(conversation["id"], code_folder=str(project))

    def turn(model):
        start = len(used)
        fake.scripts = [{"message": {"content": "Done."}, "done": True}]
        asyncio.run(drain(runner.stream_turn(ChatTurnRequest(
            conversation_id=conversation["id"], message="@reviewer what does average do in calc.py?", model=model,
            language="en", verification="light"))))
        return set(used[start:])

    assert AGENT_MODEL in turn(MODEL)                # chosen in the chat: the agent file's model still applies
    assert AGENT_MODEL in turn("auto")               # chat on Auto: the agent's own model
    services.settings.agent.custom_agents = False    # no agent in the turn: the chosen model on the next turn
    assert turn(MODEL) == {MODEL}
