"""
The Legal domain agent in the framework (engine/domains/professional/legal/agent.py, engine/domains/professional/legal/tools.py):

  - the declaration is valid and built in; offered on its Italian / English triggers, its file formats and "@legal";
    near-miss sentences with everyday words ("legge", "contratto", "ricorso", "disdetta") are not offered;
  - ChatRunner, multi-turn: an unrelated turn is byte-identical to agent.domain_agents off; a matching turn offers it
    with the same enum and turn note in every request; the next unrelated turn is back to identical;
  - network users: never offered, never run, the main-loop legal_deadline refused;
  - legal_deadline is keyword-only (its words, never a semantic extra) and "auto";
  - a delegated run: its own tools (no delegation), the playbook with the scope line, a computed tool result;
  - the claim check: a report citing an article no tool returned is not accepted and gets one retry;
  - dependencies: the install command per OS; a letter without python-docx is written as .txt with the hint;
  - Normattiva / EUR-Lex: declared (status line) before the contact, only the act's address is requested, the
    version at a date in the address, the citation line in the result;
  - contract review marks the chat as confidential and masks identifiers; letters are new files, never overwritten.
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
    return registry.get("legal")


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

    assert "engine.domains.professional.legal.agent" in registry.BUILTIN_MODULES
    assert list(registry.BUILTIN_MODULES) == sorted(registry.BUILTIN_MODULES)
    agent = _agent()
    assert agent is not None and registry.validate(agent) == [] and agent.owner_only
    assert agent.boundary and agent.report_check is not None
    tools = {factory().name: factory() for factory in agent.agent_tools + agent.main_tools}
    assert set(agent.auto_tools) == set(tools) - {"legal_letter"}             # the letter writes: not in auto_tools
    assert all(tool.owner_only for tool in tools.values())
    assert all(tools[name].read_only for name in agent.auto_tools)
    assert tools["legal_contract_review"].reads_external_files and tools["legal_source"].reads_external_files
    assert all(not s.consent for s in agent.online) and {s.key for s in agent.online} == {"normattiva", "eurlex"}
    assert len(agent.description) < 160 and len(agent.tools) + len(agent.agent_tools) <= 20


def _decide(text, files=None):
    from engine.domains.framework import registry
    from engine.domains.framework.on_demand import decide

    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=[]))
    candidates = [c for c in registry.candidates(settings, restricted=False) if c.name == "legal"]

    async def broken(model, texts):
        raise RuntimeError("no embedding model: only the deterministic matches")

    services = SimpleNamespace(settings=SimpleNamespace(memory=SimpleNamespace(embedding_model="emb")),
                               ollama=SimpleNamespace(embed=broken))
    return asyncio.run(decide(services, candidates, text, files=files))


@pytest.mark.parametrize("text", [
    "controlla il mio contratto di locazione", "scrivi una diffida ad adempiere", "prepara la messa in mora",
    "qual è il termine di prescrizione?", "opposizione al decreto ingiuntivo", "come calcolo il TFR?",
    "ci sono clausole vessatorie?", "leggimi l'art. 1453 c.c.", "il testo vigente del codice del consumo",
    "review my lease agreement", "write a subject access request", "what is the statute of limitations?",
    "compute my severance pay", "draft a cease and desist letter", "is it legal to record a call?",
    "how does the right of withdrawal work?"])
def test_offered_on_triggers(text):
    assert [(o.name, o.reason) for o in _decide(text).offered] == [("legal", "trigger")]


def test_every_declared_trigger_offers_it():
    for trigger in _agent().triggers:
        if trigger.startswith("re:"):
            continue
        decision = _decide(f"una domanda / a question: {trigger} today?")
        assert [o.name for o in decision.offered] == ["legal"], trigger
    assert _decide("serve il TFR").offered and not _decide("serve il tfr").offered      # acronym case-sensitive


def test_offered_on_files_and_mention():
    assert _decide("what is in this file?", files=["legge.akn"]).offered[0].reason == "file"
    assert _decide("check it", files=["contratto.pdf.p7m"]).offered[0].reason == "file"
    assert _decide("open the receipt", files=["daticert.xml"]).offered[0].reason == "file"
    assert _decide("@legal hello").offered[0].reason == "mention"


@pytest.mark.parametrize("text", [
    "la legge di gravità spiega le maree", "ho firmato il contratto del telefono", "studio legale a Milano",
    "the contract of the football player was renewed", "il ricorso alla forza non è mai giustificato",
    "ho fatto la disdetta di Netflix ieri", "the law of large numbers in statistics",
    "questa clausola potrebbe ledere i miei diritti", "read the file and summarise it", "serve il tfr"])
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
    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"legal"})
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
    assert "legal" not in _enum(plain)

    for message, reason in (("controlla il mio contratto di locazione", "trigger"),
                            ("verifica contratto.pdf.p7m", "file"),
                            ("@legal what is a diffida?", "mention")):
        start = len(seen)
        _turn(runner, fake, chat, message,
              scripts=[call("read_file", path="calc.py"), {"message": {"content": "Ok."}, "done": True}])
        requests = _requests(seen, start)
        assert len(requests) >= 2
        assert all("legal" in _enum(r) for r in requests) and len({r["schemas"] for r in requests}) == 1
        notes = [[m["content"] for m in r["messages"] if "## Agents available" in str(m.get("content"))]
                 for r in requests]
        assert all(n for n in notes) and len({n[-1] for n in notes}) == 1 and message in notes[0][-1]
        assert "- legal: domain agent (Legal): Italian law for everyday needs" in notes[0][-1]
        run = runner.task_store.runs(chat["id"])[-1]
        decision = next(e for e in runner.task_store.events(run["id"]) if e.get("type") == "on_demand_agents")
        assert decision["offered"][0]["name"] == "legal" and decision["offered"][0]["reason"] == reason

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
    _turn(runner, fake, conversation, "controlla il contratto di locazione e la scadenza del termine",
          user_id="lan-user", restricted=True, computer_access=False)
    request = first_request(seen, 0)
    assert "domain agent (Legal" not in json.dumps(request["messages"]) and '"legal"' not in request["schemas"]
    assert "legal_deadline" not in request["schemas"]
    registry.install(services)
    tool = services.tools.get("legal_deadline")
    assert tool.keyword_only and tool.owner_only
    network = _context(services, "c", restricted=True)
    assert "reserved to the owner" in asyncio.run(check_restricted_call(tool, {}, network))
    report, _ = asyncio.run(run_specialist("legal", "review my lease", _context(services, restricted=True)))
    assert report.startswith("Unknown agent")


def test_main_loop_tool_keyword_only(services):
    from engine.domains.framework import registry

    registry.install(services)
    selector = services.tool_selector
    assert selector._keyword_only("legal_deadline")
    for text in ("calcola la scadenza del termine per l'appello", "come funziona la sospensione feriale?",
                 "termine per impugnare la sentenza", "what is the appeal deadline?", "calcolare il termine"):
        assert "legal_deadline" in selector._optional_keyword_tools(text.lower()), text
    for text in ("what is the weather?", "the project deadline is friday", "il termine della partita",
                 "review this pull request"):
        assert "legal_deadline" not in selector._optional_keyword_tools(text.lower()), text
    assert services.permissions.policy_for("legal_deadline") == "auto"
    assert services.permissions.policy_for("legal_contract_review") == "auto"


# --------------------------------------------------------------------------- #
# A delegated run and the claim check
# --------------------------------------------------------------------------- #

def test_delegated_run_tools_playbook_and_computed_result(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    context = _context(services)
    registry_install(services)
    start = len(seen)
    fake.scripts = [call("legal_deadline", start="2026-07-20", amount=30),
                    {"message": {"content": "The deadline is 21 September 2026."}, "done": True}]
    report, _ = asyncio.run(run_specialist("legal", "when does a 30-day term from 20 July 2026 expire?", context))
    assert report == "The deadline is 21 September 2026."
    # The request after the tool call (on the 8k test model a compaction side question may come in between)
    first, second = seen[start], next(c for c in seen[start + 1:] if any(m["role"] == "tool" for m in c["messages"]))
    tools = set(first["tools"])
    assert {"legal_source", "legal_contract_review", "legal_letter", "legal_employment", "legal_deadline",
            "legislation", "word_revisions", "digital_signature", "pec_mail"} <= tools
    assert not tools & {"delegate_task", "delegate_parallel", "find_tools"}
    system = first["messages"][0]["content"]
    assert 'You are CarlEgid\'s "Legal" agent' in system and "## Method (Legal)" in system
    assert "Cite only what a tool returned" in system and "Normattiva (online)" in system
    assert "Your scope: Italian and EU law" in system
    result = json.dumps(second["messages"], ensure_ascii=False)
    assert "Deadline: 2026-09-21 (Monday)" in result and "not legal advice" in result


def registry_install(services):
    from engine.domains.framework import registry
    registry.install(services)


def test_claim_check_rejects_an_uncited_article_and_retries(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist_outcome
    from tests.unit.agents.delegation.test_delegation import _context as delegation_context
    from tests.unit.agents.delegation.test_delegation import _turn_state

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    registry_install(services)
    turn = _turn_state(effort="normal", request_text="quando scade il termine?", attachments=[], earlier=[])
    fake.scripts = [call("legal_deadline", start="2026-07-20", amount=30),
                    {"message": {"content": "Scade il 21/09/2026 (art. 155 c.p.c.; art. 1455 c.c.)."}, "done": True},
                    {"message": {"content": "Scade il 21/09/2026 (art. 155 c.p.c.)."}, "done": True}]
    start = len(seen)
    outcome = asyncio.run(run_specialist_outcome("legal", "30 days from 2026-07-20: when?",
                                                 delegation_context(services, project, turn), accept=True))
    notes = json.dumps([item["messages"] for item in seen[start:]], ensure_ascii=False)
    assert "[Acceptance check of your work" in notes and "art. 1455 c.c." in notes
    assert outcome.retried and outcome.accepted is True and outcome.report.endswith("(art. 155 c.p.c.).")


def test_claim_check_failure_is_reported_when_not_fixed(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist_outcome
    from tests.unit.agents.delegation.test_delegation import _context as delegation_context
    from tests.unit.agents.delegation.test_delegation import _turn_state

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    turn = _turn_state(effort="fast", request_text="x", attachments=[], earlier=[])
    fake.scripts = [{"message": {"content": "Per l'art. 2043 c.c. hai diritto al risarcimento."}, "done": True}]
    outcome = asyncio.run(run_specialist_outcome("legal", "posso chiedere i danni?",
                                                 delegation_context(services, project, turn, effort="fast"),
                                                 accept=True))
    assert outcome.accepted is False and not outcome.retried
    assert any("art. 2043 c.c." in p for p in outcome.problems)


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
    assert "pip install python-docx" in dependencies.install_command(deps["python_docx"], "windows")


def test_letter_without_python_docx_is_written_as_txt(services, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.professional.legal.tools import LegalLetterTool

    monkeypatch.setattr(dependencies, "_engine_module", lambda name: False)
    context = _context(services)
    out = _run(LegalLetterTool(), {"kind": "messa_in_mora", "fields": {"mittente": "Mario", "importo": "1.200"}},
               context)
    assert out.ok and out.files[0].suffix == ".txt" and "python-docx is not installed" in out.output
    assert "art. 1219 c.c." in out.files[0].read_text(encoding="utf-8")


def test_letters_are_new_files_and_mark_the_chat(services):
    from engine.security.privacy.sensitive import sensitive_categories
    from engine.domains.professional.legal.tools import LegalLetterTool

    context = _context(services)
    tool = LegalLetterTool()
    first = _run(tool, {"kind": "gdpr_accesso", "fields": {"mittente": "Ann"}, "language": "en"}, context)
    second = _run(tool, {"kind": "gdpr_accesso", "fields": {"mittente": "Ann"}, "language": "en"}, context)
    assert first.ok and second.ok and first.files[0] != second.files[0]
    assert first.files[0].parent == context.workspace / "outputs" and first.files[0].suffix == ".docx"
    assert "Fields still to complete" in first.output and "Article 15" in first.output
    assert "legal" in sensitive_categories(context)
    assert not tool.read_only and not _run(tool, {"kind": "eviction"}, context).ok


# --------------------------------------------------------------------------- #
# Online sources
# --------------------------------------------------------------------------- #

PAGE = ("<html><body><h1>Codice civile</h1><p>Art. 1453</p><p>Risolubilità del contratto per inadempimento</p>"
        "<p>Nei contratti con prestazioni corrispettive...</p><p>Art. 1454</p><p>Diffida ad adempiere</p>"
        "</body></html>")


def test_normattiva_declared_then_read_at_a_date(services, monkeypatch):
    from engine.domains.professional.legal import sources
    from engine.domains.professional.legal.tools import LegalSourceTool

    urls = []

    def handler(request):
        urls.append(str(request.url))
        return httpx.Response(200, text=PAGE, headers={"content-type": "text/html; charset=utf-8"})

    monkeypatch.setattr(sources, "TRANSPORT", httpx.MockTransport(handler))
    events = []
    out = _run(LegalSourceTool(), {"source": "normattiva", "act": "codice civile", "article": "1453",
                                   "date": "2020-01-01"}, _context(services, interactive=False, events=events))
    assert out.ok and len(urls) == 1
    assert "urn:nir:stato:regio.decreto:1942-03-16;262~art1453!vig=2020-01-01" in urls[0]
    assert "Source: Codice civile — art. 1453 c.c. — version in force on 2020-01-01" in out.output
    assert "Nei contratti" in out.output and "Diffida ad adempiere" not in out.output
    declared = json.dumps([getattr(e, "data", {}) for e in events], default=str, ensure_ascii=False)
    assert "Normattiva (online)" in declared
    missing = _run(LegalSourceTool(), {"source": "normattiva", "act": "codice civile", "article": "9999"},
                   _context(services))
    assert missing.ok and "was not isolated" in missing.output and "art. 9999" not in missing.output.split("\n")[0]


def test_eurlex_and_bad_requests_contact_nothing(services, monkeypatch):
    from engine.domains.professional.legal import sources
    from engine.domains.professional.legal.tools import LegalSourceTool

    urls = []

    def handler(request):
        urls.append(str(request.url))
        return httpx.Response(200, text="<html><p>Articolo 15</p><p>Diritto di accesso</p><p>Articolo 16</p></html>",
                              headers={"content-type": "text/html"})

    monkeypatch.setattr(sources, "TRANSPORT", httpx.MockTransport(handler))
    out = _run(LegalSourceTool(), {"source": "eurlex", "act": "gdpr", "article": "15"}, _context(services))
    assert out.ok and urls == ["https://eur-lex.europa.eu/legal-content/IT/TXT/?uri=CELEX:32016R0679"]
    assert "Diritto di accesso" in out.output and "art. 15 Reg. (UE) 2016/679 (GDPR)" in out.output
    assert not _run(LegalSourceTool(), {"source": "normattiva", "kind": "editto", "act_date": "1800-01-01"},
                    _context(services)).ok
    assert not _run(LegalSourceTool(), {"source": "gazzetta"}, _context(services)).ok
    assert len(urls) == 1


def test_local_versions_at_a_date(services, tmp_path):
    from engine.domains.professional.legal.tools import LegalSourceTool
    from tests.support.samples.legislation_samples import akn

    old, new = tmp_path / "v2020.xml", tmp_path / "v2023.xml"
    old.write_text(akn("2020-03-01", "Testo originale."), encoding="utf-8")
    new.write_text(akn("2023-01-15", "Testo modificato."), encoding="utf-8")
    out = _run(LegalSourceTool(), {"source": "local", "paths": [str(new), str(old)], "date": "2021-05-05",
                                   "article": "2"}, _context(services))
    assert out.ok and "v2020.xml" in out.output and "Testo originale" in out.output
    assert "the one in force on 2021-05-05" in out.output


# --------------------------------------------------------------------------- #
# Contracts, deadlines, employment through the tools
# --------------------------------------------------------------------------- #

def test_contract_review_masks_and_marks_confidential(services, tmp_path):
    from engine.security.privacy.sensitive import sensitive_categories
    from engine.domains.professional.legal.tools import LegalContractReviewTool
    from tests.unit.domains.professional.legal.test_legal_engine import LEASE

    contract = tmp_path / "contratto_affitto.txt"
    contract.write_text(LEASE + "Codice fiscale del conduttore: BNCNNA80A41F205X\n", encoding="utf-8")
    context = _context(services)
    out = _run(LegalContractReviewTool(), {"path": str(contract), "contract_type": "rent_4_4"}, context)
    assert out.ok and "OUTSIDE THE LIMIT" in out.output and "not legal advice" in out.output
    assert "BNCNNA80A41F205X" not in out.output
    assert "legal" in sensitive_categories(context)
    assert contract.read_text(encoding="utf-8").startswith("CONTRATTO")                 # untouched
    assert not _run(LegalContractReviewTool(), {"path": str(tmp_path / "none.txt"), "contract_type": "rent_4_4"},
                    context).ok


def test_deadline_and_employment_tools(services):
    from engine.domains.professional.legal.tools import LegalDeadlineTool, LegalEmploymentTool

    context = _context(services)
    out = _run(LegalDeadlineTool(), {"start": "2026-08-10", "amount": 40, "matter": "lavoro"}, context)
    assert out.ok and "Deadline: 2026-10-12" in out.output and "labour" in out.output
    assert not _run(LegalDeadlineTool(), {"start": "domani", "amount": 3}, context).ok
    tfr = _run(LegalEmploymentTool(), {"action": "tfr", "years": [{"year": 2024, "pay": 27000}]}, context)
    assert tfr.ok and '"gross_tfr": 1865.0' in tfr.output
    notice = _run(LegalEmploymentTool(), {"action": "notice", "received": "2026-10-11", "level": "4",
                                          "seniority_years": 6, "monthly_pay": 2600,
                                          "table": [{"level": "4", "min_years": 0, "max_years": 5, "days": 15},
                                                    {"level": "4", "min_years": 5, "days": 20}]}, context)
    assert notice.ok and '"last_day": "2026-10-31"' in notice.output and '"indemnity_in_lieu": 2000.0' in notice.output
