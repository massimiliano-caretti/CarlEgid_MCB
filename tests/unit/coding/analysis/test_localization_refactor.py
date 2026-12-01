"""
CA-10: refactor-only coding turns (renames, module splits, migrations, speed-ups) are localized too, deterministic only,
with agent.localization_refactor on (engine/coding/analysis/localization/turn.py, REFACTOR_REQUEST in
engine/coding/verification/acceptance.py). Off = those turns exactly as before.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.coding.analysis.localization import turn as T
from engine.coding.verification.loop_hooks import REFACTOR_REQUEST

# The v2 prompts the bug / feature test misses (bench/suite_v2, their opening sentences)
REFACTOR_PROMPTS = {
    "07_rename_customer_client": "Nel pacchetto crm rinomina la classe Customer in Client ovunque (codice, test, "
                                 "README) e sposta il modulo crm/customer.py in crm/client.py.",
    "08_split_utils_module": "utils.py has become a grab bag. Split it into a package: textkit/strings.py with "
                             "slugify and truncate. Then delete utils.py and update every import in the project.",
    "10_utcnow_migration": "Da Python 3.12 datetime.utcnow() e datetime.utcfromtimestamp() sono deprecati. Migra tutto "
                           "il pacchetto tracker a datetime \"aware\" in UTC.",
    "15_perf_dedup": "Importing the 20,000-customer file takes minutes: dedup.matching.find_duplicates and "
                     "unique_records are too slow. Make them fast without changing their signatures.",
    "16_perf_moving_median": "Il report giornaliero dei sensori ci mette troppo: sensors.stats.moving_median impiega "
                             "decine di secondi. Rendila veloce mantenendo esattamente gli stessi risultati.",
}
PLAIN_CHAT = ["ciao, come stai?", "What's the weather in Rome tomorrow?", "Explain how this function works.",
              "Write me a short poem about the sea.", "grazie mille, perfetto", "Tell me about the history of Rome.",
              "Quanto fa 12 per 7?", "Summarize the README for me."]
BUG = "The invoice total is wrong: fix apply_discount in app/money.py."


@pytest.mark.parametrize("task", sorted(REFACTOR_PROMPTS))
def test_the_v2_refactor_prompts_are_refactor_only(task):
    prompt = REFACTOR_PROMPTS[task]
    assert REFACTOR_REQUEST.search(prompt)
    assert not T.bug_or_feature(prompt) and T.refactor_only(prompt)


@pytest.mark.parametrize("text", PLAIN_CHAT)
def test_plain_chat_is_not_a_refactor(text):
    assert not REFACTOR_REQUEST.search(text) and not T.refactor_only(text)


def test_a_bug_or_feature_is_never_refactor_only():
    assert T.bug_or_feature(BUG) and not T.refactor_only(BUG)
    assert not T.refactor_only("Rename the helper and fix the crash in parse().")


class FakeResult:
    sources = ["names"]
    files, ranges, elapsed_s = [], [], 0.01

    def note(self):
        return "[Where to start] crm/customer.py"

    def card(self):
        return {"kind": "localization"}

    def to_dict(self):
        return {}


def _loop(tmp_path, refactor=None):
    agent = SimpleNamespace(localization=True, localization_model_picks=True, localization_max_s=45.0)
    if refactor is not None:
        agent.localization_refactor = refactor

    async def status(text):
        pass

    async def emit(event):
        pass

    async def early_query(request, max_tokens):
        return ""

    context = SimpleNamespace(project_root=str(tmp_path), plan_mode=False, effort="normal", conversation_id="c-ca10",
                              status=status, emit=emit)
    loop = SimpleNamespace(_config=SimpleNamespace(coding=True, stream_to_user=True, model=SimpleNamespace(has_tools=True)),
                           _ctx=context, _services=SimpleNamespace(settings=SimpleNamespace(agent=agent)),
                           _early_query=early_query, localization=None, task_recorder=None, notes=[],
                           _trace=SimpleNamespace(event=lambda *a, **k: None))
    loop.add_note = loop.notes.append
    return loop


@pytest.fixture
def recorded(monkeypatch):
    calls = {"localize": [], "spec": 0}

    async def localize(root, request_text, ask=None, **kwargs):
        calls["localize"].append(ask)
        return FakeResult()

    async def spec(loop, request_text, result):
        calls["spec"] += 1
        return ""

    from engine.agents.strategy import pre_step_budget, side_steps
    from engine.coding.analysis import reproduction, spec_inference
    monkeypatch.setattr(T, "localize", localize)
    monkeypatch.setattr(T, "spectrum_runner", lambda services, context: None)
    monkeypatch.setattr(reproduction, "request_first", lambda *a, **k: None)
    monkeypatch.setattr(spec_inference, "prepare", spec)
    monkeypatch.setattr(pre_step_budget, "allows_model", lambda loop, step: True)
    monkeypatch.setattr(pre_step_budget, "limited", lambda loop, seconds: seconds)
    monkeypatch.setattr(side_steps, "should_run", lambda loop, step: True)
    monkeypatch.setattr(side_steps, "record", lambda *a, **k: None)
    return calls


@pytest.mark.parametrize("refactor", [None, False])
def test_off_the_refactor_turn_is_untouched(tmp_path, recorded, refactor):
    loop = _loop(tmp_path, refactor)
    assert not T.wanted(loop, REFACTOR_PROMPTS["08_split_utils_module"])
    assert asyncio.run(T.prepare_turn(loop, REFACTOR_PROMPTS["08_split_utils_module"])) is None
    assert recorded["localize"] == [] and loop.notes == [] and loop.localization is None


def test_on_the_refactor_turn_is_localized_with_no_model_question(tmp_path, recorded):
    loop = _loop(tmp_path, True)
    result = asyncio.run(T.prepare_turn(loop, REFACTOR_PROMPTS["07_rename_customer_client"]))
    assert isinstance(result, FakeResult) and recorded["localize"] == [None] and recorded["spec"] == 0
    assert loop.notes == ["[Where to start] crm/customer.py"]


@pytest.mark.parametrize("refactor", [False, True])
def test_a_bug_turn_is_the_same_with_the_switch_on_or_off(tmp_path, recorded, refactor):
    loop = _loop(tmp_path, refactor)
    asyncio.run(T.prepare_turn(loop, BUG))
    assert recorded["localize"] == [loop._early_query] and recorded["spec"] == 1
    assert loop.notes == ["[Where to start] crm/customer.py"]
