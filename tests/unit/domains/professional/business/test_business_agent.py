"""
The "business" domain agent (engine/domains/professional/business/agent.py), everything mocked (no model, no network):

  - declaration valid and built in, helpers writing / graphics, read-only auto tools; offering on Italian / English
    triggers, export file names (attached and written), "@business"; near-miss sentences with common words never
    offer it; turned off by agent.domain_agents_disabled; owner only;
  - ChatRunner multi-turn: an unrelated turn byte-identical to agent.domain_agents off, a business turn offers it
    with the same enum and turn note in every request, the next unrelated turn identical again; network users never;
  - a delegated run: its tools (agent tools in, delegation only to its helpers), the playbook, a break-even
    computed by its tool reaching the model;
  - dependencies: install hints for every OS, the invoice check saying the XSD is missing (with the download line)
    but still running the FatturaPA checks; an invoice written by fiscal_files create_invoice checked;
  - Eurostat: declared before the contact (status line), no contact for an invalid request, the JSON-stat rows;
  - main-loop calculator keyword-only and owner-only; the writing tools put new files in the outputs folder (never
    over a file), the CRM keeps its data on this computer and archives instead of deleting; financial data marked.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
from types import SimpleNamespace

import pytest

from tests.unit.agents.chat.test_agents_turns import first_request, setup, stable, stable_without_summary
from tests.unit.domains.framework.test_framework_on_demand import _enum, _requests, _turn, _whole, fake_services
from tests.unit.agents.chat.test_workflow_examples import MODEL, call


def _agent():
    from engine.domains.framework import registry

    return registry.get("business")


def _only_business(services):
    """The other built-in domain agents stay out of the ChatRunner tests (their similarity is noise here)."""
    from engine.domains.framework import registry

    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"business"})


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


def _candidates(restricted=False):
    from engine.domains.framework import registry

    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=[]))
    return [c for c in registry.candidates(settings, restricted=restricted) if c.name == "business"]


# --------------------------------------------------------------------------- #
# Declaration and offering
# --------------------------------------------------------------------------- #

def test_declaration_valid_and_built_in():
    from engine.agents.delegation.helpers import helper_problems
    from engine.domains.framework import registry

    agent = _agent()
    assert "engine.domains.professional.business.agent" in registry.BUILTIN_MODULES
    assert list(registry.BUILTIN_MODULES) == sorted(registry.BUILTIN_MODULES)
    assert agent is not None and registry.validate(agent) == [] and agent.owner_only
    assert agent.can_call == ("writing", "graphics") and agent.boundary
    assert "Personal Finance" in agent.boundary and "forfettario" in agent.boundary
    assert helper_problems([registry.get(name) for name in registry.domain_names()]) == []
    names = {factory.name for factory in agent.agent_tools}
    assert {"business_calc", "business_plan", "business_kpi", "business_dashboard", "business_crm",
            "business_content_calendar", "business_invoice_check", "business_statistics"} <= names
    assert all(factory().read_only for factory in agent.agent_tools if factory.name in agent.auto_tools)
    assert not {"business_crm", "business_plan", "business_dashboard", "business_content_calendar"} & \
        set(agent.auto_tools)
    assert "fiscal_files" in agent.tools and "schedule_task" in agent.tools
    playbook = agent.playbook
    assert "Every number comes from a tool" in playbook and "Personal Finance agent" in playbook


@pytest.mark.parametrize("message", [
    "fammi un business plan a tre anni per una pasticceria", "calcola il punto di pareggio della mia attività",
    "prepara un preventivo per il cliente con la ritenuta", "emetti una fattura elettronica al cliente",
    "scrivi un piano di marketing per il negozio", "fai un'analisi della concorrenza", "aggiorna la pipeline di vendita",
    "build a cash flow forecast for the shop", "what is the ROAS of my campaigns?", "market sizing for a dog app",
    "compute our customer acquisition cost", "analyse my Shopify orders", "make a content calendar for Instagram",
    "issue an invoice to my client", "create an e-invoice for the consulting", "set up a CRM for my clients",
])
def test_triggers_offer_the_agent(message):
    from engine.domains.framework.on_demand import decide

    decision = asyncio.run(decide(fake_services(), _candidates(), message, files=[]))
    assert decision.names == ["business"] and decision.offered[0].reason == "trigger", message


@pytest.mark.parametrize("message", [
    "il mercato del sabato vende frutta", "il mio cliente di posta non scarica", "the CI pipeline is red",
    "rewrite this HTML markup with semantic tags", "la campagna di Russia di Napoleone", "the crm is a word I made up",
    "pay the dentist's invoice", "il margine del foglio è troppo stretto", "who won the market cap race in 1999?",
    "the kpi of my server uptime", "calcola il ricarico del telefono", "plan a trip to Rome",
])
def test_near_misses_do_not_offer_it(message):
    from engine.domains.framework.on_demand import decide

    vectors = {}

    async def embed(model, texts):                       # orthogonal vectors: no similarity offer
        return [vectors.setdefault(t, [1.0 if i == len(vectors) % 8 else 0.0 for i in range(8)]) for t in texts]

    services = SimpleNamespace(settings=SimpleNamespace(memory=SimpleNamespace(embedding_model="emb")),
                               ollama=SimpleNamespace(embed=embed))
    assert asyncio.run(decide(services, _candidates(), message, files=[])).names == [], message


def test_file_formats_mention_disabled_and_owner_only():
    from engine.domains.framework import registry
    from engine.domains.framework.on_demand import decide

    for message, files in (("what is in it?", ["orders_export_1.csv"]),
                           ("guarda", ["Bar-Campaigns-Oct-1-2026-Oct-31-2026.csv"]),
                           ("look at campaign_report_oct.csv", []), ("read it", ["Campaign report.csv"]), ("apri il mio business_plan_2027.xlsx", []),
                           ("read this", ["startup_pitch_deck.pptx"])):
        decision = asyncio.run(decide(fake_services(), _candidates(), message, files=files))
        assert decision.names == ["business"] and decision.offered[0].reason == "file", message
    for files in (["data.csv"], ["report.xlsx"], ["slides.pptx"]):
        assert asyncio.run(decide(fake_services(), _candidates(), "read this", files=files)).names == []
    decision = asyncio.run(decide(fake_services(), _candidates(), "@business help me", files=[]))
    assert decision.offered[0].reason == "mention"
    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=["business"]))
    assert "business" not in [c.name for c in registry.candidates(settings, restricted=False)]
    assert _candidates(restricted=True) == []                                                        # owner only


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def test_unrelated_turns_byte_identical_business_turns_offered(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_business(services)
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
    assert "business" not in _enum(plain)

    for message in ("fammi un business plan per la mia pasticceria", "what is the ROAS of my Google Ads campaigns?",
                    "@business prepare a quote"):
        start = len(seen)
        _turn(runner, fake, chat, message,
              scripts=[call("read_file", path="calc.py"), {"message": {"content": "Ok."}, "done": True}])
        requests = _requests(seen, start)
        assert len(requests) >= 2
        assert all("business" in _enum(r) for r in requests) and len({r["schemas"] for r in requests}) == 1
        everything = json.dumps(requests[0]["messages"], ensure_ascii=False)
        assert "- business: domain agent (Business & Marketing): small business and freelance expert" in everything
        later = json.dumps(requests[-1]["messages"], ensure_ascii=False)
        assert "- business: domain agent (Business & Marketing)" in later

    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    after = first_request(seen, start)
    assert after["schemas"] == off["schemas"]
    assert stable_without_summary(after["messages"][0]["content"], *ids) == stable(off["messages"][0]["content"], *ids)


def test_network_user_never_gets_it(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_business(services)
    services.tool_selector.select = _with_delegation(services)
    conversation = services.conversations.create_conversation(model=MODEL, user_id="lan-user")
    _turn(runner, fake, conversation, "fammi un business plan per il bar", user_id="lan-user", restricted=True,
          computer_access=False)
    request = first_request(seen, 0)
    assert "- business: domain agent" not in json.dumps(request["messages"]) and '"business"' not in request["schemas"]
    context, _events = _context(services, restricted=True)
    report, _ = asyncio.run(run_specialist("business", "x", context))
    assert report.startswith("Unknown agent")


# --------------------------------------------------------------------------- #
# A delegated run
# --------------------------------------------------------------------------- #

def test_delegated_run_tools_playbook_and_computed_result(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    context, _events = _context(services)
    start = len(seen)
    fake.scripts = [call("business_calc", kind="break_even", fixed_costs=12000, price=50, variable_cost=20),
                    {"message": {"content": "400 units."}, "done": True}]
    report, _ = asyncio.run(run_specialist("business", "break-even with 12000 fixed costs, price 50, cost 20",
                                           context))
    assert report == "400 units."
    # The request after the tool call (on the 8k test model a compaction side question may come in between)
    first, second = seen[start], next(c for c in seen[start + 1:] if any(m["role"] == "tool" for m in c["messages"]))
    tools = set(first["tools"])
    assert {"business_calc", "business_plan", "business_kpi", "business_crm", "business_invoice_check",
            "fiscal_files", "read_file"} <= tools
    assert not tools & {"delegate_parallel", "find_tools", "arena", "team_task"}
    for schema in json.loads(first["schemas"]):
        if schema["function"]["name"] == "delegate_task":                    # nested delegation: its helpers only
            assert set(schema["function"]["parameters"]["properties"]["agent"]["enum"]) <= {"writing", "graphics"}
    system = first["messages"][0]["content"]
    assert 'You are CarlEgid\'s "Business & Marketing" agent' in system
    assert "## Method (Business & Marketing)" in system and "Eurostat (public statistics API)" in system
    assert "## Tools on this computer" in system
    result = json.dumps(second["messages"], ensure_ascii=False)
    assert '\\"break_even_units\\": 400.0' in result and "not tax or legal advice" in result


# --------------------------------------------------------------------------- #
# Dependencies and the invoice check
# --------------------------------------------------------------------------- #

def test_every_dependency_has_an_install_hint_per_os():
    from engine.domains.framework import dependencies

    agent = _agent()
    for dep in agent.dependencies:
        for os_name in dep.oses or ("linux", "windows", "macos"):
            text = dependencies.missing_message(dep, os_name)
            assert "is not installed: ask the user" in text and "Do not install it yourself" in text
            assert dependencies.install_command(dep, os_name) or dep.url
    by_key = {dep.key: dep for dep in agent.dependencies}
    assert "Invoke-WebRequest" in dependencies.install_command(by_key["fatturapa_xsd"], "windows")
    assert "curl -L -o ~/.local/share/carlegid/fiscal/Schema_del_file_xml_FatturaPA_v1.2.2.xsd" in \
        dependencies.install_command(by_key["fatturapa_xsd"], "macos")


def _invoice(tmp_path):
    from engine.formats.fiscal.fatturapa_write import create_invoice
    from tests.unit.formats.fiscal.test_fiscal_fatturapa import spec

    data, invoice = create_invoice(spec())
    path = tmp_path / invoice.source
    path.write_bytes(data)
    return path


def test_invoice_check_without_the_xsd(services, tmp_path, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.formats.fiscal import schema
    from engine.security.privacy.sensitive import sensitive_categories
    from engine.domains.professional.business import tools as business_tools
    from engine.domains.professional.business.tools import BusinessInvoiceCheckTool

    monkeypatch.setattr(schema, "DEFAULT_DIR", tmp_path / "no-schema-here")
    agent = _agent()
    moved = tuple(dataclasses.replace(d, target=str(tmp_path / "missing" / d.target.rsplit("/", 1)[-1]))
                  if d.kind == "path" else d for d in agent.dependencies)
    moved_agent = dataclasses.replace(agent, dependencies=moved)
    monkeypatch.setattr(business_tools, "_agent", lambda: moved_agent)
    # _require reads the agent from main_tools: move it there too, or an XSD installed on this machine is found
    from engine.domains.professional.business import main_tools

    monkeypatch.setattr(main_tools, "_agent", lambda: moved_agent)
    dependencies.clear_cache()
    path = _invoice(tmp_path)
    context, _events = _context(services)
    try:
        result = asyncio.run(BusinessInvoiceCheckTool().run({"path": str(path)}, context))
    finally:
        dependencies.clear_cache()
    assert result.ok
    assert result.output.startswith("Schema check NOT done: the official FatturaPA XSD is not on this computer")
    assert "FatturaPA XSD schema (v1.2.2) is not installed: ask the user" in result.output
    assert "Studio Rossi" in result.output and "Technical check of the file, not tax advice." in result.output
    assert "financial" in sensitive_categories(context)


def test_invoice_check_with_a_local_schema(services, tmp_path):
    from engine.domains.professional.business.tools import BusinessInvoiceCheckTool
    from tests.unit.domains.professional.business.test_business_engine import DSIG_STUB

    path = _invoice(tmp_path)
    xsd = tmp_path / "schema" / "strict.xsd"
    xsd.parent.mkdir()
    (xsd.parent / "xmldsig-core-schema.xsd").write_text(DSIG_STUB, encoding="utf-8")
    xsd.write_text('<?xml version="1.0"?><xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema" '
                   'targetNamespace="urn:other"><xs:element name="X" type="xs:string"/></xs:schema>', encoding="utf-8")
    context, _events = _context(services)
    result = asyncio.run(BusinessInvoiceCheckTool().run({"path": str(path), "xsd": str(xsd)}, context))
    assert result.ok and "Schema check against strict.xsd: 1 errors" in result.output     # wrong root for that schema
    assert BusinessInvoiceCheckTool().read_only and BusinessInvoiceCheckTool.reads_external_files


# --------------------------------------------------------------------------- #
# Eurostat (online, declared)
# --------------------------------------------------------------------------- #

def test_statistics_declared_and_parsed(services, monkeypatch):
    from engine.domains.humanities import geography
    from engine.domains.professional.business.tools import BusinessStatisticsTool

    asked = []

    async def fake_fetch(url, max_bytes=None):
        asked.append(url)
        return {"id": ["geo", "time"], "size": [1, 1], "label": "Population", "updated": "2026-03-01",
                "dimension": {"geo": {"category": {"index": {"IT": 0}, "label": {"IT": "Italy"}}},
                              "time": {"category": {"index": {"2025": 0}}}},
                "value": [58934177]}

    monkeypatch.setattr(geography, "fetch_json", fake_fetch)
    context, events = _context(services)
    tool = BusinessStatisticsTool()
    bad = asyncio.run(tool.run({"dataset": "demo pjan"}, context))
    assert not bad.ok and not asked and not events                      # refused before any contact or status
    done = asyncio.run(tool.run({"dataset": "demo_pjan", "filters": {"geo": "IT", "sex": "T"}}, context))
    assert done.ok and len(asked) == 1 and "geo=IT" in asked[0] and "sex=T" in asked[0]
    assert '"value": 58934177' in done.output and "Eurostat, demo_pjan" in done.output
    statuses = [e for e in events if e.type == "status"]
    assert statuses and "Eurostat (public statistics API)" in json.dumps([e.data for e in statuses], ensure_ascii=False)


# --------------------------------------------------------------------------- #
# Main-loop calculator, outputs, CRM
# --------------------------------------------------------------------------- #

def test_main_loop_calculator_keyword_only_and_owner_only(services):
    from engine.domains.framework import registry
    from engine.tools.framework.access_guard import check_restricted_call

    registry.install(services)
    tool = services.tools.get("business_calc")
    assert tool is not None and tool.keyword_only and tool.owner_only
    assert services.tools.get("business_crm") is None                          # agent-only tools stay out
    selector = services.tool_selector
    for text in ("calcola il punto di pareggio con 1000 di costi fissi", "what's the break-even point?",
                 "unit economics of the subscription", "markup of 30 on a cost of 10", "compare LTV and CAC"):
        assert "business_calc" in selector._optional_keyword_tools(text.lower()), text
    for text in ("what is the weather?", "rewrite the HTML markup", "the markup language of the page",
                 "il ricarico del telefono"):
        assert "business_calc" not in selector._optional_keyword_tools(text.lower()), text
    assert services.permissions.policy_for("business_calc") == "auto"
    context, _events = _context(services, restricted=True)
    refusal = asyncio.run(check_restricted_call(tool, {"kind": "margin"}, context))
    assert refusal and "reserved to the owner" in refusal


def test_quote_returns_the_markdown_for_create_document(services):
    from engine.domains.professional.business.tools import BusinessCalcTool

    context, _events = _context(services)
    result = asyncio.run(BusinessCalcTool().run({"kind": "quote", "title": "Preventivo 7", "pension_fund_pct": 4,
                                                 "withholding_pct": 20, "lines": [
                                                     {"description": "Consulenza", "quantity": 10, "unit_price": 80}]},
                                                context))
    assert result.ok and '"net_to_pay": 855.04' in result.output and "# Preventivo 7" in result.output
    assert "fiscal_files create_invoice" in result.output
    wrong = asyncio.run(BusinessCalcTool().run({"kind": "margin", "cost": 10}, context))
    assert not wrong.ok and "give two of" in wrong.output


def test_writing_tools_use_free_names_and_keep_the_source(services, tmp_path):
    from engine.domains.professional.business.tools import BusinessContentCalendarTool, BusinessDashboardTool, BusinessPlanTool
    from tests.unit.domains.professional.business.test_business_engine import GOOGLE_ADS

    context, _events = _context(services)
    outputs = context.workspace / "outputs"
    (outputs / "business_plan.csv").write_text("mine", encoding="utf-8")
    plan = {"months": 12, "start": "2027-01", "revenue": {"start": 1000, "growth_pct": 2}, "variable_cost_pct": 30,
            "fixed_costs": [{"name": "rent", "monthly": 400}]}
    result = asyncio.run(BusinessPlanTool().run({"plan": plan}, context))
    assert result.ok and (outputs / "business_plan.csv").read_text(encoding="utf-8") == "mine"
    assert [f.name for f in result.files] == ["business_plan_2.csv", "business_plan.xlsx"]
    assert "first_month_ebitda_positive" in result.output
    from openpyxl import load_workbook

    workbook = load_workbook(outputs / "business_plan.xlsx")
    assert workbook.sheetnames == ["Monthly", "Years", "Assumptions"]
    assert workbook["Monthly"]["C2"].value == 1000 and workbook["Monthly"].max_row == 13
    source = tmp_path / "Campaign report.csv"
    source.write_text(GOOGLE_ADS, encoding="utf-8")
    first = asyncio.run(BusinessDashboardTool().run({"path": str(source), "group_by": "campaign"}, context))
    second = asyncio.run(BusinessDashboardTool().run({"path": str(source), "group_by": "campaign"}, context))
    assert first.ok and second.ok and first.files[0] != second.files[0]
    assert sorted(p.name for p in outputs.glob("Campaign*report_dashboard*.html")) == [
        "Campaign_report_dashboard.html", "Campaign_report_dashboard_2.html"]
    assert source.read_text(encoding="utf-8") == GOOGLE_ADS
    calendar = asyncio.run(BusinessContentCalendarTool().run(
        {"start": "2026-11-02", "weeks": 1, "channels": [{"name": "LinkedIn", "days": ["tue"]}], "themes": ["case"]},
        context))
    assert calendar.ok and {f.suffix for f in calendar.files} == {".csv", ".ics"}


def test_crm_tool_keeps_data_here_and_never_deletes(services):
    from engine.security.privacy.sensitive import sensitive_categories
    from engine.domains.professional.business.tools import BusinessCrmTool

    tool = BusinessCrmTool()
    assert not tool.read_only and "business_crm" not in _agent().auto_tools
    context, _events = _context(services)

    def run(**arguments):
        result = asyncio.run(tool.run(arguments, context))
        assert result.ok, result.output
        return result

    run(action="add_contact", name="Mario Rossi", company="Rossi Srl")
    run(action="add_deal", title="Sito", contact="Rossi", value=3000, stage="proposal")
    pipeline = run(action="pipeline")
    assert '"open_weighted_value": 1500.0' in pipeline.output
    followup = run(action="add_followup", contact="Rossi", due="2026-10-20", note="richiamare")
    assert "schedule_task" in followup.output
    run(action="update_contact", contact="Rossi", archived=True)
    assert '"count": 0' in run(action="find").output and '"count": 1' in run(action="find", archived=True).output
    exported = run(action="export", what="contacts")
    assert exported.files and exported.files[0].parent == context.workspace / "outputs"
    store = services.settings.paths.data_dir / "business" / "owner" / "crm.json"
    assert store.is_file() and "Mario Rossi" in store.read_text(encoding="utf-8")
    assert "financial" in sensitive_categories(context)
    assert not asyncio.run(tool.run({"action": "delete"}, context)).ok
