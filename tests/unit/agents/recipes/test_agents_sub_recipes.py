"""
Recipe sub_recipes and per-step result caching (engine/agents/recipes):

  - parsing: inline sub-recipes and data/recipes files, values templated from the parent's values, nested
    sub_recipes / bad names reported; a recipe without sub_recipes reads exactly as before;
  - the run through the REAL ChatRunner: each sub-recipe in its own chat, in order, then the prompt's turn with
    their answers; the cache is gone after a good run;
  - resume: a sub-recipe whose check fails stops the run (cache kept); running again reuses the finished step
    (no model call for it) and runs only the rest; the reduce step gets the same inputs (deterministic);
  - agent.recipe_sub_recipes off: the old "not run" note and the prompt alone;
  - access: files only inside data/recipes and only for the owner; network users get 403 for checks in inline
    sub-recipes and for sub-recipe files.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from engine.agents.recipes import recipe as rr
from engine.agents.recipes import runner as rn
from engine.agents.recipes.step_cache import CACHE_DIR_NAME

PARENT = """
title: Review
prompt: Merge the findings about {{ area }} into one list
parameters:
  - {key: area, input_type: string, requirement: required}
sub_recipes:
  - name: scan_one
    recipe:
      title: Scan one
      prompt: List the issues of {{ part }}
      parameters: [{key: part}]
    values: {part: "{{ area }} backend"}
  - name: scan_two
    recipe:
      title: Scan two
      prompt: List the issues of {{ part }}
      parameters: [{key: part}]
      retry:
        checks: [{type: shell, command: test -s notes.md}]
    values: {part: frontend}
"""


def test_parsing_and_unchanged_recipes():
    recipe = rr.parse_recipe(PARENT)
    assert [s.name for s in recipe.sub_recipes] == ["scan_one", "scan_two"]
    assert recipe.sub_recipes[0].values == {"part": "{{ area }} backend"} and recipe.runs_commands
    assert not any("sub_recipes" in line for line in recipe.report)
    again = rr.parse_recipe(recipe.normalized_yaml())
    assert [s.recipe.title for s in again.sub_recipes] == ["Scan one", "Scan two"]
    odd = rr.parse_recipe("title: t\nprompt: p\nsub_recipes:\n - {name: 'a b', path: x.yaml}\n - {name: f, path: f.yaml, "
                          "color: red}\n - {name: g}\n - name: h\n   recipe: {title: n, prompt: p, sub_recipes: "
                          "[{name: deep, path: d.yaml}]}\n")
    assert [s.name for s in odd.sub_recipes] == ["f", "h"] and odd.sub_recipes[0].path == "f.yaml"
    assert any("no valid or unique name" in line for line in odd.report)
    assert any("sub_recipes.color" in line for line in odd.report)
    assert any("needs a path or an inline recipe" in line for line in odd.report)
    assert any("one level only" in line for line in odd.sub_recipes[1].recipe.report)
    plain = rr.parse_recipe("title: t\nprompt: p")
    assert "sub_recipes" not in plain.to_dict() and "sub_recipes" not in plain.normalized_yaml()


def run_events(services, runner, rendered, check_runner=None, **kwargs):
    async def collect():
        return [json.loads(sse[6:]) async for sse in rn.run_recipe(runner, services, rendered, user_id=None,
                                                                     check_runner=check_runner, **kwargs)]
    return asyncio.run(collect())


@pytest.fixture()
def chat(services, tmp_path, monkeypatch):
    from tests.unit.agents.chat.test_workflow_examples import MODEL, make_project, runner_with_small_model

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    project = make_project(tmp_path)
    runner, fake, _ = runner_with_small_model(services, project, enabled=False)
    return runner, fake, project, MODEL


def answer(text):
    return {"message": {"content": text}, "done": True}


def user_messages(services, conversation_id):
    return [m["content"] for m in services.conversations.list_messages(conversation_id) if m["role"] == "user"]


def cache_files(services):
    folder = services.settings.paths.data_dir / CACHE_DIR_NAME
    return sorted(folder.glob("*.json")) if folder.is_dir() else []


def test_sub_recipes_run_in_order_then_the_reduce_turn(services, chat):
    runner, fake, project, model = chat
    fake.scripts = [answer("finding A"), answer("finding B"), answer("Merged.")]

    async def check_runner(command, root, timeout):
        return 0, "", ""

    rendered = rr.render(rr.parse_recipe(PARENT), {"area": "api"})
    events = run_events(services, runner, rendered, check_runner, project_folder=project, model=model)
    result = next(e for e in events if e["type"] == "recipe_result")
    assert result["outcome"] == "no_checks" and not [e for e in events if e["type"] == "error"]
    assert [(s["name"], s["result"], s["cached"]) for s in result["steps"]] == [
        ("scan_one", "finding A", False), ("scan_two", "finding B", False)]
    assert user_messages(services, result["steps"][0]["conversation_id"]) == ["List the issues of api backend"]
    assert user_messages(services, result["steps"][1]["conversation_id"]) == ["List the issues of frontend"]
    main = user_messages(services, result["conversation_id"])
    assert len(main) == 1 and main[0].startswith("Merge the findings about api into one list\n\n[Results of the sub-recipes")
    assert main[0].index("### scan_one: Scan one\nfinding A") < main[0].index("### scan_two: Scan two\nfinding B")
    assert cache_files(services) == []                                     # a good run leaves nothing to resume


def test_a_failed_step_stops_and_the_next_run_resumes(services, chat):
    runner, fake, project, model = chat
    rendered = rr.render(rr.parse_recipe(PARENT), {"area": "api"})
    fake.scripts = [answer("finding A"), answer("first try")]

    async def failing(command, root, timeout):
        return 1, "empty", ""

    events = run_events(services, runner, rendered, failing, project_folder=project, model=model)
    result = next(e for e in events if e["type"] == "recipe_result")
    assert result["outcome"] == "failed" and result["failed_step"] == "scan_two"
    assert events[-1]["type"] == "error" and "resume" in events[-1]["text"]
    assert len(cache_files(services)) == 1                                  # step 1 kept for the next run
    calls = len(fake.calls)
    fake.scripts = [answer("finding B"), answer("Merged.")]

    async def passing(command, root, timeout):
        return 0, "", ""

    events = run_events(services, runner, rendered, passing, project_folder=project, model=model)
    result = next(e for e in events if e["type"] == "recipe_result")
    assert [(s["name"], s["cached"]) for s in result["steps"]] == [("scan_one", True), ("scan_two", False)]
    assert any(e["type"] == "status" and "reused" in e["text"] for e in events)
    assert not any(str(m[-1].get("content")) == "List the issues of api backend" for m in fake.calls[calls:])
    assert "finding A" in user_messages(services, result["conversation_id"])[0]
    assert cache_files(services) == []


def test_off_keeps_the_old_behaviour(services, chat):
    runner, fake, project, model = chat
    services.settings.agent.recipe_sub_recipes = False
    fake.scripts = [answer("Merged.")]
    events = run_events(services, runner, rr.render(rr.parse_recipe(PARENT), {"area": "api"}), project_folder=project,
                        model=model)
    result = next(e for e in events if e["type"] == "recipe_result")
    assert "steps" not in result and any(e.get("text") == "sub_recipes: sub-recipes are not run" for e in events)
    assert user_messages(services, result["conversation_id"]) == ["Merge the findings about api into one list"]


def test_sub_recipe_files_stay_in_data_recipes_and_owner_only(services, tmp_path):
    folder = services.settings.paths.data_dir / "recipes"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "scan.yaml").write_text("title: File scan\nprompt: scan", encoding="utf-8")
    (tmp_path / "outside.yaml").write_text("title: Outside\nprompt: x", encoding="utf-8")
    assert rn.load_sub_recipe(rr.SubRecipe("s", path="scan.yaml"), services, False).title == "File scan"
    for path in ("../../outside.yaml", str(tmp_path / "outside.yaml"), "missing.yaml"):
        with pytest.raises(rr.RecipeError):
            rn.load_sub_recipe(rr.SubRecipe("s", path=path), services, False)
    with pytest.raises(rr.RecipeError):
        rn.load_sub_recipe(rr.SubRecipe("s", path="scan.yaml"), services, True)


def test_routes_refuse_sub_recipe_commands_and_files_to_network_users(isolated_settings):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        local.post("/api/auth/register", json={"username": "owner", "password": "secret1234-test-passphrase"})
        token = local.post("/api/auth/register", json={"username": "mario", "password": "secret1234-test-passphrase"}).json()["token"]
        network, mario = TestClient(app, client=("192.168.1.50", 50000)), {"Authorization": f"Bearer {token}"}
        checks = {"recipe": PARENT, "params": {"area": "x"}}
        assert network.post("/api/recipes/start", json=checks, headers=mario).status_code == 403
        files = {"recipe": "title: t\nprompt: p\nsub_recipes: [{name: s, path: scan.yaml}]"}
        assert network.post("/api/recipes/start", json=files, headers=mario).status_code == 403
        validated = network.post("/api/recipes/validate", json=checks, headers=mario).json()
        assert [s["name"] for s in validated["sub_recipes"]] == ["scan_one", "scan_two"]


def test_permission_dialogs_of_a_sub_recipe_reach_the_caller(services, monkeypatch, tmp_path):
    """The CLI / scheduler answer permissions from the run's stream: a sub-recipe's dialogs must reach it."""
    from engine.agents.recipes.step_cache import StepCache
    from engine.core import stream_events

    async def fake_run(chat_runner, services_, rendered, nested=False, **options):
        yield stream_events.permission_request("r1", "run_shell", {"command": "ls"}, "ls", "").to_sse()
        yield stream_events.StreamEvent("token", {"text": "inside the sub chat"}).to_sse()
        yield stream_events.StreamEvent("recipe_result", {"outcome": rn.NO_CHECKS, "conversation_id": ""}).to_sse()

    monkeypatch.setattr(rn, "run_recipe", fake_run)
    rendered = rr.render(rr.parse_recipe(PARENT), {"area": "api"})
    state = {"steps": [], "failure": None}

    async def collect():
        cache = StepCache(tmp_path, "k")
        return [json.loads(sse[6:]) async for sse in rn._sub_steps(None, services, rendered, cache, state,
                                                                    {"restricted": False})]

    types = [event["type"] for event in asyncio.run(collect())]
    assert types.count("permission_request") == 2 and "token" not in types
    assert state["failure"] is None
