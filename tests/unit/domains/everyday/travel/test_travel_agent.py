"""
The "Travel & Shopping" domain agent in the framework (engine/domains/everyday/travel/agent.py,
engine/domains/everyday/travel/tools/):

  - the declaration is valid and built in; offered on its Italian / English triggers, its file formats and
    "@travel"; everyday sentences about trains, flights, prices and hotels are not offered;
  - ChatRunner, multi-turn: an unrelated turn is byte-identical to agent.domain_agents off; a matching turn offers it
    with the same enum and turn note in every request; the next unrelated turn is back to identical;
  - network users: never offered, never run;
  - a delegated run: its own tools (its browser replaces the main one, no delegation), the playbook, a computed
    tool result;
  - dependencies: the install command per OS; a ticket picture says "not installed" without a decoder;
  - the agent's browser: no contact before the user's OK for the site (asked per site, refused unattended, a redirect
    to another site asks again), official pages declared without a dialog, payment / final purchase / login STOP even
    when the user would confirm, the checkout step is confirmed, card data never typed even when the user wrote it,
    the pages shown are recorded so prices can be checked; a price watch records only a confirmed price;
  - the trip tool: imports a pass and a mail, exports a NEW .ics / .pkpass (never overwrites), archives.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from engine.security.permissions.permission_manager import ALLOW_ONCE, CONFIRM_DESTRUCTIVE, DENY
from tests.unit.agents.chat.test_agents_turns import first_request, setup, stable, stable_without_summary, this_turn
from tests.unit.integrations.browser.test_browser_agent import FakePage, Harness, el, offline_dns  # noqa: F401  (autouse fixture)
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
    return registry.get("travel")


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
    from engine.domains.everyday.travel.tools import TravelBrowserTool

    assert "engine.domains.everyday.travel.agent" in registry.BUILTIN_MODULES
    assert list(registry.BUILTIN_MODULES) == sorted(registry.BUILTIN_MODULES)
    agent = _agent()
    assert agent is not None and registry.validate(agent) == [] and agent.owner_only and agent.boundary
    tools = {factory().name: factory() for factory in agent.agent_tools}
    assert isinstance(tools["browser"], TravelBrowserTool) and "browser" not in agent.tools
    assert all(tools[name].read_only for name in agent.auto_tools)
    assert not {"travel_trip", "travel_watch", "browser"} & set(agent.auto_tools)
    assert all(tools[name].owner_only for name in tools if name.startswith("travel_"))
    assert any(s.consent for s in agent.online) and len(agent.description) < 400
    assert len(agent.tools) + len(agent.agent_tools) <= 40


def _decide(text, files=None):
    from engine.domains.framework import registry
    from engine.domains.framework.on_demand import decide

    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=[]))
    candidates = [c for c in registry.candidates(settings, restricted=False) if c.name == "travel"]

    async def broken(model, texts):
        raise RuntimeError("no embedding model: only the deterministic matches")

    services = SimpleNamespace(settings=SimpleNamespace(memory=SimpleNamespace(embedding_model="emb")),
                               ollama=SimpleNamespace(embed=broken))
    return asyncio.run(decide(services, candidates, text, files=files))


@pytest.mark.parametrize("text", [
    "organizzami un viaggio di 5 giorni a Vienna", "cosa mettere in valigia per la montagna?",
    "confronta i prezzi di questa lavatrice", "avvisami quando il prezzo scende", "orari dei treni da Bologna a Pisa",
    "mi serve l'ESTA?", "leggi la carta d'imbarco", "noleggio auto a Cagliari", "plan a trip to Japan",
    "make a packing list", "compare prices of these headphones", "set a price alert", "cheap flights to Rome",
    "do I need ETIAS?", "what is the bus timetable to the airport?", "read my boarding pass"])
def test_offered_on_triggers(text):
    assert [(o.name, o.reason) for o in _decide(text).offered] == [("travel", "trigger")]


def test_every_declared_trigger_offers_it():
    import re

    for trigger in _agent().triggers:
        if trigger.startswith("re:"):
            word = re.sub(r"\(\?-i:|\\b|\)", "", trigger[3:])
            sample = f"a question about {word} today"
        else:
            sample = f"una domanda / a question: {trigger.upper()} today?"
        assert [o.name for o in _decide(sample).offered] == ["travel"], trigger


def test_acronyms_are_case_sensitive():
    assert _decide("esta sera vado al cinema").offered == []                  # Spanish "esta", Italian-like text
    assert _decide("do I need an ESTA?").offered[0].name == "travel"


def test_offered_on_files_and_mention():
    assert _decide("what is this?", files=["ryanair.pkpass"]).offered[0].reason == "file"
    assert _decide("read it", files=["gtfs_cttnord.zip"]).offered[0].reason == "file"
    assert _decide("open boarding_pass_FR8823.pdf").offered[0].reason == "file"
    assert _decide("@travel hello").offered[0].reason == "mention"
    assert _decide("read it", files=["notes.pdf", "data.zip", "mail.eml"]).offered == []


@pytest.mark.parametrize("text", [
    "il treno è in ritardo di dieci minuti", "my flight to Paris was delayed", "ho preso l'aereo per Londra ieri",
    "send me the brochure of the hotel", "the price of bread went up", "il prezzo della benzina è salito",
    "ho fatto un bel viaggio", "we had a great trip", "the hotel was nice", "domani vado in vacanza",
    "check out this cool video", "my wallet is empty", "packing the boxes for the move", "ci vediamo in stazione",
    "che tempo fa domani a Bologna?", "ci sono scioperi dei treni in Emilia-Romagna?"])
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
    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"travel"})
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
    assert "travel" not in _enum(plain)

    for message, reason in (("organizzami un viaggio a Vienna con la lista bagagli", "trigger"),
                            ("open ryanair.pkpass and add it to my trip", "file"),
                            ("@travel find me a hotel", "mention")):
        start = len(seen)
        _turn(runner, fake, chat, message,
              scripts=[call("read_file", path="calc.py"), {"message": {"content": "Ok."}, "done": True}])
        requests = _requests(seen, start)
        assert len(requests) >= 2
        assert all("travel" in _enum(r) for r in requests) and len({r["schemas"] for r in requests}) == 1
        notes = [[m["content"] for m in r["messages"] if "## Agents available" in str(m.get("content"))]
                 for r in requests]
        assert all(n for n in notes) and len({n[-1] for n in notes}) == 1 and message in notes[0][-1]
        assert "- travel: domain agent (Travel & Shopping): travel planner" in notes[0][-1]
        run = runner.task_store.runs(chat["id"])[-1]
        decision = next(e for e in runner.task_store.events(run["id"]) if e.get("type") == "on_demand_agents")
        assert decision["offered"][0]["name"] == "travel" and decision["offered"][0]["reason"] == reason

    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    after = first_request(seen, start)
    assert after["schemas"] == off["schemas"]
    assert stable_without_summary(after["messages"][0]["content"], *ids) == stable(off["messages"][0]["content"], *ids)
    assert "Agents available for this request" not in json.dumps(this_turn(after["messages"], unrelated))


def test_network_user_never_gets_the_agent(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.tool_selector.select = _with_delegation(services)
    conversation = services.conversations.create_conversation(model=MODEL, user_id="lan-user")
    _turn(runner, fake, conversation, "organizzami un viaggio e confronta i prezzi dei voli", user_id="lan-user",
          restricted=True, computer_access=False)
    request = first_request(seen, 0)
    assert "domain agent (Travel" not in json.dumps(request["messages"]) and '"travel"' not in request["schemas"]
    report, _ = asyncio.run(run_specialist("travel", "plan a trip", _context(services, restricted=True)))
    assert report.startswith("Unknown agent")


# --------------------------------------------------------------------------- #
# A delegated run
# --------------------------------------------------------------------------- #

def test_delegated_run_tools_playbook_and_computed_result(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    context = _context(services)
    start = len(seen)
    fake.scripts = [call("travel_documents", action="passport", expiry="2027-03-01", entry="2026-12-03",
                         departure="2026-12-10", rule="schengen", issued="2020-05-01"),
                    {"message": {"content": "Your passport is too short."}, "done": True}]
    report, _ = asyncio.run(run_specialist("travel", "is my passport fine for Schengen?", context))
    assert report == "Your passport is too short."
    # The request after the tool call (on the 8k test model a compaction side question may come in between)
    first, second = seen[start], next(c for c in seen[start + 1:] if any(m["role"] == "tool" for m in c["messages"]))
    tools = set(first["tools"])
    assert {"travel_read", "travel_trip", "travel_transit", "travel_documents", "travel_prices", "travel_watch",
            "browser", "geo_weather", "geo_compute", "calendar_add_event", "web_search"} <= tools
    assert not tools & {"delegate_task", "delegate_parallel", "find_tools", "fetch_webpage"}
    system = first["messages"][0]["content"]
    assert 'You are CarlEgid\'s "Travel & Shopping" agent' in system
    assert "Booking and checkout: only up to the payment page" in system
    assert "Your scope: trip planning" in system and "needs the user's OK" in system
    result = json.dumps(second["messages"], ensure_ascii=False)
    assert "Passport check: NOT OK" in result and "2027-03-10" in result


# --------------------------------------------------------------------------- #
# Dependencies
# --------------------------------------------------------------------------- #

def test_missing_messages_per_os():
    from engine.domains.framework import dependencies

    for dep in _agent().dependencies:
        for os_name in ("linux", "windows", "macos"):
            text = dependencies.missing_message(dep, os_name)
            command = dependencies.install_command(dep, os_name)
            assert command and f"`{command}`" in text and dep.licence in text
    deps = {d.key: d for d in _agent().dependencies}
    assert "pip install zxing-cpp" in dependencies.install_command(deps["zxingcpp"], "windows")
    assert dependencies.install_command(deps["zbarimg"], "linux") == "sudo apt install zbar-tools"
    assert dependencies.install_command(deps["pdftoppm"], "macos") == "brew install poppler"


def test_ticket_picture_without_decoder_says_not_installed(services, tmp_path, monkeypatch):
    from PIL import Image

    from engine.domains.framework import dependencies
    from engine.domains.everyday.travel.tools import TravelReadTool
    from engine.domains.everyday.travel import barcodes

    monkeypatch.setattr(barcodes, "has_zxing", lambda: False)
    monkeypatch.setattr(barcodes, "which", lambda name: None)
    monkeypatch.setattr(dependencies, "_engine_module", lambda name: False)
    picture = tmp_path / "ticket.png"
    Image.new("RGB", (20, 20), "white").save(picture)
    out = _run(TravelReadTool(), {"path": str(picture)}, _context(services))
    assert "zxing-cpp is not installed: ask the user to install it" in out.output


# --------------------------------------------------------------------------- #
# The agent's browser
# --------------------------------------------------------------------------- #

TRAVEL_SITE = {
    "https://shop.example.com/": {
        "title": "Shop", "text": "Robot vacuum X 189,90 € — in stock",
        "elements": [el("e1", "a", name="Checkout", href="https://shop.example.com/checkout"),
                     el("e2", "button", name="Buy now", type="button"),
                     el("e3", "button", name="Sign in", type="button"),
                     el("e4", "a", name="Partner offer", href="https://partner.example.net/")],
        "links": {"e1": "https://shop.example.com/checkout", "e4": "https://partner.example.net/"}},
    "https://shop.example.com/checkout": {
        "title": "Checkout", "text": "Total 194,80 € (shipping 4,90 €). Enter your card.",
        "elements": [el("e1", "input", type="text", label="Card number", field_name="cc-number", form="p",
                        autocomplete="cc-number"),
                     el("e2", "button", name="Pay now", form="p", form_action="https://shop.example.com/pay",
                        form_method="post")]},
    "https://partner.example.net/": {"title": "Partner", "text": "Other offer 170 €", "elements": []},
    "https://travel-europe.europa.eu/etias_en": {"title": "ETIAS", "text": "ETIAS official page", "elements": []},
}


@pytest.fixture()
def travel(services, monkeypatch):
    from engine.integrations.browser.sessions import BrowserSessionManager
    from engine.domains.everyday.travel.tools import TravelBrowserTool
    from engine.domains.everyday.travel import prices

    FakePage.instances.clear()
    monkeypatch.setattr(prices, "PAGE_LOG", prices.PageLog())

    def make(answer=lambda event: ALLOW_ONCE, interactive=True, user_text=""):
        h = Harness(services, answer=answer, user_text=user_text, interactive=interactive)
        from tests.unit.integrations.browser.test_browser_agent import fake_launcher
        services.browsers = BrowserSessionManager(launcher=fake_launcher(TRAVEL_SITE))
        h.loop._tools = {"browser": TravelBrowserTool()}
        return h
    return make


def _confirming(event):
    """The user allows the site for the chat, every normal dialog, and CONFIRMS every committing action."""
    if "online" in event.data:
        return "allow_always"
    return CONFIRM_DESTRUCTIVE if "destructive" in event.data else ALLOW_ONCE


def _online(events):
    return [e for e in events if e.type == "permission_request" and str(e.data["tool"]).startswith("online:")]


def test_no_contact_before_the_ok_of_the_site(travel):
    h = travel(answer=lambda event: DENY if "online" in event.data else ALLOW_ONCE)
    result = h.call(action="open", url="https://shop.example.com/")
    assert not result.ok and "did not allow" in result.output and not FakePage.instances
    asked = _online(h.events)
    assert asked and asked[0].data["tool"] == "online:travel_web:shop.example.com"
    assert asked[0].data["online"]["service"] == "travel_web:shop.example.com"


def test_site_ok_asked_once_per_site_and_redirect_asks_again(travel):
    h = travel(answer=lambda event: "allow_always" if "online" in event.data else ALLOW_ONCE)
    assert h.call(action="open", url="https://shop.example.com/").ok
    assert len(_online(h.events)) == 1
    assert h.call(action="snapshot").ok and not _online(h.events)                # remembered for this chat
    h.answer = lambda event: DENY if "online" in event.data else ALLOW_ONCE
    result = h.call(action="click", ref="e4")                                    # goes to another site
    assert not result.ok and "partner.example.net, which the user did not allow" in result.output
    assert _online(h.events)[0].data["tool"] == "online:travel_web:partner.example.net"
    assert "Other offer" not in result.output and FakePage.instances[-1].closed


def test_unattended_turn_refused_and_official_pages_declared(travel, services):
    h = travel(interactive=False)
    result = h.call(action="open", url="https://shop.example.com/")
    assert not result.ok and "has not allowed it yet" in result.output and not FakePage.instances
    h = travel(interactive=True)
    assert h.call(action="open", url="https://travel-europe.europa.eu/etias_en").ok
    assert not _online(h.events)
    assert any(e.type == "status" and "travel-europe.europa.eu (official site)" in json.dumps(e.data)
               for e in h.events)


def test_purchase_payment_and_login_stop_even_when_confirmed(travel):
    h = travel(answer=_confirming)
    assert h.call(action="open", url="https://shop.example.com/").ok
    for ref, what in (("e2", "the purchase / payment"), ("e3", "log in, sign up or account change")):
        result = h.call(action="click", ref=ref)
        assert not result.ok and "STOPPED for the user" in result.output and what in result.output
        assert ("click", ref) not in h.page.actions
    # The checkout step: allowed after the explicit confirmation
    result = h.call(action="click", ref="e1")
    assert result.ok and ("click", "e1") in h.page.actions and "The user confirmed" in result.output
    # The payment page: the card is never typed, even written by the user; "Pay now" stops
    h2 = h
    result = h2.call(action="type", ref="e1", text="4111 1111 1111 1111")
    assert not result.ok and "never types passwords, payment cards" in result.output
    result = h2.call(action="click", ref="e2")
    assert not result.ok and "STOPPED" in result.output and ("click", "e2") not in h.page.actions


def test_card_written_by_the_user_is_still_not_typed(travel):
    h = travel(answer=_confirming,
               user_text="pay with my card 4111 1111 1111 1111")
    assert h.call(action="open", url="https://shop.example.com/").ok
    assert h.call(action="click", ref="e1").ok
    result = h.call(action="type", ref="e1", text="4111 1111 1111 1111")
    assert not result.ok and not [a for a in h.page.actions if a[0] == "fill"]


def test_prices_checked_against_the_pages_shown_and_watch(travel, services):
    from engine.domains.everyday.travel.tools import TravelPricesTool, TravelWatchTool

    h = travel(answer=lambda event: "allow_always" if "online" in event.data else ALLOW_ONCE)
    assert h.call(action="open", url="https://shop.example.com/").ok
    context = h.context
    out = _run(TravelPricesTool(), {"action": "pages"}, context)
    assert "189,90 €" in out.output and "https://shop.example.com/" in out.output
    out = _run(TravelPricesTool(), {"action": "compare", "offers": [
        {"name": "Shop", "url": "https://shop.example.com/", "price": "189,90", "currency": "EUR"},
        {"name": "Elsewhere", "url": "https://other.example.org/", "price": "150", "currency": "EUR"}]}, context)
    assert "Shop: 189.90 EUR — CONFIRMED on the page" in out.output
    assert "Elsewhere: 150 EUR — NOT CONFIRMED" in out.output
    watch = TravelWatchTool()
    assert _run(watch, {"action": "add", "label": "Robot X", "url": "https://shop.example.com/", "target": "180",
                        "currency": "EUR"}, context).ok
    refused = _run(watch, {"action": "record", "id": 1, "price": "175"}, context)
    assert not refused.ok and "NOT recorded" in refused.output
    out = _run(watch, {"action": "record", "id": 1, "price": "189,90"}, context)
    assert out.ok and "Recorded 189.90 EUR" in out.output and "not yet (9.90 above)" in out.output
    assert _run(watch, {"action": "archive", "id": 1}, context).ok
    assert "No price watch" in _run(watch, {"action": "list"}, context).output


# --------------------------------------------------------------------------- #
# Trips
# --------------------------------------------------------------------------- #

def test_trip_import_export_never_overwrites(services, tmp_path):
    from engine.formats.pim.ics import read_calendar
    from engine.domains.everyday.travel.tools import TravelTripTool
    from engine.domains.everyday.travel import pkpass
    from tests.unit.domains.everyday.travel.test_travel_engine import BCBP, SPEC

    context = _context(services)
    tool = TravelTripTool()
    spec = dict(SPEC, barcode={"message": BCBP, "format": "PDF417"})
    pass_file = tmp_path / "flight.pkpass"
    pass_file.write_bytes(pkpass.write_pass(spec))
    assert _run(tool, {"action": "create", "name": "Montreal", "start": "2026-11-20"}, context).ok
    out = _run(tool, {"action": "import", "name": "Montreal", "paths": [str(pass_file)]}, context)
    assert out.ok and "1 segment(s) added" in out.output and "Flight AC834" in out.output and "YUL" in out.output
    first = _run(tool, {"action": "export", "name": "Montreal", "format": "ics"}, context)
    second = _run(tool, {"action": "export", "name": "Montreal", "format": "ics"}, context)
    assert first.files[0] != second.files[0] and first.files[0].exists()
    items, _ = read_calendar(first.files[0])
    assert items[0].summary == "Flight AC834 YUL → FRA"
    out = _run(tool, {"action": "export", "name": "Montreal", "format": "pkpass", "segment": 1}, context)
    assert pkpass.read_pass(out.files[0].read_bytes())["barcodes"][0]["message"] == "ABC123"
    assert _run(tool, {"action": "archive", "name": "Montreal"}, context).ok
    assert "No trip saved yet" in _run(tool, {"action": "list"}, context).output
    assert not _run(tool, {"action": "show", "name": "Nowhere"}, context).ok
