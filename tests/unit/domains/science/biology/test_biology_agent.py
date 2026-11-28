"""
The Biology domain agent (engine/domains/science/biology/agent.py + engine/domains/science/biology/tools/), all mocked: no model,
no CarlEgid instance, no network.

  - declaration valid and built in (registry sorted); offered on its Italian / English triggers, its file formats
    (attached or written) and "@biology", never on near-misses (genetic algorithms, computer viruses, a phone
    battery, Elisa the person, the Enzyme testing library, solar cells, Fiji the islands);
  - ChatRunner, multi-turn: an unrelated turn byte-identical to agent.domain_agents off, a biology turn offers it with
    the same enum and turn note in every request, the next unrelated turn is back to identical;
  - a delegated run: its tools (no delegation, read_slide moved in), the playbook, a result computed by its tool;
  - dependencies: install hints per OS; tools answering "not installed: ask the user"; the helper's missing library;
  - online: GBIF only declared (no dialog), cited; nothing contacted for the offline NCBI source;
  - access: owner only; read_slide still a keyword-only main-loop tool; auto tools read-only;
  - tools write NEW files only in the chat's outputs folder.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from tests.unit.agents.chat.test_agents_turns import first_request, setup, stable, stable_without_summary
from tests.unit.domains.framework.test_framework_on_demand import _enum, _requests, _turn, _whole
from tests.unit.agents.chat.test_workflow_examples import MODEL, call


@pytest.fixture(autouse=True)
def fresh_dependency_cache():
    from engine.domains.framework import dependencies
    dependencies.clear_cache()
    yield
    dependencies.clear_cache()


def _agent():
    from engine.domains.framework import registry

    return registry.get("biology")


def _context(services, conversation_id="bio-1", interactive=True, restricted=False, user_id=None, project=None):
    from engine.tools.framework.base import ToolContext

    events = []

    async def emit(event):
        events.append(event)

    context = ToolContext(conversation_id=conversation_id, model_name=MODEL, services=services, emit=emit,
                          interactive=interactive, restricted=restricted, user_id=user_id, project_root=project,
                          computer_access=not restricted)
    return context, events


def _run(tool_name, arguments, context):
    classes = {factory().name: factory for factory in _agent().agent_tools}
    return asyncio.run(classes[tool_name]().run(arguments, context))


# --------------------------------------------------------------------------- #
# Declaration and offering
# --------------------------------------------------------------------------- #

def test_declaration_valid_and_built_in():
    from engine.domains.framework import registry

    agent = _agent()
    assert "engine.domains.science.biology.agent" in registry.BUILTIN_MODULES
    assert list(registry.BUILTIN_MODULES) == sorted(registry.BUILTIN_MODULES)
    assert agent is not None and registry.validate(agent) == [] and agent.owner_only
    tools = {factory().name: factory() for factory in agent.agent_tools}
    assert len(tools) == 16 and all(tools[name].read_only for name in agent.auto_tools)
    assert "bio_sbml" not in agent.auto_tools                                   # it writes model files
    assert "read_slide" in agent.tools and not set(agent.tools) & {"delegate_task", "delegate_parallel"}
    prompt = registry.role_prompt(agent, None)
    assert "GBIF" in prompt and "THE MODEL NEVER COMPUTES" in prompt and "Bioinformatics agent" in prompt


def _decide(text, files=None, services=None):
    from engine.domains.framework import on_demand
    from engine.domains.framework import registry

    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=[]))
    candidates = [c for c in registry.candidates(settings, restricted=False) if c.name == "biology"]
    services = services or SimpleNamespace(settings=SimpleNamespace(memory=SimpleNamespace(embedding_model="")),
                                           ollama=None)
    return asyncio.run(on_demand.decide(services, candidates, text, files, registry.reference_texts()))


@pytest.mark.parametrize("text", [
    "calcola Km e Vmax con la cinetica enzimatica", "interpreta questo antibiogramma", "le UFC/mL delle piastre",
    "spiegami il quadrato di Punnett", "la popolazione è in equilibrio di Hardy-Weinberg?", "modello SEIR per il morbillo",
    "calcola l'indice di Shannon della biodiversità", "conta le colonie batteriche", "un test ELISA con curva",
    "la fotosintesi nelle piante C4", "conta le colonie batteriche", "citometria a flusso dei linfociti",
    "fit Michaelis-Menten to my data", "explain the Krebs cycle", "an antimicrobial susceptibility test with EUCAST",
    "simulate a SIR model", "population genetics with genetic drift", "plot the bacterial growth curve", "Western blot quantification",
    "cell segmentation with Cellpose", "identify this bird song with BirdNET", "a flow cytometry panel",
    "soil analysis for my vineyard", "marine biology of posidonia", "biosafety level for E. coli K-12"])
def test_triggers_offer_it(text):
    decision = _decide(text)
    assert decision.names == ["biology"] and decision.offered[0].reason == "trigger"


def test_files_and_mention_offer_it():
    assert _decide("what is this?", files=["sample_01.fcs"]).offered[0].reason == "file"
    assert _decide("open embryo.czi").offered[0].detail == "embryo.czi"
    assert _decide("read cells.ome.tif").offered[0].reason == "file"
    assert _decide("look at tumour.svs").offered[0].reason == "file"
    assert _decide("simulate glycolysis.sbml").offered[0].reason == "file"
    assert _decide("cast01.cnv please").offered[0].reason == "file"
    assert _decide("@biology what is a ribosome?").offered[0].reason == "mention"
    assert _decide("summarise data.csv").names == []


@pytest.mark.parametrize("text", [
    "write a genetic algorithm in python", "usa la programmazione genetica", "il mio computer ha un virus",
    "la batteria del telefono è scarica", "Elisa viene a cena stasera", "giochiamo a tris",
    "write enzyme tests for my React component", "le cellule fotovoltaiche del tetto", "a holiday in Fiji",
    "selezione del personale", "what is the weather tomorrow?", "the cell of the spreadsheet"])
def test_near_misses_do_not_offer_it(text):
    assert _decide(text).names == []


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def _only_biology(services):
    from engine.domains.framework import registry

    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"biology"})


def _with_delegation(services):
    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("search_code", "read_file", "write_file", "delegate_task")]
    return select


def test_unrelated_turns_byte_identical_relevant_turns_offered(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_biology(services)
    services.tool_selector.select = _with_delegation(services)
    unrelated = "please fix the failing test in calc.py"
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
    assert "biology" not in _enum(plain)

    for message, reason in (("interpreta questo antibiogramma con i breakpoint EUCAST", "trigger"),
                            ("gate the lymphocytes in tube_3.fcs", "file"),
                            ("@biology what does a ribosome do?", "mention")):
        start = len(seen)
        _turn(runner, fake, chat, message,
              scripts=[call("read_file", path="calc.py"), {"message": {"content": "Ok."}, "done": True}])
        requests = _requests(seen, start)
        assert len(requests) >= 2
        assert all(_enum(r)[-1] == "biology" for r in requests) and len({r["schemas"] for r in requests}) == 1
        assert len({r["messages"][0]["content"] for r in requests}) == 1
        assert len({json.dumps(r["messages"][1:2], ensure_ascii=False) for r in requests}) == 1
        assert "- biology: domain agent (Biology): biologist" in json.dumps(requests[0]["messages"], ensure_ascii=False)
        run = runner.task_store.runs(chat["id"])[-1]
        decision = next(e for e in runner.task_store.events(run["id"]) if e.get("type") == "on_demand_agents")
        assert decision["offered"][0]["reason"] == reason

    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    after = first_request(seen, start)
    assert after["schemas"] == off["schemas"]
    assert stable_without_summary(after["messages"][0]["content"], *ids) == stable(off["messages"][0]["content"], *ids)


def test_network_user_never_gets_it(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_biology(services)
    services.tool_selector.select = _with_delegation(services)
    conversation = services.conversations.create_conversation(model=MODEL, user_id="lan-user")
    _turn(runner, fake, conversation, "interpreta questo antibiogramma", user_id="lan-user", restricted=True,
          computer_access=False)
    request = first_request(seen, 0)
    assert '"biology"' not in request["schemas"] and "domain agent (Biology)" not in json.dumps(request["messages"])
    context, _ = _context(services, restricted=True, user_id="lan-user")
    report, _ = asyncio.run(run_specialist("biology", "x", context))
    assert report.startswith("Unknown agent")


def test_read_slide_stays_a_keyword_only_main_tool(services):
    import re

    from engine.agents.tool_choice.tool_selector import KEYWORD_ONLY_TOOLS, KEYWORD_TOOLS

    def offered(text):
        return {name for pattern, names in KEYWORD_TOOLS if re.search(pattern, text) for name in names}

    assert services.tools.get("read_slide") is not None and "read_slide" in KEYWORD_ONLY_TOOLS
    assert "read_slide" in offered("open this whole-slide image tumour.svs")
    assert "read_slide" not in offered("what is the weather tomorrow?")
    assert services.tools.get("bio_buffer") is None                             # agent-only tools stay out


# --------------------------------------------------------------------------- #
# A delegated run
# --------------------------------------------------------------------------- #

def test_delegated_run_tools_playbook_and_computed_result(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    context, _ = _context(services, project=project)
    start = len(seen)
    fake.scripts = [call("bio_buffer", buffer="HEPES", ph=7.55, concentration_mm=20, volume_ml=1000),
                    {"message": {"content": "Weigh 4.766 g of HEPES."}, "done": True}]
    report, _ = asyncio.run(run_specialist("biology", "how do I make 1 L of 20 mM HEPES pH 7.55?", context))
    assert report == "Weigh 4.766 g of HEPES."
    # The request after the tool call (on the 8k test model a compaction side question may come in between)
    first, second = seen[start], next(c for c in seen[start + 1:] if any(m["role"] == "tool" for m in c["messages"]))
    tools = set(first["tools"])
    assert {"bio_buffer", "bio_enzyme_kinetics", "bio_antibiogram", "bio_microscopy", "read_slide"} <= tools
    assert not tools & {"delegate_parallel", "find_tools", "arena", "team_task"}
    # nested delegation (I190): a delegate_task listing only its declared helper, when that helper is usable
    assert all(s["function"]["parameters"]["properties"]["agent"]["enum"] == ["bioinformatics"]
               for s in json.loads(first["schemas"]) if s["function"]["name"] == "delegate_task")
    system = first["messages"][0]["content"]
    assert 'You are CarlEgid\'s "Biology" agent' in system and "REFUSE firmly" in system
    assert "## Tools on this computer" in system
    result = json.dumps(second["messages"], ensure_ascii=False)
    assert "4766 mg" in result and "Henderson-Hasselbalch" in result


# --------------------------------------------------------------------------- #
# Dependencies
# --------------------------------------------------------------------------- #

def test_install_hints_per_os():
    from engine.domains.framework import dependencies

    for dep in _agent().dependencies:
        for os_name in ("linux", "windows", "macos"):
            text = dependencies.missing_message(dep, os_name)
            assert "is not installed: ask the user" in text and dep.licence in text
            assert ("`" in text) or ("Download:" in text)
    openslide = next(d for d in _agent().dependencies if d.key == "openslide")
    assert "brew install openslide" in dependencies.missing_message(openslide, "macos")
    assert "apt install openslide-tools" in dependencies.missing_message(openslide, "linux")


def test_tools_answer_not_installed(services, tmp_path, monkeypatch):
    from engine.domains.framework import dependencies

    monkeypatch.setattr(dependencies, "_agent_modules", lambda python, names: frozenset())
    context, _ = _context(services)
    recording = tmp_path / "cell.abf"
    recording.write_bytes(b"ABF2")
    result = _run("bio_ephys", {"path": str(recording)}, context)
    assert not result.ok and "pyabf is not installed: ask the user" in result.output
    song = tmp_path / "dawn.wav"
    song.write_bytes(b"RIFF")
    result = _run("bio_identify_species", {"path": str(song), "kind": "birdsong"}, context)
    assert not result.ok and "BirdNET (birdnetlib) is not installed" in result.output
    result = _run("bio_taxonomy", {"source": "ncbi", "query": "Homo sapiens"}, context)
    assert not result.ok and "NCBI Taxonomy dump is not installed" in result.output


def test_helper_answers_are_reported_with_the_method(services, tmp_path, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.science.biology import tools

    monkeypatch.setattr(dependencies, "_agent_modules", lambda python, names: frozenset(names))
    calls = []

    async def fake_helper(context, operation, path, args):
        calls.append((operation, Path(path).name, args))
        if operation == "image_info":
            return {"ok": False, "missing": "bioio", "error": "this microscopy format needs bioio"}
        overlay = context.workspace / "outputs" / "cells_segmentation.png"
        overlay.parent.mkdir(parents=True, exist_ok=True)
        overlay.write_bytes(b"\x89PNG")
        return {"ok": True, "result": {"count": 42}, "files": [str(overlay)], "method": "scikit-image (Otsu)"}

    monkeypatch.setattr(tools.common, "run_helper", fake_helper)
    context, _ = _context(services)
    image = tmp_path / "cells.tif"
    image.write_bytes(b"II*\x00")
    result = _run("bio_microscopy", {"path": str(image), "action": "count_cells", "min_size_px": 30}, context)
    assert result.ok and "- count: 42" in result.output and "scikit-image (Otsu)" in result.output
    assert calls[0] == ("count_cells", "cells.tif", {"min_size_px": 30}) and result.files
    monkeypatch.setattr(dependencies, "_agent_modules", lambda python, names: frozenset(n for n in names
                                                                                       if n != "bioio"))
    result = _run("bio_microscopy", {"path": str(image), "action": "info"}, context)
    assert not result.ok and "bioio (+ readers) is not installed" in result.output


# --------------------------------------------------------------------------- #
# Online services
# --------------------------------------------------------------------------- #

def _transport(monkeypatch, answers, calls):
    from engine.integrations.science_databases import client

    def handler(request):
        calls.append(str(request.url))
        for key, value in answers.items():
            if key in str(request.url):
                return httpx.Response(200, json=value)
        return httpx.Response(404, json={})

    monkeypatch.setattr(client, "TRANSPORT", httpx.MockTransport(handler))
    client.LIMITER.reset()


def test_gbif_declared_and_cited(services, monkeypatch, public_dns):
    calls = []
    _transport(monkeypatch, {
        "species/match": {"usageKey": 2492462, "scientificName": "Erithacus rubecula (Linnaeus, 1758)",
                          "rank": "SPECIES", "status": "ACCEPTED", "matchType": "EXACT", "confidence": 99,
                          "kingdom": "Animalia", "family": "Muscicapidae", "species": "Erithacus rubecula"},
        "occurrence/search": {"count": 1234, "results": [{"key": 77, "scientificName": "Erithacus rubecula",
                                                          "decimalLatitude": 45.1, "decimalLongitude": 9.2,
                                                          "country": "IT", "eventDate": "2024-04-01",
                                                          "basisOfRecord": "HUMAN_OBSERVATION"}]}}, calls)
    context, events = _context(services)
    result = _run("bio_taxonomy", {"source": "gbif", "query": "Erithacus rubecula", "occurrences": 1,
                                   "country": "it"}, context)
    assert result.ok and "https://www.gbif.org/species/2492462" in result.output and "1234 records" in result.output
    assert "[1] https://www.gbif.org/species/2492462" in result.output and "country=IT" in calls[1]
    assert not [e for e in events if e.type == "permission_request"]
    assert any(e.type == "status" and "GBIF" in json.dumps(e.data) for e in events)


def test_offline_source_contacts_nothing(services, tmp_path, monkeypatch):
    calls = []
    _transport(monkeypatch, {}, calls)
    dump = tmp_path / "taxdump"
    dump.mkdir()
    (dump / "nodes.dmp").write_text("1\t|\t1\t|\tno rank\t|\n562\t|\t1\t|\tspecies\t|\n")
    (dump / "names.dmp").write_text("1\t|\troot\t|\t\t|\tscientific name\t|\n"
                                    "562\t|\tEscherichia coli\t|\t\t|\tscientific name\t|\n")
    services.settings.biology.taxonomy_dir = str(dump)
    context, _ = _context(services)
    result = _run("bio_taxonomy", {"source": "ncbi", "query": "Escherichia coli"}, context)
    assert result.ok and "taxid 562" in result.output and calls == []


# --------------------------------------------------------------------------- #
# Files
# --------------------------------------------------------------------------- #

def test_tools_write_new_files_only(services, tmp_path):
    context, _ = _context(services)
    outputs = context.workspace / "outputs"
    outputs.mkdir(parents=True, exist_ok=True)
    (outputs / "enzyme_kinetics.svg").write_text("user's own chart")
    arguments = {"substrate": [0.5, 1, 2, 4, 8, 16], "rate": [1.67, 2.86, 4.44, 6.15, 7.62, 8.65]}
    result = _run("bio_enzyme_kinetics", arguments, context)
    assert result.ok and "Km =" in result.output
    assert (outputs / "enzyme_kinetics.svg").read_text() == "user's own chart"
    assert {p.name for p in result.files} == {"enzyme_kinetics_2.svg", "enzyme_kinetics.csv"}
    result = _run("bio_sbml", {"action": "write", "model_id": "decay", "species": {"A": 1}, "parameters": {"k": 0.2},
                               "reactions": [{"reactants": {"A": 1}, "k": "k"}]}, context)
    assert result.ok and (outputs / "decay.sbml").is_file()
    simulated = _run("bio_sbml", {"action": "simulate", "path": str(outputs / "decay.sbml"), "t_end": 5}, context)
    assert simulated.ok and "A: 1 -> 0.367879" in simulated.output
    result = _run("bio_antibiogram", {"mode": "interpret", "organism": "E. coli",
                                      "results": [{"antibiotic": "ampicillin", "mic": 4}]}, context)
    assert not result.ok and "does not ship breakpoint tables" in result.output


def test_settings_defaults():
    from engine.core.settings import BiologySettings

    defaults = BiologySettings()
    assert defaults.taxonomy_dir == "" and defaults.breakpoints_file == "" and defaults.colony_range == [30, 300]
