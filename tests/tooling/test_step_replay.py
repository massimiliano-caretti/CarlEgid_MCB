"""
The step replay of the coding settings (scripts/bench/coding_step_replay.py and its parts, eval/plans/ca0-step-replay.yaml),
with traces written by the engine's own TurnTrace and a fake model server speaking Ollama's protocol (no GPU, no model):
  - the traces: a request is rebuilt or left out, never guessed; held-out runs are refused; the files are rebuilt;
  - the two arms: off is the recorded request to the byte, on differs only by the engine's own texts;
  - no tool call of the model runs; an edit that no longer applies is a loss;
  - the run: planted effects recovered, a dead setting not shown, disturbed / out of time / resumed steps;
  - the plan: valid, inside the owner's 4 hours with its end-to-end check, refused when its choice of steps changes;
  - the offline looks.
"""

from __future__ import annotations

import asyncio
import copy
import importlib
import json
import math
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from engine.agents.loop import think_carry
from engine.agents.runs.turn_trace import TurnTrace
from engine.coding.assist import decode_diet
from engine.coding.assist.edit_format import NOTE_PREFIX
from engine.llm.backends.ollama_client import OllamaClient
from engine.maintenance.evaluation import plans
from tests.support.script_folders import add_script_folders

add_script_folders("bench")
traces = importlib.import_module("coding_step_traces")
arms = importlib.import_module("coding_step_arms")
select = importlib.import_module("coding_step_select")
measure = importlib.import_module("coding_step_measure")
analysis = importlib.import_module("coding_step_analysis")
replay = importlib.import_module("coding_step_replay")
losses = importlib.import_module("coding_step_losses")
safety = importlib.import_module("coding_step_safety")

MODEL = "qwen3.5:9b"
TASKS = ["01_invoice_rounding", "02_report_dates", "03_inventory_reservations", "04_library_late_fees", "05_agenda_tags",
         "06_shapes_refactor", "08_split_utils_module", "09_config_ini_to_toml", "11_failing_test_slug"]
OPTIONS = {"num_ctx": 32768, "temperature": 0.5, "num_predict": 4000}
FILE = "\n".join(["def total(items):", *[f"    step_{n} = {n}  # a line that stays as it is" for n in range(20)],
                  "    return sum(items)"]) + "\n"
FAT = {"path": "probe.py", "old_text": FILE, "new_text": FILE.replace("sum(items)", "sum(items) + 1")}
LEAN = {"path": "probe.py", "old_text": "    return sum(items)", "new_text": "    return sum(items) + 1"}
TOOLS = [{"type": "function", "function": {"name": name, "description": name, "parameters": {
    "type": "object", "properties": {key: {"type": "string"} for key in keys}, "required": keys}}}
    for name, keys in (("read_file", ["path"]), ("write_file", ["path", "content"]), ("run_shell", ["command"]),
                       ("edit_file", ["path", "old_text", "new_text"]))]


def _final(tokens: int, done: str = "stop") -> dict:
    return {"done": True, "done_reason": done, "eval_count": tokens, "eval_duration": int(tokens / 30 * 1e9),
            "prompt_eval_count": 9000, "prompt_eval_duration": int(1e8)}


def _night(folder: Path, task: str, night: str = "ca0-fake-d1") -> Path:
    """One recorded turn: a file written, read, edited with a fat edit, a thinking stop, the file read again, a cut."""
    trace = TurnTrace(folder / "raw", "chat", mode="always")
    messages = [{"role": "system", "content": "You are CarlEgid."}, {"role": "user", "content": f"Fix {task}."},
                {"role": "user", "content": f"{NOTE_PREFIX}Copy old_text exactly."}]

    def step(name: str, arguments: dict, result: str, tokens: int = 100, think: bool = False) -> None:
        call = {"id": "x", "name": name, "arguments": arguments}
        trace.event("step_output_cap", "num_predict 4000: 200 s left x 0.6 x 33.0 tokens/s", problem=False, cap=4000)
        trace.record_call(model=MODEL, options=OPTIONS, messages=messages, tools=TOOLS, think=think,
                          final=_final(tokens), tool_calls=[call], wall_s=tokens / 30)
        trace.tool(name, arguments, True, 0.1, len(result))
        messages.append({"role": "assistant", "content": "", "tool_calls": [
            {"function": {"name": name, "arguments": arguments}}]})
        messages.append({"role": "tool", "content": result, "tool_name": name})

    step("write_file", {"path": "probe.py", "content": FILE}, "File created")
    step("read_file", {"path": "probe.py"}, "the file as read")
    step("edit_file", FAT, "Edited", tokens=700)
    step("edit_file", {**FAT, "old_text": FAT["new_text"], "new_text": FILE}, "Edited", tokens=650)
    trace.record_call(model=MODEL, options=OPTIONS, messages=messages, tools=TOOLS, think=True, thinking="t" * 3300,
                      wall_s=25.0, error="think_budget")
    step("read_file", {"path": "probe.py"}, "the file as read again", tokens=60)
    trace.event("safe_mode", "patch 1 applied (5 samples)", problem=False)
    trace.event("step_output_cap", "num_predict 1500: 80 s left x 0.6 x 31.0 tokens/s", problem=False, cap=1500)
    trace.record_call(model=MODEL, options={**OPTIONS, "num_predict": 1500}, messages=messages, tools=TOOLS, think=False,
                      final=_final(1500, "length"), content="Now the tests:", wall_s=50.0)
    path = trace.flush()
    target = folder / night / "bench" / "runs" / "s1" / "v2" / task / "traces" / path.name
    target.parent.mkdir(parents=True)
    path.rename(target)
    return target


@pytest.fixture()
def nights(tmp_path):
    for task in TASKS:
        _night(tmp_path, task)
    return str(tmp_path / "ca0-fake-*")


@pytest.fixture()
def small_plan(nights) -> dict:
    plan = plans.load("ca0-step-replay")
    plan["replay"]["sources"] = [nights]
    plan["replay"]["settings"]["D"].update(per_task=1, draws=1)
    plan["replay"]["settings"]["T"].update(per_task=1, draws=2)
    plan["thresholds"]["min_tasks_D"] = 8
    _found, chosen = replay.chosen_steps(plan)
    for name, item in plan["replay"]["settings"].items():
        item["digest"] = select.digest(chosen[name])
    return plan


class FakeOllama:
    """/api/chat answered by `reply(payload) -> chunks`; every payload is kept."""

    def __init__(self, reply):
        self.payloads, outer = [], self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.payloads.append(payload)
                self.send_response(200)
                self.end_headers()
                try:
                    for chunk in reply(payload):
                        self.wfile.write((json.dumps(chunk) + "\n").encode())
                        self.wfile.flush()
                except OSError:                           # the bench closed the stream: what it does to stop a call
                    pass

            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"models": []}')

            def log_message(self, *args):
                pass
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture()
def fake():
    servers = []

    def start(reply) -> FakeOllama:
        servers.append(FakeOllama(reply))
        return servers[-1]
    yield start
    for item in servers:
        item.server.shutdown()
        item.server.server_close()


def _call(name: str, arguments: dict, tokens: int) -> list[dict]:
    return [{"message": {"tool_calls": [{"function": {"name": name, "arguments": arguments}}]}},
            {"message": {}, **_final(tokens)}]


def _text(payload: dict) -> str:
    return "\n".join(str(item.get("content") or "") for item in payload["messages"])


def _planted(payload: dict) -> list[dict]:
    """A model both settings help: lean edits with the diet sentence, a call that acts with the reasoning carried."""
    if payload.get("think"):
        return [{"message": {"thinking": "word " * 4}} for _ in range(900)] + [{"message": {}, **_final(900)}]
    if any(item["role"] == "user" and item["content"].startswith("[Your reasoning so far") for item in payload["messages"]):
        return _call("run_shell", {"command": "pytest"}, 80)
    if payload["options"].get("num_predict") == 1:
        return [{"message": {"content": "k"}, **_final(1)}]
    if payload["messages"][-1].get("content") == "Edited" and len(payload["messages"]) > 10:
        return _call("read_file", {"path": "probe.py"}, 60)
    lean = decode_diet.PROMPT_NOTE in _text(payload)
    source = FAT["new_text"] if any(item.get("content") == "Edited" for item in payload["messages"]) else FILE
    old = source if not lean else source.splitlines()[-1]
    return _call("edit_file", {"path": "probe.py", "old_text": old, "new_text": old.replace("sum(items)", "len(items)")},
                 150 if lean else 700)


class Quiet:
    """The guard's calls; disturbed while `busy` still holds a true."""

    def __init__(self, busy=()):
        self.busy, self.now = list(busy), False

    def wait_idle(self) -> float:
        return 0.0

    def run_started(self) -> None:
        self.now = self.busy.pop(0) if self.busy else False

    @property
    def run_disturbed(self) -> bool:
        return self.now

    def run_ended(self) -> dict:
        return {"contended": self.now, "yielded": False}


def _run(plan: dict, server: FakeOllama, root: Path, guard=None, reruns: int = 1):
    _found, chosen = replay.chosen_steps(plan)
    assert replay.choice_problem(plan, chosen) == ""

    async def go():
        client = OllamaClient(server.url, timeout_s=20)
        runner = replay.Runner(plan, chosen, client, guard or Quiet(), root, lambda text: None, reruns=reruns)
        try:
            return runner, await runner.run()
        finally:
            await client.aclose()
    return asyncio.run(go())


# --------------------------------------------------------------------------- #
# The traces
# --------------------------------------------------------------------------- #

def test_a_request_is_rebuilt_or_left_out_never_guessed(tmp_path):
    path = _night(tmp_path, TASKS[0])
    turn = traces.load_turn(path)
    assert (turn.night, turn.task, len(turn.calls), turn.unreadable) == ("ca0-fake-d1", TASKS[0], 7, 0)
    assert [item["role"] for item in turn.calls[1].messages] == ["system", "user", "user", "assistant", "tool"]
    assert turn.calls[1].tools == TOOLS and turn.calls[2].tool_ok() == [True]
    lines = path.read_text(encoding="utf-8").splitlines()
    path.write_text("\n".join(line.replace("the file as read again", "another text") for line in lines) + "\n{half a li",
                    encoding="utf-8")
    assert traces.load_turn(path).unreadable == 1            # the one request that held that text


def test_a_held_out_run_is_never_read(tmp_path):
    _night(tmp_path, TASKS[0], night="code-unseen16-d1")
    with pytest.raises(ValueError, match="held-out"):
        traces.find_traces([str(tmp_path / "code-*")])


def test_edits_apply_in_memory_as_the_engine_would(tmp_path):
    turn = traces.load_turn(_night(tmp_path, TASKS[0]))
    files = traces.project_at(turn, 3)
    assert files["probe.py"] == FAT["new_text"] and "invoicing/totals.py" in files
    task, edit = TASKS[0], lambda name, **arguments: traces.edit_text(files, TASKS[0], name, arguments)
    assert edit("edit_file", path=f"/x/work/{task}/probe.py", old_text="step_3 = 3 ", new_text="step_3 = 4 ")[0] == "probe.py"
    assert edit("edit_file", path="probe.py", old_text="not there", new_text="x") is None
    assert edit("edit_file", path="probe.py", old_text="a line that stays", new_text="x") is None         # 20 times
    assert edit("edit_file", path="probe.py", old_text="    return sum(items) + 1", new_text="    return (") is None
    assert edit("multi_edit", path="probe.py", edits="none") is None
    assert "return 7" in edit("replace_symbol", path="probe.py", symbol="total", new_code="def total(items):\n    return 7\n")[1]
    assert files["probe.py"] == FAT["new_text"]                  # nothing changed the files it was given


def test_the_usable_steps_and_their_choice(nights):
    found = select.eligible(traces.load_turns([nights]), MODEL, 32768)
    assert {name: len(steps) for name, steps in found.items()} == {"D": 18, "T": 9, "C": 9, "P": 9}
    assert select.eligible(traces.load_turns([nights]), MODEL, 40960)["D"] == []        # another context: a reload
    chosen = select.choose(found["D"], 2, seed=5)
    assert len({step.task for step in chosen[:9]}) == 9 and len(chosen) == 18           # a step of each task first
    assert select.digest(chosen) == select.digest(select.choose(found["D"][::-1], 2, seed=5))
    assert select.digest(chosen) != select.digest(select.choose(found["D"], 2, seed=6))


# --------------------------------------------------------------------------- #
# The two arms
# --------------------------------------------------------------------------- #

def test_the_on_arms_hold_the_engines_own_texts(tmp_path):
    turn = traces.load_turn(_night(tmp_path, TASKS[0]))
    first, second = turn.calls[2], turn.calls[3]
    on = arms.diet_messages(first.messages, MODEL)
    assert on[2]["content"] == f"{first.messages[2]['content']} {decode_diet.PROMPT_NOTE}"
    assert on[:2] + on[3:] == first.messages[:2] + first.messages[3:]
    noted = arms.diet_messages(second.messages, MODEL)           # the fat edit before it is worth its note
    assert len(noted) == len(second.messages) + 1 and noted[-1]["content"].startswith("[Edit size] Your last edit re-sent")
    assert arms.diet_messages(on, MODEL) is None and arms.diet_messages(on[:2], MODEL) is None
    assert arms.diet_messages(first.messages, "qwen3.6:35b") is None      # auto: a model that is not small
    loop, messages = arms.carry_loop(MODEL), list(first.messages)
    assert arms.carry_note(loop, "I reason. " * 400, messages) and len(messages) == len(first.messages) + 1
    assert messages[-1]["content"].startswith(think_carry.NOTE.split("{")[0])


def test_a_repeated_read_is_answered_from_the_request(tmp_path):
    turn = traces.load_turn(_night(tmp_path, TASKS[0]))
    before_edit, after_edit = turn.calls[2].messages, turn.calls[4].messages
    assert arms.repeats_a_read(before_edit, "read_file", {"path": "probe.py", "start_line": 3}, TASKS[0]) == "the file as read"
    assert arms.repeats_a_read(after_edit, "read_file", {"path": "probe.py"}, TASKS[0]) is None      # changed since
    assert arms.repeats_a_read(before_edit, "edit_file", LEAN, TASKS[0]) is None
    files = {"probe.py": "a\nb\n"}
    read = {"name": "read_file", "arguments": {"path": "probe.py"}}
    assert measure.read_result(after_edit, read, files, TASKS[0]) == "    1  a\n    2  b"
    assert measure.read_result(after_edit, {"name": "search_code", "arguments": {}}, files, TASKS[0]) is None


# --------------------------------------------------------------------------- #
# The run
# --------------------------------------------------------------------------- #

def test_planted_effects_are_recovered_and_nothing_runs(small_plan, fake, tmp_path):
    before = {path: path.read_bytes() for path in tmp_path.rglob("*.jsonl")}
    server, root = fake(_planted), tmp_path / "run"
    root.mkdir()
    runner, stopped = _run(small_plan, server, root)
    found = replay.result(small_plan, runner.rows)
    assert stopped == "" and found["status"] == {"D": {"measured": 9}, "T": {"measured": 9}}
    d, t = found["settings"]["D"], found["settings"]["T"]
    assert d["verdict"] == "proved" and d["numbers"]["cost"]["estimate"] == pytest.approx(math.log(150 / 700))
    assert t["verdict"] == "proved" and t["numbers"]["waste"]["estimate"] == -1.0
    assert "D agent.decode_diet: PROVED" in replay.format_result(found)
    # the off arm is the recorded request, to the byte, with its own options and tools
    step = next(item for item in replay.chosen_steps(small_plan)[1]["D"])
    sent = [item for item in server.payloads if item["messages"] == step.call.messages]
    assert sent and sent[0]["options"] == OPTIONS and len(sent[0]["tools"]) == len(TOOLS) and sent[0]["think"] is False
    assert {path: path.read_bytes() for path in before} == before                   # the runs are read only
    assert sorted(path.name for path in root.iterdir()) == ["steps.jsonl"]          # no file of the model's anywhere


def test_an_edit_that_no_longer_applies_is_a_loss(small_plan, fake, tmp_path):
    def reply(payload):
        if decode_diet.PROMPT_NOTE in _text(payload):
            return _call("edit_file", {**LEAN, "old_text": "    return sum(item)  # gone"}, 150)
        return _planted(payload)
    small_plan["replay"]["settings"].pop("T")
    runner, _ = _run(small_plan, fake(reply), tmp_path)
    found = replay.result(small_plan, runner.rows)["settings"]["D"]
    assert found["verdict"] == "harm"                       # fewer tokens, yet no write that applies
    assert found["numbers"]["tokens"]["estimate"] < 0 and found["numbers"]["write_share"]["estimate"] == -1.0
    assert found["numbers"]["change"]["estimate"] is None   # nothing applied: not measured, not zero


def test_a_setting_that_does_nothing_is_not_shown(small_plan, fake, tmp_path):
    def reply(payload):
        if payload.get("think") or payload["options"].get("num_predict") == 1:
            return _planted(payload)
        return _call("run_shell", {"command": f"touch {tmp_path / 'ran'}"}, 90)
    runner, _ = _run(small_plan, fake(reply), tmp_path)
    found = replay.result(small_plan, runner.rows)["settings"]
    assert found["T"]["verdict"] == "not shown" and found["T"]["numbers"]["waste"]["estimate"] == 0.0
    assert found["D"]["verdict"] == "not measured" and found["D"]["numbers"]["cost"]["estimate"] is None
    assert not (tmp_path / "ran").exists()                  # the model's command was read, never run


def test_thinking_that_ends_inside_its_budget_is_not_a_stop(small_plan, fake, tmp_path):
    def reply(payload):
        if payload.get("think"):
            return [{"message": {"thinking": "short"}}, *_call("run_shell", {"command": "x"}, 90)]
        return _planted(payload)
    small_plan["replay"]["settings"].pop("D")
    runner, _ = _run(small_plan, fake(reply), tmp_path)
    found = replay.result(small_plan, runner.rows)
    assert found["status"]["T"] == {"not eligible": 9} and found["settings"]["T"]["verdict"] == "not measured"
    assert all(row["tries"] == 4 for row in runner.rows if row["setting"] == "T")


def test_a_disturbed_step_runs_once_more_then_is_not_measured(small_plan, fake, tmp_path):
    small_plan["replay"]["settings"].pop("T")
    runner, _ = _run(small_plan, fake(_planted), tmp_path, guard=Quiet([False, True, False, True, True]))
    rows = [(row["status"], row["attempt"]) for row in runner.rows if row["setting"] == "D"]
    assert rows[:4] == [("disturbed", 0), ("measured", 1), ("disturbed", 0), ("disturbed", 1)] and len(rows) == 11
    assert replay.result(small_plan, runner.rows)["status"]["D"] == {"measured": 8, "disturbed": 1}
    # resumed: only the step not measured is asked again
    again, _ = _run(small_plan, fake(_planted), tmp_path)
    assert [row["status"] for row in again.rows[len(runner.rows):] if row["setting"] == "D"] == ["measured"]
    assert again.used >= runner.used


def test_the_time_limit_is_hard_also_inside_a_silent_call(small_plan, fake, tmp_path):
    hold = threading.Event()

    def reply(payload):
        if payload["options"].get("num_predict") != 1:
            hold.wait(20)                                   # Ollama writing a tool call: nothing arrives
        return _planted(payload)
    small_plan["replay"].update(load_minutes=0.01, max_minutes=0.05)
    small_plan["replay"]["settings"] = {"D": {**small_plan["replay"]["settings"]["D"], "minutes": 0.02}}
    runner, stopped = _run(small_plan, fake(reply), tmp_path)
    hold.set()
    assert "steps left at its time limit" in stopped and runner.used < 0.05 * 60 + 2
    assert [row["status"] for row in runner.rows if row["setting"] == "D"] == ["out of time"]


def test_a_call_past_its_own_limit_and_a_cut_call_have_no_calls(fake):
    async def go(reply, **limits):
        client = OllamaClient(fake(reply).url, timeout_s=20)
        try:
            return await measure.ask(client, MODEL, [{"role": "user", "content": "x"}], TOOLS, False, OPTIONS,
                                     measure.Limits(**limits))
        finally:
            await client.aclose()
    hold = threading.Event()

    def silent(_payload):
        hold.wait(10)
        yield {"message": {}, **_final(5)}
    late = asyncio.run(go(silent, call_s=0.6))
    hold.set()
    assert late.done == "cut" and late.calls == [] and late.tokens > 0 and not late.acts
    cut = asyncio.run(go(lambda _p: [{"message": {"content": "Now"}}, {"message": {}, **_final(1500, "length")}], call_s=9))
    draw = measure.edit_draw(cut, {}, TASKS[0])
    assert (draw["kind"], draw["applied"], draw["tokens"]) == ("write", False, 1500)


# --------------------------------------------------------------------------- #
# The analysis, the plan, the offline looks
# --------------------------------------------------------------------------- #

def _units(count: int, on: dict, off: dict) -> list[dict]:
    return [{"setting": "D", "task": f"t{n}", "status": "measured", "arms": {"on": [on], "off": [off]}}
            for n in range(count)]


def test_the_verdict_needs_the_guards_and_enough_tasks():
    limits = plans.load("ca0-step-replay")["thresholds"]
    off = {"tokens": 600, "kind": "edit", "applied": True, "changed": 8}
    lean = {**off, "tokens": 300}

    def verdict(units):
        return analysis.analyse("D", units, limits, 0.99)["verdict"]
    assert verdict(_units(19, lean, off)) == "proved" and verdict(_units(19, off, lean)) == "harm"
    assert verdict(_units(14, lean, off)) == "not measured"
    assert verdict(_units(19, {**lean, "changed": 4}, off)) == "not shown"        # half the change: another edit
    missing = _units(19, lean, off)
    missing[0]["arms"]["on"] = []
    assert analysis.analyse("D", missing, limits, 0.99)["numbers"]["cost"]["n"] == 18
    assert [analysis.least_tasks(level) for level in (0.95, 0.975, 0.99)] == [6, 7, 8]


def test_steps_of_one_task_count_once():
    limits = {**plans.load("ca0-step-replay")["thresholds"]}
    off, lean = {"tokens": 600, "kind": "edit", "applied": True, "changed": 8}, {"tokens": 300, "kind": "edit",
                                                                              "applied": True, "changed": 8}
    many = [{**unit, "task": "one"} for unit in _units(60, lean, off)]
    assert analysis.analyse("D", many, limits, 0.99)["numbers"]["cost"]["n"] == 1


def test_the_simulated_power_keeps_its_error_rate():
    recorded = {f"t{n}": [(600, 200), (500, 150), (400, 120)] for n in range(12)}
    given = dict(per_task=3, draws=2, noise=0.3, failed=0.05, failed_tokens=400, confidence=0.95, runs=120)
    assert analysis.power_d(recorded, followed=0.0, **given) <= 0.08 < 0.8 < analysis.power_d(recorded, followed=1.0, **given)
    stops = {f"t{n}": (3, 3, 2) for n in range(9)}
    given = dict(draws=5, stops_again=0.7, tries=4, confidence=0.96, runs=200)
    assert analysis.power_t(stops, avoided=0.0, **given) <= 0.08 < 0.8 < analysis.power_t(stops, avoided=1.0, **given)


def test_the_plan_is_valid_and_fits_the_owners_four_hours_with_its_check(tmp_path):
    plan = plans.load("ca0-step-replay")
    assert replay.plan_problems(plan) == []
    assert set(plan["replay"]["settings"]) | set(plan["replay"]["not_run"]) == set(select.SETTINGS)
    assert plan["replay"]["max_minutes"] + safety.MAX_MINUTES <= 240
    broken = copy.deepcopy(plan)
    broken["replay"]["settings"]["T"]["confidence"] = 0.95
    broken["replay"]["settings"]["D"]["minutes"] = 100
    broken["thresholds"]["min_tasks_D"] = 5
    assert len(replay.plan_problems(broken)) == 3


def test_a_changed_choice_of_steps_is_refused(small_plan, capsys):
    found, chosen = replay.chosen_steps(small_plan)
    text = replay.dry_run(small_plan, found, chosen)
    assert "the choice is the plan's" in text and "C agent.cut_call_note" in text and "NOT RUN" in text
    small_plan["replay"]["seed"] += 1
    found, chosen = replay.chosen_steps(small_plan)
    assert "REFUSED: D: the chosen steps are not the plan's" in replay.dry_run(small_plan, found, chosen)


@pytest.mark.parametrize("names", ["D,T", "", "T"])
def test_the_end_to_end_check_is_a_plan_the_harness_accepts(names, tmp_path):
    harness, planner = importlib.import_module("coding_vs_openhands"), importlib.import_module("coding_vs_openhands_plan")
    assert safety.main(["--settings", names or "P", "--folder", str(tmp_path)]) == 0
    plan = plans.load(safety.PLAN_ID, tmp_path)
    assert harness.plan_problems(plan) == [] and planner.estimate(plan)["longest_s"] <= safety.MAX_MINUTES * 60
    on = plan["frozen"]["carlegid_arms"]["carlegid_on"]
    assert ('agent.decode_diet="auto"' in on) == ("D" in names) and "agent.agentless_require_proof=true" in on
    assert 'agent.cut_call_note="off"' in on
    assert safety.main(["--settings", "D", "--folder", str(tmp_path)]) == 2          # never over an existing plan


def test_the_offline_looks(nights):
    turns = traces.load_turns([nights])
    lost = losses.lost_calls(turns)
    assert len(lost) == 9 and {(row["limit"], row["chosen_by"], row["left_s"]) for row in lost} == {(1500, "step output cap", 80)}
    rows = {row["limit_s"]: row for row in losses.silence(turns, (10, 30, 60))}
    assert rows[30]["lost_calls_cut"] == 9 and rows[30]["saved_s"] == pytest.approx(9 * 19.9, abs=2)
    assert (rows[10]["good_calls_cut"], rows[30]["good_calls_cut"], rows[60]["lost_calls_cut"]) == (18, 0, 0)
    assert "lost calls: 9, 450 s" in losses.report(turns)
