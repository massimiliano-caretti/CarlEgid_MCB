"""
PC-5.3, one evaluation-gate run (engine/domains/science/mlresearch/training/gate_job.py) with fakes only: a fake Ollama
streaming scripted answers (the base, the tuned model, a judge that prefers one of them), a fake benchmark of two
cases, a fake model queue and the Model Arena's fake residency. Each answer takes a model-queue ticket of the gate's
own party; the residency counts the gate as a turn; the models go one after the other and are put back; the verdict
and its samples land in eval_gate.json; a chat turn that starts mid-answer stops it and it is asked again after; the
owner's stop ends the gate without a verdict; the refusals come before anything loads.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from engine.domains.science.mlresearch.training import gate_job, gate_rule, gate_samples
from engine.domains.science.mlresearch.training import run_files as files
from tests.unit.llm.model_arena.fakes import GB, FakeInfo, FakeOllama, FakeResidency

CASES = [{"id": "b1", "answer": "4"}, {"id": "b2", "answer": "9"}]


class ScriptedOllama(FakeOllama):
    """Answers by model: the base and the tuned model say who they are; the judge prefers `favourite`."""

    def __init__(self, favourite: str = "tuned", tuned_solves: bool = True, **kwargs):
        super().__init__(**kwargs)
        self.favourite, self.tuned_solves = favourite, tuned_solves
        self.order: list[str] = []

    def reply(self, name: str, messages: list[dict]) -> str:
        content = messages[-1]["content"]
        if name == "judge:8b":
            first = content.split("ANSWER A:\n", 1)[1]
            return f"WINNER: {'A' if first.startswith(self.favourite) else 'B'}\nREASON: {self.favourite} is clearer"
        if content.startswith("CASE "):
            solved = name == "tuned:1b" and self.tuned_solves
            return f"Answer: {content.split()[1] if solved else 'nope'}"
        return f"{'tuned' if name == 'tuned:1b' else 'base'} answer to {content}"

    async def chat_stream(self, name, messages, tools=None, think=None, options=None, **_):
        self.calls.append(("stream", name, dict(options or {}), think, [m["role"] for m in messages]))
        self._load(name, options)
        self.order.append(name)
        text = self.reply(name, messages)
        try:
            for index in range(0, len(text), 8):
                if self.delay_s:
                    await asyncio.sleep(self.delay_s)
                yield {"message": {"content": text[index:index + 8]}, "done": False}
            yield {"message": {"content": ""}, "done": True, "eval_count": 5, "eval_duration": 1e8,
                   "done_reason": "stop"}
        finally:
            self.closed.append(name)


class FakeQueue:
    def __init__(self):
        self.acquired, self.released = [], 0

    async def acquire(self, model, user_id, on_queued=None, conversation_id=None, alone=False):
        self.acquired.append((model, conversation_id))
        return object()

    async def release(self, ticket):
        self.released += 1


@pytest.fixture
def gate(tmp_path, monkeypatch):
    settings = SimpleNamespace(paths=SimpleNamespace(data_dir=str(tmp_path / "data")))
    run = tmp_path / "data" / "training" / "lora" / "run-1"
    data = tmp_path / "set"
    files.write_json(run / files.PLAN, {"data_dir": str(data)})
    data.mkdir()
    rows = [{"messages": [{"role": "user", "content": f"q{i}"}, {"role": "assistant", "content": f"a{i}"}]}
            for i in range(10)]
    (data / "validation.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    monkeypatch.setattr(gate_samples, "benchmark_cases", lambda name: list(CASES) if name else [])
    monkeypatch.setattr(gate_samples, "case_prompt", lambda case: f"CASE {case['answer']}")
    monkeypatch.setattr(gate_samples, "grade", lambda case, answer, truncated=False: {
        "id": case["id"], "status": "PASSED" if answer == f"Answer: {case['answer']}" else "FAILED", "got": answer})
    ollama = ScriptedOllama(loaded=[{"name": "chat:9b", "size": 6 * GB, "size_vram": 6 * GB, "context_length": 16384}])
    infos = [FakeInfo("base:1b"), FakeInfo("tuned:1b", source="steered"), FakeInfo("judge:8b"), FakeInfo("chat:9b"),
             FakeInfo("nomic-embed-text", capabilities=["embedding"])]

    async def list_models(check: bool = False):
        return list(infos)

    services = SimpleNamespace(settings=settings, ollama=ollama, residency=FakeResidency(ollama, capacity=1),
                               memory_planner=None, models=SimpleNamespace(list_models=list_models),
                               model_queue=FakeQueue())
    gate_job._JOB.clear()
    yield SimpleNamespace(services=services, run=run, ollama=ollama, request=gate_job.GateRequest(
        "base:1b", "tuned:1b", "judge:8b", source="eval", benchmark="smoke", prompts=10))
    gate_job._JOB.clear()


async def _run(gate, chat_running=lambda: False, poll_s=0.01):
    prepared = await gate_job.check(gate.services, gate.run, gate.request, lambda: False)
    state = gate_job.start(gate.services, gate.run, gate.request, prepared, chat_running, "owner", poll_s=poll_s)
    await gate_job.wait_finished()
    return state, gate_job.state()


def test_a_gate_judges_both_orders_and_writes_a_better_verdict(gate):
    first, last = asyncio.run(_run(gate))
    assert first["running"] is True and first["total"] == 4 * 10 + 2 * 2
    assert last["running"] is False and last["done"] == last["total"] and last["verdict"] == gate_rule.BETTER
    record = gate_rule.read_record(gate.run)
    assert record["verdict"] == "better" and record["code"] == "better" and record["status"] == "finished"
    assert record["arena"]["won"] == 10 and record["arena"]["sign_p"] < 0.01
    assert record["benchmark"]["tuned_passed"] == 2 and record["benchmark"]["delta_points"] == 100.0
    assert record["models"] == {"base": "base:1b", "tuned": "tuned:1b", "judge": "judge:8b"}
    sample = record["samples"][0]
    assert sample["base"].startswith("base answer to q") and sample["tuned"].startswith("tuned answer to q")
    assert [v["vote"] for v in sample["votes"]] == ["B", "A"] and sample["winner"] == "tuned"
    assert sample["reference"].startswith("a") and record["cases"][0] == {"id": "b1", "base": "FAILED",
                                                                            "tuned": "PASSED"}
    order = gate.ollama.order                                       # model by model: each one loads once
    assert order == ["base:1b"] * 12 + ["tuned:1b"] * 12 + ["judge:8b"] * 20
    assert all(party == gate_job.QUEUE_PARTY for _, party in gate.services.model_queue.acquired)
    assert gate.services.model_queue.released == len(order) == len(gate.services.model_queue.acquired)
    assert gate.services.residency.turns == ["started", "finished"]
    assert gate.ollama.names() == ["chat:9b"]                       # the resident model is put back
    assert gate_rule.export_lock(gate.run)["allowed"] is True
    assert json.loads((gate.run / "comparison.json").read_text())["verdict"] == "better"   # I213 M4
    assert "**Verdict: better**" in (gate.run / "comparison.md").read_text()


def test_a_judge_that_prefers_the_base_gives_not_better_and_keeps_the_lock(gate):
    gate.ollama.favourite, gate.ollama.tuned_solves = "base", False
    asyncio.run(_run(gate))
    record = gate_rule.read_record(gate.run)
    assert record["verdict"] == "not better" and record["code"] == "worse_arena"
    assert gate_rule.export_lock(gate.run) == {"allowed": False, "verdict": "not better", "code": "worse_arena"}


def test_a_chat_turn_stops_the_answer_and_it_is_asked_again_after(gate):
    gate.ollama.delay_s = 0.03
    gate.request.prompts, gate.request.benchmark = 1, ""
    calls = []

    def chat_running() -> bool:
        calls.append(1)
        return len(calls) in (2, 3)                 # a chat starts during the first answer, ends soon after

    _first, last = asyncio.run(_run(gate, chat_running))
    assert last["yielded"] == 1 and gate.ollama.order[:2] == ["base:1b", "base:1b"]
    assert gate.ollama.closed[0] == "base:1b"       # the stopped answer closed its stream
    assert gate_rule.read_record(gate.run)["samples"][0]["base"].startswith("base answer to q")


def test_the_owners_stop_ends_the_gate_without_a_verdict(gate):
    gate.ollama.delay_s = 0.02

    async def scenario():
        prepared = await gate_job.check(gate.services, gate.run, gate.request, lambda: False)
        gate_job.start(gate.services, gate.run, gate.request, prepared, lambda: False, None)
        await asyncio.sleep(0.05)
        assert gate_job.running() and gate_job.stop() is True
        await gate_job.wait_finished()
        return gate_job.state()

    last = asyncio.run(scenario())
    assert last["phase"] == "stopped" and last["verdict"] is None and gate_job.stop() is False
    assert gate_rule.read_record(gate.run)["status"] == "stopped"
    assert gate_rule.export_lock(gate.run)["allowed"] is False
    assert not (gate.run / "comparison.json").exists()                  # a stopped gate compares nothing
    assert gate.services.residency.turns == ["started", "finished"] and gate.ollama.names() == ["chat:9b"]


@pytest.mark.parametrize("change, chat, status, words", [
    ({}, True, 409, "chat turn"),
    ({"judge": "tuned:1b"}, False, 400, "three different models"),
    ({"base": "missing:1b"}, False, 400, "not in the model list: missing:1b"),
    ({"judge": "nomic-embed-text"}, False, 400, "not in the model list"),
    ({"source": "holdout"}, False, 400, "no held-out prompts in the holdout set"),
    ({"source": "train"}, False, 400, "source: one of"),
])
def test_the_refusals_before_anything_loads(gate, change, chat, status, words):
    for key, value in change.items():
        setattr(gate.request, key, value)
    with pytest.raises(gate_job.Refused) as refused:
        asyncio.run(gate_job.check(gate.services, gate.run, gate.request, lambda: chat))
    assert refused.value.status == status and words in refused.value.text
    assert gate.ollama.order == [] and gate.services.model_queue.acquired == []


def test_a_training_run_on_the_gpu_or_ollama_off_refuse_too(gate):
    gate.ollama.gpu.background_holders = ["lora run-2"]
    with pytest.raises(gate_job.Refused, match="training run holds the GPU"):
        asyncio.run(gate_job.check(gate.services, gate.run, gate.request, lambda: False))
    gate.ollama.gpu.background_holders = []
    gate.ollama.available = False
    with pytest.raises(gate_job.Refused, match="Ollama is not running"):
        asyncio.run(gate_job.check(gate.services, gate.run, gate.request, lambda: False))
    assert gate_job.estimate_seconds(24, 13) < 15 * 60
