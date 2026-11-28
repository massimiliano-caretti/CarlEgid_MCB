"""
The "finance" domain agent in the framework (engine/domains/professional/finance/agent.py,
engine/domains/professional/finance/tools.py):

  - the declaration is valid and built in; offered on its Italian / English triggers, its file formats and
    "@finance"; near-miss sentences with everyday money words are not offered;
  - ChatRunner, multi-turn: an unrelated turn is byte-identical to agent.domain_agents off; a matching turn offers it
    with the same enum and turn note in every request; the next unrelated turn is back to identical;
  - network users: never offered, never run;
  - a delegated run: its own tools (no delegation), the playbook, a computed tool result;
  - dependencies: the install command per OS; hledger / beancount missing -> "not installed" (nothing installed);
  - public statistics: declared (status line) before any contact, no consent needed;
  - the tools end to end: the tax year required and a missing year refused, files only written as NEW outputs,
    the chat marked as holding financial data, nothing sent outward.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from tests.unit.agents.chat.test_agents_turns import first_request, setup, stable, stable_without_summary, this_turn
from tests.unit.domains.professional.finance.test_finance_engine import ITALIAN_EXPORT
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
    return registry.get("finance")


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

    assert "engine.domains.professional.finance.agent" in registry.BUILTIN_MODULES
    assert list(registry.BUILTIN_MODULES) == sorted(registry.BUILTIN_MODULES)
    agent = _agent()
    assert agent is not None and registry.validate(agent) == [] and agent.owner_only
    tools = {factory().name: factory() for factory in agent.agent_tools}
    assert set(agent.auto_tools) == set(tools)
    assert all(tool.owner_only and not getattr(tool, "outward", False) for tool in tools.values())
    assert tools["fin_budget"].reads_external_files and tools["fin_ledger"].reads_external_files
    assert len(agent.description) < 140 and all(not s.consent for s in agent.online)
    assert len(agent.tools) + len(agent.agent_tools) <= 20                       # context budget
    assert "Your scope" not in agent.boundary and "business" in agent.boundary


def _decide(text, files=None):
    from engine.domains.framework import registry
    from engine.domains.framework.on_demand import decide

    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=[]))
    candidates = [c for c in registry.candidates(settings, restricted=False) if c.name == "finance"]

    async def broken(model, texts):
        raise RuntimeError("no embedding model: only the deterministic matches")

    services = SimpleNamespace(settings=SimpleNamespace(memory=SimpleNamespace(embedding_model="emb")),
                               ollama=SimpleNamespace(embed=broken))
    return asyncio.run(decide(services, candidates, text, files=files))


@pytest.mark.parametrize("text", [
    "analizza il mio estratto conto", "calcola la rata del mutuo", "quanto costa la surroga?",
    "qual è il TAEG di questo prestito personale?", "quanta IRPEF pago?", "cosa metto nel modello 730?",
    "calcola l'IMU della casa al mare", "stima il mio ISEE", "conviene il regime forfettario?",
    "come si tassano le plusvalenze?", "make a household budget", "what is my XIRR?",
    "how much does the expense ratio cost me?", "should I refinance my mortgage?", "capital gains tax on ETFs",
    "my beancount file"])
def test_offered_on_triggers(text):
    assert [(o.name, o.reason) for o in _decide(text).offered] == [("finance", "trigger")]


def test_every_plain_trigger_offers_it():
    for trigger in _agent().triggers:
        if trigger.startswith("re:"):
            continue
        decision = _decide(f"una domanda / a question: {trigger} today?")
        assert [o.name for o in decision.offered] == ["finance"], trigger


def test_offered_on_files_and_mention():
    assert _decide("what is in this file?", files=["conto.ofx"]).offered[0].reason == "file"
    assert _decide("leggi spese.beancount").offered[0].reason == "file"
    assert _decide("open it", files=["casa.gnucash"]).offered[0].reason == "file"
    assert _decide("@finance hello").offered[0].reason == "mention"


@pytest.mark.parametrize("text", [
    "il mutuo soccorso era un'associazione operaia", "the budget of the film was huge",
    "mi serve una marca da bollo", "la banca è chiusa oggi", "the tax on sugar was in the news",
    "il prezzo forfettario del trasloco", "the interest of the readers", "investire tempo nello studio",
    "le spese di spedizione sono gratuite", "april is a good month", "il tan della funzione",
    "the journal of the expedition", "ho pagato il caffè", "a portfolio of drawings", "redditi e povertà in Italia"])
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
    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"finance"})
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
    assert "finance" not in _enum(plain)

    for message, reason in (("calcola la rata del mutuo da 100000 euro", "trigger"),
                            ("open conto.ofx and list my subscriptions", "file"),
                            ("@finance how much do I spend?", "mention")):
        start = len(seen)
        _turn(runner, fake, chat, message,
              scripts=[call("read_file", path="calc.py"), {"message": {"content": "Ok."}, "done": True}])
        requests = _requests(seen, start)
        assert len(requests) >= 2
        assert all("finance" in _enum(r) for r in requests) and len({r["schemas"] for r in requests}) == 1
        notes = [[m["content"] for m in r["messages"] if "## Agents available" in str(m.get("content"))]
                 for r in requests]
        assert all(n for n in notes) and len({n[-1] for n in notes}) == 1 and message in notes[0][-1]
        assert "- finance: domain agent (Personal Finance & Taxes): personal finance" in notes[0][-1]
        run = runner.task_store.runs(chat["id"])[-1]
        decision = next(e for e in runner.task_store.events(run["id"]) if e.get("type") == "on_demand_agents")
        assert decision["offered"][0]["name"] == "finance" and decision["offered"][0]["reason"] == reason

    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    after = first_request(seen, start)
    assert after["schemas"] == off["schemas"]
    assert stable_without_summary(after["messages"][0]["content"], *ids) == stable(off["messages"][0]["content"], *ids)
    assert "Agents available for this request" not in json.dumps(this_turn(after["messages"], unrelated))


def test_network_user_never_gets_the_agent(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist
    from engine.tools.framework.access_guard import check_restricted_call
    from engine.domains.professional.finance.tools import FinTaxTool

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.tool_selector.select = _with_delegation(services)
    conversation = services.conversations.create_conversation(model=MODEL, user_id="lan-user")
    _turn(runner, fake, conversation, "calcola la rata del mutuo e la mia IRPEF", user_id="lan-user",
          restricted=True, computer_access=False)
    request = first_request(seen, 0)
    assert "domain agent (Personal Finance" not in json.dumps(request["messages"])
    assert '"finance"' not in request["schemas"]
    network = _context(services, "c", restricted=True)
    assert "reserved to the owner" in asyncio.run(check_restricted_call(FinTaxTool(), {}, network))
    report, _ = asyncio.run(run_specialist("finance", "my taxes", _context(services, restricted=True)))
    assert report.startswith("Unknown agent")


# --------------------------------------------------------------------------- #
# A delegated run
# --------------------------------------------------------------------------- #

def test_delegated_run_tools_playbook_and_computed_result(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.permissions.set_policy("fin_tax", "auto")
    context = _context(services)
    start = len(seen)
    fake.scripts = [call("fin_tax", action="irpef", year=2025, inputs={"total_income": 35000}),
                    {"message": {"content": "Your IRPEF is 6,897.73 euro."}, "done": True}]
    report, _ = asyncio.run(run_specialist("finance", "IRPEF on a 35,000 euro salary in 2025", context))
    assert report == "Your IRPEF is 6,897.73 euro."
    # The request after the tool call (on the 8k test model a compaction side question may come in between)
    first, second = seen[start], next(c for c in seen[start + 1:] if any(m["role"] == "tool" for m in c["messages"]))
    tools = set(first["tools"])
    assert {"fin_budget", "fin_loan", "fin_invest", "fin_tax", "fin_ledger", "fin_rates", "financial_files",
            "fiscal_files", "math"} <= tools
    assert not tools & {"delegate_task", "delegate_parallel", "find_tools"}
    system = first["messages"][0]["content"]
    assert 'You are CarlEgid\'s "Personal Finance & Taxes" agent' in system
    assert "## Method (Personal Finance & Taxes)" in system and "TAX YEAR" in system
    assert "ECB exchange rates (online)" in system and "hledger" in system
    assert "Your scope: household budget" in system
    result = json.dumps(second["messages"], ensure_ascii=False)
    assert "6897.73" in result and "Technical calculation, not financial or tax advice." in result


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
    assert dependencies.install_command(deps["hledger"], "windows") == "winget install simonmichael.hledger"
    assert dependencies.install_command(deps["hledger"], "macos") == "brew install hledger"
    assert "pip install beancount" in dependencies.install_command(deps["beancount"], "linux")


def test_ledgers_say_not_installed(services, tmp_path, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.professional.finance.tools import FinLedgerTool

    monkeypatch.setattr(dependencies, "_engine_module", lambda name: False)
    monkeypatch.setattr(dependencies, "_program", lambda target: "")
    journal = tmp_path / "2026.journal"
    journal.write_text("2026-01-01 spesa\n  expenses:food  10 EUR\n  assets:bank\n", encoding="utf-8")
    beans = tmp_path / "casa.beancount"
    beans.write_text("2026-01-01 open Assets:Bank EUR\n", encoding="utf-8")
    context = _context(services)
    out = _run(FinLedgerTool(), {"action": "balances", "path": str(journal)}, context)
    assert not out.ok and "hledger is not installed: ask the user to install it" in out.output
    out = _run(FinLedgerTool(), {"action": "balances", "path": str(beans)}, context)
    assert not out.ok and "beancount is not installed" in out.output


def test_gnucash_needs_nothing(services, tmp_path):
    from engine.security.privacy.sensitive import sensitive_categories
    from engine.domains.professional.finance.tools import FinLedgerTool
    from tests.unit.domains.professional.finance.test_finance_engine import _gnucash_sqlite

    book = tmp_path / "casa.gnucash"
    _gnucash_sqlite(book)
    context = _context(services)
    out = _run(FinLedgerTool(), {"action": "balances", "path": str(book)}, context)
    assert out.ok and "Attività:Conto" in out.output and "not financial or tax advice" in out.output
    assert "financial" in sensitive_categories(context)


# --------------------------------------------------------------------------- #
# Public statistics: declared before any contact
# --------------------------------------------------------------------------- #

def test_rates_declared_then_fetched(services, monkeypatch):
    from engine.domains.professional.finance import rates
    from engine.domains.professional.finance.tools import FinRatesTool

    hosts = []

    def handler(request):
        hosts.append(request.url.host)
        return httpx.Response(200, text="TIME_PERIOD,OBS_VALUE\n2026-10-09,0.8701\n")

    monkeypatch.setattr(rates, "TRANSPORT", httpx.MockTransport(handler))
    events = []
    out = _run(FinRatesTool(), {"action": "fx", "currency": "GBP", "date": "2026-10-10"},
               _context(services, interactive=False, events=events))
    assert out.ok and hosts == ["data-api.ecb.europa.eu"] and '"rate": 0.8701' in out.output
    declared = json.dumps([getattr(e, "data", {}) for e in events], default=str)
    assert "ECB exchange rates (online)" in declared
    assert not _run(FinRatesTool(), {"action": "fx", "currency": "GBP"}, _context(services)).ok
    assert hosts == ["data-api.ecb.europa.eu"]                                 # nothing contacted without a date


# --------------------------------------------------------------------------- #
# The tools end to end
# --------------------------------------------------------------------------- #

def test_tax_tool_year_rules(services):
    from engine.domains.professional.finance.tools import FinTaxTool

    tool, context = FinTaxTool(), _context(services)
    out = _run(tool, {"action": "irpef", "inputs": {"total_income": 30000}}, context)
    assert not out.ok and "never assume one" in out.output
    out = _run(tool, {"action": "irpef", "year": 2027, "inputs": {"total_income": 30000}}, context)
    assert not out.ok and "no irpef table for tax year 2027" in out.output
    out = _run(tool, {"action": "checklist", "return_year": 2026}, context)           # the 730/2026 = tax year 2025
    assert out.ok and '"tax_year": 2025' in out.output
    out = _run(tool, {"action": "imu", "year": 2025, "inputs": {"category": "A/2", "rendita": 1000, "rate": 1.06,
                                                                 "colour": "red"}}, context)
    assert not out.ok and "unknown input(s) colour" in out.output
    out = _run(tool, {"action": "imu", "year": 2025, "inputs": '{"category": "A/2", "rendita": 1000, "rate": 1.06}'},
               context)
    assert out.ok and '"imu": 1780.8' in out.output
    assert '"rule": "isee"' in _run(tool, {"action": "tables"}, context).output


def test_budget_and_loan_exports_are_new_files(services, tmp_path):
    from engine.domains.professional.finance.tools import FinBudgetTool, FinLoanTool

    source = tmp_path / "movimenti.csv"
    source.write_text(ITALIAN_EXPORT, encoding="utf-8")
    context = _context(services)
    out = _run(FinBudgetTool(), {"action": "summary", "path": str(source)}, context)
    assert out.ok and '"money_in": 2500.0' in out.output
    assert '"period": "monthly"' in _run(FinBudgetTool(), {"action": "recurring", "path": str(source)},
                                         context).output
    first = _run(FinBudgetTool(), {"action": "export", "path": str(source)}, context).files[0]
    second = _run(FinBudgetTool(), {"action": "export", "path": str(source)}, context).files[0]
    assert first != second and first.parent == second.parent == context.workspace / "outputs"
    assert source.read_text(encoding="utf-8") == ITALIAN_EXPORT                   # the source untouched
    loan = _run(FinLoanTool(), {"action": "schedule", "export": True,
                                "inputs": {"principal": 100000, "annual_rate": 3, "years": 20}}, context)
    assert loan.ok and loan.files[0].suffix == ".csv" and len(loan.files[0].read_text().splitlines()) == 241
    assert '"schedule"' not in loan.output and "rows_all" not in loan.output
    assert not _run(FinBudgetTool(), {"action": "summary", "path": str(tmp_path / "none.csv")}, context).ok


def test_invest_tool(services):
    from engine.domains.professional.finance.tools import FinInvestTool

    context = _context(services)
    out = _run(FinInvestTool(), {"action": "capital_gains", "inputs": {"year": 2025, "gain": 1000}}, context)
    assert out.ok and '"tax": 260.0' in out.output
    out = _run(FinInvestTool(), {"action": "capital_gains", "inputs": {"year": 2031, "gain": 1000}}, context)
    assert not out.ok and "tax year 2031" in out.output
    out = _run(FinInvestTool(), {"action": "xirr", "inputs": {"flows": [{"date": "2021-01-01", "amount": -1000},
                                                                        {"date": "2022-01-01", "amount": 1100}]}},
               context)
    assert '"xirr_percent": 10.0' in out.output


def test_sensitive_paths_ask_first(services, tmp_path):
    from engine.domains.professional.finance.tools import FinBudgetTool

    context = _context(services)
    assert not FinBudgetTool().requires_confirmation({"path": str(tmp_path / "conto.csv")}, context)
    assert FinBudgetTool().requires_confirmation({"path": str(tmp_path / ".env")}, context)
