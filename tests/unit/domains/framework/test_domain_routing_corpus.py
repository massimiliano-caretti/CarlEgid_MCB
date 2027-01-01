"""
Routing corpus of the built-in domain agents (I178 near-miss corpus, I185 tie-break): CarlEgid must offer the right
agent every time it is needed and never a wrong one.

Every sentence runs through the REAL offering code (engine/agents/on_demand.decide with the candidates of
engine/domains/framework/registry) against ALL the built-in agents at once, so an overlap fails too:
  - POSITIVE: for every agent at least 15 realistic requests, Italian and English, that must offer exactly that agent;
  - NEAR_MISS: everyday sentences that contain a common word of a field and must offer nothing;
  - SHARED: requests that legitimately belong to two agents (the expected set; the turn note then adds the boundary
    lines of both, the tie-break);
  - FILES: attached files and file names written in the message.
The case tables live in tests/support/routing_corpus/ (data only); this module runs them.
The deterministic reasons only (mention, file, trigger): the similarity step needs a real embedding model and is
measured live by the delegation eval (eval/delegation, I186). A failure prints the wrong offers and the misses.

`python -m tests.unit.domains.framework.test_domain_routing_corpus` prints the confusion matrix (expected agent x offered agent).
"""

from __future__ import annotations

import asyncio
import json
from collections import Counter, defaultdict
from types import SimpleNamespace

import pytest

from tests.support.routing_corpus import FILES, NEAR_MISS, POSITIVE, SHARED


def _settings():
    return SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=[]),
                           memory=SimpleNamespace(embedding_model=""))


def offered(text: str, files: tuple[str, ...] = (), max_offers: int = 99) -> list[str]:
    """The agents the real offering code offers (deterministic reasons; no embeddings), strongest first."""
    from engine.domains.framework import on_demand
    from engine.domains.framework import registry

    settings = _settings()
    services = SimpleNamespace(settings=settings)
    decision = asyncio.run(on_demand.decide(services, registry.candidates(settings, restricted=False), text,
                                            list(files), registry.reference_texts(), max_offers=max_offers))
    return decision.names


def cases() -> list[tuple[str, tuple[str, ...], frozenset[str], str]]:
    """(text, files, expected set, kind) of the whole corpus."""
    rows = [(text, (), frozenset({name}), "positive") for name, texts in POSITIVE.items() for text in texts]
    rows += [(text, (), frozenset(), "near-miss") for text in NEAR_MISS]
    rows += [(text, (), expected, "shared") for text, expected in SHARED]
    rows += [(text, files, expected, "file") for text, files, expected in FILES]
    return rows


def evaluate() -> tuple[list[dict], dict[str, Counter]]:
    """Every case with its offers, and the confusion matrix {expected agent or "-": Counter(offered or "-")}."""
    results, matrix = [], defaultdict(Counter)
    for text, files, expected, kind in cases():
        got = offered(text, files)
        results.append({"text": text, "files": files, "kind": kind, "expected": sorted(expected), "offered": got,
                        "wrong": sorted(set(got) - expected), "missed": sorted(expected - set(got))})
        for name in expected or {"-"}:
            for other in got or ["-"]:
                matrix[name][other] += 1
    return results, matrix


def accuracy(results: list[dict]) -> dict[str, float]:
    """Per agent: the share of its cases (positive, shared, file) offered exactly right."""
    seen, right = Counter(), Counter()
    for row in results:
        for name in row["expected"]:
            seen[name] += 1
            right[name] += not row["wrong"] and not row["missed"]
    return {name: right[name] / seen[name] for name in sorted(seen)}


def print_matrix(matrix: dict[str, Counter]) -> None:
    names = sorted({n for n in matrix} | {o for row in matrix.values() for o in row})
    width = max(len(n) for n in names)
    print(" " * (width + 1) + " ".join(n[:4].rjust(4) for n in names))
    for name in names:
        row = matrix.get(name, Counter())
        print(name.rjust(width), " ".join((str(row[o]) if row[o] else ".").rjust(4) for o in names))


# --------------------------------------------------------------------------- #
# Tests
# --------------------------------------------------------------------------- #

def test_corpus_covers_every_agent_with_15_sentences():
    from engine.domains.framework import registry

    assert set(POSITIVE) == registry.domain_names()
    for name, texts in POSITIVE.items():
        assert len(texts) >= 15 and len(set(texts)) == len(texts), name


def test_corpus_no_wrong_offer_and_no_miss():
    results, matrix = evaluate()
    errors = [row for row in results if row["wrong"] or row["missed"]]
    if errors:
        print_matrix(matrix)
    assert not errors, "\n" + "\n".join(json.dumps(row, ensure_ascii=False) for row in errors)


def example_offers(text: str, services=None) -> list[str]:
    """The offers of a declared example as a turn makes them without embeddings: deterministic reasons plus the
    playbook topic of the request (agent_gate.for_turn passes detect_domains)."""
    from engine.domains.framework import on_demand
    from engine.domains.framework import registry
    from engine.domains.framework.playbooks import detect_domains

    settings = _settings()
    services = services or SimpleNamespace(settings=settings)
    decision = asyncio.run(on_demand.decide(services, registry.candidates(settings, restricted=False), text, [],
                                            registry.reference_texts(), max_offers=99,
                                            topics=detect_domains(text, [])))
    return decision.names


def test_declared_examples_offer_their_own_agent_without_embeddings():
    """Audit 2026-10-14: every agent's declared example (`examples` in its .md) offers its own agent with no embedding
    model; exactly that agent, or the documented overlap of SHARED_EXAMPLES."""
    from engine.domains.framework import registry
    from tests.support.routing_corpus import SHARED_EXAMPLES

    errors, seen = [], set()
    for agent in registry.all_agents():
        for text in agent.examples:
            seen.add(text)
            got = set(example_offers(text))
            expected = SHARED_EXAMPLES.get(text, frozenset({agent.name}))
            if agent.name not in expected or got != expected:
                errors.append((agent.name, text, sorted(got)))
    assert not errors, "\n".join(map(str, errors))
    assert set(SHARED_EXAMPLES) <= seen, set(SHARED_EXAMPLES) - seen          # no stale shared example


def test_examples_route_the_same_when_the_embedder_fails():
    """The no-embeddings fallback: a configured embedding model whose calls fail offers exactly what no model offers
    (the deterministic reasons), so a turn without embeddings still reaches the declared examples' agents."""
    from engine.domains.framework import registry

    async def broken(model, texts):
        raise RuntimeError("embedding model not available")

    settings = SimpleNamespace(agent=_settings().agent, memory=SimpleNamespace(embedding_model="missing-model"))
    services = SimpleNamespace(settings=settings, ollama=SimpleNamespace(embed=broken))
    texts = [text for agent in registry.all_agents() for text in agent.examples[:1]]
    assert [example_offers(text, services) for text in texts] == [example_offers(text) for text in texts]


def test_cap_keeps_the_strongest_offers():
    """Many agents at once: at most MAX_OFFERS, files before triggers, and among triggers the agent matched by more
    of its triggers first (not the alphabetical order of the modules)."""
    from engine.domains.framework.on_demand import MAX_OFFERS

    text = ("scrivi un comunicato stampa sulla fresatrice cnc, il cerchio di Mohr, l'antibiogramma, "
            "la meridiana e la stampa 3d con il filamento pla e lo stringing")
    names = offered(text, ("run.fit",), max_offers=MAX_OFFERS)
    assert names[0] == "garmin" and len(names) == MAX_OFFERS
    assert names[1] == "fabrication"                     # 4 of its triggers vs one for the others


def test_mention_offers_only_the_named_agent():
    """An agent named with "@" is the only offer of the turn, even when files and triggers of other agents are in
    the same message."""
    assert offered("@physics why is the sky blue?") == ["physics"]
    assert offered("@agent:geography where is Bologna?") == ["geography"]
    assert offered("please ask @nobody about it") == []
    text = ("@writing scrivi un comunicato stampa sulla fresatrice cnc, il cerchio di Mohr, l'antibiogramma, "
            "la meridiana e la stampa 3d con il filamento pla e lo stringing")
    assert offered(text, ("run.fit",)) == ["writing"]


def test_tie_break_lines_name_the_owner_of_each_concept():
    """Two offers: the turn note carries both boundary lines; one offer: no tie-break at all."""
    from engine.domains.framework import on_demand
    from engine.domains.framework import registry

    settings = _settings()
    candidates = registry.candidates(settings, restricted=False)
    boundaries = {c.name: c.boundary for c in candidates}
    assert all(boundaries.values()), [n for n, b in boundaries.items() if not b]
    decision = asyncio.run(on_demand.decide(SimpleNamespace(settings=settings), candidates,
                                            "calcola le mie zone cardiache dai dati del Garmin"))
    note = on_demand.turn_note(decision, boundaries=boundaries)
    assert "When more than one fits" in note and boundaries["garmin"] in note and boundaries["fitness"] in note
    single = asyncio.run(on_demand.decide(SimpleNamespace(settings=settings), candidates, "how did I sleep?"))
    assert single.names == ["garmin"] and "When more than one fits" not in on_demand.turn_note(single,
                                                                                              boundaries=boundaries)


def test_boundaries_name_only_existing_agents():
    """A boundary line that hands a concept to another agent must name an agent that exists."""
    import re

    from engine.domains.framework import registry

    names = registry.domain_names()
    for agent in registry.all_agents():
        for owner in re.findall(r"belongs? to (\w+)|, [\w /()]+ to (\w+)", agent.boundary):
            for name in filter(None, owner):
                assert name in names or name in {"the", "a"}, (agent.name, name)


@pytest.mark.parametrize("restricted", [True])
def test_network_users_get_no_owner_only_agent(restricted):
    from engine.domains.framework import registry

    settings = _settings()
    names = {c.name for c in registry.candidates(settings, restricted=restricted, user_id="lan-user")}
    # an owner-only agent reaches a network user only when the owner opened it (teacher.network_users, ...)
    assert not names & {a.name for a in registry.all_agents()
                        if a.owner_only and not registry.opened_to(a, settings, "lan-user")}
    assert "teacher" in names


def test_unrelated_turn_byte_identical_with_all_agents(services, tmp_path, monkeypatch):
    """All 30 built-in agents installed: an unrelated turn sends the same schemas and messages as with the domain
    agents off (similarity disabled: with the test embeddings it is noise; it is measured live)."""
    from engine.domains.framework import on_demand
    from tests.unit.agents.chat.test_agents_turns import first_request, setup
    from tests.unit.domains.framework.test_framework_on_demand import _turn, _whole
    from tests.unit.agents.chat.test_workflow_examples import MODEL

    async def no_similarity(*args, **kwargs):
        return {}, None

    monkeypatch.setattr(on_demand, "similarity", no_similarity)
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)

    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("search_code", "read_file", "write_file", "delegate_task")]

    services.tool_selector.select = select
    services.settings.agent.domain_agents_disabled = []
    unrelated = "write a python function that reads a csv file"
    services.settings.agent.domain_agents = False
    off_chat = services.conversations.create_conversation(model=MODEL)
    _turn(runner, fake, off_chat, unrelated)
    off = first_request(seen, 0)
    services.settings.agent.domain_agents = True
    chat = services.conversations.create_conversation(model=MODEL)
    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    on = first_request(seen, start)
    assert on["schemas"] == off["schemas"] and _whole(on, off_chat["id"], chat["id"]) == _whole(
        off, off_chat["id"], chat["id"])


if __name__ == "__main__":
    rows, confusion = evaluate()
    print_matrix(confusion)
    for row in rows:
        if row["wrong"] or row["missed"]:
            print(json.dumps(row, ensure_ascii=False))
    for agent, share in accuracy(rows).items():
        print(f"{agent:16} {share:.0%}")
