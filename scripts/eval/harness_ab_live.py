"""
The live runs of the harness A/B (never used by --dry-run or the tests):

  EngineRunner   an ENGINE arm: the task as one temporary, autonomous, memory-frozen chat turn of the running engine
                 (scripts/bench/coding_bench_turns.stream_turn) in the throwaway workspace, the arm's own request
                 fields, a step cap and a time cap; the Run page numbers and the traces are saved, and the traces say
                 which model, which tool set and (run.json) which harness profile the turn really used
                 (harness_ab_arms.integrity_problem, harness_ab_lean.read_run_profile)
  HarnessRunner  a HARNESS arm: the real pi / OpenCode (engine/coding/harnesses) against the engine's /v1 with the
                 adapter alias, inside CarlEgid's task sandbox (writes only in the workspace and its state folder,
                 network for the endpoint); stopped at the time cap or when a chat starts

Both return an outcome dict: status (ran | aborted | error), seconds, tokens_in / tokens_out, steps, timed_out,
models (the traced model names), tool_set, harness (the profile the run record says ran; engine arms), integrity
("" = the row measures the arm), errors.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import Callable

import httpx

PROJECT_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_DIR))
sys.path.insert(0, str(PROJECT_DIR / "scripts" / "bench"))

import bench_hygiene as hygiene  # noqa: E402
from coding_bench_turns import collect_run_data, save_changes_diff, stream_turn  # noqa: E402
from harness_ab_arms import Arm, integrity_problem, tool_set_of  # noqa: E402
from harness_ab_lean import read_run_profile  # noqa: E402
from harness_ab_tasks import AbTask  # noqa: E402

StopCheck = Callable[[], str]            # "" = go on; else why the run must stop now
WATCH_S = 10.0


def _watch(should_stop: StopCheck, on_stop: Callable[[str], None], interval: float = WATCH_S) -> threading.Event:
    """A thread polling should_stop; the first reason calls on_stop once. Set the returned event to end it."""
    finished = threading.Event()

    def loop() -> None:
        while not finished.wait(interval):
            reason = should_stop()
            if reason:
                on_stop(reason)
                return
    threading.Thread(target=loop, daemon=True).start()
    return finished


def traced_steps(folder: Path) -> tuple[set[str], set[str]]:
    """(models, tool names) of the agent's step requests in a turn's trace files (side calls are left out). The trace
    writes a tool list once, with its tools_hash, and later requests only the hash: a step's names come from the
    list traced under its hash, whichever call carried it."""
    models: set[str] = set()
    by_hash: dict[str, set[str]] = {}
    step_hashes: set[str] = set()
    names: set[str] = set()
    for path in sorted(folder.glob("*.jsonl")) if folder.is_dir() else []:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if not isinstance(item, dict):
                continue
            listed = {str(f["name"]) for tool in item.get("tools") or [] if isinstance(tool, dict)
                      for f in [tool.get("function")] if isinstance(f, dict) and f.get("name")}
            if listed and item.get("tools_hash"):
                by_hash.setdefault(str(item["tools_hash"]), set()).update(listed)
            if item.get("kind") != "step":
                continue
            if item.get("model"):
                models.add(str(item["model"]))
            names |= listed
            if item.get("tools_hash"):
                step_hashes.add(str(item["tools_hash"]))
    for key in step_hashes:
        names |= by_hash.get(key, set())
    return models, names


# --------------------------------------------------------------------------- #
# ENGINE arms
# --------------------------------------------------------------------------- #

class EngineRunner:
    def __init__(self, client: httpx.Client, base: str, guard, max_steps: int, language: str = "en"):
        self.client, self.base, self.guard = client, base.rstrip("/"), guard
        self.max_steps, self.language = max_steps, language

    def body(self, arm: Arm, task: AbTask, conversation_id: str, cap_s: float) -> dict:
        return {"conversation_id": conversation_id, "message": task.prompt, **arm.chat_fields(),
                "full_access": True, "computer_access": True, "effort": "normal", "freeze_memory": True,
                "autonomous": True, "self_note": False, "max_steps": self.max_steps, "time_budget_s": cap_s,
                "language": self.language}

    def run(self, arm: Arm, task: AbTask, work_dir: Path, artifacts: Path, cap_s: float,
            should_stop: StopCheck) -> dict:
        conversation_id = self.client.post(f"{self.base}/api/conversations", json={"temporary": True}).json()["id"]
        self.guard.own_ids.add(conversation_id)
        aborted: list[str] = []

        def stop(reason: str) -> None:
            aborted.append(reason)
            try:
                self.client.post(f"{self.base}/api/chat/{conversation_id}/stop", timeout=30)
            except httpx.HTTPError:
                pass

        started = time.monotonic()
        try:
            self.client.patch(f"{self.base}/api/conversations/{conversation_id}",
                              json={"code_folder": str(work_dir)}).raise_for_status()
            hygiene.enable_trace(self.client, self.base, conversation_id)
            events: list[dict] = []
            finished = _watch(should_stop, stop)
            try:
                stats = stream_turn(self.client, self.base, self.body(arm, task, conversation_id, cap_s),
                                    budget_s=cap_s, events_log=events)
            finally:
                finished.set()
            seconds = time.monotonic() - started
            (artifacts / "events.jsonl").write_text("".join(json.dumps(e, default=str) + "\n" for e in events),
                                                    encoding="utf-8")
            numbers = collect_run_data(self.client, self.base, conversation_id, artifacts)
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            return {"status": "error", "seconds": round(time.monotonic() - started, 1),
                    "errors": [f"{type(exc).__name__}: {exc}"]}
        finally:
            hygiene.delete_conversation(self.client, self.base, conversation_id)
            self.guard.own_ids.discard(conversation_id)
        save_changes_diff(work_dir, artifacts / "changes.diff")
        models, names = traced_steps(artifacts / "traces")
        profile = read_run_profile(artifacts)
        return {"status": "aborted" if aborted else "ran", "abort_reason": aborted[0] if aborted else "",
                "seconds": round(seconds, 1), "tokens_in": numbers.get("prompt_tokens"),
                "tokens_out": numbers.get("eval_tokens"), "steps": stats.get("steps"),
                "tool_calls": stats.get("tool_calls"), "timed_out": bool(stats.get("timed_out")),
                "resolved_model": numbers.get("resolved_model"), "models": sorted(models),
                "tool_set": tool_set_of(names), "harness": profile,
                "integrity": integrity_problem(arm, models, names, profile),
                "errors": [str(e)[:300] for e in stats.get("errors") or []]}


# --------------------------------------------------------------------------- #
# HARNESS arms
# --------------------------------------------------------------------------- #

def abortable_executor(prefix: list[str], should_stop: StopCheck, stopped: list[str], poll_s: float = 5.0):
    """run_harness's executor: the sandbox prefix before the argv, killed at the timeout or when should_stop says."""
    from engine.core.platform.os_support import new_session_options
    from engine.core.platform.processes import terminate_process_group

    async def execute(argv: list[str], cwd: Path, env: dict[str, str], timeout_s: float) -> tuple[int, str, bool]:
        process = await asyncio.create_subprocess_exec(
            *prefix, *argv, cwd=str(cwd), env={**os.environ, **env}, stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, **new_session_options())
        chunks: list[str] = []

        async def pump() -> None:
            assert process.stdout is not None
            async for raw in process.stdout:
                chunks.append(raw.decode(errors="replace"))
            await process.wait()

        reader = asyncio.ensure_future(pump())
        deadline = time.monotonic() + timeout_s
        while not reader.done():
            await asyncio.wait({reader}, timeout=poll_s)
            if reader.done():
                break
            reason = should_stop()
            if reason or time.monotonic() >= deadline:
                if reason:
                    stopped.append(reason)
                await terminate_process_group(process)
                reader.cancel()
                return -9, "".join(chunks), not reason
        return int(process.returncode or 0), "".join(chunks), False
    return execute


class HarnessRunner:
    def __init__(self, v1_base: str, key: str, ca_file: str = "", sandbox: bool = True):
        self.v1_base, self.key, self.ca_file, self.sandbox = v1_base.rstrip("/"), key, ca_file, sandbox

    def binary(self, arm: Arm) -> str | None:
        from engine.coding.harnesses import endpoint

        return endpoint.binary_for(None, endpoint.HARNESSES[arm.harness])

    def prefix(self, binary: str, work_dir: Path, state: Path) -> list[str]:
        """CarlEgid's task sandbox around the harness ([] = none available: the caller refuses the run)."""
        if not self.sandbox:
            return []
        from engine.coding.harnesses import endpoint
        from engine.sandbox.core.mounts import home_toolchains, sandbox_prefix

        readable = [*endpoint.read_roots(binary), *home_toolchains()] + ([Path(self.ca_file)] if self.ca_file else [])
        return sandbox_prefix("task", work_dir, extra_writable=[state], network=True, readable=readable)

    def run(self, arm: Arm, task: AbTask, work_dir: Path, artifacts: Path, cap_s: float,
            should_stop: StopCheck) -> dict:
        from engine.coding.harnesses import endpoint
        from engine.coding.harnesses.base import KEY_ENV, Endpoint
        from engine.coding.harnesses.runner import run_harness

        binary = self.binary(arm)
        if not binary:
            return {"status": "error", "seconds": 0.0, "errors": [f"{arm.harness} is not installed"]}
        state = artifacts / "harness_state"
        prefix = self.prefix(binary, work_dir, state)
        if self.sandbox and not prefix:
            return {"status": "error", "seconds": 0.0, "errors": ["no sandbox available (bubblewrap)"]}
        env = {KEY_ENV: self.key}
        if self.ca_file:
            env["NODE_EXTRA_CA_CERTS"] = self.ca_file          # node trusts CarlEgid's local authority, nothing else
        stopped: list[str] = []
        harness = endpoint.HARNESSES[arm.harness]
        result = asyncio.run(run_harness(harness, binary, task.prompt, Endpoint(self.v1_base, arm.model), work_dir,
                                         state, executor=abortable_executor(prefix, should_stop, stopped),
                                         timeout_s=cap_s, extra_env=env))
        save_changes_diff(work_dir, artifacts / "changes.diff")
        (artifacts / "harness_output.txt").write_text(result.output_tail, encoding="utf-8")
        return {"status": "aborted" if stopped else "ran", "abort_reason": stopped[0] if stopped else "",
                "seconds": result.duration_s, "tokens_in": result.input_tokens, "tokens_out": result.output_tokens,
                "steps": result.steps, "timed_out": result.timed_out, "exit_code": result.exit_code,
                "models": [arm.model], "tool_set": "harness", "integrity": "",
                "errors": [] if result.ok or result.timed_out else [result.final[:300]]}
