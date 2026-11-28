"""
The "Society & Culture" domain agent (engine/domains/humanities/society/agent.py, engine/domains/humanities/society/tools.py), all
mocked (saved fixtures, scripted model, no network):

  - declaration valid and built in; offered on its IT / EN triggers, the .opml format (attached or written) and
    "@society"; NOT on near-miss sentences with common words ("domani", "la Repubblica", "fan page", "strike");
  - ChatRunner, multi-turn: an unrelated turn byte-identical to domain agents off; a matching turn offers it with the
    same enum and turn note in every request; the next unrelated turn is back to identical;
  - a delegated run: its tools (no delegation), the playbook, the online services, a digest computed by news_digest
    from the fixture feeds (every feed declared online before the download, the failing source named);
  - dependencies: the missing messages per OS, strikes_calendar's .ics refused with the install hint when icalendar is
    missing; no contact when the online helper refuses;
  - access: a network user never gets the agent nor its main-loop tool; news_headlines keyword-only;
  - tools: articles (paywall respected, saved copy + history), strikes (.ics), media_check, sources (OPML export),
    personal (clear_history confirmed), news_share (always confirmed, outward, only to a paired channel);
  - Settings > News sources routes: owner only, edit, OPML import / export.
"""

from __future__ import annotations

import asyncio
import json
from datetime import date
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from tests.support.samples import society_samples as samples
from tests.unit.agents.chat.test_agents_turns import first_request, setup, stable, stable_without_summary, this_turn
from tests.unit.domains.framework.test_framework_on_demand import _enum, _requests, _turn, _whole
from tests.unit.agents.chat.test_workflow_examples import MODEL, call


@pytest.fixture()
def fixtures(monkeypatch):
    """The fixture feeds / pages instead of the network; returns the list of the URLs downloaded."""
    from engine.domains.humanities.society import fetch
    from engine.domains.humanities.society import tools as society_tools

    calls: list[str] = []
    download = samples.fake_download(calls)
    monkeypatch.setattr(fetch, "download", download)
    monkeypatch.setattr(society_tools, "download", download)
    fetch._recent.clear()
    return calls


@pytest.fixture(autouse=True)
def owner_area(request):
    """The owner's personal values, as config/settings.local.yaml gives them (D83: empty defaults for everyone)."""
    if "services" not in request.fixturenames:
        return
    society = request.getfixturevalue("services").settings.society
    society.local_area, society.region, society.province = "Bologna", "Emilia-Romagna", "Bologna"
    society.local_sources = [{"name": "Bologna in Diretta", "url": "https://www.bolognaindiretta.it/feed/"}]


def _context(services, conversation_id=None, restricted=False, interactive=True):
    from engine.tools.framework.base import ToolContext

    events = []

    async def emit(event):
        events.append(event)

    if conversation_id is None:
        conversation_id = services.conversations.create_conversation(model=MODEL)["id"]
    context = ToolContext(conversation_id=conversation_id, model_name=MODEL, services=services, emit=emit,
                          restricted=restricted, interactive=interactive, language="it")
    return context, events


def _run(tool_class, arguments, context):
    return asyncio.run(tool_class().run(arguments, context))


# --------------------------------------------------------------------------- #
# Declaration and offering
# --------------------------------------------------------------------------- #

def test_declaration_valid_and_built_in():
    from engine.domains.framework import registry
    from engine.domains.humanities.society.agent import AGENT

    assert "engine.domains.humanities.society.agent" in registry.BUILTIN_MODULES
    assert registry.validate(AGENT) == [] and registry.get("society") is AGENT
    assert AGENT.owner_only and AGENT.playbook
    assert not set(AGENT.auto_tools) & {"news_share", "news_sources", "news_personal"}   # never automatic
    assert {service.consent for service in AGENT.online} == {False}                 # public, anonymous reads
    assert all(d.licence and all(d.install.get(o) or d.install.get("any") for o in ("linux", "windows", "macos"))
               for d in AGENT.dependencies)


def _decide(text, files=None):
    from engine.domains.framework import on_demand
    from engine.domains.framework import registry

    async def broken(model, texts):                    # no embeddings: only the deterministic matches
        raise RuntimeError("no embedding model")

    services = SimpleNamespace(settings=SimpleNamespace(memory=SimpleNamespace(embedding_model="emb")),
                               ollama=SimpleNamespace(embed=broken))
    candidates = [c for c in registry.candidates(SimpleNamespace(agent=SimpleNamespace(domain_agents=True,
                                                                                         domain_agents_disabled=[])),
                                                 restricted=False) if c.name == "society"]
    return asyncio.run(on_demand.decide(services, candidates, text, files=files))


def test_offered_on_triggers_files_and_mention():
    from engine.domains.humanities.society.agent import AGENT

    for trigger in AGENT.triggers:
        if trigger.startswith("re:"):                    # a pattern, not a phrase: checked by the sentences below
            continue
        decision = _decide(f"per favore: {trigger}, grazie")
        assert decision.names == ["society"] and decision.offered[0].reason == "trigger", trigger
    for sentence in ("Fammi la RASSEGNA STAMPA di oggi", "ci sono scioperi dei treni lunedì?",
                     "give me a press review of today's newspapers", "is this a scam alert or a bufala?",
                     "cosa dice il Corriere della Sera sul Nobel?", "è una bufala la foto del lupo in centro?"):
        assert _decide(sentence).names == ["society"], sentence
    attached = _decide("import these", files=["my_feeds.OPML"])
    assert attached.offered[0].reason == "file"
    assert _decide("import ~/Downloads/subscriptions.opml please").offered[0].reason == "file"
    assert _decide("@society what's up?").offered[0].reason == "mention"


def test_not_offered_on_near_misses():
    for sentence in ("domani vado al mare con la famiglia", "il Presidente della Repubblica ha firmato",
                     "la Repubblica italiana è nata nel 1946", "update my facebook fan page cover",
                     "strike a balance between speed and memory", "what's new in python 3.13?",
                     "news.py has a bug in line 4", "write the headline of my CV", "read feeds.json",
                     "the story of my life", "corriere espresso per il pacco aziendale"):
        assert _decide(sentence).names == [], sentence


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def _with_delegation(services):
    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("search_code", "read_file", "write_file", "delegate_task")]
    return select


def test_unrelated_turns_byte_identical_relevant_turns_offered(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.tool_selector.select = _with_delegation(services)
    unrelated = "refactor calc.py so that average handles empty lists"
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
    assert "society" not in _enum(plain)

    for message, reason in (("fammi la rassegna stampa dei miei giornali", "trigger"),
                            ("import subscriptions.opml into my sources", "file"),
                            ("@society what's on in Bologna this weekend?", "mention")):
        start = len(seen)
        _turn(runner, fake, chat, message,
              scripts=[call("read_file", path="calc.py"), {"message": {"content": "Ok."}, "done": True}])
        requests = _requests(seen, start)
        assert len(requests) >= 2
        assert all("society" in _enum(r) for r in requests) and len({r["schemas"] for r in requests}) == 1
        # the turn note of THIS turn (an excerpt of an earlier turn recalled from the archive is not a turn note)
        notes = [[m["content"] for m in this_turn(r["messages"], message) if "## Agents available" in str(m.get("content"))
                  and not str(m.get("content")).startswith("[Recalled from earlier")] for r in requests]
        assert all(len(n) == 1 for n in notes) and len({n[0] for n in notes}) == 1
        assert "- society: domain agent (Society & Culture): news digests" in notes[0][0]
        run = runner.task_store.runs(chat["id"])[-1]
        decision = next(e for e in runner.task_store.events(run["id"]) if e.get("type") == "on_demand_agents")
        assert decision["offered"][0]["reason"] == reason

    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    after = first_request(seen, start)
    assert after["schemas"] == off["schemas"]
    assert stable_without_summary(after["messages"][0]["content"], *ids) == stable(off["messages"][0]["content"], *ids)


def test_network_user_never_gets_the_agent(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.tool_selector.select = _with_delegation(services)
    conversation = services.conversations.create_conversation(model=MODEL, user_id="lan-user")
    _turn(runner, fake, conversation, "fammi la rassegna stampa e il calendario scioperi", user_id="lan-user",
          restricted=True, computer_access=False)
    request = first_request(seen, 0)
    assert "society" not in json.dumps(request["messages"]) and "society" not in request["schemas"]


# --------------------------------------------------------------------------- #
# A delegated run
# --------------------------------------------------------------------------- #

def test_delegated_run_digest_computed_from_the_feeds(services, tmp_path, monkeypatch, fixtures):
    from engine.domains.framework import registry
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    registry.install(services)                                         # news_digest: "auto"
    services.settings.society.digest_hours = 0
    context, events = _context(services)
    start = len(seen)
    fake.scripts = [call("news_digest"), {"message": {"content": "Digest ready."}, "done": True}]
    report, _ = asyncio.run(run_specialist("society", "rassegna stampa di oggi", context))
    assert report == "Digest ready."
    # The request after the tool call (on the 8k test model a compaction side question may come in between)
    first, second = seen[start], next(c for c in seen[start + 1:] if any(m["role"] == "tool" for m in c["messages"]))
    assert {"news_digest", "news_compare", "news_article", "strikes_calendar", "media_check", "news_share",
            "news_sources", "news_personal", "web_search", "text_to_audio"} <= set(first["tools"])
    assert not {"delegate_task", "delegate_parallel", "find_tools"} & set(first["tools"])
    system = first["messages"][0]["content"]
    assert 'You are CarlEgid\'s "Society & Culture" agent' in system and "## Method (Society & Culture)" in system
    assert "## Online services" in system and "News feeds (the outlets you follow)" in system
    assert "## Tools on this computer" in system
    result = json.dumps(second["messages"], ensure_ascii=False)
    assert "3 outlets: Corriere della Sera, Domani, Il Fatto Quotidiano" in result
    assert "NOT READ: Fanpage (the site answered HTTP 403)" in result
    declared = [e.data for e in events if e.type == "status" and "Online: News feeds" in json.dumps(e.data)]
    assert len(declared) == 11 and len(fixtures) == 11                  # every feed declared, then downloaded
    assert not [e for e in events if e.type == "permission_request"]   # public reads: no dialog


def test_no_contact_when_the_online_helper_refuses(services, monkeypatch, fixtures):
    from engine.domains.framework import online
    from engine.domains.humanities.society.tools import NewsArticleTool, NewsHeadlinesTool, StrikesCalendarTool

    async def refuse(context, service, purpose=""):
        return f"{service.label}: refused"

    monkeypatch.setattr(online, "ensure_online", refuse)
    context, _ = _context(services)
    headlines = _run(NewsHeadlinesTool, {}, context)
    assert "no source read" in headlines.output and "Not read: Il Fatto Quotidiano (News feeds" in headlines.output
    assert not _run(StrikesCalendarTool, {}, context).ok
    assert not _run(NewsArticleTool, {"url": "https://www.corriere.it/x"}, context).ok
    assert fixtures == []                                               # nothing was downloaded


# --------------------------------------------------------------------------- #
# Dependencies
# --------------------------------------------------------------------------- #

def test_missing_messages_per_os_and_ics_refused_without_icalendar(services, monkeypatch, fixtures):
    from engine.domains.framework import dependencies
    from engine.domains.humanities.society.agent import AGENT
    from engine.domains.humanities.society.tools import StrikesCalendarTool

    for dep in AGENT.dependencies:
        for os_name in ("linux", "windows", "macos"):
            text = dependencies.missing_message(dep, os_name)
            assert text.startswith(f"{dep.label} is not installed: ask the user to install it")
            assert dependencies.install_command(dep, os_name) in text and "Do not install it yourself" in text
            assert dependencies.applies(dep, os_name)                    # cross-platform tools on every OS
    assert "winget install JohnMacFarlane.Pandoc" in dependencies.missing_message(AGENT.dependencies[4], "windows")
    dependencies.clear_cache()
    monkeypatch.setattr(dependencies, "_engine_module", lambda name: name != "icalendar")
    context, _ = _context(services)
    result = _run(StrikesCalendarTool, {"save_ics": True}, context)
    dependencies.clear_cache()
    assert not result.ok and "icalendar is not installed: ask the user to install it" in result.output
    assert fixtures == []                                               # refused before any contact


# --------------------------------------------------------------------------- #
# Main-loop tool and access
# --------------------------------------------------------------------------- #

def test_headlines_keyword_only_owner_only(services, fixtures):
    from engine.domains.framework import registry
    from engine.tools.framework.access_guard import check_restricted_call
    from engine.domains.humanities.society.tools import NewsHeadlinesTool

    registry.install(services)
    tool = services.tools.get("news_headlines")
    assert tool is not None and tool.keyword_only and tool.owner_only
    selector = services.tool_selector
    assert selector._optional_keyword_tools("quali sono le ultime notizie?") == ["news_headlines"]
    assert selector._optional_keyword_tools("today's headlines please") == ["news_headlines"]
    assert selector._optional_keyword_tools("what is the weather?") == []
    assert services.permissions.policy_for("news_headlines") == "auto"
    network, _ = _context(services, restricted=True)
    refusal = asyncio.run(check_restricted_call(tool, {}, network))
    assert refusal and "reserved to the owner" in refusal
    context, _ = _context(services)
    services.settings.society.digest_hours = 0
    output = _run(NewsHeadlinesTool, {"limit": 3}, context).output
    assert output.count("\n- ") + output.startswith("- ") <= 3 and "Nobel per la Pace" in output
    assert "Not read: " in output and "Fanpage (the site answered HTTP 403)" in output
    only = _run(NewsHeadlinesTool, {"source": "bologna in diretta"}, context).output
    assert "via Rizzoli" in only and "Nobel" not in only


# --------------------------------------------------------------------------- #
# The other tools
# --------------------------------------------------------------------------- #

def test_article_tool_respects_the_paywall_and_saves(services, fixtures):
    from engine.domains.humanities.society.tools import NewsArticleTool, personal_store

    context, _ = _context(services)
    locked = _run(NewsArticleTool, {"url": "https://www.corriere.it/esteri/analisi-riservata.shtml", "save": True},
                  context)
    assert locked.ok and "SECRET" not in locked.output and "PAYWALL" in locked.output
    assert "SECRET" not in locked.files[0].read_text(encoding="utf-8")
    free = _run(NewsArticleTool, {"url": samples.FREE_ARTICLE and
                                  "https://www.ilfattoquotidiano.it/2026/10/10/nobel-pace-pillay-sanzioni-usa-corte-penale/1001/"},
                context)
    assert "Navi Pillay ha definito le sanzioni" in free.output and not free.files
    data = personal_store(services).snapshot()
    assert [e["title"] for e in data["reading_list"]] == ["Analisi: cosa cambia per la Corte"]
    assert len(data["history"]) == 2
    services.settings.society.reading_history = False
    _run(NewsArticleTool, {"url": "https://www.corriere.it/esteri/analisi-riservata.shtml"}, context)
    assert len(personal_store(services).snapshot()["history"]) == 2


def test_compare_and_strikes_tools(services, monkeypatch, fixtures):
    from engine.formats.pim.ics import has_icalendar
    from engine.domains.humanities.society import strikes
    from engine.domains.humanities.society.tools import NewsCompareTool, NewsDigestTool, StrikesCalendarTool

    services.settings.society.digest_hours = 0
    context, _ = _context(services)
    digest = _run(NewsDigestTool, {"save": ["json", "spoken"]}, context)
    assert [p.suffix for p in digest.files] == [".json", ".txt"]
    downloaded = len(fixtures)
    listing = _run(NewsCompareTool, {}, context).output
    assert listing.startswith("1. ") and "Corriere della Sera, Domani, Il Fatto Quotidiano" in listing
    compared = _run(NewsCompareTool, {"story": 1}, context).output
    assert "numbers given: 120" in compared and "Not read (cannot be compared): Fanpage" in compared
    assert len(fixtures) == downloaded                                   # the digest's items are reused
    alone = _run(NewsCompareTool, {"query": "Fiorentina Napoli"}, context).output
    assert "Only ONE outlet" in alone

    monkeypatch.setattr(strikes, "today", lambda: date(2026, 10, 10))
    result = _run(StrikesCalendarTool, {"save_ics": has_icalendar()}, context)
    assert "PERSONALE AUTOLINEE TOSCANE BOLOGNA" in result.output and "PERSONALE GRUPPO FS" in result.output
    assert "AMTAB" not in result.output and "COBAS SCUOLA" not in result.output    # Bari; after 30 days
    if has_icalendar():
        assert result.files and result.files[0].read_bytes().startswith(b"BEGIN:VCALENDAR")
    everywhere = _run(StrikesCalendarTool, {"all": True, "days": 60}, context).output
    assert "AMTAB" in everywhere and "COBAS SCUOLA" in everywhere


def test_media_sources_and_personal_tools(services, tmp_path):
    from engine.domains.humanities.society.tools import MediaCheckTool, NewsPersonalTool, NewsSourcesTool

    context, _ = _context(services)
    scam = _run(MediaCheckTool, {"kind": "message", "text": "Ciao mamma, ho cambiato numero: fammi una ricarica"},
                context).output
    assert "risk signals: HIGH" in scam and "not proof" in scam
    opml = tmp_path / "feeds.opml"
    opml.write_text(samples.OPML, encoding="utf-8")
    imported = _run(NewsSourcesTool, {"action": "import_opml", "path": str(opml)}, context)
    assert "Imported 2 new source(s) of 3" in imported.output and opml.exists()
    exported = _run(NewsSourcesTool, {"action": "export_opml"}, context)
    assert exported.files[0].suffix == ".opml" and "Il Tirreno Bologna" in exported.files[0].read_text(encoding="utf-8")
    assert "Removed from the list: Il Tirreno Bologna" in _run(NewsSourcesTool, {"action": "remove",
                                                                                "name": "Il Tirreno Bologna"}, context).output
    assert opml.exists()                                                # a source is a list entry, never a file
    tool = NewsPersonalTool()
    assert tool.requires_confirmation({"action": "clear_history"}, context)
    assert not tool.requires_confirmation({"action": "follow", "value": "sport"}, context)
    assert _run(NewsPersonalTool, {"action": "follow", "value": "sport"}, context).output == "follow topic: Sport"
    assert "Followed topics: Sport" in _run(NewsPersonalTool, {"action": "show"}, context).output


class _Adapter:
    label = "Telegram"

    def __init__(self, paired=True):
        self.sent = []
        self.paired = paired

    def load_state(self):
        return SimpleNamespace(paired=self.paired)

    def address(self, state):
        return 42 if state.paired else None

    async def send(self, address, text):
        self.sent.append((address, text))


def test_share_always_confirmed_and_only_to_a_paired_channel(services):
    from engine.domains.humanities.society.tools import NewsShareTool

    context, _ = _context(services)
    tool = NewsShareTool()
    assert tool.requires_confirmation({"channel": "telegram", "text": "x"}, context)
    assert tool.remote_destination({"channel": "telegram"}, context) == "channel telegram"
    assert not tool.read_only and tool.outward
    adapter = _Adapter()
    services.channels = SimpleNamespace(get=lambda name: adapter if name == "telegram" else None)
    assert _run(NewsShareTool, {"channel": "telegram", "text": "Rassegna"}, context).output.startswith("Sent to Telegram")
    assert adapter.sent == [(42, "Rassegna")]
    assert not _run(NewsShareTool, {"channel": "discord", "text": "x"}, context).ok
    outside = context.workspace / "secret.txt"
    outside.write_text("private", encoding="utf-8")
    assert not _run(NewsShareTool, {"channel": "telegram", "path": str(outside)}, context).ok
    adapter.paired = False
    assert "not paired" in _run(NewsShareTool, {"channel": "telegram", "text": "x"}, context).output
    assert len(adapter.sent) == 1


# --------------------------------------------------------------------------- #
# Settings > News sources
# --------------------------------------------------------------------------- #

def test_routes_owner_only_edit_and_opml(isolated_settings):
    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        network = TestClient(app, client=("192.168.1.50", 50000))
        for method, path in (("get", "/api/society/sources"), ("get", "/api/society/sources/opml"),
                             ("post", "/api/society/sources/reset")):
            assert getattr(network, method)(path).status_code in (401, 403)
        assert network.put("/api/society/sources", json={"sources": []}).status_code in (401, 403)
        listing = local.get("/api/society/sources").json()["sources"]
        assert len(listing) == 10                       # D83: no local source by default
        listing[0]["enabled"] = False
        saved = local.put("/api/society/sources", json={"sources": listing[1:] + listing[:1]}).json()["sources"]
        assert saved[-1]["name"] == "Il Fatto Quotidiano" and saved[-1]["enabled"] is False
        bad = local.put("/api/society/sources", json={"sources": [{"name": "x", "url": "file:///etc/passwd"}]})
        assert bad.status_code == 400
        imported = local.post("/api/society/sources/opml", json={"opml": samples.OPML}).json()
        assert imported["added"] == ["ANSA - Top news", "Il Tirreno Bologna"] and imported["in_file"] == 3
        exported = local.get("/api/society/sources/opml")
        assert exported.headers["content-type"].startswith("text/x-opml") and "Il Tirreno Bologna" in exported.text
        assert len(local.post("/api/society/sources/reset").json()["sources"]) == 10
