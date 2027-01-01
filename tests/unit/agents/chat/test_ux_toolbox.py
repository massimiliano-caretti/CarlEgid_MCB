"""
I17: permission presets and toolbox per project (engine/agents/tool_choice/toolbox.py).

  - groups: registry groups + git / python / shell / browser / desktop; allow / deny semantics; validation;
  - before tool selection: the selector ranks only permitted tools; the final tool list of the turn is filtered;
  - MULTI-TURN through the real ChatRunner: a toolbox removes the forbidden tools from what the model sees and a
    call by name is refused; "Analysis only" gives the read-only tools, refuses writes, adds its note;
  - presets drive the existing switches: computer access off, approve-all ignored, network for the project's tests;
  - explicit confirmations of external actions are never removed by any preset or toolbox;
  - no preset and no toolbox: the requests sent to the model are byte-identical;
  - routes: validation, catalog, another user's project is not editable.
"""

from __future__ import annotations

import asyncio
import json

import pytest
from fastapi import HTTPException

from engine.agents.tool_choice import toolbox as tb
from tests.unit.agents.chat.test_workflow_examples import MODEL


def answer_text(text):
    return {"message": {"content": text}, "done": True}


def tool(name, group, read_only=False):
    from types import SimpleNamespace
    return SimpleNamespace(name=name, group=group, read_only=read_only)


# --------------------------------------------------------------------------- #
# Pure rules
# --------------------------------------------------------------------------- #

def test_groups_include_the_finer_groups():
    assert tb.groups_of(tool("git_push", "code")) == {"code", "git"}
    assert tb.groups_of(tool("forge_pr", "code")) == {"code", "git"}
    assert tb.groups_of(tool("run_python", "code")) == {"code", "python"}
    assert tb.groups_of(tool("browser", "computer")) == {"computer", "browser"}
    assert tb.groups_of(tool("read_file", "files")) == {"files"}


def test_allow_and_deny_semantics():
    policy = tb.ProjectPolicy(None, frozenset({"git", "python", "files"}), frozenset({"email"}))
    assert policy.permits(tool("git_commit", "code")) and policy.permits(tool("run_python", "code"))
    assert not policy.permits(tool("run_shell", "code"))                 # code allowed only through git / python
    assert not policy.permits(tool("send_email", "email"))
    assert policy.permits(tool("ask_user", "agents"))                    # meta tools stay with an allow list
    deny_only = tb.ProjectPolicy(None, frozenset(), frozenset({"git"}))
    assert deny_only.permits(tool("run_shell", "code")) and not deny_only.permits(tool("git_status", "code"))


def test_validate_and_parse_toolbox():
    groups = ["code", "email", "files", "git"]
    assert tb.validate_toolbox({"allow": ["Git", "files"], "deny": ["email"]}, groups) == \
        json.dumps({"allow": ["files", "git"], "deny": ["email"]}, sort_keys=True)
    assert tb.validate_toolbox({"allow": [], "deny": []}, groups) == ""
    with pytest.raises(ValueError, match="nuclear"):
        tb.validate_toolbox({"deny": ["nuclear"]}, groups)
    assert tb.parse_toolbox("not json") == {"allow": [], "deny": []}


def test_policy_of_project():
    assert tb.policy_of(None) is None
    assert tb.policy_of({"tool_preset": None, "toolbox": None}) is None
    assert tb.policy_of({"tool_preset": "unknown", "toolbox": ""}) is None
    merged = tb.policy_of({"tool_preset": "coding_git", "toolbox": json.dumps({"deny": ["web"]})})
    assert merged.deny == frozenset({"email", "desktop", "calendar", "web"})
    analysis = tb.policy_of({"tool_preset": "analysis_only"})
    assert analysis.read_only and analysis.refusal(tool("write_file", "files")) and \
        analysis.refusal(tool("read_file", "files", read_only=True)) is None


def test_presets_only_restrict_the_switches():
    assert set(tb.PRESETS) == {"analysis_only", "sandboxed_coding", "coding_git", "personal_automation"}
    for preset in tb.PRESETS.values():
        assert preset.computer_access in (None, False)                  # never turns computer access ON
        assert preset.full_access in (None, False)                      # never forces "approve all"


def test_every_preset_group_is_a_known_group(services):
    groups = set(tb.known_groups(services))
    for preset in tb.PRESETS.values():
        assert set(preset.deny) | set(preset.allow) <= groups, preset.key


# --------------------------------------------------------------------------- #
# Selection
# --------------------------------------------------------------------------- #

def test_selector_ranks_only_permitted_tools(services):
    from engine.agents.tool_choice.tool_selector import ToolSelector

    selector = ToolSelector(services.tools, client=None, embedding_model="none")

    async def no_embeddings():
        return [], None

    selector._tool_embeddings = no_embeddings
    policy = tb.ProjectPolicy(None, frozenset(), frozenset({"web", "code"}))
    plain = asyncio.run(selector.select("search the web and run python", True))
    boxed = asyncio.run(selector.select("search the web and run python", True, toolbox=policy))
    assert any(t.group == "web" for t in plain)
    assert boxed and not any(t.group in ("web", "code") for t in boxed)
    assert [t.name for t in boxed] == [t.name for t in plain if policy.permits(t)]


def test_find_tools_never_lists_a_forbidden_tool(services):
    from engine.tools.framework.base import ToolContext
    from engine.tools.orchestration.turn_control import FindToolsTool

    project = services.projects.create(None, "P")
    services.projects.update(project["id"], toolbox=json.dumps({"deny": ["email"]}))
    conversation = services.conversations.create_conversation(model="m", project_id=project["id"])

    async def emit(event):
        return None

    context = ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit)
    result = asyncio.run(FindToolsTool().run({"query": "email send read"}, context))
    assert "send_email" not in (result.enable_tools or []) and "read_email" not in (result.enable_tools or [])


# --------------------------------------------------------------------------- #
# Multi-turn through the ChatRunner
# --------------------------------------------------------------------------- #

def _runner(services, tmp_path):
    from tests.unit.agents.chat.test_workflow_examples import make_project, runner_with_small_model

    project_folder = make_project(tmp_path)
    runner, fake, _ = runner_with_small_model(services, project_folder, enabled=False)
    offered: list[list[str]] = []
    sent: list[list[dict]] = []
    stream = fake.chat_stream

    def chat_stream(model, messages, tools=None, *args, **kwargs):
        offered.append([t["function"]["name"] for t in tools or []])
        sent.append(json.loads(json.dumps(messages, default=str)))
        return stream(model, messages, tools, *args, **kwargs)

    services.ollama.chat_stream = chat_stream
    return runner, fake, offered, sent, project_folder


def _play(services, runner, fake, conversation_id, turns, **options):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain

    async def scenario():
        results = []
        for message, scripts in turns:
            fake.scripts = list(scripts)
            results.append(await drain(runner.stream_turn(ChatTurnRequest(
                conversation_id=conversation_id, message=message, model=MODEL, language="en", **options))))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return results

    return asyncio.run(scenario())


def _tool_results(services, conversation_id):
    return [m for m in services.conversations.list_messages(conversation_id) if m.get("role") == "tool"]


def test_multi_turn_toolbox_hides_and_refuses_forbidden_tools(services, tmp_path):
    from tests.unit.agents.chat.test_workflow_examples import call

    runner, fake, offered, _, folder = _runner(services, tmp_path)
    project = services.projects.create(None, "Boxed")
    services.projects.update(project["id"], toolbox=json.dumps({"deny": ["code"]}))   # run_tests is in "code"
    conversation = services.conversations.create_conversation(model=MODEL, project_id=project["id"])
    services.conversations.update_conversation(conversation["id"], code_folder=str(folder))
    _play(services, runner, fake, conversation["id"], [
        ("What does calc.py do?", [answer_text("It averages numbers.")]),
        ("Run the tests of calc.py", [call("run_tests"), answer_text("I cannot run the tests here.")]),
    ])
    assert offered and all("run_tests" not in names for names in offered)
    assert any("read_file" in names for names in offered)
    results = _tool_results(services, conversation["id"])
    assert any("not available in this project" in str(m.get("content")) for m in results)


def test_multi_turn_analysis_only_preset(services, tmp_path):
    from tests.unit.agents.chat.test_workflow_examples import call

    runner, fake, offered, sent, folder = _runner(services, tmp_path)
    project = services.projects.create(None, "Read only")
    services.projects.update(project["id"], tool_preset="analysis_only")
    conversation = services.conversations.create_conversation(model=MODEL, project_id=project["id"])
    services.conversations.update_conversation(conversation["id"], code_folder=str(folder))
    _play(services, runner, fake, conversation["id"], [
        ("Fix the bug in calc.py", [call("write_file", path="calc.py", content="x = 1\n"),
                                    answer_text("I can only propose the fix.")]),
        ("And explain the tests", [answer_text("They check the average.")]),
    ], full_access=True)
    assert offered and all("write_file" not in names for names in offered)
    assert (folder / "calc.py").read_text() != "x = 1\n"                                   # nothing written
    assert any("analysis only" in str(m.get("content")) for m in _tool_results(services, conversation["id"]))
    assert any(tb.READ_ONLY_PROJECT_NOTE in str(m.get("content")) for messages in sent for m in messages)
    assert not services.permissions.has_full_access(conversation["id"])                   # approve-all ignored


def test_no_toolbox_requests_are_byte_identical(services, tmp_path, monkeypatch):
    from tests.unit.agents.chat.test_workflow_examples import call

    turns = [("What does calc.py do?", [call("read_file", path="calc.py"), answer_text("It averages numbers.")]),
             ("Thanks", [answer_text("You're welcome.")])]

    def run(disable_feature):
        if disable_feature:                                              # as if the feature did not exist
            monkeypatch.setattr(tb, "policy_for_conversation", lambda *args, **kwargs: None)
        else:
            monkeypatch.undo()
        runner, fake, offered, sent, folder = _runner(services, tmp_path / ("off" if disable_feature else "on"))
        project = services.projects.create(None, "Plain")                # a project with no preset, no toolbox
        conversation = services.conversations.create_conversation(model=MODEL, project_id=project["id"])
        services.conversations.update_conversation(conversation["id"], code_folder=str(folder))
        _play(services, runner, fake, conversation["id"], turns)
        normalized = json.dumps(sent).replace(conversation["id"], "<chat>").replace(str(folder), "<folder>")
        return offered, normalized

    offered_on, sent_on = run(False)
    offered_off, sent_off = run(True)
    assert offered_on == offered_off
    # the date / time line and ids aside, everything the model receives is the same
    import re
    # (both stamps: ISO and the messages' "Wed 25/11/2026 11:17"; the two runs may straddle a minute)
    clean = lambda text: re.sub(r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2})?|\d{2}/\d{2}/\d{4} \d{2}:\d{2}",  # noqa: E731
                                "<time>", text)
    assert clean(sent_on) == clean(sent_off)


# --------------------------------------------------------------------------- #
# Switches and confirmations
# --------------------------------------------------------------------------- #

def _chat_in_project(services, **fields):
    project = services.projects.create(None, "P")
    if fields:
        services.projects.update(project["id"], **fields)
    conversation = services.conversations.create_conversation(model="m", project_id=project["id"])
    return services.projects.get(project["id"]), conversation


@pytest.mark.parametrize("preset", [None, *tb.PRESETS])
def test_explicit_confirmations_are_never_removed(services, preset):
    from engine.agents.chat.preparation import TurnPreparationMixin
    from engine.agents.chat.request import ChatTurnRequest
    from engine.security.permissions.permission_manager import EXTERNAL_TOOLS

    _, conversation = _chat_in_project(services, tool_preset=preset or "",
                                       toolbox=json.dumps({"allow": ["email", "git", "calendar", "scheduler"]}))
    preparation = TurnPreparationMixin()
    preparation._services = services
    preparation._prepare_conversation(ChatTurnRequest(conversation_id=conversation["id"], message="x", model="m",
                                                      full_access=True))
    plain = services.conversations.create_conversation(model="m")      # no project: the reference
    services.permissions.set_full_access(plain["id"], True)
    for name in EXTERNAL_TOOLS:                                          # full access (if kept) never approves them
        assert not services.permissions._full_access_covers(conversation["id"], name), (preset, name)
        assert services.permissions._is_preapproved(conversation["id"], name) == \
            services.permissions._is_preapproved(plain["id"], name), (preset, name)    # only the tool's own policy
    assert services.permissions.confirm_external is True
    # the toolbox module never touches permission policies, the destructive guard or the external list
    source = open(tb.__file__, encoding="utf-8").read().split('"""', 2)[2]      # the code, not the docstring
    for forbidden in ("set_policy", "confirm_destructive", "EXTERNAL_TOOLS", "confirm_external", "set_full_access"):
        assert forbidden not in source


def test_full_access_kept_without_a_blocking_preset(services):
    from engine.agents.chat.preparation import TurnPreparationMixin
    from engine.agents.chat.request import ChatTurnRequest

    preparation = TurnPreparationMixin()
    preparation._services = services
    for preset, expected in (("", True), ("coding_git", True), ("sandboxed_coding", False)):
        _, conversation = _chat_in_project(services, tool_preset=preset)
        preparation._prepare_conversation(ChatTurnRequest(conversation_id=conversation["id"], message="x", model="m",
                                                          full_access=True))
        assert services.permissions.has_full_access(conversation["id"]) is expected, preset


def test_network_switch_of_the_preset(services, tmp_path):
    from engine.tools.framework.base import ToolContext
    from engine.sandbox.core import project_network_allowed

    async def emit(event):
        return None

    def allowed(preset, listed=False):
        _, conversation = _chat_in_project(services, tool_preset=preset)
        services.settings.agent.sandbox_network_projects = [str(tmp_path)] if listed else []
        context = ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit,
                              project_root=tmp_path)
        return project_network_allowed(context)

    assert allowed("coding_git") is True
    assert allowed("sandboxed_coding", listed=True) is False            # the preset wins over the list
    assert allowed("", listed=True) is True and allowed("") is False     # no preset: as before
    assert allowed("personal_automation", listed=True) is True           # preset without a network switch


def test_computer_access_off_in_analysis_only(services, tmp_path):

    runner, fake, _, _, _ = _runner(services, tmp_path)
    captured = []
    _, conversation = _chat_in_project(services, tool_preset="analysis_only")
    from engine.tools.framework import base

    init = base.ToolContext.__init__

    def record(self, *args, **kwargs):
        init(self, *args, **kwargs)
        captured.append(self)

    base.ToolContext.__init__ = record
    try:
        _play(services, runner, fake, conversation["id"], [("hello", [answer_text("hi")])])
    finally:
        base.ToolContext.__init__ = init
    main = [c for c in captured if c.conversation_id == conversation["id"]][0]
    assert main.computer_access is False


# --------------------------------------------------------------------------- #
# Routes
# --------------------------------------------------------------------------- #

def test_routes_validate_and_protect(services):
    from engine.api.routes.knowledge import projects as rp
    from engine.security.auth.access_policy import Access

    owner = services.users.register("owner_u", "a long password 1", role="admin")
    other = services.users.register("other_u", "a long password 1", role="user")
    project = services.projects.create(owner["id"], "Mine")
    access = Access(owner, local=False)

    def patch(body, user, who=access):
        return asyncio.run(rp.update_project(project["id"], rp.ProjectBody(**body), user["id"], services, who))

    saved = patch({"tool_preset": "coding_git", "toolbox": {"allow": ["git", "python"], "deny": ["email"]}}, owner)
    assert saved["tool_preset"] == "coding_git" and json.loads(saved["toolbox"]) == {"allow": ["git", "python"],
                                                                                     "deny": ["email"]}
    with pytest.raises(HTTPException) as error:
        patch({"tool_preset": "root_mode"}, owner)
    assert error.value.status_code == 400
    with pytest.raises(HTTPException) as error:
        patch({"toolbox": {"deny": ["nuclear"]}}, owner)
    assert error.value.status_code == 400
    with pytest.raises(HTTPException) as error:                          # another user's project: not found
        patch({"tool_preset": ""}, other, Access(other, local=False))
    assert error.value.status_code == 404
    assert services.projects.get(project["id"])["tool_preset"] == "coding_git"
    cleared = patch({"tool_preset": "", "toolbox": {}}, owner)
    assert cleared["tool_preset"] is None and cleared["toolbox"] is None
    catalog = asyncio.run(rp.toolbox_catalog(services))
    assert {p["key"] for p in catalog["presets"]} == set(tb.PRESETS) and "git" in catalog["groups"]


def test_a_refused_project_request_writes_nothing(services):
    """Every field is validated before the project is created or changed: a 400 / 403 leaves no partial project."""
    from engine.api.routes.knowledge import projects as rp
    from engine.security.auth.access_policy import Access

    user = services.users.register("net_user", "a long password 1", role="user")
    access = Access(user, local=False)

    def create(body):
        return asyncio.run(rp.create_project(rp.ProjectBody(**body), user["id"], services, access))

    for body, status in (({"name": "A", "tool_preset": "root_mode"}, 400),
                         ({"name": "B", "verification_level": "paranoid"}, 400),
                         ({"name": "C", "hooks": {"after_edit": ["make"]}}, 403)):    # commands: owner only
        with pytest.raises(HTTPException) as error:
            create(body)
        assert error.value.status_code == status
    assert services.projects.list(user["id"]) == []
    project = create({"name": "Kept", "instructions": "be brief"})
    with pytest.raises(HTTPException):
        asyncio.run(rp.update_project(project["id"], rp.ProjectBody(name="Renamed", toolbox={"deny": ["nuclear"]}),
                                      user["id"], services, access))
    assert services.projects.get(project["id"])["name"] == "Kept"
    owner = Access(services.users.register("owner_x", "a long password 1", role="admin"), local=True)
    with pytest.raises(HTTPException) as error:                               # hooks of the wrong shape: 400, not 500
        rp._hooks_json(rp.ProjectBody(hooks={"after_edit": 5}), owner)
    assert error.value.status_code == 400


# --------------------------------------------------------------------------- #
# Modules per job (I217 M4): a project names the features its chats use, as "feature:<name>" groups
# --------------------------------------------------------------------------- #

def test_every_tool_has_its_feature_group_and_old_group_names_mean_the_same(services):
    from engine.tools.framework.catalogue import TOOLS, feature_of

    tools = services.tools.all()
    assert all(any(label.startswith(tb.FEATURE_PREFIX) for label in tb.groups_of(tool)) for tool in tools
               if type(tool).__module__.startswith("engine."))
    assert {feature_of(tool) for tool in tools} >= {feature for feature, _ in TOOLS}
    known = tb.known_groups(services)
    assert "feature:coding" in known and "feature:core" in known
    assert json.loads(tb.validate_toolbox({"allow": ["feature:core", "feature:coding"]}, known)) == {
        "allow": ["feature:coding", "feature:core"], "deny": []}
    legacy = tb.ProjectPolicy(deny=frozenset({"agents"}))          # the registry group, not the domain agents
    denied = {tool.name for tool in tools if not legacy.permits(tool)}
    assert denied == {tool.name for tool in tools if tool.group == "agents"}


def test_a_project_limited_to_some_features_offers_and_runs_only_them(services, tmp_path):
    from tests.unit.agents.chat.test_workflow_examples import call

    runner, fake, offered, _, folder = _runner(services, tmp_path)
    project = services.projects.create(None, "Writing only")
    services.projects.update(project["id"], toolbox=json.dumps({"allow": ["feature:core", "feature:documents"]}))
    conversation = services.conversations.create_conversation(model=MODEL, project_id=project["id"])
    services.conversations.update_conversation(conversation["id"], code_folder=str(folder))
    _play(services, runner, fake, conversation["id"], [
        ("What does calc.py do?", [answer_text("It averages numbers.")]),
        ("Run the tests of calc.py", [call("run_tests"), answer_text("I cannot run the tests here.")]),
    ])
    policy = tb.ProjectPolicy(allow=frozenset({"feature:core", "feature:documents"}))
    for names in offered:                         # only core / documents tools (+ the always-available meta tools)
        for name in names:
            tool = services.tools.get(name)
            assert tool is None or policy.permits(tool), name
    assert offered and all("run_tests" not in names and "generate_image" not in names for names in offered)
    assert any("read_file" in names for names in offered)
    assert any("not available in this project" in str(m.get("content"))
               for m in _tool_results(services, conversation["id"]))


# --------------------------------------------------------------------------- #
# The chat's own toolbox (I217 M4): it narrows its project's, never widens it
# --------------------------------------------------------------------------- #

def test_a_chat_toolbox_narrows_its_project_and_stands_alone_outside_one(services):
    project, conversation = _chat_in_project(services, toolbox=json.dumps({"deny": ["email"]}))
    services.conversations.update_conversation(conversation["id"], toolbox=json.dumps({"deny": ["web"]}))
    policy = tb.policy_for_conversation(services, conversation["id"])
    assert not policy.permits(tool("send_email", "email")) and not policy.permits(tool("web_search", "web"))
    assert policy.permits(tool("read_file", "files")) and policy.filters_tools
    widened = json.dumps({"allow": ["email", "files"]})                 # the chat cannot allow what the project denies
    services.conversations.update_conversation(conversation["id"], toolbox=widened)
    policy = tb.policy_for_conversation(services, conversation["id"])
    assert not policy.permits(tool("send_email", "email")) and policy.permits(tool("read_file", "files"))
    assert not policy.permits(tool("web_search", "web"))
    alone = services.conversations.create_conversation(model="m")
    assert tb.policy_for_conversation(services, alone["id"]) is None
    services.conversations.update_conversation(alone["id"], toolbox=json.dumps({"deny": ["code"]}))
    assert not tb.policy_for_conversation(services, alone["id"]).permits(tool("run_shell", "code"))
    services.conversations.update_conversation(alone["id"], toolbox="")      # cleared
    assert tb.policy_for_conversation(services, alone["id"]) is None


def test_the_chat_route_validates_its_toolbox(services):
    from engine.api.routes.chat import conversations as rc
    from engine.security.auth.access_policy import Access

    conversation = services.conversations.create_conversation(model="m")
    access = Access(None, local=True)

    def patch(body):
        return asyncio.run(rc.update_conversation(conversation["id"], rc.ConversationUpdate(**body), access, services))

    assert json.loads(patch({"toolbox": {"deny": ["email"]}})["toolbox"]) == {"allow": [], "deny": ["email"]}
    with pytest.raises(HTTPException) as error:
        patch({"toolbox": {"deny": ["nuclear"]}})
    assert error.value.status_code == 400
    assert patch({"toolbox": {}})["toolbox"] is None
