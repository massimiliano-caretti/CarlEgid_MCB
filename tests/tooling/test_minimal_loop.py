"""L3.2 (b) the minimal agent loop (scripts/bench/minimal_loop.py) against a scripted fake Ollama."""

from __future__ import annotations

import json

import httpx

from scripts.bench.minimal_loop import call_tool, minimal_solve


def _call(name, **arguments):
    return {"function": {"name": name, "arguments": arguments}}


def test_the_loop_writes_runs_the_tests_and_stops_at_the_answer(tmp_path):
    (tmp_path / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    script = [[_call("read_file", path="calc.py")], [_call("write_file", path="calc.py",
                                                            content="def add(a, b):\n    return a + b\n")],
              [_call("run_tests")], []]
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body["messages"][-1])
        calls = script.pop(0)
        return httpx.Response(200, json={"message": {"content": "" if calls else "fixed", "tool_calls": calls},
                                         "prompt_eval_count": 10, "eval_count": 5, "total_duration": 1e9})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        found = minimal_solve(client, "http://ollama", "m", "fix add", tmp_path,
                              test_command="python -c \"import calc, sys; sys.exit(0 if calc.add(2, 2) == 4 else 1)\"")
    assert (tmp_path / "calc.py").read_text().endswith("a + b\n")
    assert found["steps"] == 4 and found["tool_calls"] == 3 and found["raw_written"] == ["calc.py"]
    assert seen[-1]["content"].startswith("exit 0")                             # the tests' result reached the model
    assert found["prompt_tokens"] == 40 and found["model_seconds"] == 4.0


def test_paths_outside_the_working_copy_are_refused(tmp_path):
    assert call_tool(tmp_path, "write_file", {"path": "../escape.py", "content": "x"}, "true").startswith("error")
    assert not (tmp_path.parent / "escape.py").exists()
    assert call_tool(tmp_path, "read_file", {"path": "/etc/passwd"}, "true").startswith("error")
