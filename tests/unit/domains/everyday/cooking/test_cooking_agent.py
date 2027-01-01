"""
The "cooking" domain agent in the framework (engine/domains/everyday/cooking/agent.py, engine/domains/everyday/cooking/tools.py):

  - the declaration is valid and built in (registry sorted); offered on its Italian / English triggers, its file
    formats (attached or written) and "@cooking"; near-miss sentences with everyday words are not offered;
  - ChatRunner, multi-turn: an unrelated turn is byte-identical to agent.domain_agents off; a matching turn offers it
    with the same enum and turn note in every request; the next unrelated turn is back to identical;
  - network users: never offered, never run, the main-loop tools refused;
  - cooking_convert / cooking_food_safety are keyword-only main-loop tools ("auto"); the others are not;
  - a delegated run: its tools (no delegation), the playbook with the botulism rules, a computed result;
  - the food table is ONE shared table: the Fitness agent has food_nutrition, the Biology tool falls back to
    cooking.food_table; the "no table" message carries the download hint;
  - dependencies: install commands per OS; recipe pages without schema.org data say recipe-scrapers is missing;
  - online: Open Food Facts and recipe pages declared (status line), only the barcode sent, nothing contacted for an
    invalid code or URL;
  - an unsafe preserve is refused by the tool; outputs are new files (never overwrite); the pantry stays in the data
    folder and the user's CSV is only read.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from tests.unit.agents.chat.test_agents_turns import first_request, setup, stable, stable_without_summary, this_turn
from tests.unit.domains.framework.test_framework_on_demand import _enum, _requests, _turn, _whole
from tests.unit.agents.chat.test_workflow_examples import MODEL, call


@pytest.fixture(autouse=True)
def fresh_dependencies():
    from engine.domains.framework import dependencies
    dependencies.clear_cache()
    yield
    dependencies.clear_cache()


def _agent():
    from engine.domains.framework import registry
    return registry.get("cooking")


def _context(services, conversation_id=None, interactive=True, restricted=False, events=None):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        if events is not None:
            events.append(event)

    if conversation_id is None:
        conversation_id = services.conversations.create_conversation(model=MODEL)["id"]
    return ToolContext(conversation_id=conversation_id, model_name=MODEL, services=services, emit=emit,
                       interactive=interactive, restricted=restricted)


def _run(tool, arguments, context):
    return asyncio.run(tool.run(arguments, context))


# --------------------------------------------------------------------------- #
# Declaration and offering
# --------------------------------------------------------------------------- #

def test_declaration_valid_and_built_in():
    from engine.domains.framework import registry

    assert "engine.domains.everyday.cooking.agent" in registry.BUILTIN_MODULES
    assert list(registry.BUILTIN_MODULES) == sorted(registry.BUILTIN_MODULES)
    agent = _agent()
    assert agent is not None and registry.validate(agent) == [] and agent.owner_only and agent.boundary
    tools = {factory().name: factory() for factory in agent.agent_tools + agent.main_tools}
    assert all(tools[name].read_only for name in agent.auto_tools)
    assert not {"cooking_pantry", "cooking_export", "cooking_recipe_page"} & set(agent.auto_tools)
    assert all(tool.owner_only for tool in tools.values())
    assert tools["food_nutrition"].reads_external_files and tools["cooking_recipes"].reads_external_files
    assert len(agent.description) < 200 and {s.key for s in agent.online} == {"openfoodfacts", "recipe_pages"}
    assert all(not s.consent for s in agent.online)


def _decide(text, files=None):
    from engine.domains.framework import registry
    from engine.domains.framework.on_demand import decide

    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=[]))
    candidates = [c for c in registry.candidates(settings, restricted=False) if c.name == "cooking"]

    async def broken(model, texts):
        raise RuntimeError("no embedding model: only the deterministic matches")

    services = SimpleNamespace(settings=SimpleNamespace(memory=SimpleNamespace(embedding_model="emb")),
                               ollama=SimpleNamespace(embed=broken))
    return asyncio.run(decide(services, candidates, text, files=files))


@pytest.mark.parametrize("text", [
    "scala la ricetta per 8 persone", "dosi per 6 persone del tiramisù", "fammi la lista della spesa",
    "cosa posso cucinare stasera?", "i valori nutrizionali della pizza", "sono celiaco: ricette senza glutine",
    "carciofi sott’olio fatti in casa", "rischio di botulino nelle conserve", "convert cups to grams",
    "a weekly meal plan", "what is in my pantry?", "home canning of peaches", "is this recipe gluten-free?",
    "a Cooklang file", "the CIQUAL table"])
def test_offered_on_triggers(text):
    assert [(o.name, o.reason) for o in _decide(text).offered] == [("cooking", "trigger")]


def test_every_declared_trigger_offers_it():
    samples = {"re:\\b(?:ricetta|dosi)\\s+per\\s+\\d+\\s+persone\\b": "ricetta per 4 persone",
               "re:\\bsott['’ ]?olio\\b": "sott'olio", "re:\\bsott['’ ]?aceto\\b": "sottaceto",
               "re:\\b(?:scala|scalare|adatta|adattare|dimezza|raddoppia) (?:questa|la mia|una) ricetta\\b":
               "scala questa ricetta",
               "re:\\bricetta da \\d+ a \\d+ persone\\b": "ricetta da 4 a 10 persone",
               "re:\\bcalorie\\b.{0,40}\\bporzione di (?:questa|una|la) ricetta\\b": "calorie di una porzione di questa ricetta",
               "re:\\bcalories\\b.{0,40}\\bserving of (?:this|the|my) recipe\\b": "calories in a serving of this recipe",
               "re:\\bscale (?:this|my|the) recipe\\b": "scale this recipe"}
    for trigger in _agent().triggers:
        text = samples.get(trigger, trigger)
        decision = _decide(f"una domanda / a question: {text.upper()} today?")
        assert [o.name for o in decision.offered] == ["cooking"], trigger


def test_offered_on_files_and_mention():
    assert _decide("what is in this file?", files=["lasagne.cook"]).offered[0].reason == "file"
    assert _decide("importa le ricette", files=["ricette.paprikarecipes"]).offered[0].reason == "file"
    assert _decide("aggiorna pantry.csv").offered[0].reason == "file"
    assert _decide("@cooking ciao").offered[0].reason == "mention"
    assert _decide("summarise data.csv").offered == []


@pytest.mark.parametrize("text", [
    "a pomodoro sauce recipe", "how many calories are in an apple?", "il menu del ristorante era caro",
    "il medico mi ha fatto la ricetta", "la dispensa del corso è online", "ho cucinato la pasta",
    "the kitchen sink is leaking", "my diet is going well", "un corso di cucina vicino a me",
    "la mozzarella di bufala è buona", "the tyre pressure is low", "a jar of coins"])
def test_near_misses_not_offered(text):
    assert _decide(text).offered == []


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def _with_delegation(services):
    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("search_code", "read_file", "write_file", "delegate_task")]
    return select


def test_unrelated_turns_byte_identical_relevant_turns_offered(services, tmp_path, monkeypatch):
    from engine.domains.framework import registry

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"cooking"})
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
    assert "cooking" not in _enum(plain)

    for message, reason in (("scala la ricetta della lasagna per 10 persone", "trigger"),
                            ("open lasagne.cook and convert it", "file"),
                            ("@cooking cosa preparo stasera?", "mention")):
        start = len(seen)
        _turn(runner, fake, chat, message,
              scripts=[call("read_file", path="calc.py"), {"message": {"content": "Ok."}, "done": True}])
        requests = _requests(seen, start)
        assert len(requests) >= 2
        assert all("cooking" in _enum(r) for r in requests) and len({r["schemas"] for r in requests}) == 1
        notes = [[m["content"] for m in this_turn(r["messages"], message)
                  if "## Agents available" in str(m.get("content"))] for r in requests]
        assert all(n for n in notes) and len({n[-1] for n in notes}) == 1 and message in notes[0][-1]
        assert "- cooking: domain agent (Cooking & Nutrition): cook and nutritionist" in notes[0][-1]
        run = runner.task_store.runs(chat["id"])[-1]
        decision = next(e for e in runner.task_store.events(run["id"]) if e.get("type") == "on_demand_agents")
        assert decision["offered"][0]["name"] == "cooking" and decision["offered"][0]["reason"] == reason

    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    after = first_request(seen, start)
    assert after["schemas"] == off["schemas"]
    assert stable_without_summary(after["messages"][0]["content"], *ids) == stable(off["messages"][0]["content"], *ids)
    assert "Agents available for this request" not in json.dumps(this_turn(after["messages"], unrelated))


def test_network_user_never_gets_the_agent_nor_its_main_tools(services, tmp_path, monkeypatch):
    from engine.domains.framework import registry
    from engine.agents.specialists.specialist_runner import run_specialist
    from engine.tools.framework.access_guard import check_restricted_call

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.tool_selector.select = _with_delegation(services)
    conversation = services.conversations.create_conversation(model=MODEL, user_id="lan-user")
    _turn(runner, fake, conversation, "scala la ricetta per 8 persone e fai la lista della spesa", user_id="lan-user",
          restricted=True, computer_access=False)
    request = first_request(seen, 0)
    assert "domain agent (Cooking" not in json.dumps(request["messages"]) and '"cooking"' not in request["schemas"]
    registry.install(services)
    for name in ("cooking_convert", "cooking_food_safety"):
        tool = services.tools.get(name)
        assert tool.keyword_only and tool.owner_only
        refusal = asyncio.run(check_restricted_call(tool, {"kind": "rules"}, _context(services, "c", restricted=True)))
        assert "reserved to the owner" in refusal
    report, _ = asyncio.run(run_specialist("cooking", "scale it", _context(services, restricted=True)))
    assert report.startswith("Unknown agent")


def test_main_loop_tools_keyword_only(services):
    from engine.domains.framework import registry

    registry.install(services)
    selector = services.tool_selector
    assert selector._keyword_only("cooking_convert") and selector._keyword_only("cooking_food_safety")
    for text in ("converti 2 tazze di farina in grammi", "3 cups of sugar in grams", "1 tbsp of butter",
                 "a che temperatura al cuore il pollo?", "quanto dura in frigo il ragù?", "rischio botulino",
                 "gas mark 4 in celsius", "aglio sott'olio"):
        assert {"cooking_convert", "cooking_food_safety"} <= set(selector._optional_keyword_tools(text.lower()))
    for text in ("what is the weather?", "a cup of coffee with friends", "the oven is broken", "il frigo è rotto"):
        assert "cooking_convert" not in selector._optional_keyword_tools(text.lower())
    assert services.permissions.policy_for("cooking_convert") == "auto"
    assert services.permissions.policy_for("cooking_pantry") != "auto"
    assert services.permissions.policy_for("cooking_export") != "auto"


# --------------------------------------------------------------------------- #
# A delegated run
# --------------------------------------------------------------------------- #

def test_delegated_run_tools_playbook_and_computed_result(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.permissions.set_policy("cooking_convert", "auto")
    context = _context(services)
    start = len(seen)
    fake.scripts = [call("cooking_convert", kind="convert", amount=1, from_unit="cup", to_unit="g",
                         ingredient="flour"),
                    {"message": {"content": "About 120 g."}, "done": True}]
    report, _ = asyncio.run(run_specialist("cooking", "how many grams is a cup of flour?", context))
    assert report == "About 120 g."
    # The request after the tool call (on the 8k test model a compaction side question may come in between)
    first, second = seen[start], next(c for c in seen[start + 1:] if any(m["role"] == "tool" for m in c["messages"]))
    tools = set(first["tools"])
    assert {"cooking_convert", "cooking_food_safety", "food_nutrition", "cooking_recipes", "cooking_recipe_page",
            "cooking_export", "cooking_pantry", "read_file"} <= tools
    assert not tools & {"delegate_task", "delegate_parallel", "find_tools"}
    system = first["messages"][0]["content"]
    assert 'You are CarlEgid\'s "Cooking & Nutrition" agent' in system
    assert "## Method (Cooking & Nutrition)" in system and "Preserves (botulism) - mandatory" in system
    assert "Open Food Facts" in system and "Recipe web pages" in system
    assert '\\"value\\": 119.95' in json.dumps(second["messages"], ensure_ascii=False)


def test_the_food_table_is_shared_with_fitness_and_biology(services, tmp_path):
    from engine.domains.framework import registry
    from engine.domains.everyday.cooking.tools import FoodNutritionTool

    fitness = registry.get("fitness")
    assert "food_nutrition" in {factory().name for factory in fitness.agent_tools}
    assert "food-composition table to cooking" in registry.get("biology").boundary
    context = _context(services)
    services.settings.paths.data_dir = tmp_path
    missing = _run(FoodNutritionTool(), {"items": ["100 g pasta"]}, context)
    assert not missing.ok and "ciqual.anses.fr" in missing.output and "cooking.food_table" in missing.output
    table = tmp_path / "foods.csv"
    table.write_text("food,kcal,protein (g)\n\"Pasta, dry\",350,12\nSugar,400,0\n", encoding="utf-8")
    services.settings.cooking.food_table = str(table)
    services.settings.biology.food_table = ""
    result = _run(FoodNutritionTool(), {"items": ["160 g pasta", {"food": "sugar", "grams": 10},
                                                  "1 cup sugar", "sale q.b."], "servings": 2}, context)
    assert result.ok, result.output
    # 1 US cup of sugar = 236.588 ml x 0.845 g/ml = 199.92 g -> 799.7 kcal; total 560 + 40 + 799.7
    assert "TOTAL: energy (kcal) 1400" in result.output and "PER PORTION (1 of 2): energy (kcal) 700" in result.output
    assert "sale: not counted" in result.output
    # Biology reads the same table with the same tool (the table of the older setting biology.food_table too)
    assert "food_nutrition" in {factory().name for factory in registry.get("biology").agent_tools}
    services.settings.cooking.food_table, services.settings.biology.food_table = "", str(table)
    bio = _run(FoodNutritionTool(), {"items": [{"food": "pasta", "grams": 100}]}, context)
    assert bio.ok and "TOTAL: energy (kcal) 350" in bio.output, bio.output


# --------------------------------------------------------------------------- #
# Dependencies and online services
# --------------------------------------------------------------------------- #

def test_missing_messages_per_os():
    from engine.domains.framework import dependencies

    for dep in _agent().dependencies:
        for os_name in ("linux", "windows", "macos"):
            text = dependencies.missing_message(dep, os_name)
            command = dependencies.install_command(dep, os_name)
            assert command and f"`{command}`" in text and dep.licence in text
    deps = {d.key: d for d in _agent().dependencies}
    assert "pip install recipe-scrapers" in dependencies.install_command(deps["recipe_scrapers"], "windows")
    assert "ciqual.anses.fr" in dependencies.install_command(deps["food_table"], "macos")


PAGE = """<html><script type="application/ld+json">{"@type": "Recipe", "name": "Pancakes", "recipeYield": "4",
"recipeIngredient": ["1 cup flour", "2 eggs"], "recipeInstructions": "Mix. Cook."}</script></html>"""


def test_recipe_page_declared_and_parsed(services, monkeypatch):
    from engine.domains.everyday.cooking import tools as cooking_tools
    from engine.tools.web import web as web_tools

    seen = []

    def handler(request):
        seen.append(str(request.url))
        body = PAGE if "pancakes" in str(request.url) else "<html><p>no data</p></html>"
        return httpx.Response(200, text=body, headers={"content-type": "text/html"})

    monkeypatch.setattr(cooking_tools, "TRANSPORT", httpx.MockTransport(handler))
    monkeypatch.setattr(web_tools, "network_limits", lambda context: {})
    events = []
    context = _context(services, interactive=False, events=events)
    result = _run(cooking_tools.CookingRecipePageTool(), {"url": "https://example.org/pancakes"}, context)
    assert result.ok, result.output
    data = json.loads(result.output)
    assert data["name"] == "Pancakes" and data["servings"] == 4 and data["ingredients"][0]["unit"] == "cup"
    assert any("Recipe web pages" in str(e) for e in events)                       # declared, no dialog
    from engine.domains.framework import dependencies
    monkeypatch.setattr(dependencies, "_engine_module", lambda name: False)
    plain = _run(cooking_tools.CookingRecipePageTool(), {"url": "https://example.org/other"}, context)
    assert not plain.ok and "recipe-scrapers" in plain.output and "not installed" in plain.output
    assert _run(cooking_tools.CookingRecipePageTool(), {"url": "file:///etc/passwd"}, context).ok is False
    assert len(seen) == 2


def test_pantry_barcode_sends_only_the_barcode(services, monkeypatch, tmp_path):
    from engine.domains.everyday.cooking import tools as cooking_tools

    requests = []

    def handler(request):
        requests.append(str(request.url))
        return httpx.Response(200, json={"status": 1, "product": {
            "product_name": "Passata", "brands": "X", "allergens_tags": ["en:celery"],
            "nutriments": {"energy-kcal_100g": 24}}})

    monkeypatch.setattr(cooking_tools, "TRANSPORT", httpx.MockTransport(handler))
    services.settings.paths.data_dir = tmp_path
    context = _context(services, interactive=False)
    assert not _run(cooking_tools.CookingPantryTool(), {"action": "barcode", "barcode": "12ab"}, context).ok
    assert requests == []                                                          # nothing contacted
    result = _run(cooking_tools.CookingPantryTool(), {"action": "add", "items": [
        {"barcode": "8001234567890", "quantity": 700, "unit": "g", "expiry": "2027-03-01"}]}, context)
    assert result.ok and requests == ["https://world.openfoodfacts.org/api/v2/product/8001234567890.json"]
    listed = _run(cooking_tools.CookingPantryTool(), {"action": "list"}, context).output
    assert "Passata" in listed and "2027-03-01" in listed
    assert (tmp_path / "cooking" / "pantry.csv").is_file()


# --------------------------------------------------------------------------- #
# Safety and files
# --------------------------------------------------------------------------- #

def test_unsafe_preserve_is_refused_by_the_tool(services):
    from engine.domains.everyday.cooking.tools import CookingFoodSafetyTool

    result = _run(CookingFoodSafetyTool(), {"kind": "preserve", "food": "aglio", "method": "sott'olio"},
                  _context(services))
    data = json.loads(result.output)
    assert data["verdict"] == "UNSAFE - REFUSED" and "Refuse this method" in data["instruction"]
    ok = json.loads(_run(CookingFoodSafetyTool(), {"kind": "cook_temperature", "food": "pollo"},
                         _context(services)).output)
    assert ok["celsius"] == 74 and "USDA" in ok["source"]


def test_exports_are_new_files_and_user_files_are_only_read(services, tmp_path):
    from engine.domains.everyday.cooking.tools import CookingExportTool, CookingPantryTool

    from tests.unit.domains.everyday.cooking.test_cooking_engine import COOK

    services.settings.paths.data_dir = tmp_path / "data"
    context = _context(services)
    recipe = tmp_path / "pasta.cook"
    recipe.write_text(COOK, encoding="utf-8")
    outputs = context.workspace / "outputs"
    outputs.mkdir(parents=True, exist_ok=True)
    (outputs / "Pasta_al_pomodoro.md").write_text("mine", encoding="utf-8")
    result = _run(CookingExportTool(), {"kind": "recipe", "path": str(recipe), "format": "md", "servings": 4},
                  context)
    assert result.ok and (outputs / "Pasta_al_pomodoro.md").read_text() == "mine"
    written = result.files[0]
    assert written.name == "Pasta_al_pomodoro_2.md" and "- 320 g spaghetti" in written.read_text()
    plan = _run(CookingExportTool(), {"kind": "meal_plan", "path": str(recipe), "days": 2, "servings": 2,
                                      "start": "2026-10-12"}, context)
    assert plan.ok and {f.suffix for f in plan.files} == {".md", ".csv"} and "| spaghetti | 640 g |" in plan.output
    mine = tmp_path / "dispensa.csv"
    mine.write_text("nome,quantità,unità\nspaghetti,500,g\n", encoding="utf-8")
    before = mine.read_bytes()
    assert _run(CookingPantryTool(), {"action": "import_csv", "path": str(mine)}, context).ok
    assert mine.read_bytes() == before and (tmp_path / "data" / "cooking" / "pantry.csv").is_file()
    stocked = _run(CookingExportTool(), {"kind": "shopping_list", "path": str(recipe), "servings": 4,
                                         "use_pantry": True}, context)
    assert "| spaghetti | 0 g | 320 g | 500 g |" in stocked.output
