"""
The links of the user's request are read first, and links the user wants to WORK are opened before being promised
(Intent Contract, agent.intent_contract): detectors, the note lines, the light reminder after a web search made
before reading the user's links, a multi-turn ChatRunner chat, and "off = unchanged".
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.agents.intent import build_contract
from engine.agents.intent import detectors as D
from engine.agents.intent.clarify import worth_checking
from engine.agents.intent.contract import (MIN_NOTE_TOKENS, SECTION_TITLE, USER_LINKS_LINE, VERIFY_LINKS_LINES, IntentContract,
                                           display_url)
from engine.agents.intent.links import READ_LINKS_FIRST, link_key, observe_call, reads_user_link, remind_after
from engine.tools.framework.base import ToolResult

APPLE = "https://www.apple.com/it/mac-studio/?utm_source=newsletter&utm_campaign=autumn-2026-launch&ref=abc"
MAC_QUESTION = f"{APPLE} come collego 4 di questi in cluster via Thunderbolt?"
RAI_QUESTION = "Trovami un link per vedere Rai 1 in diretta che funzioni, e te ne devi assicurare"


def run(coro):
    return asyncio.run(coro)


# --------------------------------------------------------------------------- #
# Detectors
# --------------------------------------------------------------------------- #

def test_urls_of_keeps_the_real_url_and_trims_the_sentence():
    text = ("Look at https://example.com/a?x=1&y=2. Also (www.rai.it/dirette/rai1) and "
            "https://en.wikipedia.org/wiki/Thunderbolt_(interface), then [doc](https://docs.example.org/p).")
    assert D.urls_of(text) == ["https://example.com/a?x=1&y=2", "https://www.rai.it/dirette/rai1",
                               "https://en.wikipedia.org/wiki/Thunderbolt_(interface)"]      # at most 3
    assert D.urls_of(MAC_QUESTION) == [APPLE]
    assert D.urls_of("http://a.com http://a.com http://b.org") == ["http://a.com", "http://b.org"]
    assert D.urls_of("write to me@www.example.com or see foo.www.bar") == []
    assert D.urls_of("no links here, only www. and https://") == []


@pytest.mark.parametrize("text", [
    RAI_QUESTION,
    "Dammi un link funzionante per scaricare LibreOffice",
    "Verifica che questi link siano raggiungibili",
    "Give me a Rai 1 live stream link and make sure it works",
    "I need working links to the official stream",
    "Find me a download page that actually works",
    "Find a site which is online for the match, verify it please",
])
def test_wants_verified_links_positive(text):
    assert D.wants_verified_links(text)


@pytest.mark.parametrize("text", [
    "Give me a link to the Rai 1 stream",                       # no demand to verify
    "Verifica il codice della funzione parse",                  # nothing link-like
    "Make sure the tests pass",
    "I'm working on my website, help me with the CSS",
    "How does this work?",
])
def test_wants_verified_links_negative(text):
    assert not D.wants_verified_links(text)


def test_coding_turns_need_an_explicit_link_or_stream():
    assert not D.wants_verified_links("Make sure the download function works", coding=True)
    assert not D.wants_verified_links("Ensure the website builds without warnings", coding=True)
    assert D.wants_verified_links("Make sure the download function works")            # a chat request: yes
    assert D.wants_verified_links("Make sure every link in README.md works", coding=True)


# --------------------------------------------------------------------------- #
# Contract note
# --------------------------------------------------------------------------- #

def test_display_url_cuts_only_long_queries():
    assert display_url(APPLE) == "https://www.apple.com/it/mac-studio/?..."
    assert display_url("https://a.com/x?q=1") == "https://a.com/x?q=1"
    assert display_url("https://a.com/" + "p" * 200).endswith("...") and len(display_url("https://a.com/" + "p" * 200)) == 80


def test_note_tells_to_read_the_users_links_first():
    contract = build_contract(MAC_QUESTION)
    assert contract.urls == [APPLE]                               # the real URL is kept whole
    section = contract.section()
    assert section.startswith(SECTION_TITLE)
    assert USER_LINKS_LINE in section
    assert "User links: https://www.apple.com/it/mac-studio/?..." in section
    assert "BEFORE searching the web" in section and "say where you used other sources" in section


def test_note_asks_to_open_every_proposed_link_and_never_to_dodge_geo_blocks():
    contract = build_contract(RAI_QUESTION)
    assert contract.verify_links and not contract.urls
    section = contract.section()
    for line in VERIFY_LINKS_LINES:
        assert line in section
    assert "geo-block" in section and "paywall or login" in section and "dead" in section
    assert "Reachable is not playable" in section
    assert "official legal options" in section and "never VPNs" in section


def test_link_lines_survive_a_small_budget_and_state_round_trips():
    contract = build_contract(MAC_QUESTION + " Make sure every link you give works.")
    assert contract.urls and contract.verify_links
    small = contract.section(MIN_NOTE_TOKENS)
    assert USER_LINKS_LINE in small                               # first lines of the section
    restored = IntentContract.from_state(contract.to_state())
    assert restored.urls == contract.urls and restored.verify_links
    assert IntentContract.from_state({}).urls == [] and not IntentContract.from_state({}).verify_links


def test_no_links_no_new_lines():
    contract = build_contract("Tell me in two sentences why the sky is blue")
    assert not contract.urls and not contract.verify_links
    assert "User links" not in contract.section() and "links that work" not in contract.section()


def test_short_requests_with_a_link_get_a_contract():
    assert worth_checking(MAC_QUESTION)
    assert worth_checking("www.example.com cos'è?")
    assert worth_checking(RAI_QUESTION)
    assert not worth_checking("ciao come stai")


# --------------------------------------------------------------------------- #
# Reminder after a web search made before reading the user's links
# --------------------------------------------------------------------------- #

def fake_loop(urls):
    return SimpleNamespace(intent=SimpleNamespace(urls=urls), user_link_read=False, link_reminder_given=False)


def test_link_key_ignores_scheme_www_trailing_slash_and_query():
    assert link_key(APPLE) == link_key("http://apple.com/it/mac-studio") == "apple.com/it/mac-studio"
    assert reads_user_link({"name": "fetch_webpage", "arguments": {"url": "https://apple.com/it/mac-studio/"}}, [APPLE])
    assert reads_user_link({"name": "check_links", "arguments": {"urls": ["https://x.org", APPLE]}}, [APPLE])
    assert not reads_user_link({"name": "web_search", "arguments": {"query": APPLE}}, [APPLE])
    assert not reads_user_link({"name": "fetch_webpage", "arguments": {"url": "https://apple.com/it/"}}, [APPLE])


def test_reminder_once_per_turn_only_before_reading():
    loop = fake_loop([APPLE])
    search = {"name": "web_search", "arguments": {"query": "mac studio cluster hub switch"}}
    observe_call(loop, search)
    first = ToolResult("[1] Some hub\n   https://hub.example")
    remind_after(loop, search, first)
    assert first.output.endswith(READ_LINKS_FIRST.format(urls="https://www.apple.com/it/mac-studio/?..."))
    again = ToolResult("[2] Another")
    remind_after(loop, search, again)
    assert again.output == "[2] Another"                          # once per turn
    read_first = fake_loop([APPLE])
    observe_call(read_first, {"name": "fetch_webpage", "arguments": {"url": APPLE}})
    later = ToolResult("[1] x")
    remind_after(read_first, search, later)
    assert later.output == "[1] x"
    no_links = fake_loop([])
    plain = ToolResult("[1] x")
    remind_after(no_links, search, plain)
    assert plain.output == "[1] x"


# --------------------------------------------------------------------------- #
# Loop: non-coding contract with links, off = nothing
# --------------------------------------------------------------------------- #

def test_loop_notes_the_links_once_and_off_adds_nothing(services):
    from tests.unit.agents.intent.test_intent_contract import make_loop

    loop = make_loop(services, MAC_QUESTION, coding=False)
    loop.prepare_intent(MAC_QUESTION)
    assert loop.intent.urls == [APPLE]
    assert len(loop._pending_notes) == 1 and USER_LINKS_LINE in loop._pending_notes[0]
    services.settings.agent.intent_contract = False
    off = make_loop(services, MAC_QUESTION, coding=False)
    off.prepare_intent(MAC_QUESTION)
    assert off.intent is None and off._pending_notes == []
    result = ToolResult("[1] x")
    run(off._finish_call({"id": "c1", "name": "web_search", "arguments": {"query": "q"}}, result, False))
    assert result.output == "[1] x"


# --------------------------------------------------------------------------- #
# MULTI-TURN through the real ChatRunner (scripted model, tools mocked: no network)
# --------------------------------------------------------------------------- #

def tool_call(name, arguments):
    return {"message": {"content": "", "tool_calls": [{"function": {"name": name, "arguments": arguments}}]},
            "done": True}


def links_runner(services, monkeypatch):
    from tests.unit.agents.strategy.test_requirements_attempts import offline_runner

    runner, fake = offline_runner(services)
    names = ("web_search", "fetch_webpage", "view_webpage", "check_links")
    seen: list[tuple[str, dict]] = []

    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in names]
    services.tool_selector.select = select
    outputs = {"web_search": "[1] Thunderbolt hub switch\n   https://hub.example/switch",
               "fetch_webpage": "SOURCE [2]\nTITLE: Mac Studio\nURL: https://www.apple.com/it/mac-studio/\n\n5 ports",
               "view_webpage": "Screenshot: x.png",
               "check_links": "1. https://www.raiplay.it/dirette/rai1\n   verdict: geo_blocked | HTTP 200"}
    for name in names:
        async def fake_run(arguments, context, _name=name):
            seen.append((_name, dict(arguments)))
            return ToolResult(outputs[_name])
        monkeypatch.setattr(services.tools.get(name), "run", fake_run)
        services.permissions.set_policy(name, "auto")
    return runner, fake, seen


def tool_results(calls):
    return [str(m["content"]) for m in calls[-1] if m["role"] == "tool"]


def test_multi_turn_chat_reads_user_links_first(services, monkeypatch):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import MODEL, drain

    runner, fake, seen = links_runner(services, monkeypatch)

    async def turn(conversation_id, message, script):
        fake.scripts = script
        before = len(fake.calls)
        events = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation_id, message=message,
                                                                model=MODEL, language="it")))
        return events, fake.calls[before:]

    async def scenario():
        # Turn 1: the model searches first (the old mistake), then reads the link, then searches again
        events1, calls1 = await turn(None, MAC_QUESTION, [
            tool_call("web_search", {"query": "mac studio cluster thunderbolt hub switch"}),
            tool_call("fetch_webpage", {"url": APPLE}),
            tool_call("web_search", {"query": "thunderbolt 5 bridge macOS"}),
            {"message": {"content": "Secondo la pagina Apple: 5 porte Thunderbolt..."}, "done": True}])
        conversation_id = events1[0]["conversation"]["id"]
        # Turn 2: a link that must work; the model checks it first
        events2, calls2 = await turn(conversation_id, RAI_QUESTION, [
            tool_call("check_links", {"urls": ["https://www.raiplay.it/dirette/rai1"]}),
            {"message": {"content": "RaiPlay è bloccato dal Regno Unito; opzione ufficiale: Rai Italia."},
             "done": True}])
        # Turn 3: a new link read straight away: no reminder at all
        events3, calls3 = await turn(conversation_id, "https://example.org/spec cosa dice?", [
            tool_call("fetch_webpage", {"url": "https://example.org/spec"}),
            tool_call("web_search", {"query": "spec context"}),
            {"message": {"content": "La pagina dice..."}, "done": True}])
        await asyncio.gather(*runner._background, return_exceptions=True)
        return (events1, events2, events3), (calls1, calls2, calls3)

    events, calls = run(scenario())
    for turn_events in events:
        assert turn_events[-1]["type"] == "done"
        assert not [e for e in turn_events if e["type"] == "error"]
    # Turn 1: one note with the link; the first search got ONE reminder, the second none
    texts1 = [str(m["content"]) for m in calls[0][-1] if m["role"] == "user"]
    notes1 = [t for t in texts1 if SECTION_TITLE in t]
    assert len(notes1) == 1 and USER_LINKS_LINE in notes1[0]
    assert "User links: https://www.apple.com/it/mac-studio/?..." in notes1[0]
    results1 = tool_results(calls[0])
    assert len(results1) == 3
    reminder = READ_LINKS_FIRST.format(urls="https://www.apple.com/it/mac-studio/?...")
    assert results1[0].endswith(reminder) and reminder not in results1[2]
    assert sum(reminder in str(m["content"]) for m in calls[0][-1]) == 1
    # Turn 2: verify-link lines in the note; the earlier turn's messages unchanged (prompt-cache prefix)
    texts2 = [str(m["content"]) for m in calls[1][-1] if m["role"] == "user"]
    note2 = [t for t in texts2 if SECTION_TITLE in t and "links that work" in t]
    assert len(note2) == 1 and "never VPNs" in note2[0]
    assert notes1[0] in texts2
    assert any(name == "check_links" for name, _ in seen)
    # Turn 3: read first, so the search after it has no reminder
    results3 = tool_results(calls[2])
    assert not any("[Reminder: the user gave links" in r for r in results3[-2:])


def test_multi_turn_off_is_unchanged(services, monkeypatch):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import MODEL, drain

    services.settings.agent.intent_contract = False
    runner, fake, _ = links_runner(services, monkeypatch)

    async def scenario():
        fake.scripts = [tool_call("web_search", {"query": "mac studio cluster"}),
                        {"message": {"content": "..."}, "done": True}]
        await drain(runner.stream_turn(ChatTurnRequest(conversation_id=None, message=MAC_QUESTION, model=MODEL,
                                                       language="it")))
        await asyncio.gather(*runner._background, return_exceptions=True)

    run(scenario())
    everything = [str(m.get("content")) for messages in fake.calls for m in messages]
    assert not any(SECTION_TITLE in text or "User links" in text or "[Reminder: the user gave links" in text
                   for text in everything)
    search = [text for text in everything if "https://hub.example/switch" in text]
    assert search and not any("Reminder" in text for text in search)
