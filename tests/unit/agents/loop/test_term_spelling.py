"""The person's slipped term, corrected by the web's own wording before the turn searches (loop/term_spelling.py)."""

import asyncio
from types import SimpleNamespace

import pytest

from engine.agents.delegation.turn import DelegationTurn
from engine.agents.loop import search_guard, term_spelling
from engine.assistant.style.italian_words import _load

pytestmark = pytest.mark.skipif(_load()[0] is None or not _load()[2],
                                reason="needs the Italian Hunspell dictionary and the English word list")

# Requests with a slipped term, and what the web gives for the term as written
REQUEST = "cerca quali libri spiegano bene la grape theory e dimmi il motivo"
GRAPE = [
    {"title": "Graph theory - Wikipedia", "url": "https://en.wikipedia.org/wiki/Graph_theory",
     "snippet": "In mathematics and computer science, graph theory is the study of graphs, structures used to model "
                "pairwise relations between objects."},
    {"title": "Grape theory - Big Vineyard Encyclopedia", "url": "https://example.org/info/grape_theory/",
     "snippet": "In the present report we are reviewing some aspects of the soil of a vineyard"},
    {"title": "GRAPE THEORY (@grape.theory) • Instagram photos", "url": "https://www.instagram.com/grape.theory/",
     "snippet": "1,234 Followers - GRAPE THEORY on Instagram"},
    {"title": "Journal of Graph Theory", "url": "https://example.org/jgt/",
     "snippet": "Journal of Graph Theory is a journal for people interested in graph theory and its applications."},
    {"title": "Grape Theory Submission - JotForm", "url": "https://form.jotform.com/1", "snippet": "your wine label"},
]
LEARNING = [{"title": "Machine learning - Wikipedia", "url": "https://en.wikipedia.org/wiki/Machine_learning",
             "snippet": "Machine learning is a field of study in artificial intelligence"},
            {"title": "What is machine learning? | IBM", "url": "https://www.ibm.com/think/topics/machine-learning",
             "snippet": "Machine learning is a subset of artificial intelligence"}]


def test_the_terms_of_the_live_requests():
    assert term_spelling.terms(REQUEST, "it") == ["grape theory"]
    assert term_spelling.terms("quale manuale per studiarla in grape theori ?", "it") == ["grape theori"]
    assert term_spelling.terms("what is the best textbook for graph theori", "en") == ["graph theori"]
    assert term_spelling.terms("ciao CarlEgid, sono rientrato", "it") == []
    assert term_spelling.terms("oggi devo studiare parecchio purtroppo !", "it") == []


def test_the_web_reads_grape_theory_as_graph_theory():
    found = term_spelling.correction("grape theory", GRAPE)
    assert found is not None and found.better == "graph theory" and "Wikipedia" in found.evidence
    assert term_spelling.correction("grape theori", GRAPE).better == "graph theory"


def test_a_term_written_right_or_a_plural_is_not_corrected():
    assert term_spelling.correction("machine learning", LEARNING) is None
    networks = [{"title": "Neural network - Wikipedia", "url": "https://en.wikipedia.org/wiki/Neural_network",
                 "snippet": "neural networks"}, {"title": "neural networks", "url": "u", "snippet": "neural networks"}]
    assert term_spelling.correction("neural networks", networks) is None
    assert term_spelling.correction("grape theory", []) is None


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
    call = {"id": "1", "name": "web_search", "arguments": {"query": "vertex colouring algorithms greedy DSATUR"}}
    run(agent, call, lambda term: probed.append(term) or GRAPE)
    assert call["arguments"]["query"] == "vertex colouring algorithms greedy DSATUR"
    result = SimpleNamespace(ok=True, output="[1] results")
    search_guard.after_call(agent, call, result)
    assert 'the person wrote "grape theory"; on the web that is "graph theory"' in result.output
    second = {"id": "2", "name": "web_search", "arguments": {"query": "grape theory planar colouring comparison"}}
    run(agent, second, lambda term: probed.append(term) or GRAPE)
    assert second["arguments"]["query"] == "graph theory planar colouring comparison"
    assert probed == ["grape theory"]


def test_no_correction_and_no_network_change_nothing():
    for probe in (lambda term: LEARNING, lambda term: (_ for _ in ()).throw(OSError("offline"))):
        loop = loop_of(DelegationTurn(request_text=REQUEST, chat_turn=True))
        call = {"id": "1", "name": "web_search", "arguments": {"query": "grape theory"}}
        run(loop, call, probe)
        result = SimpleNamespace(ok=True, output="[1] results")
        search_guard.after_call(loop, call, result)
        assert call["arguments"]["query"] == "grape theory" and result.output == "[1] results"
