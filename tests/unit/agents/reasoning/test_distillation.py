"""
RSN-9, idle-time distillation (engine/agents/reasoning/experience/distill.py, promotion.py, sources.py;
scripts/eval/reasoning_distill.py; switch reasoning.idle_distillation, OFF): which runs may teach (verified, live, lab
only, never an unseen or held-out task), the strict schema and leak guard of the model's answer (a FAKE model: no GPU),
the GPU rule that never evicts a chat model, the idle rules shared with the lab, and the promotion of a candidate only
by LAB-2c on held-out development tasks. Nothing learned edits a rule, a setting or a permission.
"""

from __future__ import annotations

import ast
import asyncio
import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.agents.reasoning.experience import distill, promotion, sources
from engine.agents.reasoning.experience import entry as ex
from engine.agents.reasoning.experience.store import ExperienceStore
from engine.llm.residency.residency import LoadedModel
from tests.support.script_folders import add_script_folders

PACKAGE = Path(__file__).resolve().parents[4] / "engine" / "agents" / "reasoning" / "experience"
DEV = ["task-micro-m01_clamp_order", "task-micro-m02_failing_test_words", "task-micro-m03_failing_test_due_date"]
UNSEEN = "task-pairs-p02_money_cents_1"
FEATURES = {"feature_version": 1, "objective=min": 1, "constraint=capacity": 1, "relation=depends_on": 1,
            "property=batchable": 1, "domain=set": 1}
GOOD = ('EXPERIENCE: {"category": "optimise", "intent": "cut the number of calls to a slow records service", '
        '"principle": "Collect the distinct keys, read them in bounded bulk calls and map the answers back by key.", '
        '"prerequisite": "A bulk read exists and reads need not see writes made in between.", '
        '"counterexample": "Reads that must observe each preceding write.", "requires": ["property:batchable"], '
        '"excludes": ["property:order_dependent"]}')


def record(case_id: str = DEV[0], **changes) -> dict:
    data = {"format": 1, "source": "lab", "case_id": case_id, "set": "development", "seed": 42, "arm": "",
            "model": "qwen3.5:9b", "live": True, "verified": True, "workflow": "", "seconds": 61.5, "tokens": 9000,
            "exposure": {"structure_status": "valid", "features": FEATURES, "hint_sent": True, "hint_source": "method",
                         "chosen": "bin_packing@1"},
            "steps": ["localize: search_code 'fetch_records' -> records.py:12", "edit records.py (replace_symbol "
                      "fetch_records)", "verify: run_tests -> all passed (14)"]}
    data.update(changes)
    return data


class FakeModel:
    def __init__(self, answer: str):
        self.answer, self.prompts = answer, []

    async def __call__(self, prompt: str) -> str:
        self.prompts.append(prompt)
        return self.answer


# --------------------------------------------------------------------------- #
# Which runs may teach
# --------------------------------------------------------------------------- #

def test_only_live_verified_lab_runs_of_seen_tasks_may_teach():
    excluded = sources.excluded_ids()
    assert UNSEEN in excluded and "rb-sa-10" in excluded and DEV[0] not in excluded
    assert sources.rejection(record()) == ""
    for changes, why in [(dict(source="chat"), "not a lab run"), (dict(case_id=UNSEEN), "unseen or held out"),
                         (dict(case_id="rb-sa-10"), "unseen or held out"), (dict(set="unseen"), "unseen or held out"),
                         (dict(live=False), "not the real model"), (dict(model="lab-scripted"), "not the real model"),
                         (dict(verified=False), "not verified")]:
        assert sources.rejection(record(**changes)) == why, changes


def test_a_run_record_is_built_from_the_task_store_and_an_unseen_case_keeps_no_steps():
    exposure = {"structure_status": "valid", "features": FEATURES, "chosen": "bin_packing@1"}
    events = [{"kind": "tool", "name": "search_code", "ok": True, "arguments": {"pattern": "fetch"},
               "output_head": "records.py:12: def fetch"},
              {"kind": "decision", "type": "reasoning", "record": json.dumps(exposure)},
              {"kind": "model_call", "prompt_tokens": 1200, "eval_tokens": 300}]
    made = sources.run_record({"id": DEV[0], "set": "development"}, 43, {"status": "finished"}, {}, events,
                              passed=True, seconds=12.3, model="qwen3.5:9b", live=True)
    assert made["exposure"] == exposure and made["tokens"] == 1500 and made["workflow"] == "no_edit"
    assert made["steps"] == ["localize: search_code 'fetch' -> records.py:12"] and sources.source_key(made) == \
        f"{DEV[0]}#43"
    hidden = sources.run_record({"id": UNSEEN, "set": "unseen"}, 42, None, {}, events, passed=True, seconds=1,
                                model="m", live=True)
    assert hidden["steps"] == [] and sources.rejection(hidden)


# --------------------------------------------------------------------------- #
# The model's answer: strict schema, leak guard, atoms from the code
# --------------------------------------------------------------------------- #

def test_a_fake_model_writes_a_candidate_with_the_structure_filled_by_the_code():
    model = FakeModel(GOOD + "\n" + GOOD.replace("cut the number", "reduce the number"))
    report = asyncio.run(distill.distill([record()], model, "qwen3.5:9b"))
    assert report.calls == 1 and report.done == [f"{DEV[0]}#42"] and len(report.candidates) == 2
    found = report.candidates[0]
    assert found.status == ex.CANDIDATE and found.objectives == ["min"] and found.method == "bin_packing"
    assert set(found.atoms) == {"constraint:capacity", "relation:depends_on", "property:batchable", "domain:set"}
    assert found.sources == [f"{DEV[0]}#42"] and found.model == "qwen3.5:9b" and ex.validate(found) == []
    prompt = model.prompts[0]
    assert "verified by the task's tests" in prompt and "fetch_records" in prompt and "Never write code" in prompt


@pytest.mark.parametrize("bad", [
    GOOD.replace("Collect the distinct keys", "Edit records.py and collect the keys"),
    GOOD.replace("Collect the distinct keys", "Call fetch_records once and collect the keys"),
    GOOD.replace("Collect the distinct keys", "Make test_bulk pass by collecting the keys"),
    GOOD.replace('"principle": "Collect', '"principle": "def fetch(keys): Collect'),
    GOOD.replace('"category": "optimise"', '"category": "anything"'),
    GOOD.replace('["property:batchable"]', '["property:shiny"]'),
    GOOD.replace('"excludes"', '"patch"'),
    "EXPERIENCE: {not json}",
])
def test_a_line_that_leaks_or_breaks_the_schema_is_refused(bad):
    report = asyncio.run(distill.distill([record()], FakeModel(bad), "m"))
    assert report.candidates == [] and report.refused[f"{DEV[0]}#42"]


def test_what_is_never_asked():
    model = FakeModel("NONE")
    runs = [record(case_id=UNSEEN), record(verified=False, seed=40), record(live=False, seed=41),
            record(exposure={"structure_status": "absent"}, seed=43), record(seed=44)]
    report = asyncio.run(distill.distill(runs, model, "m", done={f"{DEV[0]}#44"}))
    assert model.prompts == [] and report.calls == 0 and report.candidates == []
    assert set(report.skipped.values()) == {"unseen or held out", "not verified", "not the real model",
                                            "no checked structure", "already distilled"}
    stopped = asyncio.run(distill.distill([record()], model, "m", should_stop=lambda: True))
    assert stopped.calls == 0 and model.prompts == []


def test_the_main_model_never_evicts_a_chat_model():
    main = "qwen3.5:9b"
    assert distill.gpu_reason([], main) == ""
    assert distill.gpu_reason([LoadedModel(main, 6 << 30, 6 << 30)], main) == ""
    assert distill.gpu_reason([LoadedModel("nomic-embed-text:latest", 1 << 28, 1 << 28)], main) == ""
    assert distill.gpu_reason([LoadedModel("qwen3.5:4b", 3 << 30, 3 << 30), LoadedModel(main, 1, 1)], main) == \
        "would evict qwen3.5:4b"


# --------------------------------------------------------------------------- #
# Promotion: LAB-2c on held-out development tasks
# --------------------------------------------------------------------------- #

def cases() -> list[dict]:
    dev = [{"id": f"task-dev-{i:02d}", "set": "development"} for i in range(24)]
    return dev + [{"id": DEV[0], "set": "development"}, {"id": UNSEEN, "set": "unseen"},
                  {"id": "task-pairs-p01_error_idiom_1", "set": "regression"}]


def fake_arm(base_pass: int, with_pass: int, seconds: float = 60.0, seen: list | None = None):
    """Passes the first base_pass (without) or with_pass (with the candidate) cases of each seed."""
    async def run_arm(planned, candidate, seed):
        if seen is not None:
            seen.append((tuple(c["id"] for c in planned), candidate.key if candidate else None, seed))
        limit = with_pass if candidate is not None else base_pass
        return [{"case_id": c["id"], "passed": i < limit, "seconds": seconds} for i, c in enumerate(planned)]
    return run_arm


@pytest.fixture()
def candidate(tmp_path):
    from engine.storage.database import Database

    store = ExperienceStore(Database(tmp_path / "engine.sqlite3"))
    report = asyncio.run(distill.distill([record()], FakeModel(GOOD), "qwen3.5:9b"))
    store.add(report.candidates[0])
    return store, store.get(report.candidates[0].key)


def test_a_candidate_that_helps_on_held_out_development_tasks_is_promoted(candidate):
    store, entry = candidate
    seen = []
    verdict = asyncio.run(promotion.validate(entry, cases(), fake_arm(12, 22, seen=seen)))
    assert verdict["allowed"] and verdict["step"] == "ok" and verdict["rule"] == "LAB-2c"
    planned = {case for ids, _key, _seed in seen for case in ids}
    assert DEV[0] not in planned and UNSEEN not in planned and "task-pairs-p01_error_idiom_1" not in planned
    assert len(planned) == 24 and [s for _i, _k, s in seen] == [42, 42, 43, 43, 44, 44]
    assert [k for _i, k, _s in seen][:2] == [None, entry.key]                      # interleaved, paired
    assert store.by_status() == [] and promotion.promote(store, entry, verdict) == ex.ACTIVE
    assert [e.key for e in store.by_status()] == [entry.key] and store.validation(entry.key)["allowed"]


@pytest.mark.parametrize("base, with_it, status", [(20, 14, ex.RETIRED), (12, 12, ex.CANDIDATE),
                                                  (12, 13, ex.CANDIDATE)],
                         ids=["worse: retired", "no gain: stays a candidate", "not shown: stays a candidate"])
def test_a_candidate_that_does_not_help_is_never_active(candidate, base, with_it, status):
    store, entry = candidate
    verdict = asyncio.run(promotion.validate(entry, cases(), fake_arm(base, with_it)))
    assert not verdict["allowed"] and promotion.promote(store, entry, verdict) == status
    assert store.by_status() == []


def test_too_few_runs_decide_nothing_and_only_a_candidate_is_promoted(candidate):
    store, entry = candidate
    verdict = asyncio.run(promotion.validate(entry, cases()[:5], fake_arm(1, 5)))
    assert verdict["step"] == "samples" and promotion.decided_status(verdict) == ex.CANDIDATE
    with pytest.raises(ValueError):
        promotion.promote(store, ex.Experience.from_dict({**entry.to_dict(), "status": ex.ACTIVE}), verdict)

    async def stray(planned, candidate_entry, seed):
        return [{"case_id": UNSEEN, "passed": True, "seconds": 1}]
    with pytest.raises(ValueError):
        asyncio.run(promotion.validate(entry, cases(), stray))


def test_nothing_learned_reaches_rules_settings_or_permissions():
    allowed = ("engine.agents.reasoning", "engine.agents.lab.case_sets", "engine.agents.lab.decision_rule",
               "engine.agents.tool_choice.workflow_examples", "engine.core.ids", "engine.llm.context.context_builder")
    for path in PACKAGE.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("engine"):
                names = [f"{node.module}.{alias.name}" for alias in node.names]
                assert all(n.startswith(allowed) for n in names), (path.name, names)
            if isinstance(node, ast.Import):
                assert not any(alias.name.startswith("engine") for alias in node.names), path.name


# --------------------------------------------------------------------------- #
# The idle job (never run live here)
# --------------------------------------------------------------------------- #

def test_the_job_is_off_by_default_and_starts_nothing(capsys):
    add_script_folders("eval", "bench", "trials")
    import reasoning_distill

    assert reasoning_distill.main(["--dry-run"]) == 0 and reasoning_distill.main([]) == 0
    assert capsys.readouterr().out.count("off (reasoning.idle_distillation)") == 2


def test_the_job_follows_the_lab_idle_rules_and_the_gpu_rule(monkeypatch, tmp_path):
    add_script_folders("eval", "bench", "trials")
    import lab_idle
    import reasoning_distill
    from engine.agents.lab.lab_files import LabFiles

    settings = SimpleNamespace(reasoning=SimpleNamespace(idle_distillation=True), lab=SimpleNamespace(
        idle_window="01:00-06:00", idle_max_minutes=60, idle_max_load_per_cpu=1000.0))
    files = LabFiles(tmp_path, None)
    night = SimpleNamespace(now=lambda: datetime(2026, 12, 20, 2, 0))
    monkeypatch.setattr(reasoning_distill, "datetime", night)
    monkeypatch.setattr(lab_idle, "_trials_state", lambda: "")
    gpu = {"reason": ""}

    async def gpu_problem(_settings):
        return gpu["reason"]
    monkeypatch.setattr(reasoning_distill, "gpu_problem", gpu_problem)
    monkeypatch.setattr(lab_idle.guard, "live_chats", lambda: ["a chat"])
    assert reasoning_distill.decision(settings, files)["reason"] == "chat_in_use"
    monkeypatch.setattr(lab_idle.guard, "live_chats", lambda: [])
    monkeypatch.setattr(lab_idle, "_trials_state", lambda: "paused")             # the owner's pause of the trials
    assert reasoning_distill.decision(settings, files)["reason"] == "paused"
    monkeypatch.setattr(lab_idle, "_trials_state", lambda: "")
    gpu["reason"] = "would evict qwen3.5:4b"
    assert reasoning_distill.decision(settings, files)["reason"] == "would evict qwen3.5:4b"
    gpu["reason"] = ""
    assert reasoning_distill.decision(settings, files)["ok"]
    monkeypatch.setattr(reasoning_distill, "datetime", SimpleNamespace(now=lambda: datetime(2026, 12, 20, 14, 0)))
    assert reasoning_distill.decision(settings, files)["reason"] == "outside_window"


def test_the_lab_a_b_carries_each_seeded_run_record_to_the_user_lab_files(tmp_path):
    from engine.agents.lab import ab
    from engine.agents.lab.lab_files import LabFiles

    async def task_run(services, runner, case, seed):
        return {"passed": seed != 43, "seconds": 2.0, "record": record(case["id"], seed=seed, verified=seed != 43)}
    result = asyncio.run(ab.run_task_case(None, None, {"id": DEV[0]}, task_run, 42))
    assert result["after"]["passes"] == 2 and [r["seed"] for r in result["records"]] == [42, 43, 44]
    files = LabFiles(tmp_path, None)
    for line in result["records"]:
        files.add_run({**line, "arm": "reasoning.subtask_memory=true"})
    assert [sources.source_key(r) for r in sources.admissible(files.runs())] == [f"{DEV[0]}#42", f"{DEV[0]}#44"]
