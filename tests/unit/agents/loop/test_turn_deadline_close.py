"""
A coding turn with a time budget from its caller closes itself (chat_budget.must_close, deadline_close.py) with the
honest state of the work; 38 of 95 recorded turns were cut with no closing answer. End to end on the real AgentLoop with
a fake model; a turn without a budget sends the same requests as before.
"""

from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace

import pytest

from engine.agents.loop import deadline_close
from tests.unit.agents.loop.test_lean_mode_loop import call, make_loop, project   # noqa: F401 (fixture)
from tests.unit.agents.strategy.test_turn_deadline import Budget, Clock

EDIT = call("editor", command="str_replace", path="shop/cart.py", old_str="    return sum(prices)\n",
            new_str="    return round(sum(prices), 2)\n")
VIEW = call("editor", command="view", path="shop/cart.py")
NOTICE = str(deadline_close.NOTICE)


def run(loop) -> str:
    return asyncio.run(asyncio.wait_for(loop.run(), 60))


def spending(budget, loop, after: dict[int, float]):
    """The time left after each number of model requests."""
    model = loop._services.ollama
    budget.remaining = lambda: after[max(k for k in after if k <= len(model.requests))]
    return budget


def test_the_turn_stops_at_the_step_boundary_and_says_the_state(services, project):   # noqa: F811
    loop, fake, conversation = make_loop(services, project, [VIEW, EDIT, call("terminal", command="echo never")])
    loop.strategy_budget = spending(Budget(0, 600), loop, {0: 600, 2: 15})
    final = run(loop)
    assert len(fake.requests) == 2 and loop.stop_reason == "step_limit"
    assert final.startswith(NOTICE) and "shop/cart.py" in final and "never run in this turn" in final
    saved = [m for m in services.conversations.list_messages(conversation) if m["role"] == "assistant"]
    assert NOTICE in saved[-1]["content"]                       # in the chat, not only returned
    assert "return round(sum(prices), 2)" in (project / "shop" / "cart.py").read_text()


def test_the_model_writes_the_report_when_it_fits_and_the_facts_stay(services, project):   # noqa: F811
    loop, fake, _ = make_loop(services, project, [VIEW, EDIT])
    asked = []

    async def chat(model, messages, tools=None, think=None, options=None):
        asked.append((messages[-1]["content"], options["num_predict"], tools))
        return {"content": "Done: rounding added, everything verified."}

    fake.chat = chat
    loop.strategy_budget = spending(Budget(0, 600, gen_tps=40), loop, {0: 600, 2: 15})
    final = run(loop)
    assert len(asked) == 1 and "the time of this turn is used up" in asked[0][0] and 0 < asked[0][1] <= 350
    assert asked[0][2] is None                                   # no tool in the closing step
    assert "Done: rounding added" in final and "never run in this turn" in final      # the claim never stands alone


@pytest.mark.parametrize("failure", ["error", "hang", "empty"])
def test_a_report_that_fails_is_replaced_by_the_facts(services, project, failure):   # noqa: F811
    loop, fake, _ = make_loop(services, project, [VIEW, EDIT])

    async def chat(*_args, **_options):
        if failure == "error":
            raise RuntimeError("model gone")
        if failure == "hang":
            await asyncio.sleep(50)
        return {"content": ""}

    fake.chat = chat
    loop.strategy_budget = spending(Budget(0, 90, gen_tps=400), loop, {0: 90, 2: 4.5})
    started = time.monotonic()
    final = run(loop)
    assert time.monotonic() - started < 20
    assert final.startswith(NOTICE) and "shop/cart.py" in final


def test_a_model_step_is_stopped_at_the_last_moment_and_its_words_are_kept(services, project):   # noqa: F811
    loop, fake, conversation = make_loop(services, project, [])

    async def endless(model, messages, tools=None, think=None, options=None):
        fake.requests.append({})
        yield {"message": {"content": "I am looking at the cart and"}, "done": False}
        await asyncio.sleep(50)
        yield {"message": {"content": " never"}, "done": True}

    fake.chat_stream = endless
    loop.strategy_budget = Clock(3.0, 30)
    loop.strategy_budget.end += 1.5                             # 4.5 s left: more than the closing step (3 s)
    started = time.monotonic()
    final = run(loop)
    assert 2.0 < time.monotonic() - started < 25 and len(fake.requests) == 1
    assert final.startswith(NOTICE)
    texts = [m["content"] for m in services.conversations.list_messages(conversation) if m["role"] == "assistant"]
    assert any("looking at the cart and" in text and "interrupted" in text for text in texts) and NOTICE in texts[-1]


def test_a_tool_with_no_limit_of_its_own_stops_with_the_turn(services, project):   # noqa: F811
    from engine.agents.loop import call_ceiling
    from engine.tools.framework.base import ToolResult

    class Slow:
        name, permission = "refactor", None

        async def run(self, arguments, context):
            await asyncio.sleep(arguments.get("wait", 50))
            return ToolResult("done")

    loop, _, _ = make_loop(services, project, [])
    loop.strategy_budget = Budget(1.0, 30)
    stopped = asyncio.run(call_ceiling.bounded(loop, Slow(), {"arguments": {}}))
    assert not stopped.ok and "not finished: time limit of the turn" in stopped.output
    assert asyncio.run(call_ceiling.bounded(loop, Slow(), {"arguments": {"wait": 0.01}})).ok


def test_a_turn_that_finishes_in_time_is_not_touched(services, project):   # noqa: F811
    answers = [VIEW, EDIT, call("finish", message="total() now rounds to 2 decimals.")]
    plain, first, _ = make_loop(services, project, answers)
    text = run(plain)
    (project / "shop" / "cart.py").write_text("def total(prices):\n    return sum(prices)\n\n\ndef double(x):\n    return x * 2\n")
    timed, second, _ = make_loop(services, project, answers)
    timed.strategy_budget = Budget(500, 600)
    assert run(timed) == text and NOTICE not in text and len(first.requests) == len(second.requests) == 3


def test_without_a_callers_budget_nothing_closes_and_the_requests_are_the_same(services, project):   # noqa: F811
    answers = [VIEW, EDIT, call("terminal", command="echo one"), call("finish", message="Done.")]
    seen = []
    for budget in (None, Budget(1, 3600, source="soft")):
        (project / "shop" / "cart.py").write_text("def total(prices):\n    return sum(prices)\n")
        loop, fake, conversation = make_loop(services, project, answers)
        loop.strategy_budget = budget
        final = run(loop)
        text = json.dumps([[r["messages"], r["tools"]] for r in fake.requests], ensure_ascii=False)
        seen.append((final, text.replace(conversation, "<chat>")))
        assert len(fake.requests) == 4 and not getattr(loop, "_closed_by_deadline", False)
    assert seen[0] == seen[1]


def test_side_questions_wait_as_always_without_a_budget(services, project):   # noqa: F811
    loop, fake, _ = make_loop(services, project, [])
    asked = []

    async def chat(model, messages, tools=None, think=None, options=None):
        asked.append(options["num_predict"])
        return {"content": "yes"}

    fake.chat = chat
    assert asyncio.run(loop.side_query("Is it done?", 700)) == "yes"
    loop.strategy_budget = Budget(200, 600)
    assert asyncio.run(loop.side_query("Is it done?", 700)) == "yes" and asked[0] == asked[1]
    loop.strategy_budget = Budget(22, 600)
    assert asyncio.run(loop.side_query("Is it done?", 700)) == "" and len(asked) == 2


def test_the_facts_of_a_cut_run_say_so():
    from engine.agents.loop.coding_close import facts

    loop = SimpleNamespace(modified_files=[], tool_log=[("run_tests", False), ("edit_file", True)],
                           tool_outputs=["Tests not finished: time limit of the turn. It neither passed nor failed.", "ok"])
    line = next(line for line in facts(loop) if "test run" in line)
    assert "not finished: time limit of the turn" in line and "FAILED" not in line and "1 edits made after it" in line
