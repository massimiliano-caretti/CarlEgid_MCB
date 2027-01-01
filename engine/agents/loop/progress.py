"""
Progress and outcome tracking of the agentic loop (mixin of AgentLoop): progress check and stuck stop, strategy
reset, errors -> lessons, modified files and tests, consecutive failures, project hooks and the final
verification gate.
"""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path

from engine.agents.modes.edits import changed_paths, is_file_change
from engine.agents.loop.common import (
    BEFORE_FINISH_FAILED_NOTE, BEFORE_FINISH_RETRIES, CHANGE_STRATEGY_HINT, COMMAND_SNAPSHOT_TOOLS, EDITING_TOOLS,
    LESSON_TOOLS,
    NO_PROGRESS_WARNING, REFLECTION_NOTE, REFLECTION_THRESHOLD, REPEATED_CALL_NOTE, REPEATED_FAILURE_THRESHOLD,
    STUCK_NOTICE,
)
from engine.agents.loop.turn_tools import THINK_TOOL
from engine.coding.turn.lessons import PendingError, error_signature, lessons_note
from engine.core.i18n import msg
from engine.core.service_views import SettingsView
from engine.tools.code.tests import RUN_TESTS_TOOL
from engine.tools.framework.base import ERROR_INVALID_INPUT, ERROR_PROTOCOL, ToolResult

logger = logging.getLogger(__name__)



def tests_ran(services: SettingsView, result: ToolResult, denied: bool) -> bool:
    """
    False for a run_tests call that never ran the tests: refused (by the user, a policy, plan mode: `denied`), or a
    protocol / invalid_input error (the call or its arguments never reached the tool), when
    agent.test_state_executed_runs_only is on (the default); always True with the setting off.
    """
    agent = getattr(getattr(services, "settings", None), "agent", None)
    if not getattr(agent, "test_state_executed_runs_only", True):
        return True
    return not denied and result.error_kind not in (ERROR_PROTOCOL, ERROR_INVALID_INPUT) and not getattr(
        result, "proves_nothing", False)                 # stopped by the turn's time budget (tools/code/tests.py)


# Bookkeeping: m03 made 6 update_todos and editor_context calls in 8 steps and never reached the stuck stop (G39)
NOT_PROGRESS_TOOLS = frozenset({THINK_TOOL, "update_todos", "update_working_memory", "editor_context", "git_status"})


class ProgressMixin:
    """Progress, failures, lessons, code changes and the turn-end gates (state in AgentLoop.__init__)."""

    def _record_progress(self, call: dict, result: ToolResult) -> None:
        """A step makes progress if it contains at least one new (not repeated) successful call."""
        signature = f"{call['name']}:{json.dumps(call.get('arguments'), sort_keys=True, ensure_ascii=False)[:2000]}"
        noted = signature == self._last_signature and call["name"] not in EDITING_TOOLS
        if noted:
            self.add_note(REPEATED_CALL_NOTE.format(name=call["name"]))      # immediate warning, without waiting for the limit
        narration = getattr(self, "narration", None)
        if narration is not None:                        # repetition guard: the same result again, nothing new
            if call["name"] == THINK_TOOL:               # a thought is narration (the think tool, loop/turn_tools.py)
                narration.observe_thought(str((call.get("arguments") or {}).get("thought") or ""))
            narration.observe_call(signature, result.output, result.ok, noted=noted,
                                   changes_state=call["name"] in EDITING_TOOLS or call["name"] in COMMAND_SNAPSHOT_TOOLS)
        self._last_signature = signature
        record = getattr(result, "test_record", None)
        if record is not None:
            self.last_test_command = record.command      # for the reviewer: the output no longer repeats it (G33)
        observe = getattr(self, "_observe_test_rerun", None)   # the same tests again, nothing changed: not progress
        rerun = observe(call, result, signature) if observe else False
        if narration is not None and getattr(getattr(self, "_config", None), "coding", False):
            from engine.agents.loop.finish_rules import is_test_command
            narration.observe_work(is_file_change(call["name"], result) and signature not in self._seen_calls,
                                   is_test_command(call["name"], call.get("arguments")))
        if result.ok and signature not in self._seen_calls and not rerun and call["name"] not in NOT_PROGRESS_TOOLS:
            self._step_progress = True                   # a thought or a to-do list is not progress: the stuck limit applies
        if is_file_change(call["name"], result) and signature not in self._seen_calls:
            # The same read or test run can now say something new: 21 of 41 recorded resets hit a read after an edit. Not
            # after an edit made before too: an edit done and undone in turn is no progress
            self._seen_calls = {seen for seen in self._seen_calls if seen.split(":", 1)[0] in EDITING_TOOLS}
        self._seen_calls.add(signature)
        if not result.ok:
            self.recent_errors = (self.recent_errors + [f"{call['name']}: {result.output[:200]}"])[-4:]

    def _observe_test_rerun(self, call: dict, result: ToolResult, signature: str) -> bool:
        """
        agent.test_rerun_no_progress (loop/finish_rules.py): a run_tests, or the same test shell command, with no file
        change and no other command since the previous test run is a re-run (True); the third one of the turn adds one
        note. Edits, scripts and other commands make the next run a real one again.
        """
        reruns = getattr(self, "test_reruns", None)
        if reruns is None:
            return False
        from engine.agents.loop.finish_rules import is_test_command
        name = call["name"]
        if is_test_command(name, call.get("arguments")):
            rerun = reruns.observe_test(signature, same_target_needed=name != "run_tests")
            note = reruns.note()
            if note:
                self.add_note(note)
                self._trace.event("test_rerun", f"{reruns.reruns} test re-runs with no change in between", problem=False)
            return rerun
        if name in EDITING_TOOLS or name in COMMAND_SNAPSHOT_TOOLS or is_file_change(name, result):
            reruns.changed()
        return False

    async def _check_repetition(self) -> bool:
        """
        Repetition guard at the end of a step (loop/narration_repeats.py): the first repetition adds a short step note;
        True when the model repeats itself again and the turn must end (the caller closes it with stop_text).
        """
        if getattr(self, "narration", None) is None:
            return False
        from engine.agents.loop.narration_repeats import CODING_NOTE, NOTE, REPETITION_NOTE, STOP
        action = self.narration.after_step()
        if action == NOTE:
            self.add_note(CODING_NOTE if getattr(self, "modified_files", None) else REPETITION_NOTE)
            self._trace.event("repetition", "the model repeats itself: note", problem=False)
        elif action == STOP:
            logger.info("Turn ended: the model keeps repeating itself (%s)", ", ".join(self.narration.events))
            self._trace.event("repetition", "the model kept repeating itself: turn ended")
            return True
        return False

    def _check_stuck(self) -> bool:
        """Warning at half the limit; True when the limit of steps without progress is reached."""
        from engine.agents.modes.debug_mode import stuck_handoff
        if stuck_handoff.neutral(self):                  # agent.debug_stuck_handoff (off: never): the probe counter decides
            return False
        self._steps_without_progress = 0 if self._step_progress else self._steps_without_progress + 1
        limit = self._services.settings.agent.no_progress_limit
        if self._steps_without_progress == max(2, limit // 2):
            from engine.agents.loop.finish_rules import GREEN_NOTE, done_when_green, green_note
            if done_when_green(self):
                if not getattr(self, "_green_noted", False):     # the fix works: finish (or the next todo), no reset
                    self._green_noted = True
                    note = green_note(self)
                    self.add_note(note)
                    self._trace.event("done_when_green", "tests pass after the change: finish" if note == GREEN_NOTE
                                      else "tests pass, todo items open: next item", problem=False)
            elif self.attempts is not None:
                self.attempts.flag_stuck()               # the strategy check injects the step-back note instead
            else:
                self.add_note(NO_PROGRESS_WARNING.format(count=self._steps_without_progress))
        return self._steps_without_progress >= limit

    async def _stop_stuck(self) -> str:
        notice = STUCK_NOTICE.format(errors="\n".join(f"- {e}" for e in self.recent_errors) or "- no error recorded")
        if self.attempts is not None and self.attempts.attempts:
            notice += f"\n\nWhat I tried:\n{self.attempts.attempts_text()}"
        logger.info("Agent stopped: no progress for %d steps", self._steps_without_progress)
        self._trace.event("stuck", f"no progress for {self._steps_without_progress} steps")   # the trace is written
        return await self._finish_with(notice)

    async def _strategy_check(self) -> bool:
        """
        Strategy reset (engine/agents/strategy/attempts.py): a persistent error, back-and-forth edits or the stuck detection
        inject a "step back" note; True when the resets did not help and the turn must stop with a report.
        """
        if self.attempts is None or not self.attempts.triggered:
            return False
        decision = self.attempts.decide()
        if decision == "stop":
            logger.info("Strategy resets without progress: stopping (%s)", self.attempts.last_reason)
            self._trace.event("strategy_stop", self.attempts.last_reason)
            return True
        if decision == "reset":
            logger.info("Strategy reset %d: %s", self.attempts.resets, self.attempts.last_reason)
            self._trace.event("strategy_reset", self.attempts.last_reason, problem=False)
            self._steps_without_progress = 0
            from engine.coding.assist import prompt_diet      # agent.prompt_diet (off): only the attempts not yet listed
            self.add_note(self.attempts.step_back_note(self.requirements.numbered() if self.requirements else "",
                                                       since_previous=prompt_diet.on(self)))
            await self._ctx.status(msg("Changing strategy: the same problem keeps coming back"))
            restored = self._restore_best_state()
            if restored:
                self.add_note(restored)                  # appended after the step-back note (prefix-cache safe)
                await self._ctx.status(msg("Changing strategy from the best state of this turn"))
        return False

    def _observe_state(self) -> None:
        """After a command: its outcome with the files the turn changed so far (engine/coding/workspace/checkpoints.py)."""
        measured = self.attempts.last_command if self.attempts is not None else None
        if self.best_states is None or not measured:
            return
        self.attempts.last_command = None
        key, failures, passed, label = measured
        try:
            self.best_states.record(key, failures, passed, list(self.modified_files), label)
        except Exception as exc:                         # a help: never a reason to fail the step
            logger.debug("Best state not recorded: %s", exc)

    def _restore_best_state(self) -> str:
        """
        Strategy reset: brings the files back to the best state observed for the command in focus (fewest failures)
        when the latest run is worse. Returns the note for the model ("" = nothing restored).
        """
        if self.best_states is None or self.attempts is None or not self.attempts.reset_key:
            return ""
        from engine.core.atomic_write import atomic_write
        from engine.coding.workspace.checkpoints import BEST_STATE_NOTE, record_before_change, restore_plan

        key = self.attempts.reset_key
        state = self.best_states.candidate(key)
        store = getattr(self._services, "checkpoints", None)
        if state is None or store is None:
            return ""
        latest = self.best_states.latest(key)
        conversation_id = self._ctx.conversation_id
        try:
            plan = restore_plan(state, list(self.modified_files), lambda path: store.turn_original(conversation_id, path))
            if not plan:
                return ""
            for path, data in plan:
                current = path.read_bytes() if path.is_file() else None
                record_before_change(self._ctx, path, current)
                if data is None:
                    path.unlink(missing_ok=True)
                else:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    atomic_write(path, data)
        except Exception as exc:
            logger.warning("Best state not restored: %s", exc)
            return ""
        self.best_states.restored(state)
        deleted = {str(path) for path, data in plan if data is None}
        self.modified_files = [p for p in self.modified_files if str(Path(p).resolve()) not in deleted]
        forget = getattr(getattr(self._services, "file_reads", None), "forget_conversation", None)
        if forget is not None:
            forget(conversation_id)                      # the restored files must be read again before editing
        self.tests_after_last_edit = False
        verification = getattr(self, "verification", None)
        if verification is not None:
            for path, _ in plan:                         # the test results so far belong to the discarded files
                verification.note_edit(path)
        root = self._ctx.project_root
        names = []
        for path, _ in plan:
            try:
                names.append(path.relative_to(root.resolve()).as_posix() if root else path.name)
            except ValueError:
                names.append(str(path))
        self._trace.event("best_state_restored", f"{state.label}: {state.failures} failing (latest {latest.failures if latest else '?'})",
                          problem=False)
        logger.info("Strategy reset: restored the best state of '%s' (%d files)", state.label, len(plan))
        return BEST_STATE_NOTE.format(command=state.label, failures=state.failures,
                                      latest=latest.failures if latest else "?", files=", ".join(names[:12]))

    def _track_lessons(self, call: dict, result: ToolResult) -> None:
        """
        Errors -> lessons: a test/script/command error is remembered until the same tool succeeds;
        the edits made in the meantime are the fix. If the error is already known the lesson is added.
        """
        name = call["name"]
        if is_file_change(name, result):
            change = f"{call['arguments'].get('path')}: {str(call['arguments'].get('new_text') or call['arguments'].get('edits') or '')[:400]}"
            for pending in self._pending_errors.values():
                pending.fixes.append(change)
            return
        if name not in LESSON_TOOLS:
            return
        if not result.ok:
            signature = error_signature(result.output)
            if signature and name not in self._pending_errors:
                self._pending_errors[name] = PendingError(name, signature, result.output[-2000:])
                frozen = getattr(self._ctx, "freeze_memory", False)       # evaluation turn: past lessons not used
                lessons = self._services.lessons.find(signature, self._ctx.user_id) \
                    if self._services.lessons and not frozen else []
                if lessons:
                    result.output += lessons_note(lessons)
        elif name in self._pending_errors:
            solved = self._pending_errors.pop(name)
            if solved.fixes:
                self.solved_errors.append(solved)

    def _track_code_changes(self, call: dict, result: ToolResult, denied: bool = False) -> None:
        """Modified files and test state: needed by the final code verification (`denied`: the call was refused)."""
        if is_file_change(call["name"], result):           # edit tools, replace_symbol, refactor (several files)
            from engine.coding.workspace.paths import resolve_code_path
            from engine.coding.workspace.scratch import is_scratch_path
            multi = bool(getattr(result, "changed_files", None))
            real = []
            for raw in changed_paths(call["name"], call["arguments"], result):
                path = resolve_code_path(str(raw), self._ctx)
                if is_scratch_path(path, self._ctx) or (multi and not path.exists()):
                    continue                                 # throwaway experiments: never verified or reviewed
                real.append(path)
            if not real:
                return
            for path in real:
                if path not in self.modified_files:
                    self.modified_files.append(path)
            self.tests_after_last_edit = False
        elif call["name"] == RUN_TESTS_TOOL:
            # The turn-end verification reads these two fields: only a call that RAN counts
            # (agent.test_state_executed_runs_only); off = every failed call, whatever its ToolResult.error_kind, counts
            # as a failed run (as before the kinds existed)
            if not tests_ran(getattr(self, "_services", None), result, denied):
                return
            self.last_test_ok = result.ok
            self.tests_after_last_edit = True

    # ------------------------------------------------------------------ #
    # Project hooks (engine/coding/workspace/project_hooks.py)
    # ------------------------------------------------------------------ #

    def _project_hooks(self):
        """Hooks of the open code folder + global ones, read again every time (CarlEgid.md may change during the turn)."""
        from engine.coding.workspace.project_hooks import global_hooks_allowed, load_hooks

        if not global_hooks_allowed(self._ctx):
            return None
        try:
            return load_hooks(self._services, self._ctx)
        except Exception as exc:
            logger.warning("Project hooks not loaded: %s", exc)
            return None

    async def _after_edit_hooks(self, call: dict, result: ToolResult) -> None:
        """after_edit hooks on the edited file: their report is appended to the result the model sees."""
        self._edits_done += 1
        hook_set = self._project_hooks()
        if hook_set is None:
            return
        from engine.coding.workspace.paths import resolve_code_path
        from engine.coding.workspace.project_hooks import run_after_edit

        # Multi-file tools (refactor) list every file they changed; the classic edit tools change their "path"
        paths = [resolve_code_path(str(p), self._ctx) for p in changed_paths(call["name"], call["arguments"], result)]
        reports = []
        for path in paths:
            try:
                report = await run_after_edit(self._services, self._ctx, hook_set, path)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("after_edit hooks failed: %s", exc)
                report = f"[project hooks not run: {type(exc).__name__}: {exc}]"
            if report:
                reports.append(report)
        if reports:
            result.output = f"{result.output}\n\n" + "\n".join(reports)

    async def _before_finish_hooks(self) -> bool:
        """
        before_finish hooks when the turn changed files (once per batch of edits): True when one failed
        and the model must go on (the report is in a note), at most BEFORE_FINISH_RETRIES times per turn.
        """
        if "_desk_plan" in self.__dict__:               # DESK-11: a desktop plan's checked result, then the model goes on
            from engine.tools.desktop import plan_turn
            if await plan_turn.turn_end(self):
                return True
        from engine.agents.loop import finish_notes
        if await finish_notes.turn_end(self):            # one note before the end: the model goes on once
            return True
        if not self._edits_done or self._edits_checked == self._edits_done:
            return False
        self._edits_checked = self._edits_done
        hook_set = self._project_hooks()
        if hook_set is None:
            return False
        from engine.coding.workspace.project_hooks import run_before_finish

        try:
            passed, report = await run_before_finish(self._services, self._ctx, hook_set)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("before_finish hooks failed: %s", exc, exc_info=True)
            from engine.agents.review.evidence_port import record_check_crash
            record_check_crash(self, "before_finish hooks", exc)      # "not verified", never a silent clean finish
            return False
        if report:
            self.hook_reports.append(report)
        if passed or self._before_finish_retries >= BEFORE_FINISH_RETRIES:
            return False
        self._before_finish_retries += 1
        self.add_note(BEFORE_FINISH_FAILED_NOTE.format(report=report))
        return True

    async def _verification_gate(self) -> bool:
        """
        Final test verification of the turn (engine/coding/verification): True = blocking findings sent back. Then,
        as the last gate, the Stop / SubagentStop hooks (tool_hooks.py): True = a hook blocked the end.
        """
        if self.verification is not None:
            from engine.coding.verification.loop_hooks import turn_end_gate
            if await turn_end_gate(self):
                return True
        from engine.coding.verification import final_gate
        if await final_gate.end_gate(self):            # small models: deterministic final checks (G1.5)
            return True
        return await self._stop_hooks()

    def _failing_tests_moved(self, result: ToolResult) -> bool:
        """A red run whose failing set differs from the last one: red-to-less-red is progress, not a repeated failure."""
        record = getattr(result, "test_record", None)
        if record is None:
            return False
        failing, previous = set(record.failing()), getattr(self, "_last_failing_tests", None)
        self._last_failing_tests = failing
        return previous is not None and failing != previous

    def _red_after_edit(self, tool_name: str, result: ToolResult) -> bool:
        """
        run_tests ran and found red tests after an edit: it measured the edit, it did not fail. "This tool failed 3
        times, use another tool or library" hid that (30 recorded runs); the attempts tracker still watches the error.
        """
        return (tool_name == RUN_TESTS_TOOL and getattr(result, "test_record", None) is not None
                and bool(self.modified_files) and not self.tests_after_last_edit)

    def _track_failures(self, tool_name: str, result: ToolResult) -> None:
        """Counts the consecutive failures and, beyond the threshold, adds the invitation to change strategy."""
        if result.ok or self._failing_tests_moved(result):
            self._consecutive_failures[tool_name] = 0
            return
        count = self._consecutive_failures.get(tool_name, 0) + 1
        self._consecutive_failures[tool_name] = count
        if self._config.coding and count == REFLECTION_THRESHOLD:
            self.add_note(REFLECTION_NOTE.format(name=tool_name, count=count))
        if count >= REPEATED_FAILURE_THRESHOLD and not self._red_after_edit(tool_name, result):
            result.output += CHANGE_STRATEGY_HINT.format(count=count)
