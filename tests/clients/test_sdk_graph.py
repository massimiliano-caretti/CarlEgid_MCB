"""
carlegid_sdk.graph (PC-6.2) without an engine: the builder's checks, conditional routing, the typed state, the
checkpoints (private files, atomic writes, the MAC that refuses a changed file, format versions and migrations, the
graph's digest), and crash-and-resume in a real child process (killed during a step and right after a commit):
a committed step never runs again, the uncommitted one runs again with attempt 2.
The engine side of the pauses and the CarlEgid steps: tests/clients/test_sdk_graph_engine.py.
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import subprocess
import sys
import textwrap
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Optional, TypedDict

import pytest

import tests.support.in_memory_engine  # noqa: F401  (puts integrations/python-client on sys.path)
from carlegid_sdk import graph_store
from carlegid_sdk.graph import (END, START, CheckpointError, CheckpointStore, Graph, GraphError, GraphStateError,
                                NodeContext)

PACKAGE = Path(__file__).resolve().parents[2] / "integrations" / "python-client"


class Counter(TypedDict, total=False):
    n: int
    log: list[str]
    note: Optional[str]


def counting_graph(limit: int = 3) -> Graph:
    graph = Graph("count", state=Counter)
    graph.add_node("inc", lambda s: {"n": s["n"] + 1, "log": s.get("log", []) + [f"inc{s['n'] + 1}"]})
    graph.add_node("check", lambda s: None)
    graph.add_edge(START, "inc").add_edge("inc", "check")
    graph.add_conditional_edges("check", lambda s: "again" if s["n"] < limit else "stop", {"again": "inc", "stop": END})
    return graph


def run(coroutine):
    return asyncio.run(coroutine)


# --------------------------------------------------------------------------- #
# The builder and conditional routing
# --------------------------------------------------------------------------- #

def test_conditional_routing_loops_until_the_route_says_stop(tmp_path):
    app = counting_graph(3).compile(checkpoints=tmp_path)
    result = run(app.run({"n": 0}, run_id="r1"))
    assert result.status == "done" and result.finished and result.next == END
    assert result.state == {"n": 3, "log": ["inc1", "inc2", "inc3"]}
    assert result.steps == 6 and [entry["node"] for entry in result.history] == ["inc", "check"] * 3
    again = run(app.resume("r1"))                          # a finished run: returned as it is, nothing runs
    assert again.status == "done" and again.steps == 6


def test_a_route_without_a_map_names_the_node_and_a_bad_choice_fails_cleanly(tmp_path):
    graph = Graph("pick", state={"choice": str, "seen": list})
    graph.add_node("start", lambda s: {"seen": ["start"]})
    graph.add_node("left", lambda s: {"seen": s["seen"] + ["left"]})
    graph.add_edge(START, "start").add_edge("left", END)
    graph.add_conditional_edges("start", lambda s: s["choice"])
    app = graph.compile(checkpoints=tmp_path)
    assert run(app.run({"choice": "left"}, run_id="ok")).state["seen"] == ["start", "left"]
    failed = run(app.run({"choice": "nowhere"}, run_id="bad"))
    assert failed.status == "failed" and "route after start" in failed.error and "'nowhere'" in failed.error
    assert failed.steps == 1 and failed.state["seen"] == ["start"]        # the step itself stays committed


def test_mapped_route_refuses_an_unknown_key_and_resume_routes_again_without_the_step(tmp_path):
    calls = []
    choice = {"value": "maybe"}
    graph = Graph("mapped", state={"x": int})
    graph.add_node("a", lambda s: calls.append("a") or {"x": s["x"] + 1})
    graph.add_node("b", lambda s: calls.append("b") or None)
    graph.add_edge(START, "a").add_edge("b", END)
    graph.add_conditional_edges("a", lambda s: choice["value"], {"yes": "b", "no": END})
    app = graph.compile(checkpoints=tmp_path)
    failed = run(app.run({"x": 0}, run_id="m"))
    assert failed.status == "failed" and "not one of ['no', 'yes']" in failed.error
    choice["value"] = "yes"
    done = run(app.resume("m"))
    assert done.status == "done" and calls == ["a", "b"] and done.state == {"x": 1}


def test_the_builder_lists_every_problem():
    graph = Graph("broken", state={"a": int})
    graph.add_node("one", lambda s: None).add_node("one", lambda s: None).add_node(END, lambda s: None)
    graph.add_node("two", lambda s: None, editable=["missing"], on_reject="ghost")
    graph.add_node("orphan", lambda s: None).add_edge("orphan", END)
    graph.add_edge("one", "nowhere").add_edge("one", "two")
    with pytest.raises(GraphError) as caught:
        graph.compile()
    problems = "\n".join(caught.value.problems)
    for expected in ("added twice", "node name '__end__'", "no entry point", "edge one -> nowhere: no node nowhere",
                     "one: has a way out already", "node two: no way out", "on_reject ghost is not a node",
                     "on_reject without a pause", "editable missing is not a key", "node orphan: not reachable"):
        assert expected in problems, expected
    with pytest.raises(GraphError):
        Graph("bad name!", state={"a": int})


def test_a_failing_step_is_not_committed_and_runs_again_on_resume(tmp_path):
    attempts = []

    def flaky(state, ctx: NodeContext):
        attempts.append((ctx.attempt, ctx.resumed, ctx.idempotency_key))
        if ctx.attempt == 1:
            raise RuntimeError("the disk was full")
        return {"x": state["x"] * 10}

    graph = Graph("flaky", state={"x": int}).add_node("first", lambda s: {"x": s["x"] + 1})
    graph.add_node("flaky", flaky).add_edge(START, "first").add_edge("first", "flaky").add_edge("flaky", END)
    app = graph.compile(checkpoints=tmp_path)
    failed = run(app.run({"x": 1}, run_id="f"))
    assert failed.status == "failed" and failed.error == "flaky: RuntimeError: the disk was full"
    assert failed.steps == 1 and failed.state == {"x": 2} and failed.next == "flaky"
    done = run(app.resume("f"))
    assert done.status == "done" and done.state == {"x": 20}
    assert attempts == [(1, False, "f:2:flaky"), (2, True, "f:2:flaky")]
    assert [(entry["node"], entry["attempt"]) for entry in done.history] == [("first", 1), ("flaky", 2)]


def test_max_steps_stops_a_loop_that_never_ends(tmp_path):
    app = counting_graph(10**6).compile(checkpoints=tmp_path, max_steps=5)
    result = run(app.run({"n": 0}, run_id="loop"))
    assert result.status == "failed" and "max_steps (5)" in result.error and result.steps == 5


def test_async_nodes_and_routes_get_copies_of_the_state(tmp_path):
    seen = []

    async def mutate(state):
        await asyncio.sleep(0)
        state["log"].append("sneaky")                      # a copy: the graph's state does not change behind it
        return {"n": 1}

    graph = Graph("copies", state=Counter).add_node("m", mutate).add_edge(START, "m")
    graph.add_conditional_edges("m", lambda s: seen.append(dict(s)) or END)
    result = run(graph.compile(checkpoints=tmp_path).run({"n": 0, "log": []}, run_id="c"))
    assert result.state == {"n": 1, "log": []} and seen == [{"n": 1, "log": []}]


# --------------------------------------------------------------------------- #
# The typed state
# --------------------------------------------------------------------------- #

class Inner(TypedDict):
    path: str
    lines: int


class Review(TypedDict, total=False):
    title: str
    mode: Literal["fast", "deep"]
    files: list[Inner]
    scores: dict[str, float]


def test_state_schema_checks_types_keys_and_required_values(tmp_path):
    graph = Graph("typed", state=Review).add_node("n", lambda s: {"scores": {"a": 1}}).add_edge(START, "n")
    app = graph.add_edge("n", END).compile(checkpoints=tmp_path)
    good = run(app.run({"title": "t", "mode": "deep", "files": [{"path": "a.py", "lines": 3}]}, run_id="ok"))
    assert good.status == "done" and good.state["scores"] == {"a": 1}
    with pytest.raises(GraphStateError) as caught:
        run(app.run({"title": 3, "mode": "slow", "typo": 1, "files": [{"path": "a.py", "lines": "3"}]}))
    problems = caught.value.problems
    assert "typo: not a key of the state schema Review" in problems
    assert "title: expected str, got int" in problems
    assert any(problem.startswith("mode: expected one of ['fast', 'deep']") for problem in problems)
    assert "files[0].lines: expected int, got str" in problems
    with pytest.raises(GraphStateError, match="files\\[0\\].path: required by Inner"):
        run(app.run({"files": [{"lines": 1}]}))


def test_json_schemas_describe_the_types_a_form_checks():
    from carlegid_sdk.graph_state import StateSchema

    schemas = StateSchema.of(Review).json_schemas(["title", "mode", "files", "scores", "not-a-key"])
    assert schemas == {
        "title": {"type": "string"}, "mode": {"enum": ["fast", "deep"]},
        "files": {"type": "array", "items": {"type": "object", "properties": {"path": {"type": "string"},
                                                                           "lines": {"type": "integer"}},
                                             "required": ["lines", "path"], "additionalProperties": False}},
        "scores": {"type": "object", "additionalProperties": {"type": "number"}}}
    loose = StateSchema.of({"note": str | None, "any": Any, "flag": bool, "raw": dict})
    assert loose.json_schemas(["note", "any", "flag", "raw"]) == {
        "note": {"anyOf": [{"type": "string"}, {"type": "null"}]}, "any": {}, "flag": {"type": "boolean"},
        "raw": {"type": "object"}}


def test_a_step_that_returns_a_wrong_type_fails_uncommitted(tmp_path):
    graph = Graph("wrong", state={"count": int}).add_node("n", lambda s: {"count": "three"})
    app = graph.add_edge(START, "n").add_edge("n", END).compile(checkpoints=tmp_path)
    result = run(app.run({"count": 0}, run_id="w"))
    assert result.status == "failed" and "count: expected int, got str" in result.error
    assert result.steps == 0 and result.state == {"count": 0}
    unknown = Graph("unknown", state={"count": int}).add_node("n", lambda s: {"other": 1})
    app = unknown.add_edge(START, "n").add_edge("n", END).compile(checkpoints=tmp_path)
    assert "other: not a key" in run(app.run({"count": 0}, run_id="u")).error


@dataclass
class Plan:
    goal: str
    steps: list[str] = field(default_factory=list)
    done: bool = False


def test_a_dataclass_schema_gives_the_nodes_instances_and_takes_them_back(tmp_path):
    def add(plan: Plan):
        assert isinstance(plan, Plan)
        return Plan(goal=plan.goal, steps=plan.steps + ["write"], done=False)

    graph = Graph("dc", state=Plan).add_node("add", add).add_node("finish", lambda p: {"done": True})
    app = graph.add_edge(START, "add").add_edge("add", "finish").add_edge("finish", END).compile(checkpoints=tmp_path)
    result = run(app.run({"goal": "ship"}, run_id="d"))
    assert result.state == {"goal": "ship", "steps": ["write"], "done": True}
    with pytest.raises(GraphStateError, match="goal: required by the state schema Plan"):
        run(app.run({}))


def test_a_schema_that_is_not_json_is_refused_when_the_graph_is_built():
    with pytest.raises(GraphStateError) as caught:
        Graph("bad", state={"when": tuple, "things": set, "keys": dict[int, str], "ok": Optional[list[str]]})
    assert [p.split(":")[0] for p in caught.value.problems] == ["when", "things", "keys"]
    with pytest.raises(GraphStateError):
        Graph("bad", state=42)


# --------------------------------------------------------------------------- #
# Checkpoints
# --------------------------------------------------------------------------- #

def test_checkpoints_are_private_and_hold_the_run(tmp_path):
    folder = tmp_path / "runs"
    run(counting_graph(1).compile(checkpoints=folder).run({"n": 0}, run_id="p"))
    data = json.loads((folder / "p.json").read_text())
    assert data["format"] == graph_store.FORMAT and data["version"] == graph_store.FORMAT_VERSION
    assert data["status"] == "done" and data["seq"] == 2 and data["in_flight"] is None and len(data["mac"]) == 64
    if os.name == "posix":
        assert (folder.stat().st_mode & 0o777, (folder / "p.json").stat().st_mode & 0o777,
                (folder / ".key").stat().st_mode & 0o777) == (0o700, 0o600, 0o600)
    assert CheckpointStore(folder).runs()[0]["run_id"] == "p"


def test_a_changed_checkpoint_is_refused_and_left_as_it_is(tmp_path):
    app = counting_graph(5).compile(checkpoints=tmp_path, max_steps=2)
    run(app.run({"n": 0}, run_id="t"))
    path = tmp_path / "t.json"
    data = json.loads(path.read_text())
    data["state"]["n"] = 99                                # edited by hand
    path.write_text(json.dumps(data))
    with pytest.raises(CheckpointError, match="changed outside carlegid-sdk"):
        run(app.resume("t"))
    assert json.loads(path.read_text())["state"]["n"] == 99
    path.write_text("{not json")
    with pytest.raises(CheckpointError, match="not a readable checkpoint"):
        app.get("t")
    path.write_text(json.dumps({"format": "something else"}))
    with pytest.raises(CheckpointError, match="not a graph checkpoint"):
        app.get("t")


def test_a_checkpoint_of_another_store_or_without_the_key_is_refused(tmp_path):
    run(counting_graph(1).compile(checkpoints=tmp_path / "a").run({"n": 0}, run_id="x"))
    (tmp_path / "b").mkdir()
    (tmp_path / "b" / "x.json").write_bytes((tmp_path / "a" / "x.json").read_bytes())
    CheckpointStore(tmp_path / "b").save({"run_id": "other", "state": {}, "status": "done"})   # b's own key
    with pytest.raises(CheckpointError, match="MAC does not match"):
        CheckpointStore(tmp_path / "b").load("x")
    (tmp_path / "a" / ".key").unlink()
    with pytest.raises(CheckpointError, match="key is missing"):
        CheckpointStore(tmp_path / "a").load("x")


def test_a_newer_format_is_refused_with_a_clear_message(tmp_path):
    store = CheckpointStore(tmp_path)
    run(counting_graph(1).compile(checkpoints=store).run({"n": 0}, run_id="v"))
    data = json.loads((tmp_path / "v.json").read_text())
    data.update(version=graph_store.FORMAT_VERSION + 1, sdk="9.0.0")
    data["mac"] = store.mac(data)                          # a genuine file of a newer SDK
    (tmp_path / "v.json").write_text(json.dumps(data))
    with pytest.raises(CheckpointError, match=r"newer carlegid-sdk \(9.0.0.*update carlegid-sdk"):
        store.load("v")
    data.update(version=0)
    data["mac"] = store.mac(data)
    (tmp_path / "v.json").write_text(json.dumps(data))
    with pytest.raises(CheckpointError, match="unknown checkpoint version 0"):
        store.load("v")


def test_an_older_format_is_migrated_in_memory_the_same_way_every_time(tmp_path, monkeypatch):
    store = CheckpointStore(tmp_path)
    run(counting_graph(1).compile(checkpoints=store).run({"n": 0}, run_id="old"))
    before = (tmp_path / "old.json").read_bytes()
    monkeypatch.setattr(graph_store, "FORMAT_VERSION", 2)
    monkeypatch.setattr(graph_store, "MIGRATIONS", {1: lambda data: {**data, "labels": data.get("labels", [])}})
    first, second = store.load("old"), store.load("old")
    assert first == second and first["version"] == 2 and first["labels"] == []
    assert (tmp_path / "old.json").read_bytes() == before  # nothing rewritten until the run's next step
    monkeypatch.setattr(graph_store, "MIGRATIONS", {})
    with pytest.raises(CheckpointError, match="no migration to 2"):
        store.load("old")


def test_the_graph_must_be_the_same_to_resume(tmp_path):
    run(counting_graph(5).compile(checkpoints=tmp_path, max_steps=1).run({"n": 0}, run_id="g"))
    changed = counting_graph(5)
    changed.add_node("extra", lambda s: None).add_edge("extra", END)
    changed.branches["check"].routes["more"] = "extra"
    with pytest.raises(CheckpointError, match="another version of graph count"):
        run(changed.compile(checkpoints=tmp_path).resume("g"))
    other = Graph("other", state=Counter).add_node("a", lambda s: None).add_edge(START, "a").add_edge("a", END)
    with pytest.raises(CheckpointError, match="belongs to graph 'count'"):
        run(other.compile(checkpoints=tmp_path).resume("g"))
    resumed = run(counting_graph(5).compile(checkpoints=tmp_path).resume("g"))   # the same graph (new code) resumes
    assert resumed.status == "done" and resumed.state["n"] == 5


def test_run_ids_locks_and_existing_runs(tmp_path):
    app = counting_graph(1).compile(checkpoints=tmp_path)
    with pytest.raises(CheckpointError, match="letters, digits"):
        run(app.run({"n": 0}, run_id="../escape"))
    run(app.run({"n": 0}, run_id="once"))
    with pytest.raises(CheckpointError, match="exists already"):
        run(app.run({"n": 0}, run_id="once"))
    store = CheckpointStore(tmp_path)
    with store.lock("busy"):
        with pytest.raises(CheckpointError, match="already running in another process"):
            run(app.run({"n": 0}, run_id="busy"))
    automatic = run(app.run({"n": 0}))
    assert automatic.run_id.startswith("count-") and [row["run_id"] for row in app.runs()][0] == automatic.run_id


def test_a_failed_write_keeps_the_previous_checkpoint(tmp_path, monkeypatch):
    app = counting_graph(5).compile(checkpoints=tmp_path, max_steps=1)
    run(app.run({"n": 0}, run_id="atomic"))
    before = (tmp_path / "atomic.json").read_bytes()

    def broken(source, target):
        raise OSError("power cut")

    monkeypatch.setattr(graph_store.os, "replace", broken)
    with pytest.raises(OSError, match="power cut"):
        run(counting_graph(5).compile(checkpoints=tmp_path).resume("atomic"))
    assert (tmp_path / "atomic.json").read_bytes() == before
    assert not [p for p in tmp_path.iterdir() if p.name.startswith(".checkpoint-")]
    monkeypatch.undo()
    assert run(counting_graph(5).compile(checkpoints=tmp_path).resume("atomic")).state["n"] == 5


# --------------------------------------------------------------------------- #
# Crash and resume in a real process
# --------------------------------------------------------------------------- #

CHILD = textwrap.dedent('''
    import asyncio, json, os, sys, time
    from typing import TypedDict
    from carlegid_sdk import graph_store
    from carlegid_sdk.graph import END, START, Graph

    folder, mode, log = sys.argv[1], sys.argv[2], sys.argv[3]

    class S(TypedDict, total=False):
        items: list

    def step(name):
        def action(state, ctx):
            with open(log, "a") as stream:
                stream.write(json.dumps([name, ctx.attempt, ctx.resumed]) + "\\n")
            if name == "b" and ctx.attempt == 1 and mode == "kill":
                open(log + ".started", "w").close()
                time.sleep(60)                     # killed from outside while it runs
            if name == "b" and ctx.attempt == 1 and mode == "exit":
                os._exit(17)                       # dies inside the step, nothing flushed or cleaned
            return {"items": state.get("items", []) + [name]}
        return action

    if mode == "between":                          # dies right after the commit of step a, before b starts
        save = graph_store.CheckpointStore.save
        def dying_save(self, data):
            save(self, data)
            if data["seq"] == 1 and data["in_flight"] is None:
                os._exit(18)
        graph_store.CheckpointStore.save = dying_save

    graph = Graph("crash", state=S)
    for name in "abc":
        graph.add_node(name, step(name))
    graph.add_edge(START, "a").add_edge("a", "b").add_edge("b", "c").add_edge("c", END)
    app = graph.compile(checkpoints=folder)
    result = asyncio.run(app.resume("r") if mode == "resume" else app.run({}, run_id="r"))
    print(json.dumps({"status": result.status, "state": result.state, "steps": result.steps,
                      "history": [[e["node"], e["attempt"]] for e in result.history]}))
''')


def child(tmp_path: Path, mode: str, wait: bool = True) -> subprocess.Popen | subprocess.CompletedProcess:
    script = tmp_path / "child_graph.py"
    script.write_text(CHILD)
    argv = [sys.executable, str(script), str(tmp_path / "runs"), mode, str(tmp_path / "log.jsonl")]
    env = {**os.environ, "PYTHONPATH": str(PACKAGE)}
    if not wait:
        return subprocess.Popen(argv, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return subprocess.run(argv, env=env, capture_output=True, text=True, timeout=120)


def calls(tmp_path: Path) -> list:
    return [json.loads(line) for line in (tmp_path / "log.jsonl").read_text().splitlines()]


def resumed_in_a_new_process(tmp_path: Path) -> dict:
    finished = child(tmp_path, "resume")
    assert finished.returncode == 0, finished.stderr
    return json.loads(finished.stdout)


@pytest.mark.skipif(os.name != "posix", reason="SIGKILL")
def test_killed_during_a_step_the_resume_runs_only_that_step_again(tmp_path):
    process = child(tmp_path, "kill", wait=False)
    deadline = time.monotonic() + 60
    while not (tmp_path / "log.jsonl.started").exists():
        assert time.monotonic() < deadline and process.poll() is None, process.stderr.read() if process.stderr else ""
        time.sleep(0.05)
    process.send_signal(signal.SIGKILL)
    process.wait(timeout=30)
    saved = json.loads((tmp_path / "runs" / "r.json").read_text())
    assert saved["status"] == "running" and saved["seq"] == 1 and saved["in_flight"]["node"] == "b"
    result = resumed_in_a_new_process(tmp_path)
    assert result["status"] == "done" and result["state"] == {"items": ["a", "b", "c"]}
    assert calls(tmp_path) == [["a", 1, False], ["b", 1, False], ["b", 2, True], ["c", 1, False]]
    assert result["history"] == [["a", 1], ["b", 2], ["c", 1]]


def test_died_inside_a_step_and_died_right_after_a_commit(tmp_path):
    died = child(tmp_path, "exit")
    assert died.returncode == 17
    result = resumed_in_a_new_process(tmp_path)
    assert result["status"] == "done" and calls(tmp_path) == [["a", 1, False], ["b", 1, False], ["b", 2, True],
                                                             ["c", 1, False]]
    again = resumed_in_a_new_process(tmp_path)             # resuming a finished run runs nothing
    assert again == result and len(calls(tmp_path)) == 4

    other = tmp_path / "between"
    other.mkdir()
    died = child(other, "between")
    assert died.returncode == 18
    saved = json.loads((other / "runs" / "r.json").read_text())
    assert saved["seq"] == 1 and saved["next"] == "b" and saved["in_flight"] is None
    result = resumed_in_a_new_process(other)
    assert result["status"] == "done" and result["state"] == {"items": ["a", "b", "c"]}
    assert calls(other) == [["a", 1, False], ["b", 1, False], ["c", 1, False]]   # a committed: never again
