"""
scripts/bench/prompt_diet.py (CODE-SPEED, docs/research/2026-12-22-prompt-diet.md) on a fake recorded run:

  - the requests are rebuilt from the traces' diffs, split into sections, and each call's sections add up to its count
  - the token fit recovers the rates a prompt was made with
  - the replay cuts what the engine would (the general method, a note's re-quote of the result above it, the project
    root, the attempts the previous step back listed) and the prefix check finds every request still extending the
    previous one, with the render breaks unchanged
  - OpenHands' proxy rows are read with the same sections
"""

from __future__ import annotations

import importlib
import json

from engine.agents.prompts.prompts import PromptContext, build_orchestrator_prompt
from tests.support.script_folders import add_script_folders

add_script_folders("bench")
pd = importlib.import_module("prompt_diet")

ROOT = "/home/user/work/projects/demo"
RATES = {"prose": 0.25, "tools": 0.28, "toolres": 0.32, "asst": 0.4, "args": 0.23, "overhead": 20.0}
TOOLS = [{"type": "function", "function": {"name": "run_tests", "description": "Runs the tests.", "parameters": {}}}]
RUN = ("Tests (pytest): THERE ARE FAILURES - 0 passed, 1 failed\n\n[1] tests/test_a.py::test_x\nAssertionError: "
       "assert 1 == 2\ntests/test_a.py:3: in test_x\n    assert f() == 2\nE   assert 1 == 2\nTarget: tests/test_a.py::test_x")
STEP_BACK = ("[Step back: several steps in a row made no progress.]\nWhat you tried in this turn and how it ended:\n"
             "{lines}\nBefore acting again write two hypotheses.")


def _system() -> str:
    from pathlib import Path
    stable = build_orchestrator_prompt(PromptContext(model_name="m", model_has_vision=False, model_has_tools=True,
                                                     workspace=Path("/w"), computer_access=True,
                                                     coding_task=True)).stable
    return stable.replace("## Environment\n", f"## Environment\n- Project root: {ROOT} — write every file there\n", 1)


def _assistant(n: int) -> dict:
    return {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "run_tests",
                                                                              "arguments": {"path": f"tests/t{n}.py"}}}]}


def _messages() -> list[list[dict]]:
    """The new messages of each call of a turn."""
    steps = [[{"role": "system", "content": _system()}, {"role": "user", "content": "Fix test_x."},
              {"role": "user", "content": f"[Editing tip] Edit {ROOT}/a.py with edit_file."}]]
    for n in range(1, 9):
        new = [_assistant(n), {"role": "tool", "content": RUN + "\n" + "x" * (40 * n), "tool_name": "run_tests"}]
        if n == 3:
            new.append({"role": "user", "content": "[Debugging] The reproduction still fails:\n" + RUN + "\nRethink."})
        if n in (4, 7):
            lines = "\n".join(f"- run_tests tests/t{k}.py -> FAILED (1 failing): AssertionError" for k in range(1, n + 1))
            new.append({"role": "user", "content": STEP_BACK.format(lines=lines)})
        steps.append(new)
    return steps


def _run(tmp_path):
    traces = tmp_path / "run" / "v2" / "11_demo" / "traces"
    traces.mkdir(parents=True)
    rows, full = [], []
    for index, new in enumerate(_messages(), 1):
        shared = len(full)
        full = full + new
        call = pd.Call("v2/11_demo", index, index % 2 == 0, 0, messages=full, tools=TOOLS)
        prompt = round(sum(RATES[k] * v for k, v in zip(pd.KINDS, pd.features(pd.parts_of(call.messages, TOOLS)))))
        rows.append({"type": "call", "call": index, "think": index % 2 == 0, "shared_prefix": shared,
                     "messages": json.dumps(new), "tools": json.dumps(TOOLS) if index == 1 else None,
                     "prompt_eval_count": prompt, "options": {"num_ctx": 32768},
                     "durations_ns": {"prompt_eval_duration": int((0.07 + 300 / 1335) * 1e9), "load_duration": 0}})
    (traces / "t.jsonl").write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    return tmp_path / "run"


def test_requests_sections_and_the_fit(tmp_path):
    calls = pd.carlegid_calls([_run(tmp_path)])
    assert len(calls) == 9 and all(c.extends for c in calls[1:]) and calls[-1].tools == TOOLS
    rates, r2 = pd.fit_rates(calls)
    assert r2 > 0.999 and abs(rates["toolres"] - RATES["toolres"]) < 0.01 and abs(rates["overhead"] - 20) < 1.0
    for call in calls:
        sections = pd.section_tokens(call, rates)
        assert abs(sum(sections.values()) - call.prompt) < 1e-6
        assert sections["tool schemas"] > 0 and sections["method"] > 0 and sections["request"] > 0
    assert pd.section_tokens(calls[-1], rates)["notes"] > 0 and pd.section_tokens(calls[0], rates)["notes"] == 0


def test_the_replay_cuts_and_keeps_the_prefix(tmp_path):
    calls = pd.carlegid_calls([_run(tmp_path)])
    rates, _ = pd.fit_rates(calls)
    _, speed, _ = pd.classify(calls)
    report = pd.replay(calls, rates, speed)
    task = report["tasks"]["v2/11_demo"]
    cuts = task["cuts"]
    assert {"system: general method", "notes: quoted tool result", "notes: step back", "notes: project root"} <= set(cuts)
    assert sum(task["after"].values()) < sum(task["before"].values()) and task["read_saved"] > 0
    assert task["after"]["tool schemas"] == task["before"]["tool schemas"]
    prefix = report["prefix"]
    assert prefix["pairs"] == 8 and prefix["extends_after"] == prefix["extends_before"] == 8
    assert prefix["render_breaks_after"] == prefix["render_breaks_before"]
    dieted, _ = pd.diet_messages(calls[-1].messages)
    second = [m["content"] for m in dieted if "Step back" in str(m.get("content"))][1]
    assert "- ... 4 earlier attempts (the last 4 of them listed in the previous step back)" in second
    assert "tests/t5.py" in second and "tests/t1.py" not in second
    assert "[Editing tip] Edit a.py with edit_file." in [m["content"] for m in dieted]
    text = pd.replay_tables(report, rates)
    assert "### Prefix check" in text and "after 8/8" in text


def test_openhands_rows_are_read(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    bodies = [{"messages_from": 0, "tools": TOOLS, "messages": [
        {"role": "system", "content": [{"type": "text", "text": "You are an agent."}]},
        {"role": "user", "content": [{"type": "text", "text": "Fix it."}]}]},
        {"messages_from": 2, "messages": [{"role": "assistant", "tool_calls": str([{"function": {
            "name": "terminal", "arguments": '{"command": "ls"}'}}])}, {"role": "tool", "content": "a.py", "name": "terminal"}]}]
    rows = [{"task": "v2/11_demo", "prompt_tokens": 500, "prompt_s": 0.5}, {"task": "v2/11_demo", "prompt_tokens": 540}]
    (work / "proxy.jsonl").write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    (work / "proxy_bodies.jsonl").write_text("\n".join(json.dumps(b) for b in bodies), encoding="utf-8")
    calls = pd.openhands_calls(work)
    assert [c.prompt for c in calls] == [500, 540] and len(calls[1].messages) == 4
    sections = pd.section_tokens(calls[1], RATES)
    assert abs(sum(sections.values()) - 540) < 1e-6 and sections["history"] > 0 and sections["tool results"] > 0
