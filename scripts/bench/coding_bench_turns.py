"""
Talking to the engine during the coding benchmark (scripts/bench/run_coding_bench.py): the streamed turn with its time
budget, the Run page data and traces, the raw-model baseline, rollback and the v1 task run.

Two transports (--transport, RunOptions.transport): "httpx" (the default, the reference path below) and "sdk"
(scripts/bench/coding_bench_sdk.py: the same requests through carlegid_sdk, the turn's TurnResult kept in its
artifacts). Both count the stream and read the Run page with the same functions (count_event, log_event,
numbers_from_view), so a row does not depend on the transport (tests/tooling/test_bench_transports.py).
"""

from __future__ import annotations

import json
import re
import shutil
import threading
import time
from pathlib import Path

import httpx
import yaml

import bench_external as ext
import bench_hygiene as hygiene
import coding_bench_scenarios as scenarios
from bench_run_record import call_timing
from cap_snapshot import CapSnapshot
from coding_bench_env import ResourceSampler
from coding_bench_grading import HIDDEN_TIMED_OUT, RunOptions, run_hidden_checks
from coding_bench_tasks import Task, _git, _is_doc_path, snapshot_files

STOP_GRACE_S = 120             # after a stop request, how long the stream may still take to end


def _compact_event(event: dict) -> dict | None:
    """What the events log keeps of a stream event (text fragments are only counted)."""
    kind = event.get("type")
    if kind in ("token", "thinking", "history", "conversation", "title"):
        return None
    if kind == "tool_call":
        return {"type": kind, "name": event.get("name"), "id": event.get("call_id") or event.get("id")}
    if kind == "tool_result":
        return {"type": kind, "name": event.get("name"), "ok": event.get("ok", True),
                "id": event.get("call_id") or event.get("id"), "chars": len(str(event.get("output") or ""))}
    if kind == "status":
        return {"type": kind, "text": str(event.get("text") or "")[:300], "key": event.get("key")}
    if kind == "activity":
        keep = {k: event.get(k) for k in ("phase", "label", "detail", "agent", "prompt_tokens", "output_tokens",
                                          "num_ctx", "tokens_per_s", "elapsed_s") if event.get(k) is not None}
        if event.get("turn"):
            keep["turn"] = event["turn"]
        return {"type": kind, **keep}
    if kind == "message_end":
        message = event.get("message") or {}
        return {"type": kind, "id": message.get("id"), "stats": message.get("stats"),
                "attachments": [a.get("kind") for a in message.get("attachments") or [] if isinstance(a, dict)]}
    if kind in ("permission_request", "permission_resolved"):
        return {"type": kind, "request_id": event.get("request_id"), "tool": event.get("tool") or event.get("tool_name"),
                "decision": event.get("decision")}
    if kind == "error":
        return {"type": kind, "text": str(event.get("message") or event.get("text") or "")[:500]}
    return {"type": kind}


def new_turn_stats() -> dict:
    return {"steps": 0, "tool_calls": 0, "tool_errors": 0, "tools": {}, "errors": [], "timed_out": False,
            "permissions": 0, "turn_stats": None}


def count_event(stats: dict, event: dict) -> bool:
    """Adds one stream event to the turn's stats; True for a permission request the caller must approve (once)."""
    kind = event.get("type")
    if kind == "message_start":
        stats["steps"] += 1
    elif kind == "tool_call":
        stats["tool_calls"] += 1
        stats["tools"][event.get("name")] = stats["tools"].get(event.get("name"), 0) + 1
    elif kind == "tool_result" and not event.get("ok", True):
        stats["tool_errors"] += 1
    elif kind == "permission_request":
        stats["permissions"] += 1
        return True
    elif kind == "error":
        stats["errors"].append(event.get("message") or event.get("text") or str(event))
    elif kind == "activity" and event.get("turn"):
        stats["turn_stats"] = event["turn"]
    return False


def log_event(events_log: list[dict] | None, event: dict, last_phase: tuple | None) -> tuple | None:
    """The compact event with its time into events_log (activity only when its phase changes); the new last phase."""
    if events_log is None:
        return last_phase
    compact = _compact_event(event)
    if compact is None:
        return last_phase
    if event.get("type") == "activity":
        phase = (compact.get("phase"), compact.get("detail"), compact.get("label"))
        if phase == last_phase and "turn" not in compact:
            return last_phase
        last_phase = phase
    events_log.append({"t": round(time.time(), 3), **compact})
    return last_phase


def stream_turn(client: httpx.Client, base: str, body: dict, *, budget_s: float | None = None,
                events_log: list[dict] | None = None, on_cap=None) -> dict:
    """
    Sends one chat turn and follows its stream: steps, tool calls/errors, permission requests (approved once),
    errors. With budget_s the turn is stopped (POST /api/chat/<id>/stop) when it runs longer; on_cap() runs first
    (cap_snapshot.py: the working copy as it is at the cap).
    events_log receives compact events with their time (activity events only when the phase changes).
    """
    stats = new_turn_stats()
    conversation_id = body.get("conversation_id")
    timers: list[threading.Timer] = []
    open_response: list[httpx.Response] = []

    def start_timer(delay: float, action) -> None:
        timer = threading.Timer(delay, action)
        timer.daemon = True
        timer.start()
        timers.append(timer)

    def close_stream() -> None:                       # the engine did not end the turn after the stop request
        for response in open_response:
            try:
                response.close()
            except Exception:
                pass

    def stop() -> None:
        stats["timed_out"] = True
        if on_cap is not None:
            on_cap()
        try:
            client.post(f"{base}/api/chat/{conversation_id}/stop", timeout=30)
        except httpx.HTTPError:
            pass
        start_timer(STOP_GRACE_S, close_stream)

    if budget_s and conversation_id:
        start_timer(budget_s, stop)
    last_phase = None
    try:
        with client.stream("POST", f"{base}/api/chat", json=body) as response:
            open_response.append(response)
            for line in _lines_until_closed(response, stats):
                if not line.startswith("data:"):
                    continue
                try:
                    event = json.loads(line[5:])
                except ValueError:
                    continue
                if count_event(stats, event):
                    client.post(f"{base}/api/permissions/{event['request_id']}", json={"decision": "allow_once"})
                last_phase = log_event(events_log, event, last_phase)
    except httpx.TimeoutException as exc:             # the engine never answered: the row is check_not_run, not a failure
        stats["errors"].append(f"{type(exc).__name__}: {exc}")
        stats["read_timeout"] = True
    finally:
        for timer in timers:
            timer.cancel()
    return stats


def _lines_until_closed(response: httpx.Response, stats: dict):
    """Lines of the stream; a stream closed by the harness after a timeout simply ends."""
    try:
        yield from response.iter_lines()
    except (httpx.HTTPError, httpx.StreamError, RuntimeError):
        if not stats.get("timed_out"):
            raise
        stats["errors"].append("stream closed by the benchmark: the turn did not end after the stop request")


def _get_json(client: httpx.Client, url: str) -> dict | list | None:
    try:
        response = client.get(url, timeout=60)
        return response.json() if response.status_code == 200 else None
    except (httpx.HTTPError, ValueError):
        return None


def collect_run_data(client: httpx.Client, base: str, conversation_id: str, artifacts: Path | None) -> dict:
    """
    The Run page data of the turn (task store) and its trace files, saved in `artifacts`; returns the numbers of
    the result row: tokens, model time, fix rounds, verification findings, stop status.
    """
    runs = _get_json(client, f"{base}/api/runs/{conversation_id}") or {}
    stored = [r for r in (runs.get("runs") or []) if r.get("source") == "store"] if isinstance(runs, dict) else []
    view = _get_json(client, f"{base}/api/runs/{conversation_id}/run/{stored[-1]['id']}") if stored else None
    numbers = numbers_from_view(view, artifacts)
    traces = _get_json(client, f"{base}/api/traces/{conversation_id}")
    keep_context(numbers, artifacts, _get_json(client, f"{base}/api/conversations/{conversation_id}/context"))
    if isinstance(traces, list) and artifacts is not None:
        for item in traces:
            name = str(item.get("name") or "")
            if not TRACE_NAME.match(name):
                continue
            try:
                response = client.get(f"{base}/api/traces/{conversation_id}/{name}", timeout=60)
            except httpx.HTTPError:
                continue
            if response.status_code == 200:
                save_trace(artifacts, name, response.content)
                numbers["trace_files"] += 1
    return numbers


def keep_context(numbers: dict, artifacts: Path | None, breakdown) -> None:
    """The turn's context breakdown (GET /api/conversations/<id>/context): its sums in the row, the whole of it saved
    as context.json in `artifacts`; nothing when the engine gave none."""
    if not isinstance(breakdown, dict):
        return
    numbers["context_parts"] = context_parts(breakdown)
    if artifacts is not None:
        artifacts.mkdir(parents=True, exist_ok=True)
        (artifacts / "context.json").write_text(json.dumps(breakdown, ensure_ascii=False, indent=1), encoding="utf-8")


def context_parts(breakdown: dict) -> dict[str, int]:
    """Tokens per part of the turn's last request (GET /api/conversations/<id>/context: system prompt, tools,
    memories, documents, turn context, conversation), {} when the engine gives none: where a turn's prompt goes."""
    parts = breakdown.get("parts") if isinstance(breakdown.get("parts"), list) else []
    out: dict[str, int] = {}
    for part in parts:
        if isinstance(part, dict) and part.get("id") is not None:
            try:
                out[str(part["id"])] = int(part.get("tokens") or 0)
            except (TypeError, ValueError):
                continue
    return out


TRACE_NAME = re.compile(r"^[A-Za-z0-9_.-]+\.jsonl$")


def save_trace(artifacts: Path, name: str, content: bytes) -> None:
    folder = artifacts / "traces"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(content)


def switch_activity(state: dict, decisions: list[dict]) -> dict:
    """What the I220 switches did in the turn, from the Run page: task-ledger entries (agent.task_ledger), debugging
    experiments and gate notes (agent.debug_experiment_gate), evidence claims (agent.evidence_ledger: at most 10, the
    Run page's decision keeps the first ten); {} = nothing."""
    activity: dict = {}
    ledger = state.get("ledger") if isinstance(state.get("ledger"), dict) else {}
    if ledger.get("entries"):
        activity["task_ledger_entries"] = len(ledger["entries"])
    board = state.get("debug_board") if isinstance(state.get("debug_board"), dict) else {}
    if board.get("experiments") or board.get("notes_given"):
        activity["debug_experiments"] = len(board.get("experiments") or [])
        activity["debug_gate_notes"] = len(board.get("notes_given") or [])
    evidence = [d for d in decisions if d.get("type") == "evidence"]
    if evidence:
        activity["evidence_claims"] = len(evidence[-1].get("entries") or [])
    return activity


def numbers_from_view(view: dict | None, artifacts: Path | None) -> dict:
    """The numbers of the result row from the Run page (EMPTY_NUMBERS without one); the page saved as run.json."""
    numbers = dict(hygiene.EMPTY_NUMBERS)
    if isinstance(view, dict):
        summary = view.get("summary") or {}
        state = view.get("state") or {}
        verification = state.get("verification") or {}
        findings = verification.get("findings") or []
        decisions = [e for e in view.get("timeline") or [] if e.get("kind") == "decision"]
        numbers.update(
            prompt_tokens=summary.get("prompt_tokens"), eval_tokens=summary.get("eval_tokens"),
            model_seconds=summary.get("model_seconds"), stop_status=(view.get("run") or {}).get("status"),
            run_id=(view.get("run") or {}).get("id"),
            fix_rounds=verification.get("fix_rounds", sum(1 for d in decisions if d.get("type") == "fix_round")),
            findings={"total": len(findings), "by_severity": _count_by(findings, "severity"),
                      "blocking": sum(1 for f in findings if f.get("blocking"))},
            resolved_model=(view.get("run") or {}).get("model"))
        # Tool calls the model wrote unusable (telemetry, M2) and the constrained recoveries of the X1 experiment
        numbers["invalid_calls"] = sum(int(d.get("invalid") or 0) for d in decisions if d.get("type") == "tool_call_telemetry")
        recoveries = [d for d in decisions if d.get("type") == "constrained_recovery"]
        numbers["recovery_attempts"] = len(recoveries)
        numbers["recovered_calls"] = sum(1 for d in recoveries if d.get("recovered"))
        numbers["new_warnings_on_changed_lines"] = (verification.get("summary") or {}).get("new_warnings_on_changed_lines")
        drafted = [d for d in decisions if d.get("type") == "blueprint"]      # blueprint_turn.py: size and side calls
        if drafted:
            numbers["blueprint"] = {key: drafted[-1].get(key) for key in ("size", "calls", "prompt_tokens",
                                                                            "eval_tokens")}
        activity = switch_activity(state, decisions)     # I220 A/B: whether the arm's switch acted at all
        if activity:
            numbers["switch_activity"] = activity
        claims = state.get("claims") if isinstance(state.get("claims"), dict) else None
        if claims is not None:                            # claim check of the final report (review/coordinator.py)
            numbers["claimed_done"] = bool(claims.get("claimed_done"))
            numbers["claims"] = {key: claims.get(key) for key in ("verified", "supported", "unsupported",
                                                                  "contradicted")}
        if artifacts is not None:
            (artifacts / "run.json").write_text(json.dumps(view, ensure_ascii=False, default=str), encoding="utf-8")
    return numbers


def _count_by(items: list[dict], key: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in items:
        value = str(item.get(key) or "unknown")
        counts[value] = counts.get(value, 0) + 1
    return counts


def save_changes_diff(work_dir: Path, target: Path) -> None:
    """The agent's changes as a git diff (untracked files included), for the record."""
    if not (work_dir / ".git").is_dir():
        return
    _git(work_dir, "add", "-N", ".")
    diff = _git(work_dir, "-c", "core.quotepath=off", "diff", "HEAD", "--stat", "--patch")
    if diff.returncode == 0:
        target.write_text(diff.stdout[:2_000_000], encoding="utf-8")


def false_done(claimed_done: bool | None, passed: bool) -> bool | None:
    """The report claimed the task done but the hidden tests failed (None when the claim check did not run)."""
    return None if claimed_done is None else bool(claimed_done) and not passed


class HttpxEngine:
    """The reference transport (--transport httpx): the bench's own httpx calls, unchanged."""

    def __init__(self, client: httpx.Client, base: str):
        self.client, self.base = client, base

    def create_chat(self, temporary: bool = True) -> str:
        return self.client.post(f"{self.base}/api/conversations", json={"temporary": temporary}).json()["id"]

    def set_code_folder(self, conversation_id: str, folder: Path) -> None:
        self.client.patch(f"{self.base}/api/conversations/{conversation_id}",
                          json={"code_folder": str(folder)}).raise_for_status()

    def enable_trace(self, conversation_id: str) -> None:
        hygiene.enable_trace(self.client, self.base, conversation_id)

    def stream_turn(self, body: dict, **options) -> dict:
        return stream_turn(self.client, self.base, body, **options)

    def collect_run_data(self, conversation_id: str, artifacts: Path | None, **_measured) -> dict:
        return collect_run_data(self.client, self.base, conversation_id, artifacts)

    def answers(self, conversation_id: str) -> list[dict]:
        return scenarios.answers(self.client, self.base, conversation_id)

    def final_text(self, conversation_id: str) -> str | None:
        chat = _get_json(self.client, f"{self.base}/api/conversations/{conversation_id}")
        return scenarios.final_text_of(chat.get("messages") or []) if isinstance(chat, dict) else None

    def rollback_check(self, conversation_id: str, work_dir: Path, before: dict[str, str]) -> bool | None:
        return rollback_check(self.client, self.base, conversation_id, work_dir, before)

    def delete(self, conversation_id: str) -> None:
        hygiene.delete_conversation(self.client, self.base, conversation_id)

    def delete_v1(self, conversation_id: str) -> None:
        self.client.delete(f"{self.base}/api/conversations/{conversation_id}")


def engine_for(client: httpx.Client, base: str, transport: str = "httpx"):
    """The engine calls of a task: HttpxEngine, or the SDK's (coding_bench_sdk.SdkEngine) with transport "sdk"."""
    if transport == "sdk":
        import coding_bench_sdk
        return coding_bench_sdk.engine(base)
    return HttpxEngine(client, base)


# RunOptions fields sent as they are in the turn body when set (None = the engine's setting)
AB_TURN_FIELDS = ("tool_extras", "best_of_n", "best_of_n_budget", "coding_lean_mode")


def _engine_turn(client: httpx.Client, base: str, task: Task, work_dir: Path, artifacts: Path,
                 options: RunOptions, keep_conversation: bool = False) -> tuple[dict, dict, float, float]:
    """
    The task as one CarlEgid chat turn: (stream stats, run numbers, seconds, budget). The chat is deleted after,
    unless keep_conversation (the caller grades first, checks the rollback and deletes it: stats["conversation_id"]).
    The peak RAM / VRAM of the machine during the turn go to stats["peak_ram_mb"] / ["peak_vram_mb"].
    """
    spec, engine = task.spec, engine_for(client, base, options.transport)
    # a temporary chat writes no measure (engine/core/temporary_scope.keeps_nothing): --keep-measures opens an ordinary
    # one, deleted after all the same, so a staging engine's tool_call_stats.json and speeds grow (T13)
    conversation_id = engine.create_chat(temporary=not options.keep_measures)
    engine.set_code_folder(conversation_id, work_dir)
    engine.enable_trace(conversation_id)                         # every bench turn is traced (Ollama durations too)
    body = {"conversation_id": conversation_id, "message": scenarios.prompt_for(options.scenario, spec["prompt"].strip()),
            "model": options.model,
            "full_access": True, "computer_access": True, "effort": options.effort, "freeze_memory": options.freeze_memory,
            "autonomous": True}                       # nobody answers questions during a benchmark
    if options.verification:
        body["verification"] = options.verification
    if options.constrained_recovery is not None:
        body["constrained_recovery"] = options.constrained_recovery
    if options.harness_profile:
        body["harness"] = options.harness_profile
    if options.blueprints is not None:
        body["blueprints"] = options.blueprints          # blueprints A/B (scripts/bench/blueprints_ab.py)
    body.update(options.switches)                        # I220 A/B: the agent switches of the arm (harness_compare.py)
    for name in AB_TURN_FIELDS:                       # tool-count (I217 M0 e) and best-of-N budget (F113b) A/B arms
        if getattr(options, name, None) is not None:
            body[name] = getattr(options, name)
    if options.language:
        body["language"] = options.language
    budget = options.timeout_s or task.time_budget_s * options.timeout_scale
    body["time_budget_s"] = budget                    # extra coding strategies must fit it (engine/agents/strategy/strategy_budget/)
    stop_after = budget + max(0.0, float(getattr(options, "stop_margin_s", 0) or 0))    # the client's stop
    # --grade-at-cap: what the turn writes after the client's stop is put back before grading (cap_snapshot.py)
    cap = CapSnapshot(work_dir, work_dir.parent / f".cap-{work_dir.name}") if options.grade_at_cap else None
    turn_options = {"on_cap": cap.take} if cap else {}
    events: list[dict] = [{"t": round(time.time(), 3), "type": "bench_start", "task": task.key, "budget_s": budget}]
    started = time.monotonic()
    sampler = ResourceSampler().start()
    # the second client of the concurrent scenario is another person's: it stays a plain httpx client on any transport
    second = scenarios.ConcurrentClient(base, stream_turn).start() if options.scenario == "concurrent" else None
    try:
        stats = engine.stream_turn(body, budget_s=stop_after, events_log=events, **turn_options)
        if second:
            stats["concurrent"] = second.finish()
        walls = [round(time.monotonic() - started, 1)]
        for text in scenarios.follow_ups(options.scenario):    # turns30: the same chat goes on
            if stats.get("read_timeout"):
                break
            begun = time.monotonic()
            turn = engine.stream_turn({**body, "message": text}, budget_s=stop_after, events_log=events,
                                      **turn_options)
            walls.append(round(time.monotonic() - begun, 1))
            scenarios.merge_turn(stats, turn)
            stats.setdefault("turn_prompt_tokens", []).append((turn.get("turn_stats") or {}).get("prompt_tokens"))
        if len(walls) > 1:
            stats["turn_walls_s"] = walls
            stats["follow_up_answers"] = engine.answers(conversation_id)
        if options.scenario in ("delegation", "team"):
            stats["delegations"] = scenarios.delegations(stats.get("tools"))
    finally:
        elapsed = time.monotonic() - started
        stats_peaks = sampler.stop()
        events.append({"t": round(time.time(), 3), "type": "bench_end"})
        (artifacts / "events.jsonl").write_text("".join(json.dumps(e, ensure_ascii=False, default=str) + "\n"
                                                        for e in events), encoding="utf-8")
    stats["peak_ram_mb"], stats["peak_vram_mb"] = stats_peaks
    if cap is not None:
        stats["writes_after_cap"], stats["cap_problem"] = cap.restore(), cap.problem or None
    run_numbers = engine.collect_run_data(conversation_id, artifacts, wall_s=round(elapsed, 1),
                                          peak_vram_mb=stats["peak_vram_mb"])
    if keep_conversation:
        stats["conversation_id"] = conversation_id
        return stats, run_numbers, elapsed, budget
    engine.delete(conversation_id)
    return stats, run_numbers, elapsed, budget


def _raw_turn(client: httpx.Client, task: Task, work_dir: Path, options: RunOptions) -> tuple[dict, dict, float, float]:
    """--raw: the bare model through Ollama (scripts/bench/bench_external.py raw_solve), no CarlEgid harness."""
    budget = options.timeout_s or task.time_budget_s * options.timeout_scale
    started = time.monotonic()
    numbers = {**hygiene.EMPTY_NUMBERS, "resolved_model": options.model}
    try:
        solved = ext.raw_solve(client, options.ollama_url or "", options.model, task.spec["prompt"], work_dir,
                               max_chars=options.raw_max_chars, timeout_s=budget)
    except (httpx.HTTPError, ValueError) as exc:
        solved = {"steps": 1, "tool_calls": 0, "tool_errors": 0, "tools": {}, "errors": [f"{type(exc).__name__}: {exc}"]}
    elapsed = time.monotonic() - started
    stats = {key: solved.get(key) for key in ("steps", "tool_calls", "tool_errors", "tools", "errors")}
    stats.update(timed_out=False, permissions=0, turn_stats=None)
    numbers.update({key: solved[key] for key in ("prompt_tokens", "eval_tokens", "model_seconds") if key in solved})
    numbers["raw_written"] = solved.get("raw_written", [])
    return stats, numbers, elapsed, budget


def _minimal_turn(client: httpx.Client, task: Task, work_dir: Path, options: RunOptions) -> tuple[dict, dict, float, float]:
    """--minimal: the same model through the minimal agent loop (scripts/bench/minimal_loop.py, L3.2 (b))."""
    from scripts.bench.minimal_loop import minimal_solve

    budget = options.timeout_s or task.time_budget_s * options.timeout_scale
    started = time.monotonic()
    numbers = {**hygiene.EMPTY_NUMBERS, "resolved_model": options.model}
    command = str(((task.spec.get("visible") or {}).get("command")) or "pytest")
    try:
        solved = minimal_solve(client, options.ollama_url or "", options.model, task.spec["prompt"], work_dir,
                               test_command=command, timeout_s=budget)
    except (httpx.HTTPError, ValueError) as exc:
        solved = {"steps": 1, "tool_calls": 0, "tool_errors": 0, "tools": {}, "errors": [f"{type(exc).__name__}: {exc}"]}
    elapsed = time.monotonic() - started
    stats = {key: solved.get(key) for key in ("steps", "tool_calls", "tool_errors", "tools", "errors")}
    stats.update(timed_out=elapsed >= budget, permissions=0, turn_stats=None)
    numbers.update({key: solved[key] for key in ("prompt_tokens", "eval_tokens", "model_seconds", "per_call",
                                                 "final_text") if key in solved})
    numbers["raw_written"] = solved.get("raw_written", [])
    return stats, numbers, elapsed, budget


def shell_command_count(tools: dict | None) -> int:
    """Shell commands the agent ran (run_shell and the persistent terminal), from the stream statistics."""
    return sum(int(count or 0) for name, count in (tools or {}).items() if name in ("run_shell", "shell_session"))


def rollback_check(client: httpx.Client, base: str, conversation_id: str, work_dir: Path, before: dict[str, str]) -> bool | None:
    """Undo of the whole turn through the engine's restore points: the working copy must be back as it was."""
    try:
        points = _get_json(client, f"{base}/api/conversations/{conversation_id}/checkpoints") or []
    except Exception:
        return None
    if not isinstance(points, list) or not points:
        return None
    first = min(points, key=lambda point: int(point.get("id") or 0))
    try:
        client.post(f"{base}/api/conversations/{conversation_id}/checkpoints/{first['id']}/restore").raise_for_status()
    except httpx.HTTPError:
        return False
    after = snapshot_files(work_dir)
    return {k: v for k, v in after.items() if not _is_doc_path(k)} == {k: v for k, v in before.items() if not _is_doc_path(k)}


def run_task(client: httpx.Client, base: str, task_dir: Path, run_dir: Path, model: str,
             freeze_memory: bool = True, constrained_recovery: bool | None = None,
             harness_profile: str | None = None, transport: str = "httpx") -> dict:
    """One v1 task (unchanged behaviour: copy in data/bench/runs/<run>/<name>, no git history)."""
    spec = yaml.safe_load((task_dir / "task.yaml").read_text())
    work_dir = run_dir / task_dir.name
    shutil.copytree(task_dir / "repo", work_dir)
    engine = engine_for(client, base, transport)
    conversation = {"id": engine.create_chat()}
    engine.set_code_folder(conversation["id"], work_dir)
    engine.enable_trace(conversation["id"])                           # every bench turn is traced, v1 included
    body = {"conversation_id": conversation["id"], "message": spec["prompt"], "model": model, "full_access": True,
            "computer_access": True, "freeze_memory": freeze_memory, "autonomous": True}
    if constrained_recovery is not None:
        body["constrained_recovery"] = constrained_recovery
    if harness_profile:
        body["harness"] = harness_profile
    started = time.monotonic()
    stats = engine.stream_turn(body)
    elapsed = time.monotonic() - started
    numbers = engine.collect_run_data(conversation["id"], None)
    reason, unanswered = hygiene.stop_reason(stats, numbers), bool(stats.get("read_timeout"))
    for key in ("timed_out", "permissions", "turn_stats"):
        stats.pop(key, None)
    stray = hygiene.remove_stray_files(work_dir, owned=True)          # the bench's own copy: listed, then removed
    passed, output = (False, hygiene.UNANSWERED_OUTPUT) if unanswered else run_hidden_checks(task_dir, work_dir)
    engine.delete_v1(conversation["id"])
    not_run = unanswered or output == HIDDEN_TIMED_OUT
    return {"task": task_dir.name, "title": spec["title"], "passed": passed, "seconds": round(elapsed), "model": model,
            **stats, "check_output": output, "freeze_memory": freeze_memory, "stop_reason": reason, "stray_files": stray,
            "resolved_model": numbers["resolved_model"], "claimed_done": numbers["claimed_done"],
            "timing": call_timing([], elapsed),         # v1 keeps no traces: the turn seconds only (AR-33 b)
            "check_not_run": not_run, "false_done": None if not_run else false_done(numbers["claimed_done"], passed),
            **{key: numbers[key] for key in ("invalid_calls", "recovery_attempts", "recovered_calls")}}
