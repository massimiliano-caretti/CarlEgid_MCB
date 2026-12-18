"""
"auto" on total time through the real routing (engine/llm/engines/total_time_select.py, turn_workload.py,
engine_health.py; RT-6, engines.total_time_selector), with the fake services of test_engine_routing.py and synthetic
calibration data: the switch off is the old rule exactly; on, the turn's size decides, the user's manual choice always
wins, an engine that lacks what the turn needs or that another running turn holds is never compared, an engine that
keeps failing pays a decaying penalty, the chat that stays on its model keeps its prompt cache, and every decision is
in the turn's trace with its numbers. The workload: the kind of task, the prompt from the chat's last request, the
answer's length from the live records of turns of the same kind (400 tokens without history).
"""

from __future__ import annotations

import asyncio
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.llm.engines import routing, turn_route
from engine.llm.engines import engine_health, total_time as tt, turn_workload
from engine.llm.engines.calibration_store import ACCEPTED, Result
from engine.llm.engines.proposals import AutoTable
from engine.llm.speeds import inference_metrics
from tests.unit.llm.engines.test_engine_routing import Llama, world as routing_world  # noqa: F401

MODEL, COLI = "inkling:q4", "Inkling-Q4@colibri"
ROOT = Path(__file__).resolve().parents[4]


def result(engine, target, ttft, decode, prompt, load):
    return Result(engine=engine, target=target, ok=True, machine="pc", build="b", measured_at=1.0, ttft_s=ttft,
                  decode_tps=decode, prompt_tps=prompt, load_s=load)


RESULTS = {"ollama": result("ollama", MODEL, 0.30, 40.0, 1500.0, 2.5),
           "llamacpp": result("llamacpp", MODEL, 0.25, 90.0, 2500.0, 3.0),
           "colibri": result("colibri", COLI, 0.25, 90.0, 2500.0, 3.0)}


def install(*engines):
    groups = {"k": {"model": MODEL, "kind": "ollama", "today": "ollama",
                    "members": {"ollama": MODEL, "llamacpp": MODEL, "colibri": COLI}}}
    proposals = {e: {"id": e, "group": "k", "engine": e, "target": RESULTS[e].target, "status": ACCEPTED}
                 for e in engines}
    routing.set_calibration(AutoTable(groups, {"k": dict(RESULTS)}, proposals))


@pytest.fixture()
def world(routing_world):
    routing_world.services.llamacpp = Llama()                       # today = Ollama for inkling:q4
    routing_world.services.settings.engines.total_time_selector = True
    loaded = [{"name": MODEL, "size_vram": 1}]

    async def loaded_models():
        return loaded

    routing_world.services.ollama.loaded_models = loaded_models
    routing_world.loaded = loaded
    engine_health.MEMORY.switched_at.clear()
    engine_health.MEMORY.last.clear()
    inference_metrics.reset()
    install("llamacpp")
    yield routing_world
    routing.set_calibration(None)


def work(tokens, task=tt.CHAT, conversation="c1", turns=1, needs=("tools",), prompt=2000, fresh=200):
    return tt.Workload(task=task, conversation=conversation, prompt_tokens=prompt, fresh_tokens=fresh,
                       output_tokens=tokens, turns=turns, needs=needs)


def turn(world, workload, user_id=None):
    async def emit(event):
        pass

    async def run():
        chosen = await routing.apply(world.services, world.services.models.infos[MODEL],
                                     SimpleNamespace(user_id=user_id, restricted=False), emit, workload=workload)
        return chosen, turn_route.snapshot(), turn_route.attributed(MODEL)

    return asyncio.run(run())


# ------------------------------------------------------------------ off = the old rule, nothing of RT-6 read
OFF_SCRIPT = f"""
import asyncio, pathlib, sys, tempfile
from types import SimpleNamespace
from tests.unit.llm.engines.test_engine_routing import Llama, world
from engine.llm.engines import routing, turn_route
from engine.llm.engines.calibration_store import ACCEPTED, Result
from engine.llm.engines.proposals import AutoTable

MODEL = {MODEL!r}
w = world.__wrapped__(pathlib.Path(tempfile.mkdtemp()))
w.services.llamacpp = Llama()
async def loaded():
    return [{{"name": MODEL, "size_vram": 1}}]
w.services.ollama.loaded_models = loaded
def result(engine, decode, load):
    return Result(engine=engine, target=MODEL, ok=True, machine="pc", build="b", measured_at=1.0, ttft_s=0.3,
                  decode_tps=decode, prompt_tps=1500.0, load_s=load)
routing.set_calibration(AutoTable({{"k": {{"model": MODEL, "members": {{"ollama": MODEL, "llamacpp": MODEL}}}}}},
                                  {{"k": {{"ollama": result("ollama", 40.0, 2.5), "llamacpp": result("llamacpp", 90.0, 3.0)}}}},
                                  {{"p": {{"id": "p", "group": "k", "engine": "llamacpp", "target": MODEL,
                                         "status": ACCEPTED}}}}))
async def emit(event):
    pass
async def run():
    await routing.apply(w.services, w.services.models.infos[MODEL], SimpleNamespace(user_id=None, restricted=False),
                        emit)
    return turn_route.snapshot(), turn_route.attributed(MODEL).to_dict()
bound, asked = asyncio.run(run())
assert bound == {{MODEL: "llamacpp"}}, bound              # the old rule: 400 tokens assumed, a faster decode
assert "selection" not in asked and "task_kind" not in asked, asked
loaded_rt6 = [name for name in ("total_time", "total_time_select", "turn_workload", "engine_health")
              if "engine.llm.engines." + name in sys.modules]
assert loaded_rt6 == [], loaded_rt6
"""


def test_off_is_the_old_rule_and_imports_nothing_of_rt6():
    """In a process of its own (this module imports RT-6's modules itself)."""
    done = subprocess.run([sys.executable, "-c", OFF_SCRIPT], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-2000:]


def test_off_short_answers_still_move_on(world):
    """The contrast the study asked for: the old rule moves a 100-token turn too; total time does not."""
    _, bound, _ = turn(world, None)
    assert bound == {MODEL: "llamacpp"}
    _, bound, asked = turn(world, work(100))
    assert bound == {} and asked.selection["chosen"] == "ollama"


# ------------------------------------------------------------------ on: the turn's size decides
@pytest.mark.parametrize("tokens,engine", [(50, "ollama"), (100, "ollama"), (400, "llamacpp"), (1000, "llamacpp"),
                                           (4000, "llamacpp")])
def test_the_studys_table_through_the_routing(world, tokens, engine):
    chosen, bound, asked = turn(world, work(tokens))
    assert bound == ({} if engine == "ollama" else {MODEL: "llamacpp"})
    selection = asked.selection
    assert selection["chosen"] == engine and selection["rule"] == "total_time" and selection["loaded"] == "ollama"
    rows = {row["engine"]: row for row in selection["candidates"]}
    assert rows["ollama"]["warm"] and not rows["llamacpp"].get("warm")
    assert rows["llamacpp"]["release_s"] == tt.RELEASE_S["ollama"] and rows["llamacpp"]["load_s"] == 3.0
    assert asked.to_dict()["selection"] is selection and "total time" in asked.text()


@pytest.mark.parametrize("task", tt.KINDS)
def test_each_task_kind_is_recorded(world, task):
    _, _, asked = turn(world, work(50, task=task))
    assert asked.task == task and asked.to_dict()["task_kind"] == task and asked.turn > 0


def test_the_users_manual_choice_always_wins(world):
    world.selector.preferences.set(None, MODEL, "ollama")
    _, bound, asked = turn(world, work(4000))
    assert bound == {MODEL: "ollama"} and asked.selection is None
    world.selector.preferences.set(None, MODEL, "llamacpp")
    _, bound, asked = turn(world, work(50))
    assert bound == {MODEL: "llamacpp"} and asked.selection is None


def test_a_model_no_proposal_covers_reads_nothing(world):
    routing.set_calibration(None)
    _, bound, asked = turn(world, work(4000))
    assert bound == {} and asked.selection is None and asked.task == tt.CHAT     # its records still learn


# ------------------------------------------------------------------ capabilities before any comparison
def test_an_engine_lacking_what_the_turn_needs_is_not_compared(world):
    install("colibri")
    world.services.models.infos[COLI] = SimpleNamespace(name=COLI, source="remote", capabilities=["vision"],
                                                        context_length=32768)
    _, _, asked = turn(world, work(4000))
    rows = {row["engine"]: row for row in asked.selection["candidates"]}
    assert rows["colibri"]["excluded"] == "lacks tools" and asked.selection["chosen"] == "ollama"
    world.services.models.infos[COLI].capabilities = ["tools"]
    _, _, asked = turn(world, work(4000, needs=("tools",), prompt=40000))
    rows = {row["engine"]: row for row in asked.selection["candidates"]}
    assert "context of 32768" in rows["colibri"]["excluded"]
    _, _, asked = turn(world, work(4000, needs=("tools", "thinking")))
    assert {row["engine"]: row for row in asked.selection["candidates"]}["colibri"]["excluded"] == "lacks thinking"
    _, _, asked = turn(world, work(4000))
    assert asked.selection["chosen"] == "colibri"


def test_a_gpu_another_running_turn_holds_is_never_released(world):
    world.selector._coordinator = SimpleNamespace(reserved_by_others=lambda runtime, model="": 1,
                                                  active=lambda runtime, model="": 0)
    try:
        _, bound, asked = turn(world, work(4000))
    finally:
        world.selector._coordinator = None
    rows = {row["engine"]: row for row in asked.selection["candidates"]}
    assert bound == {} and "other running turn" in rows["llamacpp"]["excluded"]


def test_the_requests_running_on_the_engine_are_waited_for(world):
    store = inference_metrics.metrics()
    for index in range(3):
        store.records.append({"engine": "ollama", "status": "ok", "e2e_ms": 8000.0, "model": MODEL, "started": 0})
    world.selector._coordinator = SimpleNamespace(reserved_by_others=lambda runtime, model="": 0,
                                                  active=lambda runtime, model="": 2 if runtime == "ollama" else 0)
    try:
        _, _, asked = turn(world, work(100))
    finally:
        world.selector._coordinator = None
    rows = {row["engine"]: row for row in asked.selection["candidates"]}
    assert rows["ollama"]["queue_s"] == 16.0 and rows["llamacpp"]["queue_s"] == 16.0     # it drains Ollama first


# ------------------------------------------------------------------ health: a decaying penalty
def failures(engine, count, age_s, error="CUDA out of memory"):
    import time

    for _ in range(count):
        inference_metrics.metrics().records.append({"engine": engine, "status": "error", "error": error,
                                                    "model": MODEL, "started": time.time() - age_s})


def test_an_engine_that_keeps_failing_pays_until_it_fades(world):
    failures("llama-server", 3, age_s=10)
    _, bound, asked = turn(world, work(1000))
    rows = {row["engine"]: row for row in asked.selection["candidates"]}
    assert bound == {} and rows["llamacpp"]["penalty_s"] > 0 and "oom x3" in rows["llamacpp"]["notes"][-1]
    inference_metrics.reset()
    failures("llama-server", 3, age_s=6 * 3600)                     # hours ago: faded
    _, bound, _ = turn(world, work(1000))
    assert bound == {MODEL: "llamacpp"}


def test_health_counts_fallbacks_and_anomalous_speeds():
    records = [{"engine": "ollama", "requested_engine": "llamacpp", "fallback": True, "model": MODEL, "started": 100},
               {"engine": "llama-server", "status": "ok", "tokens_per_s": 20.0, "generated_tokens": 300,
                "model": MODEL, "started": 100},
               {"engine": "llama-server", "status": "error", "error": "read timed out", "model": MODEL, "started": 100},
               {"engine": "llama-server", "status": "ok", "tokens_per_s": 88.0, "generated_tokens": 300,
                "model": "other", "started": 100}]
    found = engine_health.health("llamacpp", {MODEL}, records, now=100, calibrated_tps=90.0)
    assert found.failures == pytest.approx(1.0 + 0.5 + 1.5) and found.decode_tps == 20.0 and found.penalty_s > 0
    assert "fallback x1" in found.note and "slow x1" in found.note and "timeout x1" in found.note
    assert engine_health.health("ollama", {MODEL}, records, now=100).failures == 0


# ------------------------------------------------------------------ next turn: the chat keeps its engine
def test_the_next_turn_of_the_chat_stays_where_its_prompt_is_cached(world):
    _, bound, _ = turn(world, work(1000))                         # moved to llama.cpp, which now holds the model
    assert bound == {MODEL: "llamacpp"} and engine_health.MEMORY.age("llamacpp") < tt.MIN_RESIDENCY_S
    assert engine_health.MEMORY.served("c1", MODEL) == "llamacpp"
    world.loaded.clear()
    world.services.llamacpp._server = SimpleNamespace(model=MODEL)
    _, bound, asked = turn(world, work(50))                       # short now: Ollama would have to load again
    rows = {row["engine"]: row for row in asked.selection["candidates"]}
    assert bound == {MODEL: "llamacpp"} and asked.selection["incumbent"] == "llamacpp"
    assert rows["llamacpp"]["prompt_s"] == pytest.approx(200 / 2500, abs=1e-3)       # only the new part read


# ------------------------------------------------------------------ the workload
@pytest.mark.parametrize("request_,agent,coding,complex_task,kind", [
    ({}, None, False, False, tt.CHAT), ({}, object(), True, True, tt.AGENTS), ({}, None, True, False, tt.CODING),
    ({"turn_kind": "coding"}, None, False, False, tt.CODING), ({"attachment_ids": ["a"]}, None, False, False, tt.RAG),
    ({"knowledge_collection": ""}, None, False, False, tt.RAG), ({"think": True}, None, False, False, tt.REASONING),
    ({"effort": "deep"}, None, False, False, tt.REASONING), ({}, None, False, True, tt.TOOLS)])
def test_task_kind(request_, agent, coding, complex_task, kind):
    request = SimpleNamespace(**request_)
    assert turn_workload.task_kind(request, agent=agent, coding=coding, complex_task=complex_task) == kind


def test_needs_follow_the_model_and_the_request():
    info = SimpleNamespace(capabilities=["tools", "vision", "thinking"])
    assert turn_workload.needs(SimpleNamespace(), info) == ("tools",)
    assert turn_workload.needs(SimpleNamespace(attachment_ids=["x"], think=True), info) == ("tools", "vision",
                                                                                              "thinking")
    assert turn_workload.needs(SimpleNamespace(fixed_tools=[]), SimpleNamespace(capabilities=["tools"])) == ()


def test_output_from_the_turns_of_the_same_kind():
    rows = [{"task_kind": "coding", "client": "chat", "turn": t, "generated_tokens": n}
            for t, n in ((1, 300), (1, 900), (2, 2000), (3, 1500), (3, 100))]
    rows.append({"task_kind": "chat", "client": "chat", "turn": 4, "generated_tokens": 60})
    rows.append({"task_kind": "coding", "client": "background", "turn": 5, "generated_tokens": 9999})
    assert turn_workload.output("coding", rows) == (1600, 2, "median of the last 3 coding turns")
    tokens, calls, source = turn_workload.output("chat", rows)
    assert (tokens, calls) == (turn_workload.TURN_TOKENS, 1) and "assumed" in source


def test_records_carry_the_turn_and_kind_only_when_noted():
    from engine.llm.backends.call_metering import metered_call

    class Client:
        served_by = {MODEL: ""}

        @metered_call
        async def chat(self, model, messages=None, tools=None, think=None, options=None):
            return {"message": {"content": "ok"}}

    async def run(task):
        turn_route.clear()
        number = turn_route.note_workload(task) if task else 0
        turn_route.attribute(turn_route.Attribution(MODEL, "auto"))
        await Client().chat(MODEL)
        return number

    inference_metrics.reset()
    number = asyncio.run(run("coding"))
    record = inference_metrics.metrics().records[-1]
    assert record["task_kind"] == "coding" and record["turn"] == number
    asyncio.run(run(""))
    assert "task_kind" not in inference_metrics.metrics().records[-1]     # RT-3's record, unchanged


def test_the_prompt_from_the_chats_last_request():
    from engine.agents.chat import context_usage
    from engine.llm.context.context_builder import estimate_text_tokens

    turn_workload._SIZES.clear()
    messages = [{"role": "system", "content": "s" * 7000}, {"role": "user", "content": "u" * 700}]
    context_usage.record("chat-p", messages, 1500, 8192, "m-p")
    try:
        total, fresh, source = turn_workload.prompt("chat-p", "m-p", [{"role": "assistant", "content": "a" * 350}],
                                                    "hello there", 1, [], context_usage.latest("chat-p"))
    finally:
        context_usage.forget("chat-p")
    new = estimate_text_tokens("hello there") + turn_workload.TOKENS_PER_ATTACHMENT
    assert fresh == new + 100 + 4 and source.startswith("the chat's last request")
    assert total == 2000 + 4 + 200 + 4 + 1500 + fresh
    total, fresh, source = turn_workload.prompt("new-chat", "m-p", [], "hi", 0, [])
    assert total == turn_workload.BASE_TOKENS + estimate_text_tokens("hi") and "assumed" in source
    lean = [{"client": "chat", "model": "m-p", "prompt_tokens": n} for n in (5000, 2100, 9000)]
    total, _, source = turn_workload.prompt("new-chat", "m-p", [], "hi", 0, lean)
    assert total == 2100 + estimate_text_tokens("hi") and "leanest" in source


def test_of_turn_builds_the_workload():
    turn_obj = SimpleNamespace(conversation_id="", user_text="fix the bug in parser.py", agent_def=None,
                               complex_task=False, model=SimpleNamespace(name=MODEL, capabilities=["tools"]))
    found = turn_workload.of_turn(turn_obj, SimpleNamespace(attachment_ids=[]), [], coding=True)
    assert found.task == tt.CODING and found.output_tokens == 400 and found.turns == 1 and found.needs == ("tools",)
    assert found.prompt_tokens > turn_workload.BASE_TOKENS and float(found.sources["cost_us"]) >= 0
