"""
RSN-4, rules from examples (engine/agents/reasoning/rules.py, switch reasoning.rule_induction): the examples read
from the Intent Contract, the bounded DSL enumerator and the model's candidates all verified on every example, the
simplest consistent program reported as a hypothesis with its support and the others that fit, unsafe candidates
refused, the RULE line asked only on a hard turn with examples and the switch on (byte-identical otherwise), the
hint in the single slot below a method, and the search time (< 200 ms typical).
"""

from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace

import pytest

from engine.agents.intent import build_contract
from engine.agents.intent.detectors import examples_of
from engine.agents.modes import requirements as R
from engine.agents.reasoning import rules, slot
from engine.agents.reasoning import turn as reasoning_turn

# (request with examples, the rule expected)
FIXTURES = [
    ("write f so that f(2) = 5, f(3) = 7 and f(10) = 21", "2 * x + 1"),
    ("sq(2) = 4, sq(3) = 9, sq(5) = 25", "x * x"),
    ("k(1) = 3, k(2) = 6, k(3) = 11, k(4) = 18", "x * x + 2"),
    ("slug('Hello World') returns 'hello-world' and slug('A B C') returns 'a-b-c'", "'-'.join(x.lower().split())"),
    ("with input [3,1,2] returns [1,2,3]; with input [5,4] returns [4,5]", "sorted(x)"),
    ("g(3, 4) = 7 and g(10, 2) = 12", "a + b"),
    ("h([1,2,2,3]) = 3, h([5,5]) = 1", "len(set(x))"),
    ("spread([3,9,4]) = 6, spread([1,1]) = 0", "max(x) - min(x)"),
    ("rev('abc') = 'cba', rev('ab') = 'ba'", "x[::-1]"),
]
REQUEST = ("In text/slugs.py write slugify(title) that turns a title into a URL slug: slugify('Hello World') returns "
           "'hello-world' and slugify('A B C') returns 'a-b-c'. Add tests, keep the module's public names and do not "
           "touch text/render.py at all; the slugs must stay stable for the links already published on the site, so "
           "the same title must always give the same slug, today and after any later change of this module.")


# --------------------------------------------------------------------------- #
# The search
# --------------------------------------------------------------------------- #

def test_examples_are_read_from_calls_and_values():
    assert rules.parse_examples(examples_of("f(2) = 5, f(3) = 7")) == [((2,), 5), ((3,), 7)]
    assert rules.parse_examples(examples_of("with input [3,1] returns [1,3]; with input [2] returns [2]")) == \
        [(([3, 1],), [1, 3]), (([2],), [2])]
    assert rules.parse_examples(examples_of("f(2) = 5, f(3, 4) = 7")) is None            # arity disagrees
    assert rules.parse_examples(examples_of("f(2) = 5")) is None                         # one example: no rule


@pytest.mark.parametrize("request_text, expected", FIXTURES, ids=[e for _r, e in FIXTURES])
def test_the_simplest_consistent_rule_is_found(request_text, expected):
    found = rules.induce(examples_of(request_text))
    record = found.record()
    assert record["chosen"] == expected and record["support"] == f"{found.examples}/{found.examples}"
    assert all(rules.size_of(p.text) >= rules.size_of(expected) for p in found.consistent)
    assert record["source"] == "enumerator" and not record["stopped"]


def test_no_rule_when_nothing_fits_and_ambiguity_is_reported():
    assert rules.induce(examples_of("z(1) = 7, z(2) = 3, z(3) = 11, z(4) = 0")).chosen is None
    sort = rules.induce(examples_of("with input [3,1,2] returns [1,2,3]; with input [5,4] returns [4,5]"))
    assert len(sort.consistent) > 1 and sort.record()["alternatives"]
    assert "other rule(s) fit as well" in rules.hint_text(sort) and "a hypothesis, fits 2/2" in rules.hint_text(sort)


def test_the_model_candidates_are_verified_and_unsafe_ones_refused():
    found = rules.induce(examples_of("f(2) = 5, f(3) = 7, f(10) = 21"),
                         ["2*x + 1", "x + 3", "__import__('os').system('true')", "x.__class__", "(10 ** x)",
                          "'a' * 99999"])
    record = found.record()
    assert record["chosen"] == "2 * x + 1" and record["source"] == "model" and record["model_given"] == 6
    assert record["model_consistent"] == ["2 * x + 1"]
    for unsafe in ("__import__('os')", "x.__class__", "10 ** x", "'a' * 99999", "open('f')", "[c for c in x]" * 9,
                   "lambda: 1", "x if x else exec('1')"):
        assert rules.safe_program(unsafe, 1) is None, unsafe
    assert rules.safe_program("lambda x: sorted(x, reverse=True)", 1).run([2, 3]) == [3, 2]
    assert rules.safe_program("[v * 2 for v in x if v > 1]", 1).run([1, 2, 3]) == [4, 6]


def test_the_search_is_bounded_and_fast():
    timings = []
    for request_text, _expected in FIXTURES * 3:
        started = time.perf_counter()
        rules.induce(examples_of(request_text))
        timings.append((time.perf_counter() - started) * 1000)
    timings.sort()
    median = timings[len(timings) // 2]
    print(f"\nRSN-4 rule search: median {median:.1f} ms, max {timings[-1]:.1f} ms over {len(timings)} searches")
    assert median < 200
    capped = rules.induce(examples_of(FIXTURES[0][0]), budget_s=0.0)
    assert capped.stopped == "budget" and capped.searched == 0


# --------------------------------------------------------------------------- #
# The side question and the turn
# --------------------------------------------------------------------------- #

def recorder(answer: str):
    seen: list[tuple[str, int]] = []

    async def ask(prompt: str, max_answer_tokens: int = 0) -> str:
        seen.append((prompt, max_answer_tokens))
        return answer
    return ask, seen


LIST = "1. Write slugify(title) in text/slugs.py\n2. Add tests\nGOAL: URL slugs"
STRUCTURE = {"objective": {"sense": "find", "of": "slug rule"}, "entities": ["title", "slug"]}


def test_the_rule_line_is_asked_only_with_structure_and_is_split_off():
    base_ask, base = recorder(LIST)
    asyncio.run(R.extract_requirements(REQUEST, base_ask, contract_fields={}, structure=True))
    off_ask, off = recorder(LIST)
    asyncio.run(R.extract_requirements(REQUEST, off_ask, contract_fields={}, structure=True, rule=False))
    assert off == base and "RULE:" not in base[0][0]
    alone_ask, alone = recorder(LIST)
    asyncio.run(R.extract_requirements(REQUEST, alone_ask, contract_fields={}, rule=True))   # no structure: ignored
    plain_ask, plain = recorder(LIST)
    asyncio.run(R.extract_requirements(REQUEST, plain_ask, contract_fields={}))
    assert alone == plain
    fields: dict = {}
    answer = LIST + "\nSTRUCTURE: " + json.dumps(STRUCTURE) + "\nRULE: '-'.join(x.lower().split()) || x.lower()"
    on_ask, on = recorder(answer)
    requirements = asyncio.run(R.extract_requirements(REQUEST, on_ask, contract_fields=fields, structure=True,
                                                      rule=True))
    assert "RULE: <only when" in on[0][0] and on[0][1] == base[0][1] + rules.RULE_ANSWER_TOKENS
    assert fields["rule"] == "'-'.join(x.lower().split()) || x.lower()" and json.loads(fields["structure"]) == STRUCTURE
    assert not any("RULE" in item.text for item in requirements.items)


def loop_for(contract, rule_induction=True, method_hints=False, hard=True):
    settings = SimpleNamespace(reasoning=SimpleNamespace(problem_structure=True, rule_induction=rule_induction,
                                                         method_hints=method_hints))
    return SimpleNamespace(intent=contract, _trace=None, reasoning_hard=hard,
                           _services=SimpleNamespace(settings=settings))


def test_asks_wants_examples_a_hard_turn_and_the_switch():
    contract = build_contract(REQUEST, coding=True)
    assert reasoning_turn.asks(loop_for(contract), REQUEST) == {"structure": True, "rule": True}
    assert reasoning_turn.asks(loop_for(contract, rule_induction=False), REQUEST) == {"structure": True}
    assert reasoning_turn.asks(loop_for(contract, hard=False), REQUEST) == {"structure": False}
    assert reasoning_turn.asks(loop_for(contract), "Speed up the service please, it is slow") == {"structure": True}


def test_the_turn_puts_the_rule_in_the_slot_and_off_changes_nothing():
    fields = {"structure": json.dumps(STRUCTURE), "rule": "'-'.join(x.lower().split())"}
    off_contract = build_contract(REQUEST, coding=True)
    reasoning_turn.after_contract(loop_for(off_contract, rule_induction=False), dict(fields))
    on_contract = build_contract(REQUEST, coding=True)
    exposure = reasoning_turn.after_contract(loop_for(on_contract), dict(fields))
    assert off_contract.hint == "" and exposure.hint_source == slot.INDUCED
    assert "f(x) = '-'.join(x.lower().split())" in on_contract.hint and exposure.rule["source"] == "model"
    assert on_contract.note().replace("\n" + on_contract.hint, "") == off_contract.note()
    assert exposure.item_ms["rule"] > 0 and exposure.hint_delivered


def test_a_method_card_outranks_the_rule():
    contract = build_contract(REQUEST, coding=True)
    colouring = {"entities": list("ABC"), "objective": {"sense": "min", "of": "sessions"},
                 "relations": [{"kind": "conflict", "between": ["A", "B"]}]}
    exposure = reasoning_turn.after_contract(loop_for(contract, method_hints=True),
                                             {"structure": json.dumps(colouring)})
    assert exposure.hint_source == slot.METHOD and exposure.suppressed[slot.INDUCED].startswith("rule@1:")
