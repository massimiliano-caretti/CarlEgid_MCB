"""
I13 recipes (engine/agents/recipes):

  - goose recipe import: unknown / unsupported keys reported, goose_provider ignored, parameters typed and validated,
    {{ key }} templates, extensions mapped only to tools the engine has (an MCP server is never started);
  - the run through the REAL ChatRunner: the recipe is the turn's agent (labelled section, restrict-only tools), the
    checks run after the turn (sandbox runner faked here), a failed check -> on_failure screened + a second turn with
    the failure, then passed; a check that cannot run stops the retries as "not verified";
  - routes: validate per-user, checks / project folder owner-only, schedule owner-only; the generic task route and
    the model's schedule_task tool can never create a recipe task; the scheduler runs a recipe task;
  - CLI: carlegid run --recipe FILE --params k=v posts to /api/recipes/run.
"""

from __future__ import annotations

import asyncio
import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from engine.agents.recipes import recipe as rr
from engine.agents.recipes import runner as rn

GOOSE = """
version: 1.0.0
title: Weekly report
description: summarises the week
author:
  contact: someone
instructions: You write for {{ audience }}.
prompt: Summarise the last {{ days }} days into report.md
activities: [one]
response:
  json_schema: {type: object}
mystery: 1
parameters:
  - key: days
    input_type: number
    requirement: optional
    default: 7
    description: how many days
  - key: audience
    input_type: select
    options: [developers, managers]
    requirement: required
  - key: unused
    input_type: string
    requirement: optional
    default: x
extensions:
  - type: builtin
    name: developer
    timeout: 300
  - type: builtin
    name: jetbrains
  - type: stdio
    name: github
    cmd: npx
settings:
  goose_provider: openai
  goose_model: m-small
  temperature: 0.3
  max_turns: 6
retry:
  max_retries: 9
  timeout_seconds: 30
  checks:
    - type: shell
      command: test -s report.md
  on_failure: rm -f report.md
"""


def test_goose_recipe_is_imported_with_a_report():
    recipe = rr.parse_recipe(GOOSE)
    assert recipe.title == "Weekly report" and recipe.max_retries == rr.MAX_RETRIES
    assert recipe.checks == ["test -s report.md"] and recipe.on_failure == "rm -f report.md"
    assert recipe.check_timeout_s == 30 and recipe.settings == {"goose_model": "m-small", "temperature": 0.3, "max_turns": 6}
    report = "\n".join(recipe.report)
    for expected in ("Unknown key mystery", "response:", "activities:", "goose_provider ignored",
                     "max_retries lowered", "Parameter unused is declared but never used"):
        assert expected in report, expected
    assert "author" not in report                                              # a known key, not reported
    normalized = rr.parse_recipe(recipe.normalized_yaml())
    assert normalized.report == ["Parameter unused is declared but never used"]   # cleaned: only the real warning


@pytest.mark.parametrize("text, error", [
    ("- a list", "mapping"), ("title: x", "instructions or a prompt"), ("prompt: x", "no title"), (": [", "YAML"),
])
def test_unusable_recipes(text, error):
    with pytest.raises(rr.RecipeError, match=error):
        rr.parse_recipe(text)


def test_parameters_are_typed_and_templates_filled():
    recipe = rr.parse_recipe(GOOSE)
    rendered = rr.render(recipe, {"audience": "managers"})
    assert rendered.prompt == "Summarise the last 7 days into report.md"
    assert rendered.instructions == "You write for managers."
    with pytest.raises(rr.RecipeError, match="Missing parameters: audience"):
        rr.render(recipe, {})
    with pytest.raises(rr.RecipeError, match="choose one of"):
        rr.render(recipe, {"audience": "everyone"})
    with pytest.raises(rr.RecipeError, match="a number is needed"):
        rr.render(recipe, {"audience": "managers", "days": "seven"})
    with pytest.raises(rr.RecipeError, match="Unknown parameters"):
        rr.render(recipe, {"audience": "managers", "extra": "1"})
    flags = rr.parse_recipe("title: t\nprompt: '{{ flag }} {{ when }}'\nparameters:\n - {key: flag, input_type: boolean}\n"
                            " - {key: when, input_type: date}")
    assert rr.render(flags, {"flag": "Yes", "when": "2026-10-08"}).prompt == "true 2026-10-08"
    with pytest.raises(rr.RecipeError, match="YYYY-MM-DD"):
        rr.render(flags, {"flag": "no", "when": "tomorrow"})


def test_extensions_map_only_to_tools_the_engine_has():
    recipe = rr.parse_recipe(GOOSE)
    github_tool = SimpleNamespace(name="mcp__github__issues", group="mcp", _connection=SimpleNamespace(name="github"))
    allowlist, statuses = rr.map_extensions(recipe, [github_tool])
    assert {s["name"]: s["status"] for s in statuses} == {"developer": "mapped", "jetbrains": "unavailable",
                                                           "github": "mapped"}
    assert {"code", "files", "mcp__github__issues", "update_working_memory"} <= set(allowlist)
    allowlist, statuses = rr.map_extensions(recipe, [])
    assert statuses[2]["status"] == "unavailable" and "never starts one" in statuses[2]["detail"]
    assert "mcp__github__issues" not in allowlist
    assert rr.map_extensions(rr.parse_recipe("title: t\nprompt: p"), []) == (None, [])       # none: no restriction
    definition = rr.agent_definition(rr.render(recipe, {"audience": "managers"}), [])
    assert definition.source == "recipe" and definition.max_steps == 6 and definition.options == {"temperature": 0.3}
    assert definition.model == "m-small" and definition.instructions == "You write for managers."
    only_instructions = rr.parse_recipe("title: t\ninstructions: do it")
    assert rr.agent_definition(rr.render(only_instructions, {}), []).instructions == ""   # they are the message


def test_a_goose_model_that_does_not_run_the_recipe_is_said():
    """T34: settings.goose_model of a goose recipe (a cloud model here) is named in the run, never dropped silently."""
    definition = rr.agent_definition(rr.render(rr.parse_recipe(GOOSE), {"audience": "managers"}), [])

    async def missing(name):
        return None

    async def installed(name):
        return SimpleNamespace(name=name, source="ollama")

    async def fits(services, model):
        return True, ""

    services = SimpleNamespace(models=SimpleNamespace(get=missing))
    assert "not installed here" in asyncio.run(rn.model_note(services, definition, None))
    assert "not installed here" in asyncio.run(rn.model_note(services, definition, "auto"))
    chosen = asyncio.run(rn.model_note(services, definition, "qwen3.5:4b"))
    assert "m-small not used" in chosen and "qwen3.5:4b" in chosen
    services.models.get = installed
    import engine.agents.custom.model_fit as model_fit
    original, model_fit.model_fits = model_fit.model_fits, fits
    try:
        assert asyncio.run(rn.model_note(services, definition, None)) == ""        # it runs the recipe: nothing to say
        assert asyncio.run(rn.model_note(services, definition, "m-small")) == ""   # chosen as well: it runs it
    finally:
        model_fit.model_fits = original
    plain = rr.agent_definition(rr.render(rr.parse_recipe("title: t\nprompt: p"), {}), [])
    assert asyncio.run(rn.model_note(services, plain, None)) == ""


# --------------------------------------------------------------------------- #
# The run through the real ChatRunner
# --------------------------------------------------------------------------- #

SIMPLE = """
title: Make report
instructions: Always write plain text.
prompt: Write report.md with the word {{ word }}
parameters:
  - {key: word, input_type: string, requirement: required}
extensions:
  - {type: builtin, name: developer}
retry:
  max_retries: 2
  checks:
    - {type: shell, command: grep -q hello report.md}
  on_failure: echo cleanup
"""


def run_events(services, runner, rendered, check_runner, **kwargs):
    async def collect():
        return [json.loads(sse[6:]) async for sse in rn.run_recipe(runner, services, rendered, user_id=None,
                                                                     check_runner=check_runner, **kwargs)]
    return asyncio.run(collect())


def test_recipe_run_retries_until_the_check_passes(services, tmp_path, monkeypatch):
    from tests.unit.agents.chat.test_workflow_examples import MODEL, make_project, runner_with_small_model

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    project = make_project(tmp_path)
    runner, fake, _ = runner_with_small_model(services, project, enabled=False)
    seen = []
    stream = fake.chat_stream

    def chat_stream(model, messages, tools=None, *args, **kwargs):
        seen.append({"messages": messages, "tools": [t["function"]["name"] for t in tools or []]})
        return stream(model, messages, tools, *args, **kwargs)

    services.ollama.chat_stream = chat_stream
    fake.scripts = [{"message": {"content": "Wrote it."}, "done": True}, {"message": {"content": "Fixed."}, "done": True}]
    commands = []
    outcomes = iter([(1, "no match", ""), (0, "", ""), (0, "", "")])

    async def check_runner(command, root, timeout):
        commands.append((command, root))
        return next(outcomes)

    rendered = rr.render(rr.parse_recipe(SIMPLE), {"word": "hello"})
    events = run_events(services, runner, rendered, check_runner, project_folder=project, model=MODEL)
    result = next(e for e in events if e["type"] == "recipe_result")
    assert (result["outcome"], result["attempts"]) == ("passed", 2)
    assert not [e for e in events if e["type"] == "error"]
    assert commands == [("grep -q hello report.md", project), ("echo cleanup", project),
                        ("grep -q hello report.md", project)]
    users = [m["content"] for m in services.conversations.list_messages(result["conversation_id"]) if m["role"] == "user"]
    assert users[0] == "Write report.md with the word hello"
    assert users[1].startswith("[Recipe checks failed after attempt 1 of 3]") and "no match" in users[1]
    first = next(s for s in seen if not str(s["messages"][-1].get("content")).startswith("[Before using the tools]"))
    assert '## Recipe "Make report" [recipe file: project data]' in first["messages"][0]["content"]
    assert "Always write plain text." in first["messages"][0]["content"]
    assert "find_tools" not in first["tools"] and set(first["tools"]) - {"recall_context"} <= {
        "search_code", "read_file", "write_file", "run_tests", "update_working_memory", "update_todos", "ask_user",
        "find_files", "file_outline", "list_directory", "code_navigation", "edit_file", "multi_edit", "run_shell",
        *[t.name for t in services.tools.all() if t.group in ("code", "files")]}


def test_a_recipe_run_says_what_the_file_asked_and_is_not_used(services):
    """T34 (staging, 2026-12-01): `carlegid run --recipe` showed nothing of the report the web page's validation shows."""
    class Silent:
        async def stream_turn(self, request):
            return
            yield

    text = "title: t\nprompt: p\nmystery: 1\nactivities: [a]\nsettings:\n  goose_provider: openai\n"
    events = run_events(services, Silent(), rr.render(rr.parse_recipe(text), {}), None)
    statuses = [e["text"] for e in events if e["type"] == "status"]
    for expected in ("Unknown key mystery", "activities:", "goose_provider ignored"):
        assert any(expected in status for status in statuses), (expected, statuses)
    assert next(e for e in events if e["type"] == "recipe_result")["outcome"] == "no_checks"


def test_a_check_that_cannot_run_is_never_passed(services, tmp_path):
    from tests.unit.agents.chat.test_workflow_examples import MODEL, make_project, runner_with_small_model

    project = make_project(tmp_path)
    runner, fake, _ = runner_with_small_model(services, project, enabled=False)
    recipe = rr.parse_recipe(SIMPLE.replace("grep -q hello report.md", "rm -rf build"))
    calls = []

    async def check_runner(command, root, timeout):
        calls.append(command)
        return 0, "", ""

    events = run_events(services, runner, rr.render(recipe, {"word": "x"}), check_runner, project_folder=project,
                        model=MODEL)
    result = next(e for e in events if e["type"] == "recipe_result")
    assert result["outcome"] == "not_run" and result["attempts"] == 1 and calls == []
    assert "looks destructive" in result["checks"][0]["detail"]
    assert events[-1]["type"] == "error"
    restricted = run_events(services, runner, rr.render(rr.parse_recipe(SIMPLE), {"word": "x"}), check_runner,
                            restricted=True, model=MODEL)
    assert next(e for e in restricted if e["type"] == "recipe_result")["outcome"] == "not_run" and calls == []


# --------------------------------------------------------------------------- #
# Routes, scheduler, model tool
# --------------------------------------------------------------------------- #

@pytest.fixture()
def apps(isolated_settings):
    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        local.post("/api/auth/register", json={"username": "owner", "password": "secret1234-test-passphrase"})
        token = local.post("/api/auth/register", json={"username": "mario", "password": "secret1234-test-passphrase"}).json()["token"]
        yield app, local, TestClient(app, client=("192.168.1.50", 50000)), {"Authorization": f"Bearer {token}"}


def test_recipe_routes_access_rules(apps, tmp_path):
    app, local, network, mario = apps
    validated = network.post("/api/recipes/validate", json={"recipe": GOOSE}, headers=mario)
    assert validated.status_code == 200
    assert {e["name"]: e["status"] for e in validated.json()["extensions"]}["developer"] == "mapped"
    assert network.post("/api/recipes/validate", json={"recipe": "title: x"}, headers=mario).status_code == 400
    with_checks = {"recipe": SIMPLE, "params": {"word": "x"}}
    assert network.post("/api/recipes/run", json=with_checks, headers=mario).status_code == 403
    assert network.post("/api/recipes/start", json=with_checks, headers=mario).status_code == 403
    no_checks = {"recipe": "title: t\nprompt: hello", "project_folder": str(tmp_path)}
    assert network.post("/api/recipes/start", json=no_checks, headers=mario).status_code == 403
    owner_chat = local.post("/api/conversations", json={}).json()
    foreign = {"recipe": "title: t\nprompt: hello", "conversation_id": owner_chat["id"]}
    assert network.post("/api/recipes/start", json=foreign, headers=mario).status_code == 404
    assert local.post("/api/recipes/run", json={"recipe": SIMPLE, "params": {}}).status_code == 400   # missing word
    schedule = {"recipe": SIMPLE, "params": {"word": "x"}, "schedule_type": "manual", "schedule": {}}
    assert network.post("/api/recipes/schedule", json=schedule, headers=mario).status_code == 403
    created = local.post("/api/recipes/schedule", json=schedule)
    assert created.status_code == 200, created.text
    assert created.json()["kind"] == "recipe" and created.json()["recipe_params"] == {"word": "x"}
    generic = {"title": "t", "kind": "recipe", "prompt": SIMPLE, "schedule_type": "manual", "schedule": {}}
    assert local.post("/api/tasks", json=generic).status_code == 400                # only the recipe route
    with pytest.raises(ValueError):
        app.state.services.scheduler.tasks.update(created.json()["id"], "t", "x", "manual", {})


def with_scheduler(services):
    from engine.assistant.scheduler.scheduler_service import SchedulerService
    from engine.assistant.scheduler.task_store import TaskStore

    services.scheduler = SchedulerService(services, TaskStore(services.database))
    return services


def test_recipe_files_of_the_data_folder_are_listed_for_the_owner(apps):
    app, local, network, mario = apps
    folder = app.state.services.settings.paths.data_dir / "recipes"           # where the packages install them
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "report.yaml").write_text(SIMPLE, encoding="utf-8")
    (folder / "broken.yaml").write_text("title: x", encoding="utf-8")
    listed = local.get("/api/recipes").json()
    assert [(item["file"], item.get("title"), "error" in item) for item in listed] == [
        ("broken.yaml", None, True), ("report.yaml", "Make report", False)]
    assert network.get("/api/recipes", headers=mario).status_code == 403


def test_model_tool_cannot_schedule_a_recipe(services):
    from engine.tools.framework.base import ToolContext
    from engine.tools.personal.scheduling import ScheduleTaskTool

    with_scheduler(services)
    async def emit(event):
        return None

    context = ToolContext(conversation_id="c", model_name="m", services=services, emit=emit)
    result = asyncio.run(ScheduleTaskTool().run({"title": "t", "kind": "recipe", "prompt": SIMPLE,
                                                 "schedule_type": "manual", "schedule": {}}, context))
    assert not result.ok and "Invalid kind" in result.output


def test_scheduler_runs_a_recipe_task(services):
    from engine.assistant.scheduler.scheduler_service import RunningJob

    with_scheduler(services)
    task = services.scheduler.tasks.create(None, "Report", "recipe", "title: Report\nprompt: Say {{ word }}\n"
                                           "parameters: [{key: word}]", "manual", {},
                                           automation={"recipe_params": {"word": "hi"}}, allow_recipe=True)
    sent = []

    class FakeRunner:
        async def stream_turn(self, request):
            sent.append(request)
            yield 'data: {"type": "message_start"}\n\n'
            yield 'data: {"type": "token", "text": "Hi!"}\n\n'

    services.scheduler.attach_runner(FakeRunner())
    conversation_id, report = asyncio.run(services.scheduler.run_recipe_task(task, RunningJob("j", "t", "recipe", None)))
    assert report == "Hi!" and conversation_id
    assert sent[0].message == "Say hi" and sent[0].autonomous and sent[0].agent_definition.source == "recipe"


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #

def test_cli_run_recipe_posts_file_and_params(tmp_path):
    sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "integrations" / "cli"))
    from carlegid_cli import app as cli

    recipe = tmp_path / "r.yaml"
    recipe.write_text(SIMPLE, encoding="utf-8")
    calls = []

    class Client:
        base_url = "http://x"

        def stream_chat(self, body, path="/api/chat"):
            calls.append((path, body))
            yield {"type": "conversation", "conversation": {"id": "c1"}}
            yield {"type": "token", "text": "ok"}
            yield {"type": "recipe_result", "outcome": "passed"}

    args = cli.build_parser().parse_args(["run", "--recipe", str(recipe), "--params", "word=hello", "--params", "a=b=c",
                                          "--project", str(tmp_path)])
    out, err = io.StringIO(), io.StringIO()
    session = cli.Session(Client(), args, out, err, None)
    code = cli.cmd_run(session, args, io.StringIO())
    assert code == 0 and calls[0][0] == "/api/recipes/run"
    body = calls[0][1]
    assert body["recipe"] == SIMPLE and body["params"] == {"word": "hello", "a": "b=c"}
    assert body["project_folder"] == str(tmp_path.resolve())
    assert cli.recipe_params([["k=v", "x="]]) == {"k": "v", "x": ""}
    with pytest.raises(ValueError):
        cli.recipe_params([["novalue"]])
    with pytest.raises(SystemExit):
        cli.main(["run", "--params", "a=b"], stdout=io.StringIO(), stderr=io.StringIO())
