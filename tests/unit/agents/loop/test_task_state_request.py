"""The task state never rewrites the request (live 2026-10-31, trains Oxford to Heathrow)."""

import asyncio

from engine.agents.loop import task_state_compactor as tsc
from engine.agents.loop.robustness import RobustnessMixin  # noqa: F401 (the module the driver lives in)

REQUEST = ("dobbiamo prendere un treno qui da oxford tra le 12 - 13 per essere all'aereoporto di heathrow attorno "
           "al massimo alle 15 puoi controllare i treni in internet ? tempi e costi")
# The step-13 summary of the trace 20261031-051805_d25981
SUMMARY = ("1. Goal and constraints: User needs to take a train from Oxford to London Paddington between "
           "12:00 and 13:00 on Saturday.\n"
           "2. Files inspected or edited: No files.\n"
           "3. Commands run and important results: web_search (8+ queries).\n"
           "4. Decisions taken, rejected approaches, known bugs: Decided to use public web search. Rejected a direct "
           "Oxford–Heathrow service — none exists; the route is Oxford → London Paddington.\n"
           "5. Pending steps: 1. Find exact departure times.")
RESULTS = [{"role": "tool", "content": "Trains from Oxford to London Paddington: 44 per day, from £4."}]


def test_the_goal_section_is_the_request_word_for_word():
    text = tsc.checked_summary(SUMMARY, REQUEST, RESULTS)
    goal = text.split("\n2. ")[0]
    assert REQUEST in goal and "Liverpool" not in goal
    assert "2. Files inspected" in text and "5. Pending steps" in text


def test_a_summary_without_a_goal_section_gets_one():
    assert tsc.with_verbatim_goal("3. Commands run: ok", REQUEST).startswith(f"{tsc.GOAL_HEAD} {tsc.VERBATIM_LABEL} {REQUEST}")


def test_a_short_request_keeps_the_reading_labelled_under_it():
    text = tsc.with_verbatim_goal("1. Goal and constraints: finish the report on trains\n2. Files inspected: none", "vai avanti")
    assert "vai avanti" in text and tsc.READING_LABEL in text and "finish the report" in text


def test_no_request_leaves_the_summary_alone():
    assert tsc.with_verbatim_goal(SUMMARY, "") == SUMMARY


def test_a_rejection_no_tool_said_is_marked():
    text = tsc.mark_unverified(SUMMARY, RESULTS)
    assert text.count(tsc.UNVERIFIED_MARK) == 1
    assert "none exists;" + tsc.UNVERIFIED_MARK in text


def test_a_rejection_a_tool_said_stays_as_it_is():
    results = [{"role": "tool", "content": "There is no direct Oxford to Heathrow service on Saturdays."}]
    assert tsc.UNVERIFIED_MARK not in tsc.mark_unverified(SUMMARY, results)


def test_the_words_of_the_claim_in_a_positive_line_are_no_evidence():
    results = [{"role": "tool", "content": "Direct Oxford to Heathrow trains run hourly."}]
    assert tsc.UNVERIFIED_MARK in tsc.mark_unverified(SUMMARY, results)


def test_a_summary_without_claims_is_returned_untouched():
    plain = "3. Commands run and important results: web_search -> ok"
    assert tsc.mark_unverified(plain, []) == plain


class _Trace:
    def __init__(self):
        self.events = []

    def event(self, kind, text="", **_):
        self.events.append((kind, text))

    def record_call(self, **_):
        pass


class _Driver(RobustnessMixin):
    def __init__(self, reply):
        from types import SimpleNamespace as NS

        self.calls = 0
        outer = self

        async def chat(model, messages, tools=None, think=None, options=None, **_):
            outer.calls += 1
            return reply

        async def status(_):
            pass

        self._services = NS(ollama=NS(chat=chat))
        self._config = NS(model=NS(name="m", has_thinking=False))
        self._ctx = NS(status=status)
        self._trace = _Trace()
        self._request_text = REQUEST
        self.prompt_tokens = self.output_tokens = 0

    def _tools_tokens(self):
        return 0

    def _tool_schemas(self):
        return None


def _state(driver, structured=True):
    previous = [{"role": "user", "content": REQUEST}, *RESULTS]
    return asyncio.run(driver._model_task_state(previous, [], {"num_ctx": 8192}, structured, 500))


def test_an_empty_summary_falls_back_with_the_request_and_later_ones_cost_no_call():
    driver = _Driver({"content": ""})
    first = _state(driver)
    assert " ".join(REQUEST.split()) in first and tsc.FALLBACK_TITLE in first
    assert ("compaction_failed", "empty summary") in driver._trace.events
    second = _state(driver)
    assert driver.calls == 1 and REQUEST in second                  # one failure is the only wait of the turn


def test_a_model_summary_reaches_the_window_with_the_request():
    driver = _Driver({"content": SUMMARY})
    text = _state(driver, structured=False)
    assert driver.calls == 1 and REQUEST in text.split("\n2. ")[0] and tsc.UNVERIFIED_MARK in text
