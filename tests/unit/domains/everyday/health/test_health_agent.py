"""
The "health" domain agent in the framework (engine/domains/everyday/health/agent.py, engine/domains/everyday/health/tools.py):

  - the declaration is valid and built in; offered on its Italian / English triggers, its file formats and "@health";
    near-miss sentences with everyday words (analisi, pressione, lab, doctor) are not offered;
  - ChatRunner, multi-turn: an unrelated turn is byte-identical to agent.domain_agents off; a matching turn offers it
    with the same enum and turn note in every request; the next unrelated turn is back to identical;
  - network users: never offered, never run, the main-loop tools refused;
  - health_red_flags / health_units are keyword-only (red-flag words, lab units) and "auto";
  - a delegated run: its own tools, no web tool (health data never go online), the playbook, a computed result;
  - health data never reach an online model: the record tools refuse a cloud model / a remote model server, while the
    red-flag advice is always given;
  - dependencies: the install command per OS; the record without `cryptography` and a scan without OCR say what to
    install (nothing installed);
  - the tools end to end on the encrypted record: report read / save / list, device import, trend chart, medicines
    (stopped, never removed; interactions without a dataset refused, never from memory), calendar, visit page.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from tests.unit.agents.chat.test_agents_turns import first_request, setup, stable, stable_without_summary, this_turn
from tests.unit.domains.framework.test_framework_on_demand import _enum, _requests, _turn, _whole
from tests.unit.agents.chat.test_workflow_examples import MODEL, call

REPORT = ("Data prelievo: 03/02/2025\nGlucosio      105 H   mg/dL   70 - 100\nColesterolo totale  245  mg/dl  < 200\n"
          "Creatinina    0.9     mg/dL   0.7-1.2\n")


@pytest.fixture(autouse=True)
def fresh_dependencies(monkeypatch):
    from engine.domains.framework import dependencies
    monkeypatch.delenv("CARLEGID_HEALTH_KEY", raising=False)
    dependencies.clear_cache()
    yield
    dependencies.clear_cache()


@pytest.fixture
def health_services(services, tmp_path):
    services.settings.health.key_file = str(tmp_path / "keys" / "health.key")
    services.settings.health.medicines_file = str(tmp_path / "none" / "medicines.csv")
    services.settings.health.interactions_file = str(tmp_path / "none" / "interactions.csv")
    services.settings.health.aifa_dir = str(tmp_path / "none" / "aifa")
    services.settings.health.ddinter_dir = str(tmp_path / "none" / "ddinter")
    return services


def _agent():
    from engine.domains.framework import registry
    return registry.get("health")


def _context(services, conversation_id=None, interactive=True, restricted=False, model=MODEL):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    if conversation_id is None:
        conversation_id = services.conversations.create_conversation(model=MODEL)["id"]
    return ToolContext(conversation_id=conversation_id, model_name=model, services=services, emit=emit,
                       interactive=interactive, restricted=restricted)


def _run(tool, arguments, context):
    return asyncio.run(tool.run(arguments, context))


# --------------------------------------------------------------------------- #
# Declaration and offering
# --------------------------------------------------------------------------- #

def test_declaration_valid_and_built_in():
    from engine.domains.framework import registry

    assert "engine.domains.everyday.health.agent" in registry.BUILTIN_MODULES
    assert list(registry.BUILTIN_MODULES) == sorted(registry.BUILTIN_MODULES)
    agent = _agent()
    assert agent is not None and registry.validate(agent) == [] and agent.owner_only
    tools = {factory().name: factory() for factory in agent.agent_tools + agent.main_tools}
    assert set(agent.auto_tools) == set(tools) and all(tool.owner_only for tool in tools.values())
    assert len(agent.description) < 170 and not agent.online and agent.boundary
    assert len(agent.tools) + len(agent.agent_tools) <= 20
    assert not set(agent.tools) & {"web_search", "fetch_webpage", "browser", "ask_expert"}     # never online
    assert {"read_health_file", "medical_image", "anonymize_dicom"} <= set(agent.tools)
    assert all(tools[name].reads_external_files for name in ("health_labs", "health_import", "health_medicines"))


def _decide(text, files=None):
    from engine.domains.framework import registry
    from engine.domains.framework.on_demand import decide

    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=[]))
    candidates = [c for c in registry.candidates(settings, restricted=False) if c.name == "health"]

    async def broken(model, texts):
        raise RuntimeError("no embedding model: only the deterministic matches")

    services = SimpleNamespace(settings=SimpleNamespace(memory=SimpleNamespace(embedding_model="emb")),
                               ollama=SimpleNamespace(embed=broken))
    return asyncio.run(decide(services, candidates, text, files=files))


@pytest.mark.parametrize("text", [
    "leggi le mie analisi del sangue", "com'è la mia glicemia?", "quando devo fare il pap test?",
    "cosa dice il bugiardino?", "ci sono interazioni tra farmaci?", "il mio calendario vaccinale",
    "importa il diario della pressione", "domande da fare al medico", "converti 100 mg/dl in mmol/l",
    "read my blood test results", "my HbA1c went up", "check drug interactions for my medication list",
    "what is the vaccination schedule at 65?", "import from apple health", "trend of my ldl cholesterol",
    "what does the package leaflet say?"])
def test_offered_on_triggers(text):
    assert [(o.name, o.reason) for o in _decide(text).offered] == [("health", "trigger")]


def test_every_declared_trigger_offers_it():
    for trigger in _agent().triggers:
        if trigger.startswith("re:"):
            continue
        decision = _decide(f"una domanda / a question: {trigger.upper()} today?")
        assert [o.name for o in decision.offered] == ["health"], trigger


def test_offered_on_files_and_mention():
    assert _decide("what is in this file?", files=["referto_2025.pdf"]).offered[0].reason == "file"
    assert _decide("read results.hl7 please").offered[0].reason == "file"
    assert _decide("import", files=["blood_pressure_2024.csv"]).offered[0].reason == "file"
    assert _decide("@health hello").offered[0].reason == "mention"


@pytest.mark.parametrize("text", [
    "ho fatto una bella analisi del mercato", "the lab is closed on Sunday", "la pressione delle gomme è bassa",
    "under pressure from my boss", "il principio di Archimede", "my doctor is on holiday",
    "la visita al museo è domani", "serve un farmaco salvavita", "the patient has a viral infection",
    "domani ho un appuntamento dallo psichiatra", "what is the differential diagnosis of chest pain?",
    "how many calories are in an apple?", "stasera vado in palestra", "the blood moon was beautiful last night",
    "a test of the new release", "ho letto il foglio delle istruzioni della lavatrice"])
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
    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"health"})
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
    assert "health" not in _enum(plain)

    for message, reason in (("leggi le mie analisi del sangue di febbraio", "trigger"),
                            ("open referto_2025.pdf and make a table", "file"),
                            ("@health what are my vaccines?", "mention")):
        start = len(seen)
        _turn(runner, fake, chat, message,
              scripts=[call("read_file", path="calc.py"), {"message": {"content": "Ok."}, "done": True}])
        requests = _requests(seen, start)
        assert len(requests) >= 2
        assert all("health" in _enum(r) for r in requests) and len({r["schemas"] for r in requests}) == 1
        notes = [[m["content"] for m in r["messages"] if "## Agents available" in str(m.get("content"))]
                 for r in requests]
        assert all(n for n in notes) and len({n[-1] for n in notes}) == 1
        assert message in json.dumps(requests[0]["messages"], ensure_ascii=False)
        assert "- health: domain agent (Health (my medical data)): reads your own medical data" in notes[0][-1]
        run = runner.task_store.runs(chat["id"])[-1]
        decision = next(e for e in runner.task_store.events(run["id"]) if e.get("type") == "on_demand_agents")
        assert decision["offered"][0]["name"] == "health" and decision["offered"][0]["reason"] == reason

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
    _turn(runner, fake, conversation, "leggi le analisi del sangue, ho dolore al petto", user_id="lan-user",
          restricted=True, computer_access=False)
    request = first_request(seen, 0)
    assert "domain agent (Health" not in json.dumps(request["messages"]) and '"health"' not in request["schemas"]
    registry.install(services)
    for name in ("health_red_flags", "health_units"):
        tool = services.tools.get(name)
        assert tool.keyword_only and tool.owner_only
        assert "reserved to the owner" in asyncio.run(check_restricted_call(tool, {}, _context(services, "c",
                                                                                               restricted=True)))
    report, _ = asyncio.run(run_specialist("health", "read my labs", _context(services, restricted=True)))
    assert report.startswith("Unknown agent")


def test_main_loop_tools_keyword_only(services):
    from engine.domains.framework import registry

    registry.install(services)
    selector = services.tool_selector
    assert selector._keyword_only("health_red_flags") and selector._keyword_only("health_units")
    for text in ("ho un dolore al petto da stamattina", "my father has slurred speech", "non riesco a respirare",
                 "quanto fa 100 mg/dl in mmol/l?", "hba1c 48 mmol/mol in percent", "febbre da 4 giorni"):
        offered = selector._optional_keyword_tools(text.lower())
        assert "health_red_flags" in offered and "health_units" in offered, text
    for text in ("what is the weather?", "il telefono non risponde", "pressure on the team", "a chest of drawers"):
        assert "health_red_flags" not in selector._optional_keyword_tools(text.lower()), text
    for name in ("health_red_flags", "health_units", "health_labs", "health_visit"):
        assert services.permissions.policy_for(name) == "auto"


# --------------------------------------------------------------------------- #
# A delegated run
# --------------------------------------------------------------------------- #

def test_delegated_run_tools_playbook_and_computed_result(health_services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    services = health_services
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    context = _context(services)
    start = len(seen)
    fake.scripts = [call("health_units", value=100, from_unit="mg/dL", to_unit="mmol/L", analyte="glucose"),
                    {"message": {"content": "100 mg/dL = 5.551 mmol/L."}, "done": True}]
    report, _ = asyncio.run(run_specialist("health", "convert my glucose 100 mg/dL to mmol/L", context))
    assert report == "100 mg/dL = 5.551 mmol/L."
    # The request after the tool call (on the 8k test model a compaction side question may come in between)
    first, second = seen[start], next(c for c in seen[start + 1:] if any(m["role"] == "tool" for m in c["messages"]))
    tools = set(first["tools"])
    assert {"health_labs", "health_import", "health_trends", "health_units", "health_medicines", "health_calendar",
            "health_red_flags", "health_visit", "read_health_file"} <= tools
    assert not tools & {"delegate_task", "delegate_parallel", "find_tools", "web_search", "fetch_webpage"}
    system = first["messages"][0]["content"]
    assert 'You are CarlEgid\'s "Health (my medical data)" agent' in system
    assert "## Method (Health" in system and "Symptoms first" in system
    assert "Your scope: the user's own medical data" in system
    assert "100 mg/dL = 5.551 mmol/L (molar mass 180.156 g/mol (Glucose))" in json.dumps(second["messages"],
                                                                                           ensure_ascii=False)


# --------------------------------------------------------------------------- #
# Health data never reach an online model
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("model", ["gpt-oss:120b-cloud", "glm-4.6:cloud"])
def test_online_model_refused_red_flags_always_answered(health_services, tmp_path, model):
    from engine.formats.health.privacy import health_data_marked
    from engine.domains.everyday.health.tools import (HealthLabsTool, HealthMedicinesTool, HealthRedFlagsTool,
                                                 HealthTrendsTool, HealthVisitTool)

    report = tmp_path / "referto.txt"
    report.write_text(REPORT, encoding="utf-8")
    context = _context(health_services, model=model)
    for tool, arguments in ((HealthLabsTool(), {"action": "read", "path": str(report)}),
                            (HealthTrendsTool(), {"target": "glucose"}), (HealthMedicinesTool(), {"action": "list"}),
                            (HealthVisitTool(), {})):
        out = _run(tool, arguments, context)
        assert not out.ok and "never sent to an online model" in out.output and "105" not in out.output
    out = _run(HealthRedFlagsTool(), {"text": "dolore al petto"}, context)
    assert out.ok and out.output.startswith("CALL 112 NOW")
    assert health_data_marked(context)


def test_remote_model_server_refused(health_services, tmp_path):
    from engine.domains.everyday.health.tools import HealthLabsTool

    health_services.settings.ollama.base_url = "https://ollama.example.com"
    out = _run(HealthLabsTool(), {"action": "list"}, _context(health_services))
    assert not out.ok and "not on this computer" in out.output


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
    assert dependencies.install_command(deps["tesseract"], "windows") == "winget install UB-Mannheim.TesseractOCR"
    assert dependencies.install_command(deps["poppler"], "linux") == "sudo apt install poppler-utils"
    assert dependencies.install_command(deps["poppler"], "macos") == "brew install poppler"


def test_record_without_cryptography_and_scan_without_ocr(health_services, tmp_path, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.formats.health import documents
    from engine.domains.everyday.health.tools import HealthLabsTool

    real = dependencies._engine_module
    monkeypatch.setattr(dependencies, "_engine_module", lambda name: False if name == "cryptography" else real(name))
    out = _run(HealthLabsTool(), {"action": "list"}, _context(health_services))
    assert not out.ok and "cryptography" in out.output and "is not installed" in out.output
    dependencies.clear_cache()
    monkeypatch.setattr(dependencies, "_program", lambda target: "")
    monkeypatch.setattr(documents, "which", lambda name: None)
    scan = tmp_path / "scan.pdf"
    scan.write_bytes(b"%PDF-1.4\n%%EOF\n")
    monkeypatch.setattr(documents, "_pypdf", lambda path: ("", 1))
    out = _run(HealthLabsTool(), {"action": "read", "path": str(scan)}, _context(health_services))
    assert not out.ok and "OCR" in out.output and "Tesseract OCR is not installed" in out.output


# --------------------------------------------------------------------------- #
# The tools end to end
# --------------------------------------------------------------------------- #

def test_labs_read_save_list_and_trend(health_services, tmp_path):
    from engine.domains.everyday.health.tools import HealthLabsTool, HealthTrendsTool

    report = tmp_path / "referto.txt"
    report.write_text(REPORT, encoding="utf-8")
    context = _context(health_services)
    out = _run(HealthLabsTool(), {"action": "read", "path": str(report)}, context)
    assert out.ok and "3 results read" in out.output and "| Glucosio (Glucose) | 105 | mg/dL | 70 - 100 | H |" in \
        out.output and out.output.startswith("CarlEgid is not a medical device")
    assert "Saved 3 results" in _run(HealthLabsTool(), {"action": "save", "path": str(report)}, context).output
    assert "(3 already there)" in _run(HealthLabsTool(), {"action": "save", "path": str(report)}, context).output
    out = _run(HealthLabsTool(), {"action": "save", "date": "2023-02-01", "results": [
        {"name": "Glicemia", "value": 5.0, "unit": "mmol/L", "low": 3.9, "high": 5.5}]}, context)
    assert "Saved 1 results" in out.output
    assert "2 stored results" in _run(HealthLabsTool(), {"action": "list", "target": "glucose"}, context).output
    undated = tmp_path / "nodate.txt"
    undated.write_text("Glucosio 99 mg/dL 70-100\n", encoding="utf-8")
    out = _run(HealthLabsTool(), {"action": "save", "path": str(undated)}, context)
    assert not out.ok and "no sample date" in out.output
    out = _run(HealthTrendsTool(), {"target": "glicemia", "unit": "mg/dL"}, context)
    data = json.loads(out.output.split("\n", 1)[1])
    assert data["Glucose"]["first"]["value"] == pytest.approx(90.08, abs=0.01) and data["Glucose"]["last"]["value"] == 105
    assert out.files and out.files[0].suffix == ".png" and out.files[0].parent == context.workspace / "outputs"


def test_import_devices_and_measure_trend(health_services, tmp_path):
    from engine.domains.everyday.health.tools import HealthImportTool, HealthTrendsTool

    csv_file = tmp_path / "omron.csv"
    csv_file.write_text("Date,Time,Systolic (mmHg),Diastolic (mmHg),Pulse (bpm)\n2025-01-03,07:30,128,82,64\n"
                        "2025-02-03,07:30,138,88,66\n", encoding="utf-8")
    context = _context(health_services)
    dry = _run(HealthImportTool(), {"path": str(csv_file), "dry_run": True}, context)
    assert "nothing stored" in dry.output
    out = _run(HealthImportTool(), {"path": str(csv_file)}, context)
    assert '"stored_measurements": 6' in out.output
    trend = _run(HealthTrendsTool(), {"target": "blood_pressure"}, context)
    assert '"Systolic blood pressure"' in trend.output and trend.files
    assert not _run(HealthImportTool(), {"path": str(tmp_path / "x.docx")}, context).ok


def test_medicines_list_stop_and_interactions_never_from_memory(health_services, tmp_path):
    from engine.domains.everyday.health.tools import HealthMedicinesTool

    tool = HealthMedicinesTool()
    context = _context(health_services)
    assert _run(tool, {"action": "add", "name": "Norvasc", "active_ingredient": "amlodipina", "dose": "5 mg"},
                context).ok
    assert _run(tool, {"action": "add", "name": "Zocor", "active_ingredient": "simvastatina"}, context).ok
    out = _run(tool, {"action": "interactions"}, context)
    assert not out.ok and "CarlEgid ships none" in out.output and "user's decision" in out.output
    table = tmp_path / "ddi.csv"
    table.write_text("drug_a,drug_b,severity,description,source\nsimvastatin,amlodipine,moderate,raised levels,"
                     "fixture\n", encoding="utf-8")
    health_services.settings.health.interactions_file = str(table)
    out = json.loads(_run(tool, {"action": "interactions"}, context).output.split("\n", 1)[1])
    assert out["interactions"][0]["severity"] == "moderate" and "does NOT mean" in out["limits"]
    assert "Marked as stopped" in _run(tool, {"action": "stop", "name": "zocor"}, context).output
    listed = json.loads(_run(tool, {"action": "list"}, context).output.split("\n", 1)[1])
    assert [m["name"] for m in listed["current"]] == ["Norvasc"] and listed["stopped"][0]["name"] == "Zocor"
    assert "AIFA" in _run(tool, {"action": "lookup", "query": "tachipirina"}, context).output


def test_interactions_onc_then_ddinter_with_brand_atc_and_licences(health_services, tmp_path):
    """Synthetic fixtures (never the downloaded data): a brand becomes its ingredient through the medicines list,
    ONC rows come first, DDInter rows follow by severity, each with source and licence; lookup adds AIFA's ATC
    description and the pack's strength."""
    from engine.domains.everyday.health.tools import HealthMedicinesTool
    from tests.unit.formats.health.test_drug_data import write_fixtures

    paths = write_fixtures(tmp_path / "data")
    settings = health_services.settings.health
    settings.medicines_file, settings.interactions_file = str(paths["medicines"]), str(paths["onc"])
    settings.aifa_dir, settings.ddinter_dir = str(paths["aifa"]), str(paths["ddinter"])
    tool = HealthMedicinesTool()
    context = _context(health_services)
    out = _run(tool, {"action": "interactions", "ingredients": ["Zocorix", "claritromicina", "warfarin"]}, context)
    assert out.ok and out.output.startswith("CarlEgid is not a medical device")
    data = json.loads(out.output.split("\n", 1)[1])
    assert data["brands_resolved"] == {"Zocorix": ["SIMVASTATINA"]}
    first = data["interactions"][0]
    assert first["dataset_pair"] == ["Simvastatin", "Clarithromycin"] and "ONC" in first["source"]
    assert "public domain" in first["licence"]
    ddinter_rows = [row for row in data["interactions"] if "DDInter" in row["source"]]
    assert [row["severity"] for row in ddinter_rows] == ["Major", "Major", "Minor"]
    assert all("CC BY-NC-SA 4.0" in row["licence"] for row in ddinter_rows)
    assert data["datasets"][1]["atc_groups_missing"] == "CDGHJLMNPRSV"
    assert "does NOT mean" in data["limits"] and "never stop or change" in data["limits"]
    found = json.loads(_run(tool, {"action": "lookup", "query": "zocorix"}, context).output.split("\n", 2)[2])
    assert found[0]["atc_description"] == "SIMVASTATINA" and found[0]["ingredients"][0]["quantity"] == "20"
    assert "Fonte: AIFA" in found[0]["source"]


def test_calendar_red_flags_visit(health_services):
    from engine.domains.everyday.health.tools import HealthCalendarTool, HealthRedFlagsTool, HealthVisitTool

    context = _context(health_services)
    out = _run(HealthCalendarTool(), {"age_years": 52, "sex": "F"}, context)
    assert "mammography" in out.output and "PNPV 2023-2025" in out.output
    assert "does not guess" in _run(HealthCalendarTool(), {"age_years": 52, "country": "US"}, context).output
    out = _run(HealthRedFlagsTool(), {"readings": {"spo2": 90, "bogus": 1}}, context)
    assert out.output.startswith("CALL 112 NOW") and "oxygen saturation 90" in out.output
    out = _run(HealthRedFlagsTool(), {"text": "un po' di tosse"}, context)
    assert "No red flag recognised" in out.output and "do not reassure" in out.output
    out = _run(HealthVisitTool(), {"reason": "controllo", "questions": ["Devo ripetere gli esami?"]}, context)
    assert out.ok and out.files[0].suffix == ".md" and "Devo ripetere gli esami?" in out.files[0].read_text()


def test_audit_never_holds_health_values():
    from engine.tools.framework.base import ToolResult
    from engine.domains.everyday.health.tools import HealthRedFlagsTool

    tool = HealthRedFlagsTool()
    redacted = tool.redact_arguments({"text": "dolore al petto", "readings": {"systolic": 190}}, None)
    assert "dolore" not in json.dumps(redacted) and "190" not in json.dumps(redacted)
    assert tool.audit_summary(ToolResult("CALL 112")) == "result withheld: health data"
