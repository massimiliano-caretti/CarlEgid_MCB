"""
RSN-8, subtask experience memory (engine/agents/reasoning/experience/, switch reasoning.subtask_memory): the entry's
schema and its leak guard (never a patch, code, a test detail, a file or line reference), the store (only ACTIVE
entries are ever retrieved), the deterministic structural retrieval with its refusals, the precedence rule of the
single hint slot (a method card first, the experience recorded as suppressed), nothing at all with the switch off,
and the retrieval time on the turn path.
"""

from __future__ import annotations

import json
import time
from types import SimpleNamespace

import pytest

from engine.agents.intent import IntentContract
from engine.agents.reasoning import representation as rep
from engine.agents.reasoning import slot
from engine.agents.reasoning import turn as reasoning_turn
from engine.agents.reasoning.experience import entry as ex
from engine.agents.reasoning.experience import retrieve
from engine.agents.reasoning.experience.store import ExperienceStore
from engine.agents.reasoning.exposure import Exposure

SERVICE = {"entities": ["service", "records API", "keys"], "objective": {"sense": "min", "of": "record requests"},
           "relations": [{"kind": "depends_on", "between": ["service", "records API"]}],
           "variables": [{"name": "batch", "domain": "set"}],
           "constraints": [{"kind": "capacity", "text": "the bulk endpoint takes at most 200 keys per call"}]}


def experience(**changes) -> ex.Experience:
    data = dict(category="optimise", intent="cut the record requests of a slow service with bulk reads",
                principle="Collect the distinct keys first, then read them in bounded bulk calls and map the answers "
                          "back by key.",
                prerequisite="A bulk read exists and the reads need not observe writes made in between.",
                counterexample="Reads that must see each preceding write: batching returns stale data.",
                objectives=["min"], atoms=["constraint:capacity", "relation:depends_on", "domain:set"],
                requires=["property:batchable"], excludes=["property:order_dependent"],
                sources=["task-micro-m04_order_discount#42"], model="main", status=ex.ACTIVE)
    data.update(changes)
    return ex.Experience(**data)


def structure(properties=(), **changes) -> rep.ProblemStructure:
    parsed, errors = rep.parse_object({**SERVICE, "properties": list(properties), **changes})
    assert parsed is not None, errors
    return parsed


@pytest.fixture(scope="module")
def database(tmp_path_factory):
    from engine.storage.database import Database

    return Database(tmp_path_factory.mktemp("experiences") / "engine.sqlite3")


# --------------------------------------------------------------------------- #
# The entry
# --------------------------------------------------------------------------- #

def test_a_valid_entry_and_what_a_broken_one_lacks():
    good = experience()
    assert ex.validate(good) == [] and good.key == f"{good.id}@1" and good.id.startswith("exp-")
    assert ex.Experience.from_dict(good.to_dict()) == good
    for change, expected in [
            (dict(category="magic"), "category magic"), (dict(intent=""), "intent must be a text"),
            (dict(objectives=["guess"]), "objectives must list"), (dict(atoms=["property:shiny"]), "unknown atom"),
            (dict(requires=["property:batchable"], excludes=["property:batchable"]), "both required and excluded"),
            (dict(sources=[]), "sources must name")]:
        assert any(expected in p for p in ex.validate(experience(**change))), change


@pytest.mark.parametrize("text, why", [
    ("Apply this:\n@@ -1,3 +1,4 @@\n+ cache = {}", "a patch"),
    ("Use ```python\nx = 1```", "a patch"),
    ("Write def fetch_all(keys): first", "code"),
    ("The check test_bulk_order passes once ordered", "a test detail"),
    ("Look at the hidden suite first", "a test detail"),
    ("Change records/client.py to batch", "a file name"),
    ("The loop at line 42 is the slow part", "a line reference"),
])
def test_the_leak_guard_refuses_patches_code_and_test_details(text, why):
    assert any(why in p for p in ex.validate(experience(principle=text))), ex.validate(experience(principle=text))


def test_a_forbidden_term_of_the_source_task_is_refused():
    entry = experience(intent="the order discount case: cut its record requests")
    assert ex.validate(entry, forbidden=["order discount"]) and not ex.validate(entry, forbidden=["m04_order"])


def test_the_hint_is_one_line_within_the_slot():
    line = experience().hint(slot.HINT_CHARS - len(slot.PREFIX))
    assert "\n" not in line and len(line) <= slot.HINT_CHARS - len(slot.PREFIX)
    assert line.startswith("Verified experience (optimise: ")


# --------------------------------------------------------------------------- #
# The store
# --------------------------------------------------------------------------- #

def test_the_store_keeps_versions_and_only_active_entries_are_read(database):
    store = ExperienceStore(database)
    active, candidate = experience(), experience(intent="another way to cut requests", status=ex.CANDIDATE)
    assert store.add(active) == active.key and store.add(active) is None          # the same id@version: ignored
    assert store.add(candidate) == candidate.key
    assert [e.key for e in store.by_status()] == [active.key]                    # a candidate is never retrieved
    assert [e.key for e in store.by_status(ex.CANDIDATE)] == [candidate.key]
    first = store.version()
    assert first.startswith("1 active ")
    assert store.set_status(candidate.key, ex.ACTIVE, {"rule": "LAB-2c", "allowed": True})
    assert store.validation(candidate.key)["allowed"] and store.get(candidate.key).status == ex.ACTIVE
    assert store.version() != first and store.version().startswith("2 active ")
    with pytest.raises(ValueError):
        store.add(experience(principle="see records/client.py"))
    for key in (active.key, candidate.key):
        store.set_status(key, ex.RETIRED)
    assert store.by_status() == []


# --------------------------------------------------------------------------- #
# Retrieval
# --------------------------------------------------------------------------- #

def test_retrieval_aligns_on_the_structure_and_refuses_the_counterexample():
    entries = [experience()]
    found = retrieve.retrieve(entries, structure(["batchable"]), IntentContract(goal="speed up the service"))
    assert found.chosen is not None and found.chosen.key == entries[0].key and found.score >= retrieve.MIN_SCORE
    refuted = retrieve.retrieve(entries, structure(["batchable", "order_dependent"]))
    assert refuted.chosen is None and refuted.refused[entries[0].key] == ["refuted by property:order_dependent"]
    unproven = retrieve.retrieve(entries, structure())
    assert unproven.chosen is None and "needs property:batchable (not established)" in unproven.refused[entries[0].key]
    other = rep.parse_object({"objective": {"sense": "estimate"}, "properties": ["uncertain"]})[0]
    assert retrieve.retrieve(entries, other).scores == {} and retrieve.retrieve(entries, other).refused == {}


def test_retrieval_is_deterministic_and_the_intent_breaks_structural_ties():
    near = experience(intent="cut record requests of a slow service")
    far = experience(intent="lower the number of truck trips for parcels")
    shape = structure(["batchable"])
    contract = IntentContract(goal="the service makes too many record requests")
    answers = {retrieve.retrieve(order, shape, contract).chosen.key for order in ([near, far], [far, near])}
    assert answers == {near.key}
    scores = retrieve.retrieve([near, far], shape, contract).scores
    assert scores[near.key] > scores[far.key]


# --------------------------------------------------------------------------- #
# The single hint slot: the precedence rule
# --------------------------------------------------------------------------- #

def apply_both(properties, method_hints: bool):
    from engine.agents.reasoning.methods import matcher

    contract = IntentContract(goal="speed up the service")
    exposure = Exposure(hard=True, structure_requested=True, structure_status="valid")
    shape = structure(properties)
    if method_hints:
        matcher.apply(contract, shape, exposure)
    retrieve.apply(contract, shape, exposure, [experience()], "1 active x")
    return contract, exposure


def test_a_method_card_takes_the_slot_first_and_the_experience_is_recorded_suppressed():
    contract, exposure = apply_both(["batchable"], method_hints=True)
    assert exposure.hint_source == slot.METHOD and exposure.chosen == "bin_packing@1"
    assert exposure.experience_chosen == experience().key and exposure.experience_suppressed
    assert exposure.slot_rule == retrieve.PRECEDENCE == slot.RULE
    assert slot.RULE.index("method") < slot.RULE.index("experience") < slot.RULE.index("assistant")
    assert exposure.suppressed == {slot.EXPERIENCE: experience().key}
    assert contract.note().count(slot.PREFIX) == 1
    assert f"suppressed experience {experience().key}" in exposure.line()


def test_the_experience_takes_an_empty_slot():
    contract, exposure = apply_both(["batchable"], method_hints=False)
    assert exposure.hint_source == slot.EXPERIENCE and exposure.chosen == experience().key
    assert not exposure.experience_suppressed and contract.hint.startswith(slot.PREFIX + "Verified experience")
    assert exposure.to_dict()["version"] == 3 and exposure.memory_version == "1 active x"


def test_nothing_fits_nothing_is_sent():
    contract, exposure = apply_both([], method_hints=True)
    assert contract.hint == "" and not exposure.hint_sent and exposure.experience_chosen == ""
    assert exposure.experience_refused == {experience().key: ["needs property:batchable (not established)"]}


# --------------------------------------------------------------------------- #
# The switch and the turn path
# --------------------------------------------------------------------------- #

def loop_with(database, subtask_memory: bool, structure_data: dict):
    events = []
    settings = SimpleNamespace(reasoning=SimpleNamespace(problem_structure=True, method_hints=False,
                                                         subtask_memory=subtask_memory))
    loop = SimpleNamespace(intent=IntentContract(goal="speed up the service"), _services=SimpleNamespace(
        settings=settings, database=database),
        _trace=SimpleNamespace(event=lambda kind, text, **data: events.append((kind, data))))
    exposure = reasoning_turn.after_contract(loop, {"structure": json.dumps(structure_data)})
    return loop, exposure, events


def test_off_the_note_is_byte_identical_and_on_it_ends_with_the_experience(database):
    store = ExperienceStore(database)
    store.add(experience(intent="bulk reads for a slow records service"))
    data = {**SERVICE, "properties": ["batchable"]}
    off_loop, off_exposure, _ = loop_with(database, False, data)
    assert not off_exposure.experience_matched and off_loop.intent.hint == "" and off_exposure.experience_ms == 0
    on_loop, on_exposure, events = loop_with(database, True, data)
    assert on_exposure.hint_source == slot.EXPERIENCE and events[0][1]["experience_chosen"]
    assert on_loop.intent.note().replace("\n" + on_loop.intent.hint, "") == off_loop.intent.note()
    # no structure asked (a simple turn, or problem_structure off): nothing at all
    assert reasoning_turn.after_contract(on_loop, {}) is None and reasoning_turn.after_contract(on_loop, None) is None


def test_retrieval_time_on_the_turn_path_with_a_full_store(database):
    store = ExperienceStore(database)
    for index in range(200):
        store.add(experience(intent=f"variant {index} of cutting requests", sources=[f"task-x#{index}"]))
    data = {**SERVICE, "properties": ["batchable"]}
    loop_with(database, True, data)                                          # the first read parses the rows
    timings = []
    for _ in range(20):
        started = time.perf_counter()
        _loop, exposure, _events = loop_with(database, True, data)
        timings.append((time.perf_counter() - started) * 1000)
        assert exposure.experience_ms > 0 and len(exposure.experience_scores) >= 200
    timings.sort()
    print(f"\nRSN-8 retrieval, 200+ active entries: median {timings[10]:.2f} ms per hard turn "
          f"(retrieval alone {exposure.experience_ms:.2f} ms)")
    assert timings[10] < 50
