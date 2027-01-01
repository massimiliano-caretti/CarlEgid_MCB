"""
The "chemistry" domain agent (engine/domains/science/chemistry/agent.py), everything mocked (no model, no network, no
program that is not installed):

  - declaration valid and built in; offering on Italian / English triggers (case-sensitive "pH" / "SMILES"), file
    formats (attached and written), "@chemistry"; near misses never offer it; turned off by
    agent.domain_agents_disabled; owner only;
  - ChatRunner multi-turn: an unrelated turn byte-identical to agent.domain_agents off, a chemistry turn offers it
    with the same enum and turn note in every request, the next unrelated turn identical again; network users never;
  - a delegated run: its tools (agent tools in, delegation out), the playbook with the golden rule and the safety
    refusal, a pH computed by chem_compute reaching the model;
  - dependencies: install hints for every OS, the per-OS quantum chemistry choice (PySCF / Psi4), RDKit / OSRA /
    Open Babel / OPSIN missing -> "not installed: ask the user", the RDKit helper protocol in a Python without RDKit;
  - PubChem: declared before any contact (status line), the client mocked, GHS parsing;
  - main-loop chem_molar_mass keyword-only and owner-only; the IR analysis CarlEgid had stays in the main loop and is
    the agent's IR module; charts and structure files written as new files only, the source untouched.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from tests.unit.agents.chat.test_agents_turns import first_request, setup, stable, stable_without_summary
from tests.unit.domains.framework.test_framework_on_demand import _enum, _requests, _turn, _whole, fake_services
from tests.unit.agents.chat.test_workflow_examples import MODEL, call


def _agent():
    from engine.domains.framework import registry

    return registry.get("chemistry")


def _only_chemistry(services):
    """The other built-in domain agents stay out of the ChatRunner tests (their similarity is noise here)."""
    from engine.domains.framework import registry

    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"chemistry"})


def _with_delegation(services):
    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("search_code", "read_file", "write_file", "delegate_task")]
    return select


def _context(services, restricted=False, interactive=False):
    from engine.tools.framework.base import ToolContext

    events = []

    async def emit(event):
        events.append(event)

    conversation = services.conversations.create_conversation(model=MODEL)
    context = ToolContext(conversation_id=conversation["id"], model_name=MODEL, services=services, emit=emit,
                          restricted=restricted, interactive=interactive)
    return context, events


def _candidates(settings=None):
    from engine.domains.framework import registry

    settings = settings or SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=[]))
    return [c for c in registry.candidates(settings, restricted=False) if c.name == "chemistry"]


def _no_similarity():
    vectors = {}

    async def embed(model, texts):                       # orthogonal vectors: no similarity offer
        return [vectors.setdefault(t, [1.0 if i == len(vectors) % 8 else 0.0 for i in range(8)]) for t in texts]

    return SimpleNamespace(settings=SimpleNamespace(memory=SimpleNamespace(embedding_model="emb")),
                           ollama=SimpleNamespace(embed=embed))


# --------------------------------------------------------------------------- #
# Declaration and offering
# --------------------------------------------------------------------------- #

def test_declaration_valid_and_built_in():
    from engine.domains.framework import registry

    agent = _agent()
    assert "engine.domains.science.chemistry.agent" in registry.BUILTIN_MODULES
    assert list(registry.BUILTIN_MODULES) == sorted(registry.BUILTIN_MODULES)
    assert agent is not None and registry.validate(agent) == [] and agent.owner_only
    names = {factory.name for factory in agent.agent_tools}
    assert {"chem_compute", "chem_analyze", "chem_plot", "chem_molecule", "chem_structure_file",
            "chem_pubchem"} == names
    assert "chem_plot" not in agent.auto_tools and "chem_structure_file" not in agent.auto_tools
    tools = {factory.name: factory() for factory in agent.agent_tools + agent.main_tools}
    assert all(tools[name].read_only for name in agent.auto_tools)
    assert not tools["chem_plot"].read_only and not tools["chem_structure_file"].read_only
    assert {s.key for s in agent.online} == {"pubchem", "nist_webbook"}


@pytest.mark.parametrize("message", [
    "calcola il pH di una soluzione 0,1 M di acido acetico", "fai la curva di titolazione con NaOH",
    "retta di taratura e limite di rilevabilità del metodo", "bilancia la reazione Fe + O2 -> Fe2O3",
    "integra i picchi di questo cromatogramma HPLC", "qual è lo stato di ossidazione del manganese nel permanganato",
    "what is the pH of 0.01 M NaOH?", "balance the equation for propane combustion",
    "compute the measurement uncertainty budget of my titration", "convert this SMILES to InChI",
    "assign the bands of my FTIR spectrum", "Grubbs test on these replicates", "draw it with RDKit",
    "safety data sheet hazards of acetone", "Henderson-Hasselbalch for a phosphate buffer",
])
def test_triggers_offer_the_agent(message):
    from engine.domains.framework.on_demand import decide

    decision = asyncio.run(decide(fake_services(), _candidates(), message, files=[]))
    assert decision.names == ["chemistry"] and decision.offered[0].reason == "trigger", message


@pytest.mark.parametrize("message", [
    "she smiles a lot in this photo", "the ph of the project is unclear", "balance my budget for next month",
    "the reaction of the market to the news", "calibrate the colours of my monitor", "a periodic task every hour",
    "refactor this function into smaller molecules of code", "il tampone del laboratorio analisi è positivo?",
    "fammi un riassunto del capitolo", "the solution to this bug is a buffer overflow check",
])
def test_near_misses_do_not_offer_it(message):
    from engine.domains.framework.on_demand import decide

    assert asyncio.run(decide(_no_similarity(), _candidates(), message, files=[])).names == [], message


def test_file_formats_mention_switch_and_owner_only():
    from engine.domains.framework import registry
    from engine.domains.framework.on_demand import decide

    for message, files in (("summarise it", ["aspirin.sdf"]), ("open caffeine.mol2 please", []),
                           ("look at sample.jdx", []), ("match spectra.mgf with my library", []),
                           ("read run_01.mzML", []), ("the structure is in quartz.cif", []),
                           ("look at it", ["acqus"]), ("convert drawing.cdxml", [])):
        decision = asyncio.run(decide(fake_services(), _candidates(), message, files=files))
        assert decision.names == ["chemistry"] and decision.offered[0].reason == "file", message
    decision = asyncio.run(decide(fake_services(), _candidates(), "@chemistry help me", files=[]))
    assert decision.offered[0].reason == "mention"
    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=["chemistry"]))
    assert _candidates(settings) == []
    settings.agent.domain_agents_disabled = []
    assert "chemistry" not in [c.name for c in registry.candidates(settings, restricted=True)]


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def test_unrelated_turns_byte_identical_chemistry_turns_offered(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_chemistry(services)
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
    assert "chemistry" not in _enum(plain)

    for message in ("calcola il pH di una soluzione 0,1 M di acido acetico", "balance the equation Fe + O2",
                    "@chemistry check my titration"):
        start = len(seen)
        _turn(runner, fake, chat, message,
              scripts=[call("read_file", path="calc.py"), {"message": {"content": "Ok."}, "done": True}])
        requests = _requests(seen, start)
        assert len(requests) >= 2
        assert all("chemistry" in _enum(r) for r in requests) and len({r["schemas"] for r in requests}) == 1
        everything = json.dumps(requests[0]["messages"], ensure_ascii=False)
        assert "- chemistry: domain agent (Chemistry): chemistry expert" in everything
        later = json.dumps(requests[-1]["messages"], ensure_ascii=False)
        assert "- chemistry: domain agent (Chemistry)" in later

    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    after = first_request(seen, start)
    assert after["schemas"] == off["schemas"]
    assert stable_without_summary(after["messages"][0]["content"], *ids) == stable(off["messages"][0]["content"], *ids)


def test_network_user_never_gets_it(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_chemistry(services)
    services.tool_selector.select = _with_delegation(services)
    conversation = services.conversations.create_conversation(model=MODEL, user_id="lan-user")
    _turn(runner, fake, conversation, "calcola il pH di questa soluzione", user_id="lan-user", restricted=True,
          computer_access=False)
    request = first_request(seen, 0)
    assert "- chemistry: domain agent" not in json.dumps(request["messages"]) and '"chemistry"' not in request["schemas"]
    context, _events = _context(services, restricted=True)
    report, _ = asyncio.run(run_specialist("chemistry", "x", context))
    assert report.startswith("Unknown agent")


# --------------------------------------------------------------------------- #
# A delegated run
# --------------------------------------------------------------------------- #

def test_delegated_run_tools_playbook_and_computed_result(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.permissions.set_policy("chem_compute", "auto")
    context, _events = _context(services)
    start = len(seen)
    fake.scripts = [call("chem_compute", operation="ph", args={"systems": [{"system": "acetic", "conc": 0.1}]}),
                    {"message": {"content": "pH 2.88."}, "done": True}]
    report, _ = asyncio.run(run_specialist("chemistry", "pH of 0.1 M acetic acid", context))
    assert report == "pH 2.88."
    # The request after the tool call (on the 8k test model a compaction side question may come in between)
    first, second = seen[start], next(c for c in seen[start + 1:] if any(m["role"] == "tool" for m in c["messages"]))
    tools = set(first["tools"])
    assert {"chem_compute", "chem_analyze", "chem_plot", "chem_molecule", "chem_pubchem", "run_python",
            "read_file"} <= tools
    assert not tools & {"delegate_parallel", "find_tools", "arena", "team_task"}
    # nested delegation (I190): a delegate_task listing only its declared helper, when that helper is usable
    assert all(s["function"]["parameters"]["properties"]["agent"]["enum"] == ["julia"]
               for s in json.loads(first["schemas"]) if s["function"]["name"] == "delegate_task")
    system = first["messages"][0]["content"]
    assert 'You are CarlEgid\'s "Chemistry" agent' in system and "## Method (Chemistry)" in system
    assert "FIRMLY REFUSE" in system and "never from memory" in system and "PubChem (NCBI)" in system
    assert "## Tools on this computer" in system and "ChemDraw .cdx / .cdxml" in system
    result = json.dumps(second["messages"], ensure_ascii=False)
    assert '\\"pH\\": 2.88' in result and "check" in result


def test_compute_tool_reports_bad_arguments_and_unknown_operations(services):
    from engine.domains.science.chemistry.tools import ChemComputeTool

    context, _events = _context(services)
    bad = asyncio.run(ChemComputeTool().run({"operation": "balance", "args": {"equations": "x"}}, context))
    assert not bad.ok and "accepted: equation" in bad.output
    unknown = asyncio.run(ChemComputeTool().run({"operation": "teleport"}, context))
    assert not unknown.ok and "unknown operation" in unknown.output
    impossible = asyncio.run(ChemComputeTool().run({"operation": "balance", "args": {"equation": "NaCl -> KCl"}},
                                                   context))
    assert not impossible.ok and "cannot be balanced" in impossible.output


# --------------------------------------------------------------------------- #
# Dependencies
# --------------------------------------------------------------------------- #

def test_every_dependency_has_an_install_hint_per_os():
    from engine.domains.framework import dependencies

    agent = _agent()
    for dep in agent.dependencies:
        assert dep.licence
        for os_name in dep.oses or ("linux", "windows", "macos"):
            text = dependencies.missing_message(dep, os_name)
            assert "is not installed: ask the user" in text and "Do not install it yourself" in text
            assert dependencies.install_command(dep, os_name) or dep.url
    by_key = {dep.key: dep for dep in agent.dependencies}
    assert dependencies.applies(by_key["pyscf"], "linux") and not dependencies.applies(by_key["pyscf"], "windows")
    assert dependencies.applies(by_key["psi4"], "windows") and not dependencies.applies(by_key["psi4"], "macos")
    assert "brew install open-babel" in dependencies.missing_message(by_key["openbabel"], "macos")
    assert "sudo apt install osra" in dependencies.missing_message(by_key["osra"], "linux")


def _nothing_installed(monkeypatch):
    from engine.domains.framework import dependencies

    dependencies.clear_cache()
    monkeypatch.setattr(dependencies, "_program", lambda target: "")
    monkeypatch.setattr(dependencies, "_agent_env_program", lambda python, target: "")
    monkeypatch.setattr(dependencies, "_agent_modules", lambda python, names: frozenset())


def test_structure_tools_say_what_is_missing(services, tmp_path, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.science.chemistry import molecules
    from engine.domains.science.chemistry.tools import ChemMoleculeTool, ChemStructureFileTool

    _nothing_installed(monkeypatch)
    ran = []

    async def never(*args, **kwargs):
        ran.append(args)
        raise AssertionError("no program may run when it is missing")

    monkeypatch.setattr(molecules, "rdkit", never)
    monkeypatch.setattr(molecules, "osra", never)
    monkeypatch.setattr(molecules, "obabel", never)
    monkeypatch.setattr(molecules, "opsin", never)
    services.settings.chemistry.opsin_jar = str(tmp_path / "missing.jar")
    image = tmp_path / "drawn.png"
    image.write_bytes(b"\x89PNG")
    source = tmp_path / "drawing.cdxml"
    source.write_text("<CDXML/>", encoding="utf-8")
    context, _events = _context(services)
    try:
        rdkit = asyncio.run(ChemMoleculeTool().run({"operation": "properties", "smiles": "CCO"}, context))
        osra = asyncio.run(ChemMoleculeTool().run({"operation": "image_to_smiles", "image": str(image)}, context))
        opsin = asyncio.run(ChemMoleculeTool().run({"operation": "name_to_structure", "names": ["ethanol"]}, context))
        babel = asyncio.run(ChemStructureFileTool().run({"operation": "convert", "file": str(source), "to": "mol"},
                                                        context))
    finally:
        dependencies.clear_cache()
    assert not rdkit.ok and "RDKit is not installed: ask the user" in rdkit.output and "pip install rdkit" in rdkit.output
    assert not osra.ok and "OSRA is not installed" in osra.output
    assert not opsin.ok and "is not installed" in opsin.output
    assert not babel.ok and "Open Babel is not installed" in babel.output
    assert not ran


def test_rdkit_helper_protocol_without_rdkit(tmp_path):
    helper = Path(__file__).resolve().parents[5] / "engine" / "sandbox" / "helpers" / "chemistry_engine.py"
    probe = subprocess.run([sys.executable, "-c", "import importlib.util as u; print(bool(u.find_spec('rdkit')))"],
                           capture_output=True, text=True, check=True)
    if probe.stdout.strip() == "True":
        pytest.skip("RDKit is installed in the test interpreter")
    request = {"operation": "properties", "args": {"smiles": "CCO"}, "outputs": str(tmp_path)}
    run = subprocess.run([sys.executable, "-I", str(helper), json.dumps(request)], capture_output=True, text=True,
                         timeout=60, check=False)
    line = next(line for line in run.stdout.splitlines() if line.startswith("CARLEGID_CHEM_RESULT "))
    answer = json.loads(line.split(" ", 1)[1])
    assert answer["ok"] is False and answer["missing"] == "rdkit"


def test_rdkit_answer_is_reported_with_the_program(services, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.science.chemistry import molecules
    from engine.domains.science.chemistry.tools import ChemMoleculeTool

    monkeypatch.setattr(dependencies, "require", lambda agent, keys, settings=None: "")
    seen = []

    async def fake_rdkit(context, operation, args, files=None):
        seen.append((operation, args))
        return {"ok": True, "result": {"formula": "C2H6O", "tpsa": 20.23}, "files": [], "notes": ["RDKit 2025.03"]}

    monkeypatch.setattr(molecules, "rdkit", fake_rdkit)
    context, _events = _context(services)
    result = asyncio.run(ChemMoleculeTool().run({"operation": "properties", "smiles": "CCO"}, context))
    assert result.ok and "C2H6O" in result.output and "RDKit 2025.03" in result.output
    assert seen == [("properties", {"smiles": "CCO"})]
    missing = {"ok": False, "missing": "rdkit", "error": "x"}

    async def missing_rdkit(*args, **kwargs):
        return missing

    monkeypatch.setattr(molecules, "rdkit", missing_rdkit)
    failed = asyncio.run(ChemMoleculeTool().run({"operation": "stereo", "smiles": "CCO"}, context))
    assert not failed.ok and "RDKit is not installed" in failed.output


# --------------------------------------------------------------------------- #
# PubChem (public, declared)
# --------------------------------------------------------------------------- #

GHS_SAMPLE = {"Record": {"RecordNumber": 180, "Section": [{"TOCHeading": "Safety and Hazards", "Section": [{
    "TOCHeading": "GHS Classification", "Information": [
        {"Name": "Pictogram(s)", "Value": {"StringWithMarkup": [{"String": "  ", "Markup": [
            {"Type": "Icon", "Extra": "Flammable"}, {"Type": "Icon", "Extra": "Irritant"}]}]}},
        {"Name": "Signal", "Value": {"StringWithMarkup": [{"String": "Danger"}]}},
        {"Name": "GHS Hazard Statements", "Value": {"StringWithMarkup": [
            {"String": "H225: Highly Flammable liquid and vapor"},
            {"String": "H319: Causes serious eye irritation"}]}},
        {"Name": "Precautionary Statement Codes", "Value": {"StringWithMarkup": [{"String": "P210, P233"}]}}]}]}]}}


def test_pubchem_declared_and_parsed(services, monkeypatch):
    from engine.domains.science.chemistry import pubchem
    from engine.domains.science.chemistry.tools import ChemPubChemTool

    urls = []

    async def fake_get(url, client=None, session=None):
        urls.append(url)
        if "pug_view" in url:
            return GHS_SAMPLE
        return {"PropertyTable": {"Properties": [{"CID": 180, "MolecularFormula": "C3H6O"}]}}

    monkeypatch.setattr(pubchem, "_get_json", fake_get)
    context, events = _context(services)
    result = asyncio.run(ChemPubChemTool().run({"operation": "safety", "identifier": "acetone"}, context))
    assert result.ok and "H225" in result.output and "Flammable" in result.output and "Danger" in result.output
    assert urls[0].endswith("/compound/name/acetone/property/" + pubchem.PROPERTIES + "/JSON")
    assert "compound/180/JSON?heading=GHS" in urls[1]
    statuses = [json.dumps(e.data, ensure_ascii=False) for e in events if e.type == "status"]
    assert any("PubChem (NCBI)" in s for s in statuses)                 # the online use is declared

    async def empty(url, client=None, session=None):
        return {"Record": {"Section": []}}

    monkeypatch.setattr(pubchem, "_get_json", empty)
    with pytest.raises(pubchem.PubChemError, match="no GHS"):
        asyncio.run(pubchem.ghs(1))


def test_pubchem_waits_for_its_rate_limit_and_asks_the_same_url_once(monkeypatch):
    """PubChem allows 5 requests/s per address: the shared limiter of the scientific databases is used, and an
    answer already received is not asked for again (a loop over the same compounds hammered NCBI before)."""
    from engine.domains.science.chemistry import pubchem
    from engine.integrations.science_databases import client as science_client

    pubchem.clear_cache()
    assert science_client.DEFAULT_RATES["pubchem"] == 5.0
    assert science_client.rate_for("pubchem") == 5.0
    assert science_client.rate_for("pubchem", SimpleNamespace(rate_limits={"pubchem": 1.0})) == 1.0

    waited: list[tuple[str, float]] = []

    async def fake_wait(service, per_second):
        waited.append((service, per_second))

    calls = []

    class FakeResponse:
        status_code = 200
        content = b"{}"

        @staticmethod
        def json():
            return {"PropertyTable": {"Properties": [{"CID": 702, "MolecularFormula": "C2H6O"}]}}

    class FakeClient:
        @staticmethod
        async def get(url):
            calls.append(url)
            return FakeResponse()

    monkeypatch.setattr(science_client.LIMITER, "wait", fake_wait)
    first = asyncio.run(pubchem.properties("ethanol", "name", client=FakeClient()))
    second = asyncio.run(pubchem.properties("ethanol", "name", client=FakeClient()))
    assert first == second and first["compounds"][0]["CID"] == 702
    assert len(calls) == 1, "the second lookup must come from the cache"
    assert waited == [("pubchem", 5.0)]
    pubchem.clear_cache()


def test_pubchem_goes_through_the_science_database_session(services, monkeypatch):
    """Inside a tool call the requests use client.Session: its rate limit, outbound policy and size gate."""
    from engine.domains.science.chemistry import pubchem
    from engine.domains.science.chemistry.tools import ChemPubChemTool

    pubchem.clear_cache()
    asked = []

    class FakeSession:
        @staticmethod
        async def get(service, url, **options):
            asked.append((service, url, options))
            from engine.integrations.science_databases.client import Fetched

            return Fetched(url, 200, "application/json",
                           b'{"PropertyTable": {"Properties": [{"CID": 702, "MolecularFormula": "C2H6O"}]}}')

    monkeypatch.setattr(ChemPubChemTool, "_session", staticmethod(lambda context: FakeSession()))
    context, _ = _context(services)
    result = asyncio.run(ChemPubChemTool().run({"operation": "properties", "identifier": "ethanol"}, context))
    assert result.ok and "C2H6O" in result.output
    assert asked and asked[0][0] == "pubchem" and asked[0][2]["accept_status"] == (404,)
    pubchem.clear_cache()


# --------------------------------------------------------------------------- #
# Main loop, the existing IR feature, files written
# --------------------------------------------------------------------------- #

def test_molar_mass_main_tool_keyword_only_and_owner_only(services):
    from engine.domains.framework import registry
    from engine.tools.framework.access_guard import check_restricted_call

    registry.install(services)
    tool = services.tools.get("chem_molar_mass")
    assert tool is not None and tool.keyword_only and tool.owner_only
    assert services.tools.get("chem_compute") is None                       # agent-only tools stay out
    selector = services.tool_selector
    assert "chem_molar_mass" in selector._optional_keyword_tools("qual è la massa molare del solfato di rame?")
    assert "chem_molar_mass" in selector._optional_keyword_tools("molecular weight of caffeine")
    for text in ("what is the weather?", "the mass of the moon", "molare il dente"):
        assert "chem_molar_mass" not in selector._optional_keyword_tools(text), text
    assert services.permissions.policy_for("chem_molar_mass") == "auto"
    context, _events = _context(services)
    result = asyncio.run(tool.run({"formulas": ["CuSO4·5H2O", "Xx"]}, context))
    assert result.ok and "249.677" in result.output and "unknown element" in result.output
    restricted, _ = _context(services, restricted=True)
    refusal = asyncio.run(check_restricted_call(tool, {"formulas": ["H2O"]}, restricted))
    assert refusal and "reserved to the owner" in refusal


def test_existing_ir_feature_stays_in_the_main_loop_and_is_the_agents_ir_module(services, tmp_path):
    from engine.domains.framework import playbooks as domain_playbooks
    from engine.domains.science.chemistry.tools import ChemAnalyzeTool, ChemPlotTool

    assert domain_playbooks.detect_domains("assign the bands of this FTIR spectrum", []) == [domain_playbooks.FTIR]
    x = np.linspace(4000, 600, 1701)
    y = 0.05 + 0.9 * np.exp(-((x - 1715) / 10) ** 2)
    path = tmp_path / "sample.csv"
    original = "\n".join(f"{a},{b}" for a, b in zip(x, y))
    path.write_text(original, encoding="utf-8")
    context, _events = _context(services)
    analysed = asyncio.run(ChemAnalyzeTool().run({"operation": "ir_spectrum", "path": str(path)}, context))
    assert analysed.ok and "C=O" in analysed.output and "TENTATIVE" in analysed.output
    first = asyncio.run(ChemPlotTool().run({"operation": "spectrum", "args": {"path": str(path)}}, context))
    second = asyncio.run(ChemPlotTool().run({"operation": "spectrum", "args": {"path": str(path)}}, context))
    assert first.ok and second.ok
    pictures = sorted(p.name for p in (context.workspace / "outputs").glob("*.png"))
    assert len(pictures) == 2 and path.read_text(encoding="utf-8") == original
    assert ChemPlotTool().target_paths({"operation": "spectrum", "args": {"path": str(path)}}, context) == [path]
    assert ChemAnalyzeTool().target_paths({"operation": "chromatogram", "args": {"path": str(path)}},
                                          context) == [path]


def test_charts_of_titrations_and_calibration(services):
    from engine.domains.science.chemistry.tools import ChemPlotTool

    context, _events = _context(services)
    titration = asyncio.run(ChemPlotTool().run({"operation": "titration_acid_base", "args": {
        "analyte": [{"system": "acetic", "conc": 0.1}], "v0": 25, "titrant": {"strong_base": 0.1}, "v_max": 50,
        "step": 0.5}}, context))
    speciation = asyncio.run(ChemPlotTool().run({"operation": "speciation", "args": {"spec": "phosphoric"}}, context))
    calibration = asyncio.run(ChemPlotTool().run({"operation": "calibration", "args": {
        "x": [0, 2, 4, 6], "y": [0.1, 2.0, 4.1, 5.9], "filename": "taratura"}}, context))
    assert titration.ok and speciation.ok and calibration.ok
    assert '"volume": 25.0' in titration.output
    assert (context.workspace / "outputs" / "taratura.png").is_file() and len(calibration.files) == 1
