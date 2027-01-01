"""
The "garmin" domain agent in the framework (engine/domains/everyday/garmin/agent.py, engine/domains/everyday/garmin/tools.py):

  - the declaration is valid and built in; offered on its Italian / English triggers, its file formats (attached or
    written), "@garmin"; near-miss sentences with common words of the field are not offered;
  - ChatRunner, multi-turn: an unrelated turn is byte-identical to agent.domain_agents off; a matching turn offers it
    with the same enum and turn note in every request; the next unrelated turn is back to identical; a network
    user's turn never gets it and its main-loop tool is refused;
  - garmin_daily is keyword-only (offered on its words, never a semantic extra);
  - a delegated run: its own tools (no delegation), the playbook, a tool result computed from the local store;
  - dependencies: the install command per OS for every declared dependency, the per-OS tools, a tool returning the
    "not installed" text; Garmin Connect: nothing contacted before the user's OK, refused in an unattended turn,
    synced after "allow once";
  - the workout sent to the watch always asks first (denied = nothing copied); the USB auto-import job exists only
    when garmin.usb_auto_import is on;
  - the tools end to end on a small store: import a watch folder, day view, daily read, training, correlation with
    the calendar, alerts, exports, workout and plan files.
"""

from __future__ import annotations

import asyncio
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.unit.agents.chat.test_agents_turns import first_request, setup, stable, stable_without_summary, this_turn
from tests.unit.domains.framework.test_framework_on_demand import _enum, _requests, _turn, _whole
from tests.unit.domains.everyday.garmin.test_garmin_data import SPEC, FakeGarmin, FakeModule, monitoring_fit, sleep_fit, write
from tests.unit.formats.geodata.test_geo_sport import running_fit
from tests.unit.agents.chat.test_workflow_examples import MODEL, call


@pytest.fixture(autouse=True)
def fresh_dependencies():
    from engine.domains.framework import dependencies
    dependencies.clear_cache()
    yield
    dependencies.clear_cache()


def _agent():
    from engine.domains.framework import registry
    return registry.get("garmin")


def _context(services, conversation_id=None, interactive=True, restricted=False, events=None):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        if events is not None:
            events.append(event)

    if conversation_id is None:
        conversation_id = services.conversations.create_conversation(model=MODEL)["id"]
    return ToolContext(conversation_id=conversation_id, model_name=MODEL, services=services, emit=emit,
                       interactive=interactive, restricted=restricted)


def _utc(services):
    services.settings.garmin.timezone = "UTC"


# --------------------------------------------------------------------------- #
# Declaration and offering
# --------------------------------------------------------------------------- #

def test_declaration_valid_and_built_in():
    from engine.domains.framework import registry

    assert "engine.domains.everyday.garmin.agent" in registry.BUILTIN_MODULES
    agent = _agent()
    assert agent is not None and registry.validate(agent) == [] and agent.owner_only
    assert "garmin_send_workout" not in agent.auto_tools and "garmin_live" not in agent.auto_tools
    tools = {factory().name: factory() for factory in agent.agent_tools + agent.main_tools}
    assert all(tools[name].read_only for name in agent.auto_tools)                  # only read-only tools are auto
    assert {"inspect_file", "convert_geo_file"} <= set(agent.tools)                # FIT / TCX shared with geo


def _decide(text, files=None):
    from engine.domains.framework import registry
    from engine.domains.framework.on_demand import decide

    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=[]))
    candidates = [c for c in registry.candidates(settings, restricted=False) if c.name == "garmin"]

    async def broken(model, texts):
        raise RuntimeError("no embedding model: only the deterministic matches")

    services = SimpleNamespace(settings=SimpleNamespace(memory=SimpleNamespace(embedding_model="emb")),
                               ollama=SimpleNamespace(embed=broken))
    return asyncio.run(decide(services, candidates, text, files=files))


@pytest.mark.parametrize("text", [
    "come ho dormito questa settimana?", "how did I sleep this week?", "my Garmin says I'm tired",
    "perché la Body Battery è bassa oggi?", "is my HRV low?", "la mia variabilità cardiaca è scesa",
    "what is my resting heart rate trend", "la frequenza cardiaca a riposo è salita", "VO2max this month",
    "analizza il carico di allenamento", "my training load is too high", "imposta le zone cardiache sul Garmin",
    "importa il database di Gadgetbridge", "the ANT+ stick", "create a structured workout",
    "crea un allenamento strutturato per il Forerunner", "sync Garmin Connect"])
def test_offered_on_triggers(text):
    decision = _decide(text)
    assert [(o.name, o.reason) for o in decision.offered] == [("garmin", "trigger")]


def test_every_declared_trigger_offers_it():
    for trigger in _agent().triggers:
        decision = _decide(f"una domanda / a question: {trigger.upper()} today?")
        assert [o.name for o in decision.offered] == ["garmin"], trigger


def test_offered_on_files_and_mention():
    assert _decide("what is in this file?", files=["Morning_Run.FIT"]).offered[0].reason == "file"
    assert _decide("analizza 2026-09-01-07-00.fit e dimmi le zone").offered[0].reason == "file"
    assert _decide("read export/UDSFile_2026.json").offered[0].reason == "file"
    assert _decide("ride.tcx please").offered[0].reason == "file"
    assert _decide("@garmin hello").offered[0].reason == "mention"


@pytest.mark.parametrize("text", [
    "I need to sleep more", "the battery of my phone is low", "what time zone is Tokyo in?",
    "fit the model to the data", "a fitting room", "my heart is broken", "il cuore della città",
    "training a neural network", "addestramento del modello", "la batteria del telefono è scarica",
    "dormire bene è importante", "convert this gpx track", "zone di Milano"])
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
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    from engine.domains.framework import registry
    # The other built-in agents stay out: with the test embeddings their similarity to any sentence is noise
    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"garmin"})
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
    assert "garmin" not in _enum(plain)

    for message, reason in (("come ho dormito questa settimana col mio Garmin?", "trigger"),
                            ("open morning_run.fit and summarise it", "file"),
                            ("@garmin what is up today?", "mention")):
        start = len(seen)
        _turn(runner, fake, chat, message,
              scripts=[call("read_file", path="calc.py"), {"message": {"content": "Ok."}, "done": True}])
        requests = _requests(seen, start)
        assert len(requests) >= 2
        assert all(_enum(r)[-1] == "garmin" for r in requests) and len({r["schemas"] for r in requests}) == 1
        notes = [[m["content"] for m in this_turn(r["messages"], message) if "## Agents available" in str(m.get("content"))]
                 for r in requests]
        assert all(len(n) == 1 for n in notes) and len({n[0] for n in notes}) == 1
        assert "- garmin: domain agent (Garmin): analyses the user's Garmin watch data" in notes[0][0]
        run = runner.task_store.runs(chat["id"])[-1]
        decision = next(e for e in runner.task_store.events(run["id"]) if e.get("type") == "on_demand_agents")
        assert decision["offered"][0]["name"] == "garmin" and decision["offered"][0]["reason"] == reason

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
    _turn(runner, fake, conversation, "come ho dormito? garmin body battery hrv", user_id="lan-user",
          restricted=True, computer_access=False)
    request = first_request(seen, 0)
    assert "domain agent (Garmin)" not in json.dumps(request["messages"]) and '"garmin"' not in request["schemas"]
    assert "garmin_daily" not in request["schemas"]
    registry.install(services)
    tool = services.tools.get("garmin_daily")
    assert tool.keyword_only and tool.owner_only
    network = _context(services, "c", restricted=True)
    assert "reserved to the owner" in asyncio.run(check_restricted_call(tool, {}, network))
    report, _ = asyncio.run(run_specialist("garmin", "how did I sleep", _context(services, restricted=True)))
    assert report.startswith("Unknown agent")


def test_main_loop_tool_keyword_only(services):
    from engine.domains.framework import registry

    registry.install(services)
    selector = services.tool_selector
    assert selector._keyword_only("garmin_daily")
    for text in ("come ho dormito stanotte?", "how did I sleep last night?", "my body battery today",
                 "show my HRV", "frequenza cardiaca a riposo di oggi"):
        assert "garmin_daily" in selector._optional_keyword_tools(text.lower())
    for text in ("what is the weather?", "I slept badly, any tips for insomnia?", "the battery is low"):
        assert "garmin_daily" not in selector._optional_keyword_tools(text.lower())
    assert services.permissions.policy_for("garmin_daily") == "auto"
    assert services.permissions.policy_for("garmin_send_workout") == "ask"


# --------------------------------------------------------------------------- #
# A delegated run
# --------------------------------------------------------------------------- #

def _fill_store(services, tmp_path):
    from engine.domains.everyday.garmin.tools import store_for

    _utc(services)
    store = store_for(services.settings)
    from engine.domains.everyday.garmin.health_fit import import_file
    import_file(write(tmp_path / "m.fit", monitoring_fit()), store)
    import_file(write(tmp_path / "s.fit", sleep_fit(datetime(2026, 9, 9, 23, 0, tzinfo=timezone.utc))), store)
    return store


def test_delegated_run_tools_playbook_and_computed_result(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _fill_store(services, tmp_path)
    services.permissions.set_policy("garmin_health", "auto")
    context = _context(services)
    start = len(seen)
    fake.scripts = [call("garmin_health", view="day", day="2026-09-10"),
                    {"message": {"content": "You slept 4 hours."}, "done": True}]
    report, _ = asyncio.run(run_specialist("garmin", "how did I sleep on 10 September?", context))
    assert report == "You slept 4 hours."
    # The request after the tool call (on the 8k test model a compaction side question may come in between)
    first, second = seen[start], next(c for c in seen[start + 1:] if any(m["role"] == "tool" for m in c["messages"]))
    tools = set(first["tools"])
    assert {"garmin_health", "garmin_import", "garmin_send_workout", "garmin_live", "inspect_file"} <= tools
    assert not tools & {"delegate_task", "delegate_parallel", "find_tools"}
    system = first["messages"][0]["content"]
    assert 'You are CarlEgid\'s "Garmin" agent' in system and "## Method (Garmin)" in system
    assert "Garmin Connect (your Garmin account, online)" in system and "needs the user's OK" in system
    assert "- garminconnect (Python) (" in system or "Every optional tool of your field is installed" in system \
        or "garminconnect" not in system.split("## Tools on this computer")[-1]
    result = json.dumps(second["messages"], ensure_ascii=False)
    assert "sleep_total_min: 240 min" in result and "CarlEgid is not a medical device" in result
    from engine.formats.health.privacy import health_data_marked
    assert health_data_marked(context.conversation_id)


# --------------------------------------------------------------------------- #
# Dependencies
# --------------------------------------------------------------------------- #

def test_missing_messages_per_os_and_per_os_tools():
    from engine.domains.framework import dependencies

    agent = _agent()
    for dep in agent.dependencies:
        for os_name in dep.oses or ("linux", "windows", "macos"):
            text = dependencies.missing_message(dep, os_name)
            command = dependencies.install_command(dep, os_name)
            assert command and f"`{command}`" in text and "Do not install it yourself" in text and dep.licence in text
    assert "pip install garminconnect" in dependencies.install_command(agent.dependencies[0], "windows")
    linux = {s.dependency.key for s in dependencies.check(agent.dependencies, os_name="linux")}
    mac = {s.dependency.key for s in dependencies.check(agent.dependencies, os_name="macos")}
    windows = {s.dependency.key for s in dependencies.check(agent.dependencies, os_name="windows")}
    assert "mtp_linux" in linux and "openmtp" not in linux and "openmtp" in mac and "mtp_linux" not in windows


def test_tools_say_not_installed(services, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.everyday.garmin.tools import GarminConnectSyncTool, GarminLiveTool

    monkeypatch.setattr(dependencies, "_engine_module", lambda name: False)
    result = asyncio.run(GarminConnectSyncTool().run({"days": 3}, _context(services)))
    assert not result.ok and "garminconnect (Python) is not installed: ask the user to install it" in result.output
    result = asyncio.run(GarminLiveTool().run({"action": "scan"}, _context(services)))
    assert "Bleak (Python) is not installed" in result.output
    result = asyncio.run(GarminLiveTool().run({"action": "start", "channel": "ant"}, _context(services)))
    assert "openant (Python) is not installed" in result.output


# --------------------------------------------------------------------------- #
# Garmin Connect: consent before any contact
# --------------------------------------------------------------------------- #

def _sync_tool(monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.everyday.garmin.tools import GarminConnectSyncTool

    monkeypatch.setattr(dependencies, "_engine_module", lambda name: name == "garminconnect")
    monkeypatch.setenv("CARLEGID_GARMIN_EMAIL", "me@example.org")
    monkeypatch.setenv("CARLEGID_GARMIN_PASSWORD", "pw")
    tool = GarminConnectSyncTool()
    tool.library = FakeModule
    FakeGarmin.calls.clear()
    return tool


def _answering(services, events, decision, coroutine):
    async def scenario():
        task = asyncio.create_task(coroutine)
        while not task.done():
            await asyncio.sleep(0.01)
            for event in events:
                if event.type == "permission_request" and not event.data.get("_answered"):
                    event.data["_answered"] = True
                    services.permissions.resolve(event.data["request_id"], decision)
        return await task
    return asyncio.run(scenario())


def test_connect_unattended_refused_and_deny_sends_nothing(services, monkeypatch):
    tool = _sync_tool(monkeypatch)
    unattended = _context(services, interactive=False)
    result = asyncio.run(tool.run({"days": 2}, unattended))
    assert not result.ok and "has not allowed it yet" in result.output and FakeGarmin.calls == []
    events = []
    context = _context(services, events=events)
    result = _answering(services, events, "deny", tool.run({"days": 2}, context))
    assert "did not allow Garmin Connect" in result.output and FakeGarmin.calls == []
    dialog = [e for e in events if e.type == "permission_request"][0]
    assert dialog.data["tool"] == "online:garmin_connect"
    assert dialog.data["online"]["service"] == "garmin_connect"
    assert "unofficial library" in dialog.data["summary"].lower()


def test_connect_allowed_once_logs_in_and_syncs(services, monkeypatch):
    from engine.domains.everyday.garmin.tools import store_for

    _utc(services)
    tool = _sync_tool(monkeypatch)
    events = []
    context = _context(services, events=events)
    result = _answering(services, events, "allow_once", tool.run({"start": "2026-09-22", "end": "2026-09-23"}, context))
    assert "needs" not in result.output and "verification code" in result.output       # MFA asked
    assert ("login", None) in FakeGarmin.calls and not any(c[0] == "stats" for c in FakeGarmin.calls)
    result = _answering(services, events, "allow_once", tool.run({"start": "2026-09-22", "end": "2026-09-23",
                                                                  "mfa_code": "654321"}, context))
    assert result.ok and "daily values" in result.output and ("resume", "654321") in FakeGarmin.calls
    assert store_for(services.settings).daily("steps")["2026-09-22"] == 8000
    assert tool.redact_arguments({"mfa_code": "654321"}, context) == {"mfa_code": "***"}
    assert tool.remote_destination({}, context)


# --------------------------------------------------------------------------- #
# Safety: sending a workout asks first; auto import off by default
# --------------------------------------------------------------------------- #

def test_send_workout_always_confirmed_and_denied_copies_nothing(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist
    from engine.domains.everyday.garmin.workouts import workout_fit

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    mount = tmp_path / "media" / "WATCH"
    (mount / "GARMIN").mkdir(parents=True)
    services.settings.garmin.usb_paths = [str(mount)]
    services.permissions.set_policy("garmin_send_workout", "auto")             # even "auto" asks: confirmation
    events = []
    context = _context(services, events=events)
    workout = write(context.workspace / "outputs" / "w.fit", workout_fit(SPEC))
    from engine.domains.everyday.garmin.tools import GarminSendWorkoutTool
    assert GarminSendWorkoutTool().requires_confirmation({"file": str(workout), "via": "usb"}, context)
    fake.scripts = [call("garmin_send_workout", file=str(workout), via="usb"),
                    {"message": {"content": "Not sent."}, "done": True}]
    report, _ = _answering(services, events, "deny", run_specialist("garmin", "send it", context))
    asked = [e for e in events if e.type == "permission_request"]
    assert asked and asked[0].data["tool"] == "garmin_send_workout"
    assert not (mount / "GARMIN" / "NewFiles").exists()
    services.permissions.begin_turn(context.conversation_id)   # the next message: the denial was for that turn only
    fake.scripts = [call("garmin_send_workout", file=str(workout), via="usb"),
                    {"message": {"content": "Sent."}, "done": True}]
    _answering(services, events, "allow_once", run_specialist("garmin", "send it", context))
    assert [p.name for p in (mount / "GARMIN" / "NewFiles").iterdir()] == ["w.fit"]


def test_usb_auto_import_job_only_when_on(services, tmp_path):
    from engine.domains.everyday.garmin import auto_import

    added = []
    services.scheduler = SimpleNamespace(add_system_job=lambda *args, **kwargs: added.append(args[0]))
    auto_import.register(services)
    assert added == []                                                           # default: off, nothing polled
    services.settings.garmin.usb_auto_import = True
    services.settings.agent.domain_agents_disabled = ["garmin"]
    auto_import.register(services)
    assert added == []
    services.settings.agent.domain_agents_disabled = []
    auto_import.register(services)
    assert added == ["Garmin watch import"]
    _utc(services)
    mount = tmp_path / "media" / "W"
    write(mount / "GARMIN" / "Monitor" / "m.fit", monitoring_fit())
    services.settings.garmin.usb_paths = [str(mount)]
    assert asyncio.run(auto_import.import_once(services)) == ["Garmin device at " + str(mount) + ": 1 new files imported"]
    assert asyncio.run(auto_import.import_once(services)) == []                 # unchanged watch: not read again


# --------------------------------------------------------------------------- #
# The tools end to end
# --------------------------------------------------------------------------- #

def test_tools_end_to_end(services, tmp_path):
    from engine.domains.everyday.garmin import tools

    _utc(services)
    context = _context(services)
    empty = asyncio.run(tools.GarminHealthTool().run({"view": "dashboard"}, context))
    assert empty.output == tools.EMPTY_STORE
    folder = tmp_path / "copy_of_watch" / "GARMIN"
    write(folder / "Monitor" / "m.fit", monitoring_fit())
    write(folder / "Sleep" / "s.fit", sleep_fit(datetime(2026, 9, 9, 23, 0, tzinfo=timezone.utc)))
    write(folder / "Activity" / "run.fit", running_fit())
    result = asyncio.run(tools.GarminImportTool().run({"source": "folder", "path": str(folder.parent)}, context))
    assert result.ok and "3 files imported" in result.output and "Days stored" in result.output
    day = asyncio.run(tools.GarminHealthTool().run({"view": "day", "day": "2026-09-10"}, context)).output
    assert "sleep_score: 82" in day and "resting_hr: 50 bpm" in day
    daily = asyncio.run(tools.GarminDailyTool().run({"day": "2026-09-10"}, context)).output
    assert "Last 7 days" in daily and "sleep_total_min (min), n=1, mean 240.0" in daily
    training = asyncio.run(tools.GarminTrainingTool().run({"view": "activities", "period": "2026-05"}, context))
    assert "1 activities" in training.output and "running" in training.output
    assert "km" not in training.output and training.output.rstrip().endswith(" m")      # the owner: metres only
    activity_id = training.output.split("\n")[1].split()[1]
    detail = asyncio.run(tools.GarminTrainingTool().run({"view": "activity", "activity": activity_id}, context))
    assert "time in zones" in detail.output and "FIT / TCX file" in detail.output
    assert " km" not in detail.output
    services.calendar.add_event(None, "Meeting", "2026-09-10T09:00", "2026-09-10T11:30", sync_external=False)
    correlation = asyncio.run(tools.GarminCorrelateTool().run({"a": "resting_hr", "b": "calendar_hours",
                                                               "period": "2026-09"}, context))
    assert "Not enough overlapping days" in correlation.output                     # one day only: honest
    assert tools.calendar_hours(context, tools.store_for(services.settings), date(2026, 9, 10),
                                date(2026, 9, 11)) == {"2026-09-10": 2.5, "2026-09-11": 0.0}
    alerts = asyncio.run(tools.GarminAlertsTool().run({"day": "2026-09-10"}, context))
    assert "No observation" in alerts.output
    report = asyncio.run(tools.GarminExportTool().run({"kind": "report", "period": "2026-09"}, context))
    assert report.ok and report.files[0].suffix == ".html"
    csv_file = asyncio.run(tools.GarminExportTool().run({"kind": "daily_csv", "period": "2026-09"}, context)).files[0]
    assert csv_file.read_text().startswith("day,sleep_total_min,sleep_score,resting_hr")
    route = asyncio.run(tools.GarminExportTool().run({"kind": "route", "activity": activity_id,
                                                      "formats": ["gpx"]}, context))
    assert route.ok and route.files[0].suffix == ".gpx"
    workout = asyncio.run(tools.GarminWorkoutTool().run({"action": "create", "spec": SPEC}, context))
    assert workout.ok and workout.files[0].suffix == ".fit"
    assert workout.files[0].with_suffix(".workout.json").exists() and "4. repeat steps 2-3 x4" in workout.output
    plan = asyncio.run(tools.GarminWorkoutTool().run({"action": "plan", "goal": "10k", "weeks": 6,
                                                      "sessions_per_week": 3, "base_weekly_min": 120,
                                                      "start": "2026-10-12", "fit_files": True}, context))
    assert plan.ok and [f.suffix for f in plan.files] == [".csv", ".ics", ".fit", ".fit", ".fit"]
    assert "BEGIN:VEVENT" in plan.files[1].read_text()
    bad = asyncio.run(tools.GarminWorkoutTool().run({"action": "create", "spec": {"steps": [{"duration": "?"}]}},
                                                    context))
    assert not bad.ok and "not understood" in bad.output


def test_send_workout_refuses_a_non_workout_file(services, tmp_path):
    from engine.domains.everyday.garmin.tools import GarminSendWorkoutTool

    context = _context(services)
    activity = write(tmp_path / "run.fit", running_fit())
    result = asyncio.run(GarminSendWorkoutTool().run({"file": str(activity), "via": "usb"}, context))
    assert not result.ok and "not a workout" in result.output
    assert Path(activity).read_bytes() == running_fit()
    assert date.today() - timedelta(days=1) < date.today()
