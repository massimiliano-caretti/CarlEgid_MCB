"""
The History domain agent (engine/domains/humanities/history/agent.py + engine/domains/humanities/history/tools.py), all mocked:

  - declaration valid and built in; offered on its Italian / English triggers, its file formats (attached or written)
    and "@history", never on near-miss sentences with common words (git history, order history, project timeline,
    historical prices, class ancestors, a paper's manuscript); similarity with fake embeddings;
  - ChatRunner, multi-turn: an unrelated turn byte-identical to agent.domain_agents off, a matching turn offers it
    with the same enum and turn note in every request, the next unrelated turn is back to identical;
  - a delegated run: its tools (no delegation), the playbook, a result computed by its tool;
  - dependencies: install hints per OS, Kraken only where it runs, tools answering "not installed: ask the user";
  - online: Wikipedia only declared, Europeana asks the user's OK before any contact, refused in unattended turns;
  - access: owner only (offering, runs, main-loop tools); main-loop tools keyword-only;
  - the tools: timelines / genealogy write NEW files only, maps / values / documents / offline Wikipedia behaviours.
"""

from __future__ import annotations

import asyncio
import gzip
import json
from types import SimpleNamespace

import httpx
import pytest

from tests.unit.agents.chat.test_agents_turns import first_request, setup, stable, stable_without_summary
from tests.unit.domains.framework.test_framework_on_demand import _enum, _requests, _turn, _whole
from tests.unit.agents.chat.test_workflow_examples import MODEL, call


def _agent():
    from engine.domains.framework import registry

    return registry.get("history")


def _context(services, conversation_id="hist-1", interactive=True, restricted=False, user_id=None, project=None):
    from engine.tools.framework.base import ToolContext

    events = []

    async def emit(event):
        events.append(event)

    context = ToolContext(conversation_id=conversation_id, model_name=MODEL, services=services, emit=emit,
                          interactive=interactive, restricted=restricted, user_id=user_id, project_root=project,
                          computer_access=not restricted)
    return context, events


def _run(tool_name, arguments, context):
    from engine.domains.humanities.history import tools

    classes = {cls.name: cls for cls in (tools.HistoryCalendarTool, tools.HistoryValueTool, tools.HistoryTimelineTool,
                                         tools.HistoryMapTool, tools.GenealogyTool, tools.HistoryDocumentTextTool,
                                         tools.HistorySourcesTool, tools.HistoryOfflineWikiTool)}
    return asyncio.run(classes[tool_name]().run(arguments, context))


# --------------------------------------------------------------------------- #
# Declaration and offering
# --------------------------------------------------------------------------- #

def test_declaration_valid_and_built_in():
    from engine.domains.framework import registry

    agent = _agent()
    assert "engine.domains.humanities.history.agent" in registry.BUILTIN_MODULES
    assert agent is not None and registry.validate(agent) == [] and agent.owner_only
    assert "history_timeline" not in agent.auto_tools and "genealogy" not in agent.auto_tools   # they write
    assert {"history_calendar", "history_value"} <= set(agent.tools)


def _decide(text, files=None, services=None):
    from engine.domains.framework import on_demand
    from engine.domains.framework import registry

    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=[]))
    candidates = [c for c in registry.candidates(settings, restricted=False) if c.name == "history"]
    services = services or SimpleNamespace(settings=SimpleNamespace(memory=SimpleNamespace(embedding_model="")),
                                           ollama=None)
    return asyncio.run(on_demand.decide(services, candidates, text, files, registry.reference_texts()))


@pytest.mark.parametrize("text", [
    "fammi una linea del tempo del Risorgimento", "spiegami le cause della seconda guerra mondiale",
    "che cosa significa paleografia?", "ricostruisci il mio albero genealogico", "il calendario giuliano a Roma",
    "quanto vale con la rivalutazione monetaria?", "le ere geologiche e l'estinzione di massa del Cretaceo",
    "build a historical timeline of the Cold War", "a medieval manuscript in Latin", "my family tree from 1800",
    "convert this Julian calendar date", "the Middle Ages in Italy", "explain the Bronze Age collapse",
    "historiography of the French Revolution", "make a historical map of Europe in 1815"])
def test_triggers_offer_it(text):
    decision = _decide(text)
    assert decision.names == ["history"] and decision.offered[0].reason == "trigger"


def test_files_and_mention_offer_it():
    assert _decide("check this", files=["rossi_family.ged"]).offered[0].reason == "file"
    assert _decide("open nonni.gramps and draw the tree").offered[0].detail == "nonni.gramps"
    assert _decide("convert roma_timelinejs.json").offered[0].reason == "file"
    assert _decide("read page_0001.alto.xml").offered[0].reason == "file"
    assert _decide("@history who was Cavour?").offered[0].reason == "mention"


@pytest.mark.parametrize("text", [
    "show the git history of this file", "lo storico degli ordini del mese", "project timeline for Q3",
    "plot the historical stock prices of ACME", "list the class ancestors in python", "my paper manuscript is due",
    "cancella la cronologia del browser", "what is the weather tomorrow?", "the history of commands in bash"])
def test_near_misses_do_not_offer_it(text):
    assert _decide(text).names == []


def test_similarity_with_fake_embeddings():
    agent = _agent()
    vectors = {agent.description: [1.0, 0.0, 0.0]}
    for example in agent.examples:
        vectors[example] = [0.0, 1.0, 0.0]

    async def embed(model, texts):
        return [vectors.get(t, [0.0, 0.0, 1.0]) if t != "why did the Sforza family lose their power?" else [1.0, 0.0, 0.0]
                for t in texts]

    services = SimpleNamespace(settings=SimpleNamespace(memory=SimpleNamespace(embedding_model="emb")),
                               ollama=SimpleNamespace(embed=embed))
    decision = _decide("why did the Sforza family lose their power?", services=services)
    assert decision.names == ["history"] and decision.offered[0].reason == "similarity"
    assert _decide("compile my code", services=services).names == []


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def _only_history(services):
    from engine.domains.framework import registry

    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"history"})


def _with_delegation(services):
    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("search_code", "read_file", "write_file", "delegate_task")]
    return select


def test_unrelated_turns_byte_identical_relevant_turns_offered(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_history(services)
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
    assert "history" not in _enum(plain)

    for message, reason in (("fammi una linea del tempo del Risorgimento con le fonti", "trigger"),
                            ("check the dates in rossi.ged", "file"),
                            ("@history who was Cavour?", "mention")):
        start = len(seen)
        _turn(runner, fake, chat, message,
              scripts=[call("read_file", path="calc.py"), {"message": {"content": "Ok."}, "done": True}])
        requests = _requests(seen, start)
        assert len(requests) >= 2
        assert all(_enum(r)[-1] == "history" for r in requests) and len({r["schemas"] for r in requests}) == 1
        assert len({r["messages"][0]["content"] for r in requests}) == 1
        everything = json.dumps(requests[0]["messages"], ensure_ascii=False)
        assert "- history: domain agent (History): historian" in everything
        run = runner.task_store.runs(chat["id"])[-1]
        decision = next(e for e in runner.task_store.events(run["id"]) if e.get("type") == "on_demand_agents")
        assert decision["offered"][0]["reason"] == reason

    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    after = first_request(seen, start)
    assert after["schemas"] == off["schemas"]
    assert stable_without_summary(after["messages"][0]["content"], *ids) == stable(off["messages"][0]["content"], *ids)


def test_network_user_never_gets_it(services, tmp_path, monkeypatch):
    from engine.tools.framework.access_guard import check_restricted_call

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_history(services)
    services.tool_selector.select = _with_delegation(services)
    conversation = services.conversations.create_conversation(model=MODEL, user_id="lan-user")
    _turn(runner, fake, conversation, "fammi una linea del tempo del Risorgimento", user_id="lan-user",
          restricted=True, computer_access=False)
    request = first_request(seen, 0)
    assert '"history"' not in request["schemas"] and "domain agent (History)" not in json.dumps(request["messages"])
    context, _ = _context(services, restricted=True, user_id="lan-user")
    tool = services.tools.get("history_calendar")
    assert tool.keyword_only and tool.owner_only
    assert "reserved to the owner" in asyncio.run(check_restricted_call(tool, {"date": "1582-10-04"}, context))
    from engine.agents.specialists.specialist_runner import run_specialist
    report, _ = asyncio.run(run_specialist("history", "x", context))
    assert report.startswith("Unknown agent")


def test_main_loop_tools_on_keywords_only(services):
    selector = services.tool_selector
    assert set(selector._optional_keyword_tools("convert 4 October 1582 in the julian calendar")) >= \
        {"history_calendar", "history_value"}
    assert selector._optional_keyword_tools("quanto valgono 1000 lire del 1960 oggi?") != []
    assert selector._optional_keyword_tools("what is the weather tomorrow?") == []
    assert services.permissions.policy_for("history_calendar") == "auto"
    assert services.tools.get("history_timeline") is None                      # agent-only tools stay out


# --------------------------------------------------------------------------- #
# A delegated run
# --------------------------------------------------------------------------- #

def test_delegated_run_tools_playbook_and_computed_result(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    context, _ = _context(services, project=project)
    start = len(seen)
    fake.scripts = [call("history_calendar", date="1752-09-02", from_calendar="julian", state="great_britain"),
                    {"message": {"content": "It was 13 September 1752 (Gregorian)."}, "done": True}]
    report, _ = asyncio.run(run_specialist("history", "what Gregorian date was 2 September 1752 in London?",
                                           context))
    assert report == "It was 13 September 1752 (Gregorian)."
    # The request after the tool call (on the 8k test model a compaction side question may come in between)
    first, second = seen[start], next(c for c in seen[start + 1:] if any(m["role"] == "tool" for m in c["messages"]))
    tools = set(first["tools"])
    assert {"history_calendar", "history_value", "history_timeline", "history_map", "genealogy",
            "history_document_text", "history_sources", "history_offline_wiki"} <= tools
    assert not tools & {"delegate_task", "delegate_parallel", "find_tools"}
    system = first["messages"][0]["content"]
    assert 'You are CarlEgid\'s "History" agent' in system and "## Sources and citations (always)" in system
    assert "NO denialism" in system and "Wikipedia" in system and "## Tools on this computer" in system
    result = json.dumps(second["messages"], ensure_ascii=False)
    assert "gregorian: 1752-09-13" in result and "Calendar in force in great_britain: julian" in result


# --------------------------------------------------------------------------- #
# Dependencies
# --------------------------------------------------------------------------- #

def test_install_hints_per_os_and_kraken_only_where_it_runs():
    from engine.domains.framework import dependencies

    agent = _agent()
    for dep in agent.dependencies:
        for os_name in dep.oses or ("linux", "windows", "macos"):
            text = dependencies.missing_message(dep, os_name)
            assert "is not installed: ask the user" in text and dep.licence in text
            assert ("`" in text) or ("Download:" in text)
    kraken = next(d for d in agent.dependencies if d.key == "kraken")
    assert not dependencies.applies(kraken, "windows") and dependencies.applies(kraken, "linux")
    assert "pipx install kraken" in dependencies.missing_message(kraken, "macos")
    tesseract = next(d for d in agent.dependencies if d.key == "tesseract")
    assert "winget install UB-Mannheim.TesseractOCR" in dependencies.missing_message(tesseract, "windows")
    statuses = dependencies.check(agent.dependencies, None, "windows")
    assert "kraken" not in [s.dependency.key for s in statuses]


def test_tools_answer_not_installed(services, tmp_path, monkeypatch):
    import sys

    from engine.domains.framework import dependencies

    dependencies.clear_cache()
    monkeypatch.setattr(dependencies, "_program", lambda target: "")
    monkeypatch.setattr(dependencies, "_engine_module", lambda name: False)
    monkeypatch.setitem(sys.modules, "convertdate", None)
    try:
        context, _ = _context(services)
        scan = tmp_path / "page.png"
        scan.write_bytes(b"\x89PNG")
        result = _run("history_document_text", {"path": str(scan)}, context)
        assert not result.ok and "Tesseract OCR is not installed: ask the user" in result.output
        assert "Do not install it yourself" in result.output
        result = _run("history_document_text", {"path": str(scan), "engine": "kraken"}, context)
        assert not result.ok and "Kraken HTR is not installed" in result.output
        result = _run("history_calendar", {"date": "2000-01-01", "to": ["hebrew", "julian"]}, context)
        assert result.ok and "julian: 1999-12-19" in result.output
        assert "convertdate is not installed: ask the user" in result.output
    finally:
        dependencies.clear_cache()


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


def test_wikipedia_declared_and_cited(services, monkeypatch, public_dns):
    calls = []
    _transport(monkeypatch, {"w/api.php": {"query": {"search": [{"title": "Camillo Benso di Cavour",
                                                                "snippet": "statista"}]}},
                             "page/summary": {"extract": "Camillo Benso, conte di Cavour..."}}, calls)
    context, events = _context(services)
    result = _run("history_sources", {"source": "wikipedia", "query": "Cavour", "lang": "it"}, context)
    assert result.ok and "[1] https://it.wikipedia.org/wiki/Camillo_Benso_di_Cavour" in result.output
    assert not [e for e in events if e.type == "permission_request"]
    assert any(e.type == "status" and "Wikipedia" in json.dumps(e.data) for e in events) and len(calls) == 2


def test_europeana_asks_before_any_contact(services, monkeypatch, public_dns):
    calls = []
    _transport(monkeypatch, {"europeana": {"totalResults": 0, "items": []}}, calls)
    context, events = _context(services)
    monkeypatch.delenv("CARLEGID_EUROPEANA_KEY", raising=False)
    result = _run("history_sources", {"source": "europeana", "query": "mappe"}, context)
    assert not result.ok and "free API key" in result.output and calls == []
    monkeypatch.setenv("CARLEGID_EUROPEANA_KEY", "secret-key")
    unattended, unattended_events = _context(services, "hist-2", interactive=False)
    result = _run("history_sources", {"source": "europeana", "query": "mappe"}, unattended)
    assert not result.ok and "has not allowed it yet" in result.output and calls == []

    async def scenario(decision):
        from engine.domains.humanities.history.tools import HistorySourcesTool

        task = asyncio.create_task(HistorySourcesTool().run({"source": "europeana", "query": "mappe"}, context))
        for _ in range(500):
            await asyncio.sleep(0)
            for event in [e for e in events if e.type == "permission_request" and not e.data.get("_answered")]:
                event.data["_answered"] = True
                assert calls == []                                               # nothing sent before the OK
                assert event.data["tool"] == "online:europeana"
                services.permissions.resolve(event.data["request_id"], decision)
            if task.done():
                break
        return await task

    denied = asyncio.run(scenario("deny"))
    assert not denied.ok and "Nothing was sent" in denied.output and calls == []
    allowed = asyncio.run(scenario("allow_always"))
    assert allowed.ok and len(calls) == 1 and "wskey=secret-key" in calls[0]
    assert "secret-key" not in allowed.output


# --------------------------------------------------------------------------- #
# The tools
# --------------------------------------------------------------------------- #

def test_timeline_tool_writes_new_files_only(services):
    context, _ = _context(services)
    events = [{"title": "Spedizione dei Mille", "start": "1860-05-05", "source": "https://it.wikipedia.org/x"},
              {"title": "Roma capitale", "start": "1871"}]
    first = _run("history_timeline", {"title": "Risorgimento", "events": events,
                                       "formats": ["png", "html", "json", "csv"]}, context)
    assert first.ok and [f.suffix for f in first.files] == [".png", ".html", ".json", ".csv"]
    assert "UNVERIFIED (no source given): Roma capitale" in first.output
    second = _run("history_timeline", {"title": "Risorgimento", "events": events, "formats": ["png"]}, context)
    assert second.files[0] != first.files[0] and second.files[0].name == "Risorgimento_2.png"
    reread = _run("history_timeline", {"path": str(first.files[2]), "formats": ["csv"]}, context)
    assert reread.ok and "2 events" in reread.output
    bad = _run("history_timeline", {"events": [{"title": "x", "start": "soon"}]}, context)
    assert not bad.ok and "date not readable" in bad.output


def test_map_value_genealogy_document_and_offline_tools(services, tmp_path):
    from tests.unit.domains.humanities.history.test_history_engine import ALTO, GRAMPS, TREE, _snapshots

    context, _ = _context(services)
    settings = services.settings
    settings.history.basemaps_dir = str(tmp_path / "none")
    missing = _run("history_map", {"action": "map", "year": 1500}, context)
    assert not missing.ok and "git clone --depth 1" in missing.output
    _snapshots(tmp_path / "maps")
    settings.history.basemaps_dir = str(tmp_path / "maps")
    at = _run("history_map", {"action": "at", "year": 100, "lat": 45, "lon": 20}, context)
    assert "Snapshot used: 200 BC" in at.output and "Roman Empire" in at.output
    drawn = _run("history_map", {"action": "map", "year": -100}, context)
    assert drawn.ok and drawn.files[0].suffix == ".png" and "Parthia" in drawn.output
    # the drawn polities also as a GeoJSON beside the picture (agent review I181), read back by the geo reader
    from engine.formats.geodata.files import read_geo

    layer = drawn.files[1]
    assert layer.suffix == ".geojson" and layer.stem == drawn.files[0].stem and "GeoJSON of the polities" in drawn.output
    assert {f.properties.get("NAME") for f in read_geo(layer).features} >= {"Parthia"}

    settings.history.revaluation_dir = str(tmp_path / "istat")
    assert "Download the current workbooks" in _run("history_value", {"method": "istat", "amount": 1000,
                                                                      "from_year": 1960}, context).output
    (tmp_path / "istat").mkdir()
    (tmp_path / "istat" / "coeff.csv").write_text("Anni;2023;2024\n1960;30,5;31,25\n", encoding="utf-8")
    value = _run("history_value", {"method": "istat", "amount": 1000, "from_year": 1960}, context)
    assert "= 31,250.00 in the money of 2024" in value.output and "Source: Istat" in value.output
    assert "1 EUR = 1936.27 ITL" in _run("history_value", {"method": "lira_euro", "amount": 1000}, context).output

    from engine.domains.humanities.history import gedcom
    source = tmp_path / "verdi.ged"
    source.write_text(gedcom.write_gedcom(TREE), encoding="utf-8")
    before = source.read_bytes()
    assert "3 people, 1 families" in _run("genealogy", {"action": "read", "path": str(source)}, context).output
    assert "0 errors, 0 warnings" in _run("genealogy", {"action": "validate", "path": str(source)}, context).output
    chart = _run("genealogy", {"action": "chart", "path": str(source), "person": "Giuseppe"}, context)
    assert chart.ok and chart.files[0].suffix == ".png" and source.read_bytes() == before
    written = _run("genealogy", {"action": "write", "tree": TREE, "filename": "verdi"}, context)
    assert written.ok and written.files[0].name == "verdi.ged" and written.files[0].parent.name == "outputs"
    gramps = tmp_path / "f.gramps"
    gramps.write_bytes(gzip.compress(GRAMPS))
    assert "Gramps XML" in _run("genealogy", {"action": "read", "path": str(gramps)}, context).output

    alto = tmp_path / "page_0001.alto.xml"
    alto.write_bytes(ALTO)
    text = _run("history_document_text", {"path": str(alto)}, context)
    assert text.ok and "Anno Domini-\nMDCCLII" in text.output

    settings.history.zim_path = ""
    offline = _run("history_offline_wiki", {"action": "search", "query": "Cavour"}, context)
    assert not offline.ok and "ONLY with the user's explicit permission" in offline.output


def test_settings_defaults():
    from engine.core.settings import HistorySettings, get_settings

    assert HistorySettings() == HistorySettings(basemaps_dir="", revaluation_dir="", zim_path="", kraken_model="")
    assert get_settings().history.zim_path == ""
