"""
How CarlEgid speaks of herself (engine/assistant/style/assistant_identity.py; the owner's request of 2026-10-15):

  - the versioned defaults (agent.assistant_gender neutral, agent.personal_identity off) leave every prompt
    byte-identical: the identity keeps its pre-change SHA-256;
  - feminine: one line after the identity in EVERY turn kind (conversation, coding, lean, plan, no tools, network
    user), the rest of the prompt unchanged;
  - warm: the section only in the owner's personal conversation turns, where conversation and coding prompts already
    part (the shared start unchanged); never in coding, plan, custom-agent, autonomous or network-user turns.
"""

from __future__ import annotations

import hashlib
from types import SimpleNamespace

from engine.agents.prompts.prompts import DOMAIN_GUIDE, ORCHESTRATOR_IDENTITY, PromptContext, build_orchestrator_prompt
from engine.assistant.style import assistant_identity

IDENTITY_SHA = "4bfc1cc4ee5f3f1cf638e2fa4990ac6a6b8bfca8b369a5d8a41a614da2568fce"       # the identity prompt, named CarlEgid
FEMININE = assistant_identity.GENDER_LINES["feminine"]
WARM_TITLE = "## Who you are in this conversation"
KINDS = {"conversation": {}, "coding": {"coding_task": True}, "lean": {"coding_task": True, "lean": True},
         "plan": {"plan_mode": True}, "no_tools": {"model_has_tools": False}, "network": {"restricted": True}}


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def stable(tmp_path, **fields) -> str:
    base = dict(model_name="m", model_has_vision=False, model_has_tools=True, workspace=tmp_path, computer_access=False)
    return build_orchestrator_prompt(PromptContext(**{**base, **fields})).stable


def fake_services(gender="neutral", identity="off"):
    return SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(assistant_gender=gender,
                                                                          personal_identity=identity)))


def request(**fields):
    return SimpleNamespace(**{"autonomous": False, "restricted": False, "self_owner": False, **fields})


# --------------------------------------------------------------------------- #
# Versioned defaults: byte-identical
# --------------------------------------------------------------------------- #

def test_versioned_defaults_are_inert(services, tmp_path):
    assert services.settings.agent.assistant_gender == "neutral"
    assert services.settings.agent.personal_identity == "off"
    assert assistant_identity.prompt_fields(services, request(), False, False) == {"gender_line": "",
                                                                                   "personal_identity": "",
                                                                                   "labelled_memory_types": False,
                                                                                   "memory_names_rule": False,
                                                                                   "memory_plans_rule": True,   # on
                                                                                   "present_world_rule": False,
                                                                                   "own_actions_rule": False}
    assert sha(ORCHESTRATOR_IDENTITY) == IDENTITY_SHA
    for kind, fields in KINDS.items():
        text = stable(tmp_path, **fields)
        assert text.startswith(ORCHESTRATOR_IDENTITY + "\n\n"), kind
        assert FEMININE not in text and WARM_TITLE not in text, kind


def test_unknown_values_fall_back_to_the_prompts_as_before():
    services = fake_services(gender="Neutral", identity=False)                  # YAML `off` unquoted is False
    assert assistant_identity.prompt_fields(services, request(), False, False) == {"gender_line": "",
                                                                                   "personal_identity": "",
                                                                                   "labelled_memory_types": False,
                                                                                   "memory_names_rule": False,
                                                                                   "memory_plans_rule": False,
                                                                                   "present_world_rule": False,
                                                                                   "own_actions_rule": False}
    assert assistant_identity.gender_line(fake_services(gender="robot")) == ""
    assert assistant_identity.gender_line(SimpleNamespace()) == ""


# --------------------------------------------------------------------------- #
# The gender line and the warm section in the prompt
# --------------------------------------------------------------------------- #

def test_the_feminine_line_joins_every_turn_kind_and_nothing_else_changes(tmp_path):
    assert assistant_identity.gender_line(fake_services(gender="feminine")) == FEMININE
    assert "feminine" in FEMININE and "your name stays " in FEMININE
    for kind, fields in KINDS.items():
        on, off = stable(tmp_path, gender_line=FEMININE, **fields), stable(tmp_path, **fields)
        head = f"{ORCHESTRATOR_IDENTITY}\n{FEMININE}\n\n"
        assert on.startswith(head), kind
        assert on.replace(f"\n{FEMININE}", "", 1) == off, kind


def test_the_warm_section_sits_where_conversation_and_coding_part(tmp_path):
    warm = assistant_identity.PERSONAL_IDENTITY
    on, off = stable(tmp_path, personal_identity=warm), stable(tmp_path)
    assert on == off.replace(DOMAIN_GUIDE, f"{warm}\n\n{DOMAIN_GUIDE}", 1)
    shared = on.split(warm)[0]
    assert stable(tmp_path, coding_task=True).startswith(shared)          # the start shared with coding: unchanged
    no_tools = stable(tmp_path, model_has_tools=False, personal_identity=warm)
    assert no_tools == f"{stable(tmp_path, model_has_tools=False)}\n\n{warm}"
    # the text: a person talking, still doing the tasks, sincere about not being human
    assert warm.startswith(WARM_TITLE)
    for words in ("not a service describing its actions", "companion", "character of your own", "warmly",
                  "do it as always", "never claim to be a human being"):
        assert words in warm


def test_the_warm_section_only_in_the_owners_personal_turns():
    warm = fake_services(identity="warm")
    assert assistant_identity.personal_identity(warm, request(), False, False) == assistant_identity.PERSONAL_IDENTITY
    assert assistant_identity.personal_identity(fake_services(), request(), False, False) == ""
    assert assistant_identity.personal_turn(request(restricted=True, self_owner=True), False, False)  # paired owner
    for case in (dict(coding=True), dict(plan=True), dict(agent_definition=object()),
                 dict(request=request(autonomous=True)), dict(request=request(autonomous=True, callback="x")),
                 dict(request=request(restricted=True))):
        args = {"request": request(), "coding": False, "plan": False, "agent_definition": None, **case}
        assert not assistant_identity.personal_turn(**args), case
        assert assistant_identity.personal_identity(warm, **args) == "", case


# --------------------------------------------------------------------------- #
# Through the ChatRunner
# --------------------------------------------------------------------------- #

def test_runner_folder_chat_coding_conversation_plan_and_autonomous(services, tmp_path):
    from tests.unit.coding.workspace.test_layers_chat_notes import (ANSWER, HARDWARE, chat, setup, system_of,
                                                                    three_turns, turn)

    project, runner, fake, _ = setup(services, tmp_path)
    services.settings.agent.assistant_gender = "feminine"
    services.settings.agent.personal_identity = "warm"
    conversation = chat(services, project)
    first, second, third = three_turns(runner, fake, conversation)
    for requests, warm in ((first, False), (second, True), (third, False)):     # coding, conversation, coding
        systems = [system_of(r) for r in requests if system_of(r)]
        assert systems and all(FEMININE in s for s in systems)
        assert all((WARM_TITLE in s) == warm for s in systems)
    for options in ({"plan_mode": True}, {"autonomous": True}):
        systems = [system_of(r) for r in turn(runner, fake, conversation, HARDWARE, [ANSWER], **options)
                   if system_of(r)]
        assert systems and all(FEMININE in s and WARM_TITLE not in s for s in systems), options


def test_runner_network_user_and_custom_agent_turns_stay_without_the_warm_section(services, tmp_path, monkeypatch):
    from tests.unit.agents.chat.test_agents_turns import first_request, new_chat, setup
    from tests.unit.agents.chat.test_workflow_examples import MODEL
    from tests.unit.domains.framework.test_framework_on_demand import _turn

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.settings.agent.domain_agents = False
    services.settings.agent.assistant_gender = "feminine"
    services.settings.agent.personal_identity = "warm"

    def system(conversation, text, **options):
        start = len(seen)
        _turn(runner, fake, conversation, text, **options)
        return first_request(seen, start)["messages"][0]["content"]

    owner = system(services.conversations.create_conversation(model=MODEL), "ciao, come stai?")
    assert FEMININE in owner and WARM_TITLE in owner
    network = system(services.conversations.create_conversation(model=MODEL, user_id="lan-user"), "ciao",
                     user_id="lan-user", restricted=True, computer_access=False)
    assert FEMININE in network and WARM_TITLE not in network
    agent = system(new_chat(services, project), "@reviewer hello")
    assert "<<<AGENT INSTRUCTIONS" in agent and WARM_TITLE not in agent
