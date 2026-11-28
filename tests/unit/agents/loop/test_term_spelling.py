"""The person's slipped term, corrected by the web's own wording before the turn searches (loop/term_spelling.py)."""

import asyncio
from types import SimpleNamespace

import pytest

from engine.agents.delegation.turn import DelegationTurn
from engine.agents.loop import search_guard, term_spelling
from engine.assistant.style.italian_words import _load

pytestmark = pytest.mark.skipif(_load()[0] is None or not _load()[2],
                                reason="needs the Italian Hunspell dictionary and the English word list")

# Live 2026-11-17, chat 00000000: the owner's requests, and what the web gives for the term as he wrote it
REQUEST = "informati e studi acosa potrebbe essere meglio dei trasformer per il drag discovery e perchè è meglio ?"
DRAG = [
    {"title": "Drug discovery - Wikipedia", "url": "https://en.wikipedia.org/wiki/Drug_discovery",
     "snippet": "In the fields of medicine, biotechnology, and pharmacology, drug discovery is the process by which new "
                "candidate medications are discovered."},
    {"title": "Drag discovery - Big Chemical Encyclopedia", "url": "https://chempedia.info/info/drag_discovery/",
     "snippet": "In the present report we are reviewing some aspects of structural bioinformatics"},
    {"title": "DRAG DISCOVERY (@drag.discovery) • Instagram photos", "url": "https://www.instagram.com/drag.discovery/",
     "snippet": "1,111 Followers - DRAG DISCOVERY on Instagram"},
    {"title": "Nature Reviews Drug Discovery", "url": "https://www.nature.com/nrd/",
     "snippet": "Nature Reviews Drug Discovery is a journal for people interested in drug discovery and development."},
    {"title": "Drag Discovery Submission - JotForm", "url": "https://form.jotform.com/1", "snippet": "your stage name"},
]
LEARNING = [{"title": "Machine learning - Wikipedia", "url": "https://en.wikipedia.org/wiki/Machine_learning",
             "snippet": "Machine learning is a field of study in artificial intelligence"},
            {"title": "What is machine learning? | IBM", "url": "https://www.ibm.com/think/topics/machine-learning",
             "snippet": "Machine learning is a subset of artificial intelligence"}]


def test_the_terms_of_the_live_requests():
    assert term_spelling.terms(REQUEST, "it") == ["drag discovery"]
    assert term_spelling.terms("quale architettura per usarla in drag discoveri ?", "it") == ["drag discoveri"]
    assert term_spelling.terms("what is the best architecture for drug discoveri", "en") == ["drug discoveri"]
    assert term_spelling.terms("ciao MainProfile, sono rientrato", "it") == []
    assert term_spelling.terms("oggi devo lavorare molto purtroppo !", "it") == []


def test_the_web_reads_drag_discovery_as_drug_discovery():
    found = term_spelling.correction("drag discovery", DRAG)
    assert found is not None and found.better == "drug discovery" and "Wikipedia" in found.evidence
    assert term_spelling.correction("drag discoveri", DRAG).better == "drug discovery"


def test_a_term_written_right_or_a_plural_is_not_corrected():
    assert term_spelling.correction("machine learning", LEARNING) is None
    networks = [{"title": "Neural network - Wikipedia", "url": "https://en.wikipedia.org/wiki/Neural_network",
                 "snippet": "neural networks"}, {"title": "neural networks", "url": "u", "snippet": "neural networks"}]
    assert term_spelling.correction("neural networks", networks) is None
    assert term_spelling.correction("drag discovery", []) is None


class Trace:
    def __init__(self):
        self.events = []

    def event(self, kind, text, **_):
        self.events.append((kind, text))


def loop_of(turn, stream=True):
    agent = SimpleNamespace(chat_turn_seconds=300, chat_search_limit=3)
    return SimpleNamespace(_ctx=SimpleNamespace(delegation=turn, language="it"), echo_request=REQUEST if stream else "",
                           _trace=Trace(), _config=SimpleNamespace(stream_to_user=stream, coding=False, max_steps=16),
                           steps=0, _tools={}, _hidden_tools={},
                           _services=SimpleNamespace(settings=SimpleNamespace(agent=agent)))


def run(loop, call, probe):
    assert search_guard.intercept(loop, call) is None
    asyncio.run(term_spelling.check(loop, call, probe))


def test_the_researchers_query_without_the_term_gets_the_line_and_the_probe_runs_once():
    probed = []
    turn = DelegationTurn(request_text=REQUEST, chat_turn=True)
    agent = loop_of(turn, stream=False)                  # the delegated researcher: the turn's request
    call = {"id": "1", "name": "web_search", "arguments": {"query": "causal relationship detection Mamba RWKV"}}
    run(agent, call, lambda term: probed.append(term) or DRAG)
    assert call["arguments"]["query"] == "causal relationship detection Mamba RWKV"
    result = SimpleNamespace(ok=True, output="[1] results")
    search_guard.after_call(agent, call, result)
    assert 'the person wrote "drag discovery"; on the web that is "drug discovery"' in result.output
    second = {"id": "2", "name": "web_search", "arguments": {"query": "drag discovery neural architecture comparison"}}
    run(agent, second, lambda term: probed.append(term) or DRAG)
    assert second["arguments"]["query"] == "drug discovery neural architecture comparison"
    assert probed == ["drag discovery"]


def test_no_correction_and_no_network_change_nothing():
    for probe in (lambda term: LEARNING, lambda term: (_ for _ in ()).throw(OSError("offline"))):
        loop = loop_of(DelegationTurn(request_text=REQUEST, chat_turn=True))
        call = {"id": "1", "name": "web_search", "arguments": {"query": "drag discovery"}}
        run(loop, call, probe)
        result = SimpleNamespace(ok=True, output="[1] results")
        search_guard.after_call(loop, call, result)
        assert call["arguments"]["query"] == "drag discovery" and result.output == "[1] results"
