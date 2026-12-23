"""
OpenHands' answers to coding tasks, for the comparison of PC-1.3 (scripts/bench/coding_vs_openhands.py).

OpenHands Agent Canvas runs in its own container; this module drives its REST API (the agent server's
/api/conversations): for each task a fresh working copy (the same prepare_workdir the bench uses for CarlEgid, git
history included) goes into a folder the container mounts, one conversation receives the task's prompt and works on
that folder, and the conversation is paused when the task's time budget runs out, as the bench stops a CarlEgid turn.
What the folder holds then is the answer: run_coding_bench.py --compare-tool grades it with the same hidden checks.

    python scripts/bench/openhands_runs.py --api http://127.0.0.1:8799 --key-file KEY --projects DIR \
        --llm-base http://172.17.0.1:11435/v1 [--container NAME] [TASK ...]

Per task it writes DIR/../openhands_meta/<task>.json: status, seconds, the stop reason, tokens, the final answer and
the peak RAM / VRAM of the machine. With grade_at_cap (the comparison's default) the working copy is copied when the
budget runs out, before the pause, and what OpenHands writes until the pause lands is put back after it
(cap_snapshot.py; the paths in writes_after_cap): the answer graded is the one at the cap, as for CarlEgid. The working copy stays in DIR/<task id>/ (the container's files are made readable
and its own .openhands folders removed, as the bench ignores CarlEgid's .carlegid folder).

With a guard (scripts/bench/live_chat_guard.py, the comparison's daytime rule, the same as CarlEgid's arm) each task
first waits for quiet (a live chat or another program asking Ollama, then QUIET_S with nothing): the wait is never part
of its budget. A task something overlaps is stopped early ("disturbed": it will not count), kept in
openhands_attempts.jsonl beside the meta folder, and run again `reruns` time(s); disturbed on its last try, its meta
says not_measured and it is not graded.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cap_snapshot import CapSnapshot  # noqa: E402
from coding_bench_env import ResourceSampler  # noqa: E402
from coding_bench_tasks import Task, load_tasks, prepare_workdir  # noqa: E402
from live_chat_guard import NoGuard, rerun_yielded  # noqa: E402

DONE = ("finished", "error", "stuck")
POLL_S = 5.0
PAUSE_WAIT_S = 90.0
CONTAINER_PROJECTS = "/projects"
TOOL_FOLDERS = (".openhands",)
ATTEMPTS = "openhands_attempts.jsonl"     # every attempt's meta, the disturbed ones too (beside the meta folder)


def llm_settings(model: str, base_url: str, task_key: str) -> dict:
    """OpenHands' LLM for one task: the model through the proxy; everything else at OpenHands' defaults."""
    return {"usage_id": "agent", "model": f"openai/{model}", "base_url": base_url, "api_key": "local",
            "extra_headers": {"X-Bench-Task": task_key}}


def start_body(task: Task, model: str, base_url: str, container_dir: str = CONTAINER_PROJECTS) -> dict:
    return {"workspace": {"kind": "LocalWorkspace", "working_dir": f"{container_dir}/{task.id}"},
            "agent_settings": {"llm": llm_settings(model, base_url, task.key)},
            "initial_message": {"role": "user", "content": [{"type": "text", "text": task.spec["prompt"].strip()}],
                                "run": True},
            "autotitle": False, "tags": {"bench": task.key}}


def token_usage(info: dict) -> dict:
    """Prompt / completion tokens of a conversation (its stats or metrics; {} when it reports none)."""
    usage = ((info.get("metrics") or {}).get("accumulated_token_usage") or {})
    if not usage:
        for metrics in ((info.get("stats") or {}).get("usage_to_metrics") or {}).values():
            usage = (metrics or {}).get("accumulated_token_usage") or {}
            if usage:
                break
    return {key: usage.get(key) for key in ("prompt_tokens", "completion_tokens", "cache_read_tokens") if key in usage}


def docker_exec(container: str, *command: str) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", "exec", "-u", "0", container, *command], capture_output=True, text=True,
                          timeout=120)


def reset_folder(folder: Path, container: str) -> None:
    """Remove an old working copy (files the container wrote belong to its user: removed from inside)."""
    if not folder.exists():
        return
    if container:
        docker_exec(container, "rm", "-rf", f"{CONTAINER_PROJECTS}/{folder.name}")
    shutil.rmtree(folder, ignore_errors=True)


def open_to_container(folder: Path) -> None:
    """The container's user (another uid) must write the working copy."""
    for root, dirs, files in os.walk(folder):
        for name in dirs:
            os.chmod(os.path.join(root, name), 0o777)
        for name in files:
            path = os.path.join(root, name)
            os.chmod(path, os.stat(path).st_mode | 0o666)
    os.chmod(folder, 0o777)


def hand_back(folder: Path, container: str) -> list[str]:
    """After the run: everything readable by this user, OpenHands' own folders removed; returns the removed ones."""
    target = f"{CONTAINER_PROJECTS}/{folder.name}"
    if container:
        docker_exec(container, "chmod", "-R", "a+rwX", target)
    removed = [str(path.relative_to(folder)) for name in TOOL_FOLDERS for path in folder.rglob(name)]
    for name in TOOL_FOLDERS:
        if container:
            docker_exec(container, "find", target, "-name", name, "-prune", "-exec", "rm", "-rf", "{}", "+")
        for path in folder.rglob(name):
            shutil.rmtree(path, ignore_errors=True)
    return removed


class Api:
    def __init__(self, base: str, key: str, client: httpx.Client | None = None):
        self.base = base.rstrip("/")
        self.client = client or httpx.Client(timeout=httpx.Timeout(120, connect=10))
        self.headers = {"X-Session-API-Key": key}

    def get(self, path: str):
        response = self.client.get(self.base + path, headers=self.headers)
        response.raise_for_status()
        return response.json()

    def post(self, path: str, body: dict | None = None):
        response = self.client.post(self.base + path, headers=self.headers, json=body or {})
        response.raise_for_status()
        return response.json() if response.content else {}


def wait_conversation(api: Api, conversation: str, budget_s: float, started: float, sleep=time.sleep,
                      clock=time.monotonic, on_cap=None, disturbed=None) -> tuple[str, dict]:
    """
    Poll until the conversation ends or the budget runs out (then on_cap(), then pause it); returns (stop reason,
    last info). disturbed() true at a poll: paused at once, reason "disturbed" (the attempt will not count).
    """
    info: dict = {}
    seen_running = False
    while True:
        try:
            info = api.get(f"/api/conversations/{conversation}")
        except httpx.HTTPError as exc:
            info = {**info, "poll_error": str(exc)[:200]}
        status = str(info.get("execution_status") or "")
        seen_running = seen_running or status == "running"
        if status in DONE:
            return status, info
        if status == "idle" and seen_running:
            return "idle", info
        if disturbed is not None and disturbed():
            reason = "disturbed"
            break
        if clock() - started >= budget_s:
            reason = "budget"
            break
        sleep(POLL_S)
    if on_cap is not None and reason == "budget":
        on_cap()
    try:
        api.post(f"/api/conversations/{conversation}/pause")
    except httpx.HTTPError:
        pass
    waited = 0.0
    while waited < PAUSE_WAIT_S:
        try:
            info = api.get(f"/api/conversations/{conversation}")
        except httpx.HTTPError:
            break
        if info.get("execution_status") != "running":
            break
        sleep(POLL_S)
        waited += POLL_S
    return reason, info


def final_answer(api: Api, conversation: str) -> str:
    try:
        answer = api.get(f"/api/conversations/{conversation}/agent_final_response")
    except (httpx.HTTPError, ValueError):
        return ""
    if isinstance(answer, dict):
        answer = answer["response"] if "response" in answer else answer.get("content") or json.dumps(answer)
    return str(answer or "")[-4000:]


def cap_snapshot(folder: Path, store: Path, container: str) -> CapSnapshot:
    """The copy at the cap of a working copy the container writes (its files made readable first)."""
    def readable() -> None:
        if container:
            docker_exec(container, "chmod", "-R", "a+rX", f"{CONTAINER_PROJECTS}/{folder.name}")
    return CapSnapshot(folder, store, before_take=readable)


def write_meta(meta_dir: Path, meta: dict) -> None:
    meta_dir.mkdir(parents=True, exist_ok=True)
    (meta_dir / f"{meta['id']}.json").write_text(json.dumps(meta, indent=1, ensure_ascii=False) + "\n",
                                                encoding="utf-8")


def run_task(api: Api, task: Task, projects: Path, meta_dir: Path, *, model: str, llm_base: str, container: str,
             budget_s: float | None = None, grade_at_cap: bool = False, disturbed=None) -> dict:
    """One task end to end; returns (and writes) its meta. disturbed(): wait_conversation's early stop."""
    folder = projects / task.id
    reset_folder(folder, container)
    prepare_workdir(task, folder)
    open_to_container(folder)
    budget = float(budget_s or task.time_budget_s)
    meta = {"task": task.key, "id": task.id, "budget_s": budget, "model": model}
    cap = cap_snapshot(folder, meta_dir.parent / "cap" / task.id, container) if grade_at_cap else None
    sampler = ResourceSampler().start()
    started = time.monotonic()
    try:
        created = api.post("/api/conversations", start_body(task, model, llm_base))
        conversation = str(created.get("id") or created.get("conversation_id") or "")
        meta["conversation"] = conversation
        reason, info = wait_conversation(api, conversation, budget, started, on_cap=cap.take if cap else None,
                                         disturbed=disturbed)
        meta.update(stop_reason=reason, execution_status=info.get("execution_status"), tokens=token_usage(info),
                    final_answer=final_answer(api, conversation))
    except (httpx.HTTPError, ValueError) as exc:
        meta.update(stop_reason="error", error=f"{type(exc).__name__}: {str(exc)[:300]}")
    meta["seconds"] = round(time.monotonic() - started, 1)
    meta["peak_ram_mb"], meta["peak_vram_mb"] = sampler.stop()
    meta["removed_tool_folders"] = hand_back(folder, container)
    if cap is not None:                                  # the answer graded is the one at the cap
        meta["writes_after_cap"], meta["cap_problem"] = cap.restore(), cap.problem or None
    write_meta(meta_dir, meta)
    return meta


def run_tasks(tasks: list[Task], *, api: Api, projects: Path, meta_dir: Path, model: str, llm_base: str,
              container: str, before_task=None, log=print, budget_s: float | None = None,
              grade_at_cap: bool = False, guard=None, reruns: int = 0) -> list[dict]:
    """The tasks in order, every attempt's meta (the module docstring: the guard, the reruns); before_task(task) runs
    first (the container still answers), then the guard's wait for quiet."""
    guard = guard or NoGuard()
    found: list[dict] = []
    for task in tasks:
        for _, rerun in rerun_yielded([task.key], found, most=reruns):
            if before_task is not None:
                before_task(task)
            pause = guard.task_started()
            log(f"--> openhands {task.key}{f' (run again after a disturbance: {rerun})' if rerun else ''} ...")
            meta = run_task(api, task, projects, meta_dir, model=model, llm_base=llm_base, container=container,
                            budget_s=budget_s, grade_at_cap=grade_at_cap, disturbed=lambda: guard.run_disturbed)
            meta.update(guard.row_fields(pause, last_try=rerun >= reruns), attempt=rerun + 1)
            write_meta(meta_dir, meta)
            with (meta_dir.parent / ATTEMPTS).open("a", encoding="utf-8") as out:
                out.write(json.dumps(meta, ensure_ascii=False) + "\n")
            log(f"    {meta.get('skipped') or meta.get('stop_reason')} in {meta.get('seconds')} s, "
                f"tokens {meta.get('tokens')}")
            found.append(meta)
    return found


def measured(metas: list[dict]) -> list[str]:
    """The task ids whose last attempt counts (not disturbed on every try), in order: the ones to grade."""
    last = {meta["id"]: meta for meta in metas}
    return [task for task, meta in last.items() if not meta.get("not_measured")]


def main(argv: list[str] | None = None) -> int:          # pragma: no cover - needs the container
    parser = argparse.ArgumentParser(description="OpenHands' answers to coding tasks")
    parser.add_argument("tasks", nargs="*", help="v2 task ids or prefixes (default: all)")
    parser.add_argument("--api", default="http://127.0.0.1:8799")
    parser.add_argument("--key-file", required=True, help="file holding the session API key")
    parser.add_argument("--projects", required=True, type=Path, help="host folder the container mounts as /projects")
    parser.add_argument("--llm-base", default="http://172.17.0.1:11435/v1")
    parser.add_argument("--model", default="qwen3.5:9b")
    parser.add_argument("--container", default="", help="the container's name (files fixed from inside it)")
    args = parser.parse_args(argv)
    key = Path(args.key_file).read_text(encoding="utf-8").strip()
    tasks = load_tasks("v2", args.tasks)
    with httpx.Client(timeout=httpx.Timeout(120, connect=10)) as client:
        run_tasks(tasks, api=Api(args.api, key, client), projects=args.projects.resolve(),
                  meta_dir=args.projects.resolve().parent / "openhands_meta", model=args.model,
                  llm_base=args.llm_base, container=args.container)
    return 0


if __name__ == "__main__":
    sys.exit(main())
