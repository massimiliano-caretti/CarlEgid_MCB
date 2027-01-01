"""
SKC-2, the description loop on CarlEgid's real trigger (engine/memory/skill_evals/triggers.py, optimize.py):

  - with the description unchanged, the verdict of every request is the skills editor's test, which calls the turn's
    own search (learned skills + skill folders, the bar, the merge, the inline threshold): the same selection, rank
    and inlining; a candidate description changes the verdict as its embedding does, with ONE embedding per
    candidate and no chat model call per request;
  - the 60/40 split is stratified and the same every time; the loop proposes from the train failures only (the
    held-out requests never reach the model), stops when the train set passes, skips a repeat, keeps the best by
    held-out accuracy and writes optimization.json; a proposal is cleaned (one line, no angle brackets, 1024 chars).
"""

from __future__ import annotations

import asyncio
import json

import pytest

from engine.memory.skill_editor import matching
from engine.memory.skill_evals import optimize, target, triggers
from engine.memory.skill_evals.improve import clean_description

REQUESTS = [
    ("summarise orders csv files and flag odd rows", True),
    ("summarise the CSV of orders for March", True),
    ("csv summary of the orders please", True),
    ("fill PDF forms with pypdf", False),
    ("what is the weather in Rome", False),
    ("build the monthly report", False),
    ("use csv-summary on sales.csv", True),
]


def run(coroutine):
    return asyncio.run(coroutine)


def queries(rows=REQUESTS):
    return [{"query": text, "should_trigger": wanted} for text, wanted in rows]


def test_the_unchanged_description_gives_the_editors_verdict_for_every_request(world):
    services = world.services
    run(services.skills.save("monthly report", "builds the monthly report", "print('report')", "u1",
                             deduplicate=False))
    found = target.locate(services, world.path, None)
    prepared = run(triggers.prepare(services, found, queries(), "u1"))
    assert prepared.notes == [] and len(prepared.skills) == 2
    measured = run(triggers.measure(services, prepared, [found.skill.description]))[0]
    for row in measured["rows"]:
        editor = run(matching.test_request(services, row["query"], kind="file", target=world.path, user_id="u1",
                                           project_root=None, restricted=False))
        assert (row["selected"], row["rank"], row["inlined"]) == (editor["selected"], editor["rank"],
                                                                  editor["inlined"]), row["query"]
        if editor["selected"]:
            assert row["score"] == pytest.approx(editor["score"], abs=1e-3)
    assert {row["query"]: row["selected"] for row in measured["rows"]}["use csv-summary on sales.csv"]  # named: 0.9
    assert world.client.chats == []                                     # no chat model in the measure


def test_a_candidate_description_costs_one_embedding_and_moves_the_verdict(world):
    services = world.services
    found = target.locate(services, world.path, None)
    prepared = run(triggers.prepare(services, found, queries([("fill PDF forms with pypdf", True)]), None))
    before = len(world.client.embedded)
    measured = run(triggers.measure(services, prepared, ["summarise CSV of orders", "fill PDF forms with pypdf"]))
    assert len(world.client.embedded) - before == 2
    assert [m["accuracy"] for m in measured] == [0.0, 1.0]
    assert measured[1]["rows"][0]["rank"] in (1, 2)
    tie = run(triggers.measure(services, prepared, ["fill PDF forms with pypdf"], triggers.INLINED))[0]
    assert tie["rows"][0]["inlined"] is False                 # the same text as pdf-forms: that one is inlined
    named = run(triggers.prepare(services, found, queries([("use csv-summary on sales.csv", True)]), None))
    inlined = run(triggers.measure(services, named, ["anything"], triggers.INLINED))[0]
    assert inlined["rows"][0]["inlined"] is True and inlined["rows"][0]["score"] == 0.9


def test_switched_off_folders_and_a_user_only_skill_are_said(world):
    services = world.services
    services.settings.agent.portable_skills = False
    found = target.locate(services, world.path, None)
    prepared = run(triggers.prepare(services, found, queries(), None))
    assert triggers.NOTE_FOLDERS_OFF in prepared.notes
    assert run(triggers.measure(services, prepared, [found.skill.description]))[0]["rows"][0]["selected"] is False


def test_the_split_is_stratified_and_the_same_every_time():
    rows = [{"query": f"yes {n}", "should_trigger": True} for n in range(10)] + \
           [{"query": f"no {n}", "should_trigger": False} for n in range(10)]
    train, test = optimize.split(rows)
    assert len(train) == 12 and len(test) == 8 and sum(q["should_trigger"] for q in test) == 4
    assert optimize.split(list(reversed(rows)))[1] != [] and optimize.split(rows) == (train, test)
    assert not {q["query"] for q in train} & {q["query"] for q in test}


def test_queries_are_cleaned_saved_and_generated(world, tmp_path):
    rows = [{"query": "  a\n b ", "should_trigger": True}, {"query": "A B", "should_trigger": False}, "x",
            {"query": "", "should_trigger": True}, {"query": "c", "should_trigger": "yes"}]
    assert optimize.clean_queries(rows) == [{"query": "a b", "should_trigger": True},
                                            {"query": "c", "should_trigger": False}]
    assert optimize.save_queries(tmp_path, rows) == optimize.load_queries(tmp_path)
    found = target.locate(world.services, world.path, None)
    world.client.answers.append(json.dumps({"queries": [{"query": "sum orders.csv", "should_trigger": True},
                                                        {"query": "fill a PDF", "should_trigger": False}]}))
    from engine.memory.skill_evals.model_ask import asker
    generated = run(optimize.generate_queries(found, asker(world.services), "m", count=2))
    assert generated == [{"query": "sum orders.csv", "should_trigger": True},
                         {"query": "fill a PDF", "should_trigger": False}]
    assert "csv-summary" in world.client.chats[0][1][1]["content"]


def test_the_loop_proposes_from_train_failures_and_keeps_the_best_held_out(world):
    services = world.services
    found = target.locate(services, world.path, None)
    rows = queries([("fill PDF forms with pypdf", True), ("fill the PDF forms of the tax office", True),
                    ("pypdf fill PDF forms quickly", True), ("fill PDF forms with pypdf now", True),
                    ("what is the weather in Rome", False), ("build the monthly report", False),
                    ("book a table for two", False), ("translate this poem", False)])
    train, test = optimize.split(rows)
    held_out = {q["query"] for q in test}
    proposals = ["fill PDF forms with pypdf", "fill PDF forms with pypdf", "<b>fill PDF forms</b> tax office pypdf"]
    seen = []

    async def ask(model, messages, schema):
        seen.append(messages[1]["content"])
        return {"description": proposals.pop(0)}

    rounds = []

    async def on_round(label):
        rounds.append(label)

    result = run(optimize.optimize(services, found, rows, ask, "m", user_id=None, rounds=5, on_round=on_round))
    attempts = result["attempts"]
    assert attempts[0]["description"] == found.skill.description and attempts[0]["round"] == 0
    assert attempts[1]["description"] == "fill PDF forms with pypdf"
    assert result["best"]["test_accuracy"] >= result["before"]["test_accuracy"] and result["improved"]
    assert all(row["pass"] for row in attempts[-1]["train"]) or len(attempts) == 6
    assert rounds[0] == "round 0" and len(rounds) == len(attempts)
    assert not any(query in text for text in seen for query in held_out)            # the held-out stay unseen
    saved = json.loads((found.root(services.settings) / optimize.RESULT_FILE).read_text())
    assert saved["best"]["round"] == result["best"]["round"] and saved["base_hash"] == found.base_hash
    with pytest.raises(ValueError, match="two requests"):
        run(optimize.optimize(services, found, rows[:3], ask, "m", user_id=None))


def test_a_repeated_proposal_is_asked_again_then_the_loop_stops(world):
    services = world.services
    found = target.locate(services, world.path, None)
    rows = queries([("fill PDF forms with pypdf", True), ("pypdf fill PDF forms", True), ("PDF forms pypdf", True),
                    ("the weather in Rome", False), ("a table for two", False), ("this poem", False)])
    calls = []

    async def ask(model, messages, schema):
        calls.append(1)
        return {"description": found.skill.description}

    result = run(optimize.optimize(services, found, rows, ask, "m", user_id=None, rounds=3))
    assert len(calls) == 2 and len(result["attempts"]) == 1 and result["improved"] is False


def test_a_proposed_description_is_cleaned():
    assert clean_description("  two\nlines <tag>x</tag> ") == "two lines tagx/tag"
    assert len(clean_description("a" * 2000)) == 1024
    best = optimize.best([{"round": 0, "test_accuracy": 0.5, "train_accuracy": 0.5},
                          {"round": 1, "test_accuracy": 0.75, "train_accuracy": 0.25},
                          {"round": 2, "test_accuracy": 0.75, "train_accuracy": 0.25}])
    assert best["round"] == 1
