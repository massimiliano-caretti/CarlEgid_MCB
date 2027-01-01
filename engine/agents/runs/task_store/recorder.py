"""TaskRecorder: what a turn's run did, recorded as it happens."""

from __future__ import annotations

import hashlib
import time
from pathlib import Path
from typing import Any

from engine.core.ids import utc_now_iso

from engine.agents.runs.task_store.common import (
    EDITING_TOOLS,
    MAX_OUTPUT_HEAD,
    MAX_SIDE_EFFECTS,
    MAX_SUMMARY_CHARS,
    _dumps,
    _edit_texts,
    _read,
    _test_results,
    action_key,
    action_signature,
    count_changes,
    equivalent_actions,
    is_side_effect,
    logger,
    short_json,
    stack_summary,
    unified_diff,
)
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.agents.runs.task_store.store import TaskStore


# --------------------------------------------------------------------------- #
# Recorder: one per turn, attached to the main agent loop
# --------------------------------------------------------------------------- #

class TaskRecorder:
    """
    Collects the timeline of the turn and snapshots its state; checkpoint() writes what changed in one
    transaction. Every method is safe: a failure is logged and never breaks the turn.
    """

    def __init__(self, store: TaskStore, run_id: str, conversation_id: str, context=None, file_reads=None):
        self.store = store
        self.file_reads = file_reads          # the "read before you modify" registry: the files seen survive a crash
        self.run_id = run_id
        self.conversation_id = conversation_id
        self.context = context
        self._hashes: dict[str, str] = {}
        self._extra: dict[str, Any] = {}
        self._events: list[dict] = []
        self._seq = 0
        self._started: dict[str, tuple[float, dict]] = {}
        self._debug_stage: str | None = None
        self._evidence_records = 0
        self._meta: dict[str, Any] = {}
        self.step = 0
        self.side_effects: list[dict] = []
        self.compactions: list[str] = []
        self.finished = False
        self.completed_actions: dict[str, dict] = {}   # restored from an interrupted run: never repeated silently
        self.pending_side_effects: dict[str, dict] = {}  # call id -> side-effecting call running now (durable)

    # ------------------------------------------------------------------ events
    def _event(self, kind: str, **data: Any) -> None:
        self._events.append({"seq": self._seq, "kind": kind, "at": time.time(), "step": self.step,
                             "data": data})
        self._seq += 1

    def decision(self, kind: str, text: str = "", **data: Any) -> None:
        try:
            self._event("decision", type=kind, text=str(text)[:600], **data)
        except Exception as exc:
            logger.debug("Decision not recorded: %s", exc)

    def error(self, text: str, stack: str = "") -> None:
        self._event("error", text=str(text)[:1000], stack=stack[:3000])

    def set_part(self, part: str, value: Any) -> None:
        self._extra[part] = value

    def part(self, part: str) -> Any:
        """A part set with set_part in this turn (None when not set)."""
        return self._extra.get(part)

    def set_meta(self, **fields: Any) -> None:
        self._meta.update(fields)

    # ------------------------------------------------------------------ trace observer (turn_trace.py)
    def on_trace_call(self, summary: dict) -> None:
        try:
            if summary.get("kind", "step") == "step":
                self.step += 1
            durations = summary.get("durations_ns") or {}
            eval_s = (durations.get("eval_duration") or 0) / 1e9
            eval_count = summary.get("eval_count") or 0
            self._event("model_call", call_kind=summary.get("kind", "step"), model=summary.get("model"),
                        num_ctx=summary.get("num_ctx"), prompt_tokens=summary.get("prompt_eval_count"),
                        eval_tokens=eval_count, duration_s=summary.get("wall_s"),
                        first_token_s=summary.get("first_token_s"),
                        tokens_per_s=round(eval_count / eval_s, 1) if eval_s > 0 else None,
                        done_reason=summary.get("done_reason"), tool_calls=summary.get("tool_calls") or [],
                        content_chars=summary.get("content_chars"), error=summary.get("error") or "")
            self._meta["steps"] = self.step
        except Exception as exc:
            logger.debug("Model call not recorded: %s", exc)

    def on_trace_event(self, kind: str, text: str, problem: bool, data: dict) -> None:
        try:
            if kind == "error":
                self.error(text, data.get("stack", ""))
                return
            if kind == "compaction" and data.get("summary"):
                self.compactions = (self.compactions + [str(data["summary"])[:MAX_SUMMARY_CHARS]])[-3:]
                self._extra["compaction"] = {"summaries": list(self.compactions), "count": len(self.compactions)}
            extra = {k: v for k, v in data.items() if k != "summary" and isinstance(v, (str, int, float, bool, list))}
            self._event("decision", type=kind, text=str(text)[:600], problem=bool(problem), **extra)
        except Exception as exc:
            logger.debug("Trace event not recorded: %s", exc)

    # ------------------------------------------------------------------ tools
    def _path_of(self, call: dict) -> Path | None:
        raw = (call.get("arguments") or {}).get("path")
        if not raw or self.context is None:
            return None
        try:
            from engine.coding.workspace.paths import resolve_code_path
            return resolve_code_path(str(raw), self.context)
        except Exception:
            return None

    def _display(self, path: Path) -> str:
        for root in (getattr(self.context, "project_root", None), getattr(self.context, "code_root", None)):
            if root:
                try:
                    return Path(path).resolve().relative_to(Path(root).resolve()).as_posix()
                except (ValueError, OSError):
                    continue
        return str(path)

    def tool_started(self, call: dict) -> None:
        try:
            before = {}
            if call.get("name") in EDITING_TOOLS:
                path = self._path_of(call)
                if path is not None:
                    before = {"path": path, "content": _read(path)}
            self._started[call.get("id") or ""] = (time.monotonic(), before)
        except Exception as exc:
            logger.debug("Tool start not recorded: %s", exc)

    def _key(self, name: str, arguments: dict, tool) -> dict:
        """{"key": the call's idempotency key} with agent.resume_equivalent_actions on ({} off: entries as before)."""
        services = getattr(self.context, "services", None)
        if not equivalent_actions(getattr(services, "settings", None)):
            return {}
        return {"key": action_key(name, arguments, tool, self.context)}

    def side_effect_starting(self, call: dict, tool) -> None:
        """
        Written durably BEFORE a side-effecting call runs (tool, arguments hash, started_at): a crash while it runs
        leaves its trace, and the resume treats an identical call as "outcome unknown". Never raises.
        """
        name = call.get("name") or ""
        if self.finished or not is_side_effect(name, tool):
            return
        try:
            arguments = call.get("arguments") or {}
            self.pending_side_effects[call.get("id") or name] = {
                "tool": name, "arguments": short_json(arguments), "signature": action_signature(name, arguments),
                **self._key(name, arguments, tool), "started_at": utc_now_iso()}
            self._extra["pending_side_effects"] = list(self.pending_side_effects.values())
            self.checkpoint()
        except Exception as exc:
            logger.warning("Pending side effect not recorded: %s", exc)

    def tool_finished(self, call: dict, result, denied: bool = False, tool=None) -> None:
        try:
            if self.pending_side_effects.pop(call.get("id") or call.get("name") or "", None) is not None:
                self._extra["pending_side_effects"] = list(self.pending_side_effects.values())
            self._tool_finished(call, result, denied, tool)
        except Exception as exc:
            logger.debug("Tool result not recorded: %s", exc)

    def _tool_finished(self, call: dict, result, denied: bool, tool) -> None:
        name = call.get("name") or ""
        arguments = call.get("arguments") or {}
        started, before = self._started.pop(call.get("id") or "", (None, {}))
        duration = round(time.monotonic() - started, 3) if started is not None else None
        output = str(getattr(result, "output", "") or "")
        ok = bool(getattr(result, "ok", False))
        side_effect = is_side_effect(name, tool)
        self._event("tool", name=name, call_id=call.get("id"), arguments=short_json(arguments), duration_s=duration,
                    ok=ok, denied=denied, output_chars=len(output), output_head=output[:MAX_OUTPUT_HEAD],
                    side_effect=side_effect)
        self._extra["last_tool"] = {"name": name, "arguments": short_json(arguments), "ok": ok, "denied": denied,
                                    "output_head": output[:MAX_OUTPUT_HEAD], "done": True}
        if ok and before.get("path") is not None:
            after = _read(before["path"])
            if after != before.get("content"):
                display = self._display(before["path"])
                diff = unified_diff(display, before.get("content"), after)
                added, removed = count_changes(diff)
                self._event("patch", path=display, tool=name, diff=diff, added=added, removed=removed,
                            new_file=before.get("content") is None)
        elif ok and _edit_texts(result) is not None:              # an edit tool whose start was not seen
            path, original, content = _edit_texts(result)
            display = self._display(Path(path))
            diff = unified_diff(display, original, content)
            added, removed = count_changes(diff)
            self._event("patch", path=display, tool=name, diff=diff, added=added, removed=removed, new_file=original is None)
        elif ok and getattr(result, "changed_files", None):
            self._event("patch", tool=name, files=[self._display(Path(p)) for p in result.changed_files][:30], diff="")
        if name == "run_tests":
            from engine.agents.review.evidence_port import parse_test_output
            run = parse_test_output(output, "agent")
            self._event("test", source="run_tests", command=short_json(arguments, 200), ok=ok if run is None else run.ok,
                        passed=run.passed if run else None, failed=run.failures if run else None,
                        failing=list(run.failing[:8]) if run else [], summary=output.strip().splitlines()[0][:200] if output.strip() else "")
        if side_effect and not denied:
            entry = {"tool": name, "arguments": short_json(arguments), "signature": action_signature(name, arguments),
                     **self._key(name, arguments, tool), "ok": ok, "result": output[:MAX_OUTPUT_HEAD],
                     "at": utc_now_iso()}
            self.side_effects = (self.side_effects + [entry])[-MAX_SIDE_EFFECTS:]
            self._extra["side_effects"] = list(self.side_effects)
            self.checkpoint()                    # written at once: a crash must not forget an action already done

    # ------------------------------------------------------------------ snapshot and write
    def snapshot(self, loop) -> dict:
        """The parts of the state as they are now (computed from the loop; cheap)."""
        parts: dict[str, Any] = {}
        requirements = getattr(loop, "requirements", None)
        if requirements and hasattr(requirements, "to_state"):
            parts["requirements"] = requirements.to_state()
        intent = getattr(loop, "intent", None)
        if intent is not None and hasattr(intent, "to_state"):
            parts["intent"] = intent.to_state()           # Intent Contract (resume; continuity of a follow-up turn)
        attempts = getattr(loop, "attempts", None)
        if attempts is not None and (attempts.attempts or attempts.resets) and hasattr(attempts, "to_state"):
            parts["attempts"] = attempts.to_state()
        debug = getattr(loop, "debug", None)
        if debug is not None and getattr(debug, "active", False):
            state = debug.protocol.to_state()
            parts["debug"] = state
            if state["stage"] != self._debug_stage:
                if self._debug_stage is not None or state["stage"]:
                    self.decision("debug_stage", f"debugging stage: {state['stage']}", stage=state["stage"])
                self._debug_stage = state["stage"]
        ledger = getattr(loop, "task_ledger", None)
        if ledger is not None:                            # agent.task_ledger (engine/coding/turn/task_ledger.py)
            parts["ledger"] = ledger.to_state()
        board = getattr(loop, "debug_board", None)
        if board is not None:                             # agent.debug_experiment_gate (debug_experiments.py)
            parts["debug_board"] = board.to_state()
        files = [self._display(Path(p)) for p in getattr(loop, "modified_files", None) or []]
        if files:
            parts["files_changed"] = files
        analysis = getattr(loop, "_analysis", "")
        if analysis:
            parts["analysis"] = analysis
        try:
            from engine.agents.review.todos import TODO_STORE
            items = TODO_STORE.board(self.conversation_id).items
            if items:
                parts["todos"] = [item.to_dict() for item in items]
        except Exception as exc:
            logger.debug("Todo board not added to the task snapshot: %s", exc)
        verification = self._verification_part(loop)
        if verification:
            parts["verification"] = verification
        if getattr(getattr(loop, "_config", None), "coding", False):    # the next turn's "hai finito?" answers from it
            try:
                from engine.agents.loop.coding_close import facts
                lines = facts(loop)
                if lines:
                    parts["closing_facts"] = lines
            except Exception as exc:
                logger.debug("Closing facts not added to the task snapshot: %s", exc)
        return parts

    def _verification_part(self, loop) -> dict | None:
        session = getattr(loop, "verification", None)
        evidence = getattr(session, "evidence", None)
        if evidence is not None and hasattr(evidence, "summary"):
            records = list(getattr(evidence, "records", []) or [])
            for record in records[self._evidence_records:]:
                self._event("test", source=record.source, command=str(record.command)[:200], ok=record.ok,
                            passed=len(record.passed) or record.counts.get("passed"),
                            failed=len(record.failing()) or record.counts.get("failed"),
                            failing=record.failing()[:8], run_kind=record.kind, full_suite=record.full_suite,
                            in_copy=record.in_copy, duration_s=round(record.duration_s, 2),
                            framework=getattr(record, "framework", ""), results=_test_results(record))
            self._evidence_records = len(records)
            summary = evidence.summary()
            summary.pop("last_full_run", None)
            report = getattr(session, "last_report", None)
            findings = [f.to_dict() for f in getattr(report, "findings", [])][:12] if report is not None else []
            return {"summary": summary, "findings": findings, "fix_rounds": getattr(session, "fix_rounds", 0)}
        if getattr(loop, "last_test_ok", None) is not None:
            return {"summary": {"tests_status": "passed" if loop.last_test_ok else "failed",
                                "tests_ran_after_last_edit": bool(getattr(loop, "tests_after_last_edit", False))}}
        return None

    def _changed(self, parts: dict) -> tuple[dict, dict[str, str]]:
        """(parts that changed since the last successful write, their new digests)."""
        changed, digests = {}, {}
        for part, value in parts.items():
            digest = hashlib.sha1(_dumps(value).encode("utf-8")).hexdigest()
            if self._hashes.get(part) != digest:
                digests[part] = digest
                changed[part] = value
        return changed, digests

    def checkpoint(self, loop=None, **meta: Any) -> None:
        """
        Step boundary: what changed since the last write, in one transaction. A failed write (e.g. the database
        busy) loses nothing: its parts, events and run fields are written again by the next checkpoint.
        """
        if self.finished:
            return
        try:
            if self.file_reads is not None:
                self._extra["files_seen"] = self.file_reads.seen(self.conversation_id)
            parts = {**(self.snapshot(loop) if loop is not None else {}), **self._extra}
            changed, digests = self._changed(parts)
            self._meta.update(meta)
            events, self._events = self._events, []
            if not changed and not events and not self._meta:
                return
            fields, self._meta = self._meta, {}
            try:
                self.store.write(self.run_id, changed, events, fields)
            except Exception:
                self._events = events + self._events
                self._meta = {**fields, **self._meta}
                raise
            self._hashes.update(digests)
        except Exception as exc:
            logger.warning("Task state not saved: %s", exc)

    def finish(self, status: str, detail: str = "", loop=None, error: BaseException | None = None, **meta) -> None:
        if self.finished:
            return
        try:
            if error is not None:
                self.error(f"{type(error).__name__}: {error}", stack_summary(error))
            self._event("stop", status=status, detail=detail[:600])
            self.checkpoint(loop, **meta)
            self.finished = True
            self.store.mark(self.run_id, status, detail)
        except Exception as exc:
            logger.warning("End of the run not saved: %s", exc)
            self.finished = True
