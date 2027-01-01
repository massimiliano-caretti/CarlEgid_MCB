"""
The minimal agent loop (TODO.md LAUNCH PLAN L3.2 (b)): the SAME model on the same task through the smallest loop that
can fix code -- four tools (list_files, read_file, write_file, run_tests) through Ollama's native tool calling, a step
and time budget, nothing else (no planning phases, no verification, no memory, no retrieval, no repair formats).
CarlEgid's contribution on a task is then what it resolves beyond this loop (rule R5), not beyond a single request
(--raw, which one-shots whole files and so overstates the harness's value).

Paths are confined to the working copy; run_tests runs the task's visible test command there, with a timeout (the
grading reruns everything in its own way afterwards).
"""

from __future__ import annotations

import json
import shlex
import subprocess
import time
from pathlib import Path

import httpx

MAX_STEPS = 30
TEST_TIMEOUT_S = 120
READ_MAX_CHARS = 20_000
OUTPUT_MAX_CHARS = 4_000
SYSTEM = ("You fix code in the repository you are given. Use the tools: list the files, read what you need, write "
          "the whole new content of a file with write_file, run the tests with run_tests. When the tests pass, answer "
          "with a short summary and no tool call.")
TOOLS = [
    {"type": "function", "function": {"name": "list_files", "description": "List the repository's files.",
                                      "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {"name": "read_file", "description": "Read a file of the repository.",
                                      "parameters": {"type": "object", "properties": {"path": {"type": "string"}},
                                                     "required": ["path"]}}},
    {"type": "function", "function": {"name": "write_file", "description": "Replace a file's whole content.",
                                      "parameters": {"type": "object", "properties": {"path": {"type": "string"},
                                                                                      "content": {"type": "string"}},
                                                     "required": ["path", "content"]}}},
    {"type": "function", "function": {"name": "run_tests", "description": "Run the repository's tests.",
                                      "parameters": {"type": "object", "properties": {}}}},
]


def _inside(work_dir: Path, path: str) -> Path | None:
    target = (work_dir / str(path or "")).resolve()
    return target if target == work_dir.resolve() or work_dir.resolve() in target.parents else None


def call_tool(work_dir: Path, name: str, arguments: dict, test_command: str) -> str:
    """One tool call's result text (errors are results too: the model reads them)."""
    if name == "list_files":
        return "\n".join(sorted(str(path.relative_to(work_dir)) for path in work_dir.rglob("*")
                                if path.is_file() and ".git" not in path.parts))[:OUTPUT_MAX_CHARS]
    target = _inside(work_dir, arguments.get("path", "")) if name in ("read_file", "write_file") else None
    if name == "read_file":
        if target is None or not target.is_file():
            return f"error: no such file {arguments.get('path')!r}"
        return target.read_text(encoding="utf-8", errors="replace")[:READ_MAX_CHARS]
    if name == "write_file":
        if target is None:
            return "error: the path is outside the repository"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(str(arguments.get("content") or ""), encoding="utf-8")
        return f"written {target.relative_to(work_dir)}"
    if name == "run_tests":
        try:
            done = subprocess.run(shlex.split(test_command or "pytest"), cwd=work_dir, capture_output=True, text=True,
                                  timeout=TEST_TIMEOUT_S)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return f"error: {type(exc).__name__}: {exc}"
        return f"exit {done.returncode}\n{(done.stdout + done.stderr)[-OUTPUT_MAX_CHARS:]}"
    return f"error: unknown tool {name!r}"


def minimal_solve(client: httpx.Client, ollama_url: str, model: str, task_prompt: str, work_dir: Path, *,
                  test_command: str = "pytest", timeout_s: float = 600, max_steps: int = MAX_STEPS,
                  num_ctx: int = 32768) -> dict:
    """The loop; numbers for the result row (steps, tool calls, tokens, model seconds, the files written)."""
    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": task_prompt}]
    started, steps, calls, errors, written = time.monotonic(), 0, 0, 0, set()
    tools: dict[str, int] = {}
    prompt_tokens = eval_tokens = 0
    model_seconds = 0.0
    per_call: list[dict] = []          # every call as Ollama timed it (bench_run_record.call_times' fields)
    final_text = None
    budget_errors: list[str] = []
    while steps < max_steps and time.monotonic() - started < timeout_s:
        steps += 1
        # a call never outlives the budget by more than 30 s (BENCH-HONEST: the arms' caps compare): past it the
        # loop ends as if the model had answered nothing more, with what it wrote so far
        remaining = timeout_s - (time.monotonic() - started)
        try:
            response = client.post(f"{ollama_url.rstrip('/')}/api/chat", timeout=max(30.0, remaining + 30.0),
                                   json={"model": model, "stream": False, "messages": messages, "tools": TOOLS,
                                         "options": {"num_ctx": num_ctx, "temperature": 0}})
        except httpx.TimeoutException:
            budget_errors.append("the model call ran past the budget: stopped")
            break
        response.raise_for_status()
        data = response.json()
        prompt_tokens += int(data.get("prompt_eval_count") or 0)
        eval_tokens += int(data.get("eval_count") or 0)
        model_seconds += (data.get("total_duration") or 0) / 1e9
        per_call.append(_call_time(data, num_ctx))
        message = data.get("message") or {}
        if str(message.get("content") or "").strip():
            final_text = str(message["content"]).strip()[-4000:]
        messages.append({"role": "assistant", "content": message.get("content") or "",
                         **({"tool_calls": message["tool_calls"]} if message.get("tool_calls") else {})})
        if not message.get("tool_calls"):
            break                                          # the final answer
        for item in message["tool_calls"]:
            function = item.get("function") or {}
            name, arguments = str(function.get("name") or ""), function.get("arguments") or {}
            if isinstance(arguments, str):
                try:
                    arguments = json.loads(arguments)
                except ValueError:
                    arguments = {}
            calls += 1
            tools[name] = tools.get(name, 0) + 1
            result = call_tool(work_dir, name, arguments, test_command)
            errors += result.startswith("error")
            if name == "write_file" and result.startswith("written"):
                written.add(result.split(" ", 1)[1])
            messages.append({"role": "tool", "content": result})
    return {"steps": steps, "tool_calls": calls, "tool_errors": errors, "tools": tools, "errors": budget_errors,
            "prompt_tokens": prompt_tokens, "eval_tokens": eval_tokens, "model_seconds": round(model_seconds, 1),
            "raw_written": sorted(written), "per_call": per_call, "final_text": final_text}


def _call_time(data: dict, num_ctx: int) -> dict:
    """One /api/chat answer's own counts and durations (seconds), as the proxy and the traces record them."""
    def seconds(name: str) -> float | None:
        value = data.get(name)
        return round(value / 1e9, 3) if isinstance(value, (int, float)) else None
    return {"prompt_tokens": int(data.get("prompt_eval_count") or 0), "prompt_s": seconds("prompt_eval_duration"),
            "generated": int(data.get("eval_count") or 0), "eval_s": seconds("eval_duration"),
            "load_s": seconds("load_duration"), "total_s": seconds("total_duration"), "num_ctx": num_ctx}
