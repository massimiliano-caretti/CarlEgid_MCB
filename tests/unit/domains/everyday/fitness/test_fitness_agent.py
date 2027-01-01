"""
The "fitness" domain agent in the framework (engine/domains/everyday/fitness/agent.py, engine/domains/everyday/fitness/tools/):

  - the declaration is valid and built in; offered on its Italian / English triggers, its export file names
    (attached or written) and "@fitness"; near-miss sentences with common words are not offered;
  - ChatRunner, multi-turn: an unrelated turn is byte-identical to agent.domain_agents off; a matching turn offers it
    with the same enum and turn note in every request; the next unrelated turn is back to identical;
  - network users: never offered, never run, the main-loop calculator refused;
  - fitness_calc is keyword-only (its words, never a semantic extra) and "auto";
  - a delegated run: its own tools (no delegation), the playbook with the safety rules, a computed tool result;
  - dependencies: the install command per OS for every dependency; fitness_technique says "not installed" when
    MediaPipe / OpenCV are missing (nothing installed), and runs the helper when they are (mocked);
  - Open Food Facts: declared (status line), only the barcode sent, nothing contacted for an invalid code;
  - the tools end to end: calculator, programme with Excel / .ics, export read, the training log per client with
    consent, ACWR from the Garmin store (optional import).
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
    return registry.get("fitness")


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

    assert "engine.domains.everyday.fitness.agent" in registry.BUILTIN_MODULES
    assert list(registry.BUILTIN_MODULES) == sorted(registry.BUILTIN_MODULES)
    agent = _agent()
    assert agent is not None and registry.validate(agent) == [] and agent.owner_only
    tools = {factory().name: factory() for factory in agent.agent_tools + agent.main_tools}
    assert all(tools[name].read_only for name in agent.auto_tools)
    assert not {"fitness_log", "fitness_programme", "fitness_food", "fitness_technique"} & set(agent.auto_tools)
    assert all(tool.owner_only for tool in tools.values())
    assert len(agent.description) < 140 and agent.online[0].consent is False


def _decide(text, files=None):
    from engine.domains.framework import registry
    from engine.domains.framework.on_demand import decide

    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=[]))
    candidates = [c for c in registry.candidates(settings, restricted=False) if c.name == "fitness"]

    async def broken(model, texts):
        raise RuntimeError("no embedding model: only the deterministic matches")

    services = SimpleNamespace(settings=SimpleNamespace(memory=SimpleNamespace(embedding_model="emb")),
                               ollama=SimpleNamespace(embed=broken))
    return asyncio.run(decide(services, candidates, text, files=files))


@pytest.mark.parametrize("text", [
    "crea una scheda di allenamento per ipertrofia", "qual è il mio massimale di panca piana?",
    "programma di allenamento per lo stacco da terra", "quanta massa grassa ho con il plicometro?",
    "calcola il mio fabbisogno calorico e i macronutrienti", "make me a workout plan for the gym",
    "estimate my one rep max", "my 1RM on squat", "sets at RPE 8", "how many sets for hypertrophy",
    "Wilks and IPF GL for my total", "plan a deload week", "a couch to 5k plan", "front lever progression",
    "import my Hevy workouts"])
def test_offered_on_triggers(text):
    assert [(o.name, o.reason) for o in _decide(text).offered] == [("fitness", "trigger")]


def test_every_declared_trigger_offers_it():
    samples = {"re:\\bshould i (?:train|work out|run|lift) (?:hard |today|this)": "should I train hard",
               "re:\\b(?:devo|posso) allenarmi (?:forte |oggi|duro)": "posso allenarmi oggi"}
    for trigger in _agent().triggers:
        text = samples.get(trigger) or (trigger[3:].replace("\\b", "").replace(" ?", " ").replace("\\", "")
                                        if trigger.startswith("re:") else trigger)
        decision = _decide(f"una domanda / a question: {text.upper()} today?")
        assert [o.name for o in decision.offered] == ["fitness"], trigger


def test_offered_on_files_and_mention():
    assert _decide("what is in this file?", files=["strong.csv"]).offered[0].reason == "file"
    assert _decide("analizza FitNotes_Export_2026.csv").offered[0].reason == "file"
    assert _decide("read apple_health/export.xml please").offered[0].reason == "file"
    assert _decide("@fitness hello").offered[0].reason == "mention"


@pytest.mark.parametrize("text", [
    "I need to sleep more", "a fitting room", "the table is strong", "lift the lid", "press the button",
    "il programma della festa", "una scheda tecnica del prodotto", "my body is tired", "a dead lift of the economy",
    "set the timer", "la massa del pianeta", "il corpo umano", "train a neural network", "macros in Excel",
    "the cut command in bash", "dots and lines", "il treno è in ritardo"])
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
    # The other built-in agents stay out: with the test embeddings their similarity to any sentence is noise
    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"fitness"})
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
    assert "fitness" not in _enum(plain)

    for message, reason in (("crea una scheda di allenamento per ipertrofia, 4 giorni", "trigger"),
                            ("open strong.csv and summarise my lifts", "file"),
                            ("@fitness what should I do today?", "mention")):
        start = len(seen)
        _turn(runner, fake, chat, message,
              scripts=[call("read_file", path="calc.py"), {"message": {"content": "Ok."}, "done": True}])
        requests = _requests(seen, start)
        assert len(requests) >= 2
        assert all("fitness" in _enum(r) for r in requests) and len({r["schemas"] for r in requests}) == 1
        notes = [[m["content"] for m in this_turn(r["messages"], message) if "## Agents available" in str(m.get("content"))]
                 for r in requests]
        # the note of THIS turn (earlier turns keep theirs: earlier messages are never edited)
        assert all(n for n in notes) and len({n[-1] for n in notes}) == 1 and message in notes[0][-1]
        assert "- fitness: domain agent (Fitness & Bodybuilding): gym coach" in notes[0][-1]
        run = runner.task_store.runs(chat["id"])[-1]
        decision = next(e for e in runner.task_store.events(run["id"]) if e.get("type") == "on_demand_agents")
        assert decision["offered"][0]["name"] == "fitness" and decision["offered"][0]["reason"] == reason

    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    after = first_request(seen, start)
    assert after["schemas"] == off["schemas"]
    assert stable_without_summary(after["messages"][0]["content"], *ids) == stable(off["messages"][0]["content"], *ids)
    assert "Agents available for this request" not in json.dumps(this_turn(after["messages"], unrelated))


def test_network_user_never_gets_the_agent_nor_its_main_tool(services, tmp_path, monkeypatch):
    from engine.domains.framework import registry
    from engine.agents.specialists.specialist_runner import run_specialist
    from engine.tools.framework.access_guard import check_restricted_call

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.tool_selector.select = _with_delegation(services)
    conversation = services.conversations.create_conversation(model=MODEL, user_id="lan-user")
    _turn(runner, fake, conversation, "scheda di allenamento e massimale di panca piana", user_id="lan-user",
          restricted=True, computer_access=False)
    request = first_request(seen, 0)
    assert "domain agent (Fitness" not in json.dumps(request["messages"]) and '"fitness"' not in request["schemas"]
    assert "fitness_calc" not in request["schemas"]
    registry.install(services)
    tool = services.tools.get("fitness_calc")
    assert tool.keyword_only and tool.owner_only
    network = _context(services, "c", restricted=True)
    assert "reserved to the owner" in asyncio.run(check_restricted_call(tool, {"kind": "one_rm"}, network))
    report, _ = asyncio.run(run_specialist("fitness", "my 1RM", _context(services, restricted=True)))
    assert report.startswith("Unknown agent")


def test_main_loop_tool_keyword_only(services):
    from engine.domains.framework import registry

    registry.install(services)
    selector = services.tool_selector
    assert selector._keyword_only("fitness_calc")
    for text in ("qual è il mio 1rm?", "calcola il massimale da 100 kg x 5", "my tdee please", "wilks score",
                 "body fat with the navy method", "massa grassa con le pliche", "acwr of my training"):
        assert "fitness_calc" in selector._optional_keyword_tools(text.lower())
    for text in ("what is the weather?", "a fat cat", "the navy of italy", "dots and dashes"):
        assert "fitness_calc" not in selector._optional_keyword_tools(text.lower())
    assert services.permissions.policy_for("fitness_calc") == "auto"
    assert services.permissions.policy_for("fitness_log") != "auto"


# --------------------------------------------------------------------------- #
# A delegated run
# --------------------------------------------------------------------------- #

def test_delegated_run_tools_playbook_and_computed_result(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist
    from engine.formats.health.privacy import health_data_marked

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.permissions.set_policy("fitness_calc", "auto")
    context = _context(services)
    start = len(seen)
    fake.scripts = [call("fitness_calc", kind="one_rm", weight=100, reps=5),
                    {"message": {"content": "About 117 kg."}, "done": True}]
    report, _ = asyncio.run(run_specialist("fitness", "my squat 1RM from 100 kg x 5?", context))
    assert report == "About 117 kg."
    # The request after the tool call (on the 8k test model a compaction side question may come in between)
    first, second = seen[start], next(c for c in seen[start + 1:] if any(m["role"] == "tool" for m in c["messages"]))
    tools = set(first["tools"])
    assert {"fitness_calc", "fitness_programme", "fitness_log", "fitness_technique", "fitness_food",
            "read_file"} <= tools
    assert not tools & {"delegate_task", "delegate_parallel", "find_tools"}
    system = first["messages"][0]["content"]
    assert 'You are CarlEgid\'s "Fitness & Bodybuilding" agent' in system
    assert "## Method (Fitness & Bodybuilding)" in system and "NO steroids, SARMs" in system
    assert "Open Food Facts (public food database, online)" in system
    result = json.dumps(second["messages"], ensure_ascii=False)
    assert '\\"epley\\": 116.7' in result and '\\"brzycki\\": 112.5' in result
    assert not health_data_marked(context.conversation_id)                  # a 1RM is not body data


# --------------------------------------------------------------------------- #
# Dependencies
# --------------------------------------------------------------------------- #

def test_missing_messages_per_os():
    from engine.domains.framework import dependencies

    for dep in _agent().dependencies:
        for os_name in ("linux", "windows", "macos"):
            text = dependencies.missing_message(dep, os_name)
            command = dependencies.install_command(dep, os_name)
            assert command and f"`{command}`" in text and "Do not install it yourself" in text and dep.licence in text
    deps = {d.key: d for d in _agent().dependencies}
    assert "pip install mediapipe" in dependencies.install_command(deps["mediapipe"], "windows")
    assert "Invoke-WebRequest" in dependencies.install_command(deps["wger_data"], "windows")
    assert "git clone" in dependencies.install_command(deps["free_exercise_db"], "macos")


def test_technique_says_not_installed(services, monkeypatch, tmp_path):
    from engine.domains.framework import dependencies
    from engine.domains.everyday.fitness.tools import FitnessTechniqueTool

    monkeypatch.setattr(dependencies, "_agent_modules", lambda python, names: frozenset({"cv2"}))
    video = tmp_path / "squat.mp4"
    video.write_bytes(b"\x00" * 100)
    result = _run(FitnessTechniqueTool(), {"path": str(video)}, _context(services))
    assert not result.ok and "MediaPipe Pose (Python) is not installed: ask the user to install it" in result.output
    assert "pip install mediapipe" in result.output


def test_technique_runs_the_helper_and_computes(services, monkeypatch, tmp_path):
    """MediaPipe mocked: the sandboxed helper's JSON is replaced by synthetic landmarks."""
    from engine.domains.framework import dependencies
    from engine.domains.everyday.fitness import tools as fitness_tools
    from tests.unit.domains.everyday.fitness.test_fitness_engine import _side_frame

    monkeypatch.setattr(dependencies, "_agent_modules", lambda python, names: frozenset({"cv2", "mediapipe"}))
    knee = []
    for _ in range(2):
        knee += [170 - 10 * i for i in range(11)] + [70 + 10 * i for i in range(11)]
    frames = [{str(k): list(v) for k, v in _side_frame(a).items()} for a in knee + [170] * 3]
    seen = {}

    async def landmarks(self, video, context):
        seen["video"] = video
        return {"fps": 10, "frames": frames}, ""

    monkeypatch.setattr(fitness_tools.FitnessTechniqueTool, "_landmarks", landmarks)
    video = tmp_path / "squat.mp4"
    video.write_bytes(b"\x00" * 100)
    result = _run(fitness_tools.FitnessTechniqueTool(), {"path": str(video), "exercise": "squat"}, _context(services))
    assert result.ok and seen["video"] == video.resolve()
    data = json.loads(result.output.split(":\n", 1)[1])
    assert data["repetitions"] == 2 and data["reps"][0]["below_parallel"] is True
    assert "not a medical" in data["note"]


# --------------------------------------------------------------------------- #
# Open Food Facts (online, declared)
# --------------------------------------------------------------------------- #

def test_food_barcode_declared_and_only_the_barcode_sent(services, monkeypatch):
    from engine.domains.everyday.fitness import tools as fitness_tools

    requests = []

    def handler(request):
        requests.append(str(request.url))
        return httpx.Response(200, json={"status": 1, "product": {
            "product_name": "Greek yogurt", "brands": "X", "nutriments": {
                "energy-kcal_100g": 97, "proteins_100g": 9, "carbohydrates_100g": 4, "fat_100g": 5}}})

    monkeypatch.setattr(fitness_tools.food, "TRANSPORT", httpx.MockTransport(handler))
    events = []
    result = _run(fitness_tools.FitnessFoodTool(), {"barcode": "8001234567890", "grams": 150},
                  _context(services, interactive=False, events=events))
    assert result.ok and requests == ["https://world.openfoodfacts.org/api/v2/product/8001234567890.json"]
    data = json.loads(result.output)
    assert data["per_100g"]["protein_g"] == 9 and data["per_portion"]["protein_g"] == 13.5
    assert any("Open Food Facts" in json.dumps(getattr(e, "data", {}), default=str) for e in events)
    requests.clear()
    assert not _run(fitness_tools.FitnessFoodTool(), {"barcode": "12"}, _context(services)).ok and requests == []


# --------------------------------------------------------------------------- #
# The tools end to end
# --------------------------------------------------------------------------- #

def test_calc_tool_kinds(services):
    from engine.domains.everyday.fitness.tools import FitnessCalcTool

    tool = FitnessCalcTool()
    context = _context(services)
    out = _run(tool, {"kind": "rpe_load", "e1rm": 150, "reps": 5, "rir": 2}, context)
    assert out.ok and '"load": 122.5' in out.output
    out = _run(tool, {"kind": "points", "total_kg": 700, "bodyweight_kg": 100, "sex": "male"}, context)
    assert '"dots": 430.86' in out.output and '"ipf_gl"' in out.output
    out = _run(tool, {"kind": "energy", "weight_kg": 80, "height_cm": 180, "age": 30, "sex": "male",
                      "activity": "moderate", "goal": "cut", "change_percent": -40}, context)
    assert '"change_percent": -25.0' in out.output and "not medical advice" in out.output
    out = _run(tool, {"kind": "acwr", "sessions": [{"date": "2026-09-01", "minutes": 60, "rpe": 7},
                                                   {"date": "2026-09-03", "minutes": 45, "rpe": 8}]}, context)
    assert out.ok and "sRPE" in out.output
    out = _run(tool, {"kind": "acwr", "source": "garmin"}, context)
    assert not out.ok and "no activities" in out.output or "not available" in out.output
    assert not _run(tool, {"kind": "body_fat_navy", "sex": "female", "height_cm": 165, "neck_cm": 33,
                           "waist_cm": 75}, context).ok


def test_programme_tool_with_exports(services):
    from engine.domains.everyday.fitness.tools import FitnessProgrammeTool

    context = _context(services)
    out = _run(FitnessProgrammeTool(), {"goal": "hypertrophy", "level": "beginner", "days": 3, "weeks": 4,
                                        "equipment": ["home"], "export": ["xlsx", "ics"],
                                        "start_date": "2026-10-12"}, context)
    assert out.ok and len(out.files) == 2 and all(f.parent == context.workspace / "outputs" for f in out.files)
    assert {f.suffix for f in out.files} == {".xlsx", ".ics"} and "## Week 1" in out.output
    assert "Barbell" not in out.output                                          # home equipment only
    again = _run(FitnessProgrammeTool(), {"goal": "hypertrophy", "level": "beginner", "days": 3, "weeks": 4,
                                          "equipment": ["home"], "export": ["xlsx"]}, context)
    assert again.files[0] != out.files[0] and all(f.exists() for f in out.files)  # never overwritten


def test_read_export_and_log_per_client(services, tmp_path):
    from engine.formats.health.privacy import health_data_marked
    from engine.domains.everyday.fitness.tools import FitnessLogTool, FitnessReadExportTool
    from tests.unit.domains.everyday.fitness.test_fitness_engine import APPLE, STRONG

    export = tmp_path / "strong.csv"
    export.write_text(STRONG, encoding="utf-8")
    context = _context(services)
    out = _run(FitnessReadExportTool(), {"path": str(export)}, context)
    assert out.ok and "strong export, 3 sets, 1 rows not readable" in out.output
    assert "Squat (Barbell): 2 sessions" in out.output and out.files and out.files[0].suffix == ".png"
    assert health_data_marked(context.conversation_id)
    apple = tmp_path / "export.xml"
    apple.write_text(APPLE, encoding="utf-8")
    out = _run(FitnessReadExportTool(), {"path": str(apple)}, context)
    assert out.ok and "BodyMass (kg): 2 days" in out.output and "TraditionalStrengthTraining" in out.output

    log = FitnessLogTool()
    out = _run(log, {"action": "import", "path": str(export)}, context)
    assert out.ok and "3 sets added to the log of me" in out.output
    assert "0 sets added" in _run(log, {"action": "import", "path": str(export)}, context).output
    refused = _run(log, {"action": "add_sets", "client": "Luca", "sets": [{"exercise": "Bench", "weight_kg": 60,
                                                                            "reps": 8}]}, context)
    assert not refused.ok and "consent" in refused.output
    out = _run(log, {"action": "add_sets", "client": "Luca", "client_consent": True,
                     "sets": [{"date": "2026-09-01", "exercise": "Barbell bench press", "weight_kg": 60, "reps": 8}]},
               context)
    assert out.ok and "1 sets added to the log of Luca" in out.output
    out = _run(log, {"action": "analyse"}, context)
    assert "Training log of me" in out.output and "Barbell bench press" not in out.output   # clients separate
    assert "luca" in _run(log, {"action": "clients"}, context).output
    assert _run(log, {"action": "add_body", "measurement": {"date": "2026-09-01", "weight_kg": 80}}, context).ok
    assert '"weight_kg"' in _run(log, {"action": "body_trend"}, context).output
    assert not _run(log, {"action": "import", "path": str(tmp_path / "missing.csv")}, context).ok
