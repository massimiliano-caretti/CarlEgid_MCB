"""
Which engine and model for coding (scripts/bench/coding_engine_ab.py and its parts, eval/plans/ca0-mtp35b.yaml), with fakes
only (no GPU, no Ollama, no llama-server, no staging copy):
  - the plan: valid, within 240 minutes at the very most, the first look within 40, tuning tasks said to be so;
  - the arms: what llama-server and a staging copy are given; a changed file is refused;
  - a quiet machine: other programs' CPU or GPU void a measure, the bench's own work does not;
  - stage 1: every arm the same steps in mirrored order, a void step taken again, an engine that does not start or dies is
    that arm's result; the bar in both directions;
  - stage 2: the order, the repeats, the time limit, the answering model checked; every verdict in both directions;
  - the whole run: ends at the first look when nothing passes, goes on with one arm or two, stops on a busy machine, resumes.
"""

from __future__ import annotations

import asyncio
import copy
import importlib
import json
from collections import Counter
from types import SimpleNamespace

import pytest

from engine.llm.backends.llamacpp.local_models import draft_args, parse_local_models
from engine.llm.backends.llamacpp.server_args import parse_help
from engine.maintenance.evaluation import plans
from tests.support.script_folders import add_script_folders
from tests.tooling import test_step_replay as recorded

add_script_folders("bench")
ab = importlib.import_module("coding_engine_ab")
engine_arms = importlib.import_module("coding_engine_arms")
live = importlib.import_module("coding_engine_live")
machine = importlib.import_module("coding_engine_machine")
steps = importlib.import_module("coding_engine_steps")
tasks = importlib.import_module("coding_engine_tasks")

BASE, SPEED, MODEL = "ollama-9b", "llama-9b-mtp3", "moe-35b"


@pytest.fixture()
def plan() -> dict:
    return plans.load("ca0-mtp35b")


# --------------------------------------------------------------------------- #
# The plan
# --------------------------------------------------------------------------- #

def test_the_plan_is_valid_and_its_very_longest_run_fits_four_hours(plan):
    assert ab.plan_problems(plan) == []
    assert plan["max_minutes"] == 240 and plan["steps"]["max_minutes"] <= 40 and plan["tasks"]["repeats"] >= 2
    assert [round(ab.longest_s(plan, count) / 60) for count in (2, 3)] == [228, 236]      # as its header says
    assert "none clean" in plan["sets"]["test"]
    for task in plan["tasks"]["order"]:
        assert task[:2] in plan["sets"]["tuning"]


@pytest.mark.parametrize("change, said", [
    (lambda plan: plan["tasks"].update(budget_s=400), "the very longest run"),
    (lambda plan: plan["tasks"].update(repeats=1), "at least 2"),
    (lambda plan: plan["tasks"]["order"].__setitem__(1, "05_agenda_tags"), "each task once"),
    (lambda plan: plan["tasks"]["sure"].update({3: 3}), "min_tasks"),
    (lambda plan: plan["thresholds"].pop("tie"), "missing ['tie']"),
    (lambda plan: plan["questions"]["speed"]["arms"].append(MODEL), "each other arm under one question"),
    (lambda plan: plan["engines"]["arms"][BASE].update(draft={"type": "mtp"}), "only on llama-server"),
    (lambda plan: plan["engines"]["arms"][SPEED].update(file="nothing"), "names one of engines.files"),
    (lambda plan: plan.update(max_minutes=600), "over the owner's limit"),
])
def test_a_plan_that_breaks_a_rule_is_refused(plan, change, said):
    change(plan)
    assert said in " ".join(ab.plan_problems(plan))


def test_the_dry_run_starts_nothing_and_needs_no_trace_no_gpu_and_no_file(plan, monkeypatch):
    def never(*args, **kwargs):
        raise AssertionError("the dry run started or asked something")
    for name in ("run", "Popen"):
        monkeypatch.setattr(f"subprocess.{name}", never)
    monkeypatch.setattr("urllib.request.urlopen", never)
    monkeypatch.setattr("httpx.get", never)
    plan["steps"]["sources"] = ["/nowhere/ca0-*"]
    plan["engines"]["llama_server"] = "/nowhere/llama-server"
    text = ab.dry_run(plan, *steps.chosen_steps(plan))
    assert "no recorded step found" in text and "/nowhere/llama-server: not there" in text
    assert "the whole run 228 min" in text and "the whole run 236 min" in text


# --------------------------------------------------------------------------- #
# The arms
# --------------------------------------------------------------------------- #

def test_llama_server_gets_the_draft_of_its_arm(plan):
    arms = engine_arms.arms_of(plan)
    features = parse_help("--spec-type none,draft-mtp,ngram-simple\n--spec-draft-n-max N   most tokens\n")

    def draft(name):
        entry = parse_local_models(engine_arms.local_model(arms[name], 32768))[arms[name].model]
        return draft_args(entry, features, 1, {"qwen35.nextn_predict_layers": 1})
    assert draft("llama-9b") == [] and draft(MODEL) == []
    assert draft("llama-9b-mtp2") == ["--spec-type", "draft-mtp", "--spec-draft-n-max", "2"]
    assert draft("llama-9b-mtp3") == ["--spec-type", "draft-mtp", "--spec-draft-n-max", "3"]
    assert arms["llama-9b-mtp3-ngram"].extra_args == ("--spec-type", "draft-mtp,ngram-simple")


def test_the_staging_copy_runs_the_arm_and_nothing_else_chooses_an_engine(plan):
    import yaml

    def sets(name):
        items = [item.partition("=") for item in engine_arms.staging_sets(engine_arms.arms_of(plan)[name], plan)]
        assert len({key for key, _, _ in items}) == len(items)
        return {key: yaml.safe_load(value) for key, _, value in items}
    ollama, moe, chained = sets(BASE), sets(MODEL), sets("llama-9b-mtp3-ngram")
    assert ollama["llamacpp.local_models"] == {} and ollama["llamacpp.models"] == []
    assert moe["llamacpp.local_models"]["qwen3.6-35b-a3b"]["thinking"] is False
    assert chained["llamacpp.extra_args"] == ["--spec-type", "draft-mtp,ngram-simple"]
    for item in (ollama, moe, chained):
        assert "backends" not in item["features.disabled"] and item["engines.selector"] is False
        assert item["agent.finish_when_green"] is True and item["llamacpp.draft_rule"] is False


def test_another_file_under_the_same_name_is_refused(plan, tmp_path):
    path = tmp_path / "model.gguf"
    path.write_bytes(b"a" * 100)
    plan["engines"]["files"] = {"one": {"path": str(path), "id": engine_arms.file_id(str(path))}}
    plan["engines"]["llama_server"], plan["engines"]["llama_server_id"] = str(path), engine_arms.file_id(str(path))
    assert engine_arms.missing_files(plan) == []
    path.write_bytes(b"a" * 99 + b"b")
    assert "another file" in engine_arms.missing_files(plan)[0]


# --------------------------------------------------------------------------- #
# A quiet machine
# --------------------------------------------------------------------------- #

class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def _watch(clock, others, own=0.0, programs=lambda _mb: []):
    """others / own: CPU cores kept busy, or a function of the time."""
    spent = {"at": 0.0, "all": 0.0, "own": 0.0}

    def busy():
        seconds = clock.now - spent["at"]
        mine = own * seconds
        spent.update(at=clock.now, own=spent["own"] + mine,
                     all=spent["all"] + mine + (others(clock.now) if callable(others) else others) * seconds)
        return spent["all"], spent["own"]
    return machine.MachineWatch(4, busy=busy, gpu=programs, clock=clock, sleep=clock.sleep, poll_s=0)


@pytest.mark.parametrize("others, own, void", [(0.5, 12.0, False), (3.9, 0.0, False), (4.5, 0.0, True), (20.0, 12.0, True)])
def test_only_the_work_of_other_programs_voids_a_measure(others, own, void):
    clock = Clock()
    watch = _watch(clock, others, own)
    watch.begin()
    clock.now += 30
    assert bool(watch.end()) is void and watch.cores == others and watch.voided == int(void)


def test_a_gpu_program_seen_only_in_the_middle_voids_the_measure():
    clock, there = Clock(), [[], ["a game (pid 7) on the GPU"], []]
    watch = _watch(clock, 0.0, programs=lambda _mb: there.pop(0) if there else [])
    watch.begin()
    clock.now += 10
    watch.look()
    clock.now += 10
    assert "a game (pid 7)" in watch.end()
    watch.begin()
    clock.now += 10
    assert watch.end() == ""                            # and the next measure starts clean


def test_the_wait_ends_when_the_load_goes_and_gives_up_when_it_stays():
    clock = Clock()
    assert _watch(clock, lambda now: 18.0 if now < 60 else 1.0).wait_calm(600) is True and 60 <= clock.now < 90
    clock = Clock()
    assert _watch(clock, 18.0).wait_calm(600) is False and clock.now >= 600


def test_right_after_a_calm_measure_no_look_is_needed_but_after_a_void_one_it_is():
    clock = Clock()
    watch = _watch(clock, lambda now: 0.0 if now < 100 else 18.0)
    watch.begin()
    clock.now += 50
    assert watch.end() == "" and watch.wait_calm(60) is True and clock.now == 50
    watch.begin()
    clock.now += 100
    assert watch.end() and watch.wait_calm(60) is False


def test_the_gpu_list_leaves_out_the_bench_and_small_programs(monkeypatch):
    monkeypatch.setattr("coding_bench_env.gpu_snapshot", lambda: {"processes": [
        {"pid": 1, "name": "ollama", "used_memory_mb": 6000}, {"pid": 2, "name": "llama-server", "used_memory_mb": 5000},
        {"pid": 3, "name": "browser", "used_memory_mb": 40}, {"pid": 4, "name": "train.py", "used_memory_mb": None}]})
    monkeypatch.setattr(machine, "own_processes", lambda: {1: None})
    assert machine.gpu_programs(100) == ["llama-server (pid 2) on the GPU", "train.py (pid 4) on the GPU"]


def test_the_real_counters_can_be_read():
    total, own = machine.busy_seconds()
    assert total > own > 0


# --------------------------------------------------------------------------- #
# Stage 1
# --------------------------------------------------------------------------- #

@pytest.fixture()
def small(plan, tmp_path) -> dict:
    """The plan on synthetic traces, four tasks."""
    for task in recorded.TASKS[:4]:
        recorded._night(tmp_path / "nights", task)
    plan["steps"].update(sources=[str(tmp_path / "nights" / "ca0-fake-*")], prompt_tokens=[5000, 14000], count=4)
    plan["thresholds"]["min_steps"] = 4
    _found, chosen = steps.chosen_steps(plan)
    plan["steps"]["digest"] = steps.select.digest(chosen)
    assert len({step.task for step in chosen}) == len(chosen) == 4
    return plan


class Client:
    """An engine: `speed` tokens/s, an edit that applies (or `reply`'s own chunks). It moves the clock."""

    def __init__(self, clock, name, speed, reply=None):
        self.clock, self.name, self.speed, self.reply, self.asked = clock, name, speed, reply, []

    async def chat_stream(self, model, messages, tools=None, think=None, options=None):
        self.asked.append({"model": model, "messages": messages, "tools": tools, "think": think, "options": options})
        if options["num_predict"] == 1:
            tokens, chunks = 1, [{"message": {"content": "k"}}]
        else:
            tokens = 460
            chunks = (self.reply or _edit)(messages)
        self.clock.now += tokens / self.speed
        for chunk in chunks:
            yield {"done": False, **chunk}
        yield {"done": True, "done_reason": "stop", "message": {}, "eval_count": tokens,
               "eval_duration": int(tokens / self.speed * 1e9), "prompt_eval_count": 12000,
               "prompt_eval_duration": int(6e9), "prompt_new_tokens": 9000, "draft_tokens": 200, "draft_accepted_tokens": 150}


def _edit(messages, path="probe.py"):
    """Undo or redo the recorded edit, whichever fits the file as it is: always applies."""
    edited = any(item.get("content") == "Edited" for item in messages)
    line = "    return sum(items)" + (" + 1" if edited else "")
    return [{"message": {"tool_calls": [{"function": {"name": "edit_file", "arguments": {
        "path": path, "old_text": line + ("\n" if edited else ""), "new_text": "    return len(items)\n" if edited
        else "    return len(items)"}}}]}}]


class Rig:
    def __init__(self, clock, speeds, replies=None, refuse=()):
        self.clock, self.speeds, self.replies, self.refuse = clock, speeds, replies or {}, set(refuse)
        self.opened, self.closed, self.clients = [], 0, {}

    async def open(self, arm):
        self.opened.append(arm.name)
        if arm.name in self.refuse:
            raise RuntimeError("llama-server exited: unknown speculative type")
        self.clients.setdefault(arm.name, []).append(
            Client(self.clock, arm.name, self.speeds.get(arm.name, 30), self.replies.get(arm.name)))
        return self.clients[arm.name][-1]

    async def close(self):
        self.closed += 1

    def vram_mb(self):
        return 7000


class Calm:
    """The machine watch; `busy`: the measures (counted from 1) that are void."""

    def __init__(self, busy=(), calm=True):
        self.busy, self.count, self.calm, self.cores = set(busy), 0, calm, 0.0

    def wait_calm(self, _limit):
        return self.calm

    def begin(self):
        self.count += 1

    def end(self):
        return "other programs kept 20.0 CPU cores busy" if self.count in self.busy else ""


def _lab(plan, root, clock, watch=None, guard=None, used_s=0.0):
    root.mkdir(parents=True, exist_ok=True)
    return ab.Lab(plan, root, "r1", guard or recorded.Quiet(), watch or Calm(), lambda text: None, used_s, clock)


def _stage_one(plan, tmp_path, rig, clock, **given):
    lab = _lab(plan, tmp_path / "root", clock, **given)
    _found, chosen = steps.chosen_steps(plan)
    stopped = asyncio.run(steps.StepStage(plan, engine_arms.arms_of(plan), chosen, rig, lab).run())
    numbers = steps.analyse(plan, lab.rows("steps"))
    return lab, stopped, numbers, steps.bar(plan, numbers)


FAST = {BASE: 30, "llama-9b": 40, "llama-9b-mtp2": 90, SPEED: 100, "llama-9b-mtp3-ngram": 101, MODEL: 25}


def test_every_arm_gets_the_same_requests_in_mirrored_order(small, tmp_path):
    clock = Clock()
    rig = Rig(clock, FAST)
    lab, stopped, numbers, _passed = _stage_one(small, tmp_path, rig, clock)
    order = small["conditions"]
    assert stopped == "" and rig.opened == [*order, *order[::-1]] and rig.closed == 12
    sent = {name: [[(ask["messages"], ask["options"], ask["think"]) for ask in client.asked] for client in clients]
            for name, clients in rig.clients.items()}
    assert all(item == sent[BASE] for item in sent.values())
    first_pass = sent[BASE][0]
    assert first_pass[1][0] == first_pass[2][0] and first_pass[1][1]["num_predict"] == 1      # the cold prompt
    assert {ask[1]["num_predict"] for ask in first_pass[2:]} == {small["steps"]["num_predict"]}
    assert numbers[SPEED] == {**numbers[SPEED], "steps": 4, "answers": 8, "well_formed": 8, "usable": 8, "decode_tps": 100.0,
                              "draft_acceptance": 0.75, "cold_prefill_tps": 1500.0, "vram_mb": 7000}
    assert not (tmp_path / "root" / "stages").exists()


def test_the_bar_lets_the_fast_arm_through_and_ties_go_to_the_simpler_one(small, tmp_path):
    clock = Clock()
    _lab_, _stopped, numbers, passed = _stage_one(small, tmp_path, Rig(clock, FAST), clock)
    assert not passed["llama-9b"]["passes"] and "1.33 times" in passed["llama-9b"]["why"]
    assert passed["llama-9b-mtp2"]["passes"] and passed[SPEED]["passes"] and passed[MODEL]["passes"]
    assert steps.winners(small, numbers, passed) == {"speed": SPEED, "model": MODEL}          # 101 against 100: a tie


@pytest.mark.parametrize("reply, why", [
    (lambda messages: [{"message": {"content": "I would edit the file."}}], "0 usable answers"),
    (lambda messages: [{"message": {"tool_calls": [{"function": {"name": "edit_file", "arguments": {"path": "probe.py"}}}]}}],
     "0 usable answers"),
    (lambda messages: [{"message": {"tool_calls": [{"function": {"name": "invented", "arguments": {}}}]}}], "0 usable"),
    (lambda messages: _edit(messages, path="other.py"), "0 usable answers"),
])
def test_a_fast_arm_whose_answers_are_no_good_is_out(small, tmp_path, reply, why):
    clock = Clock()
    _lab_, _stopped, _numbers, passed = _stage_one(small, tmp_path, Rig(clock, FAST, {SPEED: reply}), clock)
    assert not passed[SPEED]["passes"] and why in passed[SPEED]["why"]
    assert passed["llama-9b-mtp2"]["passes"]


def test_a_slow_35b_is_out(small, tmp_path):
    clock = Clock()
    _lab_, _stopped, _numbers, passed = _stage_one(small, tmp_path, Rig(clock, {**FAST, MODEL: 8}), clock)
    assert not passed[MODEL]["passes"] and "at most 45" in passed[MODEL]["why"]


def test_an_engine_that_does_not_start_is_that_arms_result(small, tmp_path):
    clock = Clock()
    rig = Rig(clock, FAST, refuse=["llama-9b-mtp3-ngram"])
    lab, stopped, numbers, passed = _stage_one(small, tmp_path, rig, clock)
    assert stopped == "" and numbers["llama-9b-mtp3-ngram"]["steps"] == 0
    assert "0 steps measured" in passed["llama-9b-mtp3-ngram"]["why"] and passed[SPEED]["passes"]
    assert any("unknown speculative type" in row.get("why", "") for row in lab.rows("steps"))


def test_an_error_in_the_middle_of_an_answer_counts_against_the_arm(small, tmp_path):
    clock = Clock()

    def dies(messages):
        raise ConnectionError("the server died")
    _lab_, _stopped, numbers, passed = _stage_one(small, tmp_path, Rig(clock, FAST, {SPEED: dies}), clock)
    assert numbers[SPEED]["answers"] == 8 and numbers[SPEED]["usable"] == 0 and not passed[SPEED]["passes"]


def test_a_void_step_is_taken_again_and_void_twice_it_is_not_measured(small, tmp_path):
    clock = Clock()
    lab, _stopped, numbers, _passed = _stage_one(small, tmp_path, Rig(clock, FAST), clock, watch=Calm(busy=[4, 9, 10]))
    rows = [row for row in lab.rows("steps") if row["arm"] == MODEL and row["pass"] == 0]
    assert Counter(row["status"] for row in rows)["void"] == 1 and numbers[MODEL]["steps"] == 4
    twice = [row for row in lab.rows("steps") if row["status"] == "void" and row["arm"] == "llama-9b-mtp3-ngram"]
    assert len(twice) == 2 and numbers["llama-9b-mtp3-ngram"]["steps"] < 4
    assert numbers[SPEED]["steps"] == 4


def test_a_chat_during_a_step_voids_it(small, tmp_path):
    clock = Clock()
    lab, _stopped, numbers, _passed = _stage_one(small, tmp_path, Rig(clock, FAST), clock,
                                                 guard=recorded.Quiet([False, False, True]))
    assert sum(row["status"] == "void" for row in lab.rows("steps")) == 1 and numbers[MODEL]["steps"] == 4


def test_when_the_time_ends_only_the_35b_has_lost_steps(small, tmp_path):
    clock = Clock()
    rig = Rig(clock, FAST)
    _lab_, _stopped, _numbers, _passed = _stage_one(small, tmp_path, rig, clock)
    small["steps"]["max_minutes"] = (clock.now - 5) / 60
    clock = Clock()
    _lab_, stopped, numbers, _passed = _stage_one(small, tmp_path / "again", Rig(clock, FAST), clock)
    assert "time limit" in stopped and clock.now <= small["steps"]["max_minutes"] * 60 + 20
    assert [arm for arm, item in numbers.items() if item["steps"] < 4] == [MODEL]


# --------------------------------------------------------------------------- #
# Stage 2
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("names", [[BASE, SPEED], [BASE, SPEED, MODEL]])
def test_every_run_once_no_arm_always_first(plan, names):
    parts = tasks.segments(plan, names)
    runs = [(arm, *run) for arm, item in parts for run in item]
    assert Counter(runs) == Counter((arm, task, repeat) for arm in names for task in plan["tasks"]["order"] for repeat in (1, 2))
    place = {run: index for index, run in enumerate(runs)}
    first = Counter(min(names, key=lambda arm, task=task, repeat=repeat: place[arm, task, repeat])
                    for task in plan["tasks"]["order"] for repeat in (1, 2))
    assert first[BASE] == 6 and first[names[-1]] == 6
    sure = {task for _arm, item in parts[:10] for task, _repeat in item} if len(names) == 3 else set(plan["tasks"]["order"])
    assert sure == set(plan["tasks"]["order"][:tasks.sure_tasks(plan, len(names))])


class Stage:
    """The staging copies: `outcome(arm, task, attempt)` gives (passed, seconds)."""

    def __init__(self, clock, outcome, refuse=(), answered=None):
        self.clock, self.outcome, self.refuse, self.answered = clock, outcome, set(refuse), answered or {}
        self.started, self.stopped, self.labels = [], 0, []

    def start(self, arm):
        self.started.append(arm.name)
        self.clock.now += 20
        if arm.name in self.refuse:
            raise RuntimeError("the staging copy did not start")

    def task(self, arm, task, label):
        self.labels.append(f"{task} {label}")
        passed, seconds = self.outcome(arm.name, task)
        self.clock.now += seconds
        return {"id": task, "passed": passed, "seconds": seconds, "false_done": False, "timed_out": seconds >= 300,
                "resolved_model": self.answered.get(arm.name, arm.model),
                "timing": {"per_call": [{"generated": 100, "eval_s": 3.0}]}}

    def stop(self):
        self.stopped += 1


def _stage_two(plan, tmp_path, stage, clock, names=(BASE, SPEED), **given):
    lab = _lab(plan, tmp_path / "root", clock, **given)
    stopped = tasks.TaskStage(plan, engine_arms.arms_of(plan), list(names), stage, lab).run()
    return lab, stopped


def _faster(arm, _task):
    return True, 100.0 if arm == SPEED else 200.0


def test_a_faster_arm_that_loses_nothing_is_a_candidate(plan, tmp_path):
    clock = Clock()
    stage = Stage(clock, _faster)
    lab, stopped = _stage_two(plan, tmp_path, stage, clock)
    found = tasks.verdict(plan, lab.rows("tasks"), "speed", SPEED)
    assert stopped == "" and stage.stopped == len(stage.started) == 7 and len(set(stage.labels)) == 24
    assert found["verdict"] == "candidate" and found["seconds_ratio"] == 0.5 and found["seconds_ratio_ci"] == [0.5, 0.5]
    assert found["tasks"] == 6 and found["resolved"] == [12, 12]


def _rows(plan, arm, outcome, count=6):
    """outcome(arm, index of the task, repeat) -> (passed, seconds, false_done)."""
    return [{"arm": name, "task": task, "repeat": repeat, "status": "measured",
             **dict(zip(("passed", "seconds", "false_done"), outcome(name, index, repeat)))}
            for name in (plan["baseline"], arm) for index, task in enumerate(plan["tasks"]["order"][:count])
            for repeat in (1, 2)]


@pytest.mark.parametrize("count, outcome, verdict", [
    (6, lambda arm, task, repeat: (True, 90 if arm == SPEED else 100, False), "not shown"),          # 10 % only
    (4, lambda arm, task, repeat: (True, 50 if arm == SPEED else 100, False), "not shown"),          # no interval
    (3, lambda arm, task, repeat: (True, 50 if arm == SPEED else 100, False), "not measured"),
    (6, lambda arm, task, repeat: (True, (130 if task == 5 else 50) if arm == SPEED else 100, False), "not shown"),
    (6, lambda arm, task, repeat: (arm != SPEED or task > 0, 50 if arm == SPEED else 100, False), "harm"),   # 2 runs lost
    (6, lambda arm, task, repeat: (arm != SPEED or (task, repeat) != (0, 1), 50 if arm == SPEED else 100, False),
     "candidate"),                                                                                  # 1 run lost: allowed
    (6, lambda arm, task, repeat: (True, 50 if arm == SPEED else 100, arm == SPEED and task == 0), "harm"),
    (6, lambda arm, task, repeat: (True, 150 if arm == SPEED else 100, False), "harm"),              # slower on every task
])
def test_the_speed_verdict(plan, count, outcome, verdict):
    assert tasks.verdict(plan, _rows(plan, SPEED, outcome, count), "speed", SPEED)["verdict"] == verdict


@pytest.mark.parametrize("outcome, verdict", [
    (lambda arm, task, repeat: (arm == MODEL or task > 1, 250, False), "candidate"),                 # 4 more runs
    (lambda arm, task, repeat: (arm == MODEL or task > 0, 250, False), "not shown"),                 # 2 more
    (lambda arm, task, repeat: ((task != 5) if arm == MODEL else task in (0, 5), 250, False), "not shown"),   # one task lost
    (lambda arm, task, repeat: (arm == MODEL or task > 1, 250, arm == MODEL and (task, repeat) == (3, 1)), "not shown"),
    (lambda arm, task, repeat: (arm != MODEL, 100, False), "harm"),
])
def test_the_model_verdict(plan, outcome, verdict):
    assert tasks.verdict(plan, _rows(plan, MODEL, outcome), "model", MODEL)["verdict"] == verdict


def test_a_task_without_every_repeat_is_left_out_never_a_failure(plan):
    rows = _rows(plan, SPEED, lambda arm, task, repeat: (True, 50 if arm == SPEED else 100, False))
    rows[-1]["status"] = "void"
    rows[0]["check_not_run"] = True
    found = tasks.verdict(plan, rows, "speed", SPEED)
    assert found["tasks"] == 4 and found["resolved"] == [8, 8]
    assert tasks.verdict(plan, [], "speed", SPEED) == {"arm": SPEED, "tasks": 0, "verdict": "not measured"}


def test_an_answer_of_another_model_is_not_the_arms(plan, tmp_path):
    clock = Clock()
    lab, _stopped = _stage_two(plan, tmp_path, Stage(clock, _faster, answered={SPEED: "qwen3.5:9b"}), clock)
    assert {row["status"] for row in lab.rows("tasks") if row["arm"] == SPEED} == {"not measured"}
    assert tasks.verdict(plan, lab.rows("tasks"), "speed", SPEED)["verdict"] == "not measured"


def test_a_void_run_is_taken_again_under_another_label(plan, tmp_path):
    clock = Clock()
    stage = Stage(clock, _faster)
    lab, _stopped = _stage_two(plan, tmp_path, stage, clock, watch=Calm(busy=[1]))
    assert len(stage.labels) == len(set(stage.labels)) == 25 and stage.labels[0][:-1] == stage.labels[1][:-1]
    assert tasks.verdict(plan, lab.rows("tasks"), "speed", SPEED)["tasks"] == 6


def test_nothing_is_started_that_could_end_after_the_limit(plan, tmp_path):
    clock = Clock()
    lab, stopped = _stage_two(plan, tmp_path, Stage(clock, lambda arm, task: (False, 420.0)), clock, used_s=100 * 60)
    assert stopped == "the run's time limit" and lab.used_s() <= 240 * 60
    assert len(lab.rows("tasks")) < 24


def test_the_worst_case_of_both_plans_is_inside_the_limit(plan, tmp_path):
    for names, root in (((BASE, SPEED), "a"), ((BASE, SPEED, MODEL), "b")):
        clock = Clock()
        lab, _stopped = _stage_two(plan, tmp_path / root, Stage(clock, lambda arm, task: (False, 420.0)), clock, names,
                                   used_s=41 * 60)
        sure = tasks.sure_tasks(plan, len(names))
        assert all(len([row for row in lab.rows("tasks") if row["arm"] == name and row["task"] == task]) == 2
                   for name in names for task in plan["tasks"]["order"][:sure])
        assert lab.used_s() <= 240 * 60


def test_an_arm_whose_copy_does_not_start_does_not_end_the_run(plan, tmp_path):
    clock = Clock()
    stage = Stage(clock, _faster, refuse=[SPEED])
    lab, stopped = _stage_two(plan, tmp_path, stage, clock)
    assert stopped == "" and stage.stopped == len(stage.started)
    assert Counter(row["status"] for row in lab.rows("tasks")) == {"measured": 12, "not started": 12}


# --------------------------------------------------------------------------- #
# The whole run
# --------------------------------------------------------------------------- #

def _run(plan, root, clock, speeds, outcome=_faster, watch=None, used_s=0.0):
    lab = _lab(plan, root, clock, watch, used_s=used_s)
    rig, stage, phases = Rig(clock, speeds), Stage(clock, outcome), []
    state = SimpleNamespace(update=lambda **fields: phases.append(fields.get("phase")))
    _found, chosen = steps.chosen_steps(plan)
    found = asyncio.run(ab.run_stages(plan, engine_arms.arms_of(plan), chosen, lab, rig, stage, state))
    json.dumps(found)
    return found, rig, stage, phases


def test_the_first_look_ends_a_run_that_nothing_passes(small, tmp_path):
    clock = Clock()
    found, _rig, stage, phases = _run(small, tmp_path / "root", clock, {name: 30 for name in FAST} | {MODEL: 5})
    assert stage.started == [] and phases == ["stage 1"] and found["verdicts"] == {}
    assert found["stopped"] == "no arm passed stage 1" and "stage 2: not run" in ab.format_result(found)


def test_one_arm_or_two_go_on(small, tmp_path):
    clock = Clock()
    found, _rig, stage, _phases = _run(small, tmp_path / "one", clock, {**FAST, MODEL: 5})
    assert found["went_on"] == {"speed": SPEED} and set(stage.started) == {BASE, SPEED}
    assert found["verdicts"]["speed"]["verdict"] == "candidate" and "CANDIDATE over 6 tasks" in ab.format_result(found)
    clock = Clock()
    found, _rig, stage, _phases = _run(small, tmp_path / "two", clock, FAST)
    assert set(found["verdicts"]) == {"speed", "model"} and set(stage.started) == {BASE, SPEED, MODEL}
    assert found["verdicts"]["model"]["tasks"] == 6 and found["verdicts"]["model"]["verdict"] == "not shown"


def test_a_busy_machine_stops_the_run_and_a_resumed_one_takes_only_the_rest(small, tmp_path):
    class Turns(Calm):
        def wait_calm(self, _limit):
            return self.count < 20
    clock = Clock()
    with pytest.raises(ab.NotCalm):
        _run(small, tmp_path / "root", clock, FAST, watch=Turns())
    before = (tmp_path / "root" / "steps.jsonl").read_text(encoding="utf-8")
    found, rig, _stage, _phases = _run(small, tmp_path / "root", clock, FAST, used_s=600)
    after = (tmp_path / "root" / "steps.jsonl").read_text(encoding="utf-8")
    assert after.startswith(before) and MODEL not in rig.opened[:1]
    assert all(item["steps"] == 4 and item["answers"] == 8 for item in found["steps"].values())
    assert found["used_min"] >= 10


# --------------------------------------------------------------------------- #
# The live half, up to where it would start something
# --------------------------------------------------------------------------- #

class Services:
    def __init__(self):
        self.model, self.engine, self.env, self.calls = "", "http://127.0.0.1:8783", {"A": "1"}, []

    def start_staging(self, sets):
        self.calls.append(("start", self.model, sets))

    def set_context(self, num_ctx):
        self.calls.append(("context", self.model, num_ctx))

    def stop(self):
        self.calls.append(("stop",))


def test_a_staging_copy_has_the_arms_model_loaded_before_the_first_task(plan, tmp_path, monkeypatch):
    sent = []

    def post(url, json, timeout):
        sent.append((url, json))
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"loaded_model": json["model"], "note": ""})
    monkeypatch.setattr(live, "empty_card", lambda plan, log: None)
    monkeypatch.setattr(live.campaign.httpx, "post", post)
    services = Services()
    stage = live.StagingTasks(plan, tmp_path, lambda text: None, services)
    arm = engine_arms.arms_of(plan)[MODEL]
    stage.start(arm)
    assert [call[:2] for call in services.calls] == [("start", arm.model), ("context", arm.model)]
    assert sent == [("http://127.0.0.1:8783/api/ollama/power", {"on": True, "model": arm.model})]
    command = stage.command(arm, "05_agenda_tags", "r1-x")
    assert command[command.index("--model") + 1] == arm.model and command[command.index("--timeout") + 1] == "300"
    assert "--grade-at-cap" in command and "--keep-measures" in command and "05_agenda_tags" in command

    seen = {}
    monkeypatch.setattr(live.staging, "run_bench", lambda command, cwd, env, *rest: seen.update(env=env) or 0)
    assert stage.task(arm, "05_agenda_tags", "r1-x") is None                       # no graded row: not measured
    assert seen["env"] == {"A": "1", "CARLEGID_LIVE_ENGINE": "off"} and services.env == {"A": "1"}


def test_a_model_that_did_not_load_is_said(plan, tmp_path, monkeypatch):
    monkeypatch.setattr(live, "empty_card", lambda plan, log: None)
    monkeypatch.setattr(live.campaign.httpx, "post", lambda *args, **kwargs: SimpleNamespace(
        raise_for_status=lambda: None, json=lambda: {"loaded_model": "", "note": "out of memory"}))
    with pytest.raises(RuntimeError, match="out of memory"):
        live.StagingTasks(plan, tmp_path, lambda text: None, Services()).start(engine_arms.arms_of(plan)[MODEL])


def test_a_run_needs_both_locks_a_clean_commit_and_the_plans_files(plan, tmp_path, monkeypatch, capsys):
    with pytest.raises(SystemExit):
        ab.main(["--run", "r1", "--root", str(tmp_path), "--gpu-lock", "x"])
    assert "--staging-lock" in capsys.readouterr().err
    args = SimpleNamespace(resume=False, run="r1")
    monkeypatch.setattr("coding_vs_openhands.ollama_digest", lambda name: "56671c2ab938")
    monkeypatch.setattr(engine_arms, "missing_files", lambda plan: [])
    assert ab.start_problem(args, plan, "abc", {}) == ""
    assert "clean clone" in ab.start_problem(args, plan, "abc-dirty", {})
    assert "--resume" in ab.start_problem(args, plan, "abc", {"run": "r1"})
    monkeypatch.setattr(engine_arms, "missing_files", lambda plan: ["model.gguf: another file"])
    assert "another file" in ab.start_problem(args, plan, "abc", {})
    state = {"plan": plan["id"], "run": "r1", "commit": "abc", "phase": "stage 1", "plan_digest": "old"}
    assert "the plan changed" in ab.start_problem(SimpleNamespace(resume=True, run="r1"), plan, "abc", state)


def test_the_bench_arms_of_the_other_plans_are_unchanged():
    campaign = live.campaign
    assert campaign.STAGING_SETS[1] == 'router.agent_model="qwen3.5:9b"' and len(campaign.STAGING_SETS) == 6
    assert copy.copy(campaign.Services(engine_arms.Path("."), "k", None)).model == campaign.MODEL
