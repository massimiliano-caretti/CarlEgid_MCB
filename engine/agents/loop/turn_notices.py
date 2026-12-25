"""
Step-boundary notices of the agentic loop (mixin of AgentLoop): short facts the model cannot see by itself, APPENDED as
step notes (AgentLoop.add_note) before the next model call, so the stable prompt and the turn note stay byte-identical
and no extra model call is made. Both are off by default; with them off nothing here adds anything.

  wrap-up note      (agent.wrap_up_note) the model never sees its step limit or the turn's time budget, and long coding
                    turns end by hitting them in the middle of the work. Once per run of the loop for each threshold:
                    when the steps left reach WRAP_UP_STEPS (limits of at least MIN_STEP_LIMIT steps) and when the time
                    left falls under WRAP_UP_TIME_SHARE of a time budget the caller gave (request.time_budget_s, e.g.
                    the benchmark's task timeout; engine/agents/strategy/strategy_budget/), one note says how much is
                    left and to wrap up (both facts in one note when they come due together):
                        [Turn budget] 3 steps left of 30. Wrap up now: finish the change in progress, run the tests and
                        report what is done and what is not.
                    agent.wrap_up_note_budgeted: a turn WITH a caller's time budget gets these notes even when the
                    global switch is off (a turn without one is unchanged). agent.delegation_wrap_up_note: a run
                    delegated from a chat turn gets them too, its time note from the turn's chat_turn_seconds.
                    Relative thresholds only: nothing depends on the machine.
  exit notices      (agent.background_exit_notes) a background process of the chat terminal (shell_session start) that
                    ended by itself is reported once, with its exit code and the last lines of its log:
                        [Background process] 'server' (npm run dev) exited with code 1 (started 12 s ago). Log tail:
                        Error: listen EADDRINUSE | ... Full log: <path> (shell_session action='logs', name='server').
                    A process whose end the model already saw (logs / list) or that CarlEgid started for its own checks
                    is not reported (engine/coding/workspace/shell_sessions.py take_exited). A background sub-agent
                    run (delegate_task background=true) that finished is reported the same way to the chat's main
                    run, once, with its report in one line (engine/agents/delegation/background.py agent_line).
  watch notes       (same switch) the lines a watch of the chat matched since the last note (shell_session
                    action='watch', engine/agents/runs/output_watch.py), all the watches in one note:
                        [Watch] 'watch:server' (until /ready/): 1 new matching line: ready on :8000. Watch ended: the
                        until pattern matched. Full output: <path>
                    Told once: what a step note took never wakes the chat (engine/agents/chat/background_wake.py).
  user commands     (always; nothing is added when the person typed nothing) a command the person ran in the shared
                    terminal panel (engine/agents/runs/user_terminal.py) is told once, at the next step:
                        [Terminal] the user ran: npm test in /project (exit 1, last lines: FAIL src/a.test.js | ...)
"""

from __future__ import annotations

import logging
import time

from engine.agents.loop import chat_budget, live_pages, search_guard

logger = logging.getLogger(__name__)

WRAP_UP_STEPS = 3                 # steps left (this one included) when the note is added
MIN_STEP_LIMIT = 10               # shorter step limits: no step-based note (it would come in the middle of the work)
WRAP_UP_TIME_SHARE = 0.2          # share of the caller's time budget left when the note is added
SEARCHES_BEFORE_NOTE = 4           # web searches of a chat turn before the model is told to stop and use what it has
SEARCH_NOTE = ("[Turn budget] {count} web searches in this turn and the results repeat. Stop searching: open the most "
               "relevant page once with fetch_webpage, or answer now with what you have and say what is missing.")
CLOSING_REQUEST = ("No more tools: the turn's steps are used up. Answer the user's request now, in their language, "
                   "with what the tool results above show, and say plainly what you could not find. Do not mention "
                   "steps or limits, and invent nothing. Nothing more is done in this turn: never announce a next step "
                   "as if you were doing it (\"correggo e riprovo\"); if one is left, ask whether to go on with it.")
CLOSING_HAVE = ("This is what the pages gave: keep the verified values with their source apart from the missing ones, "
                "and say so when a page is a general one and not today's live departures.")
CLOSING_FAILED = ("These tools failed, so what they should have made does not exist: {failed}. Say it plainly, and "
                  "never write that a file was created or is ready when its step failed.")
CLOSING_TOKENS = 800
TAIL_LINES = 3
TAIL_LINE_CHARS = 160


def wrap_up_note(steps_left: int, max_steps: int, seconds_left: float | None, coding: bool) -> str:
    """The note (steps_left counts the step about to run; seconds_left None = no time budget)."""
    parts = []
    if steps_left <= WRAP_UP_STEPS:
        parts.append(f"{steps_left} step{'s' if steps_left != 1 else ''} left of {max_steps}")
    if seconds_left is not None:
        parts.append(f"about {max(0, round(seconds_left))} s of the time budget left")
    advice = ("finish the change in progress, run the tests and report what is done and what is not"
              if coding else "give your answer with what you have, and say what is still missing")
    return f"[Turn budget] {'; '.join(parts)}. Wrap up now: {advice}."


def exit_note(name: str, command: str, code: int | None, seconds: float, log_path, tail: str) -> str:
    """One exit notice: name, command, exit code, time since the start, the last log lines on one line, the full log path."""
    short = " ".join(str(command or "").split())
    short = short if len(short) <= 80 else short[:77] + "..."
    lines = [line.strip()[:TAIL_LINE_CHARS] for line in (tail or "").splitlines() if line.strip()][-TAIL_LINES:]
    log = f" Log tail: {' | '.join(lines)}." if lines else " The log is empty."
    return (f"[Background process] '{name}' ({short}) exited with code {code} (started {max(0, round(seconds))} s ago).{log} "
            f"Full log: {log_path} (shell_session action='logs', name='{name}').")


class TurnNoticesMixin:
    """Wrap-up note and background exit notices at the step boundaries (state in AgentLoop.__init__)."""

    def _turn_notices(self, step: int) -> None:
        """Before the model call of step `step` (0-based): adds the notices that are due. Never raises."""
        watch = getattr(self, "investigation_watch", None)
        if watch is not None:                               # an open investigation: no new fact, the next source
            watch.on_step(self, step)
        agent = getattr(getattr(self._services, "settings", None), "agent", None)
        if agent is None:
            return
        if step == 0:
            from engine.agents.loop.offer_assent import open_turn
            open_turn(self)                              # "si" to an offer of the last answer
        if getattr(agent, "background_exit_notes", False) is True:
            self._note_exited_processes()
            self._note_watch_events()
            self._note_finished_agents()
        self._note_user_runs()
        wanted = getattr(agent, "wrap_up_note", False) is True or self._chat_turn() or self._delegated_wrap_up() or (
            getattr(agent, "wrap_up_note_budgeted", False) is True and self._request_budget() is not None)
        if wanted and not (self._wrap_up_noted and getattr(self, "_wrap_up_time_noted", False)):
            self._note_wrap_up(step)

    def _request_budget(self):
        """The caller's real time budget of the turn (TurnBudget with budget_source "request"); None = no deadline."""
        from engine.agents.strategy import turn_deadline
        budget = turn_deadline.budget_of(self)
        return budget if budget is getattr(self, "strategy_budget", None) else None      # its own, not a parent's

    def _delegated_wrap_up(self) -> bool:
        """agent.delegation_wrap_up_note: a run delegated from a chat turn is told its steps and the turn's time (live
        2026-11-14/16: three delegated runs closed by the 300 s of the chat turn at 5-9 of 16 steps, never told)."""
        agent = getattr(getattr(self._services, "settings", None), "agent", None)
        return (getattr(agent, "delegation_wrap_up_note", False) is True and not self._config.stream_to_user
                and not self._config.coding and chat_budget.turn_of(self) is not None)

    def _chat_turn(self) -> bool:
        """A conversation with the user, not coding (live 2026-10-31: asked for trains, 15 near-identical searches in
        11 minutes ended in the bare step-limit notice: the stuck checks are for coding, the limit was never shown)."""
        return bool(getattr(self._config, "stream_to_user", False) and not self._config.coding)

    def _note_repeated_searches(self, calls: list[dict]) -> None:
        """Once a turn: a chat turn that keeps searching is told to open a page or answer."""
        if not self._chat_turn():
            return
        self._web_searches = getattr(self, "_web_searches", 0) + sum(
            1 for call in calls or [] if (call.get("function") or call).get("name") == "web_search")
        threshold = search_guard.limit(self) or SEARCHES_BEFORE_NOTE
        if self._web_searches >= threshold and not getattr(self, "_search_noted", False):
            self._search_noted = True
            self.add_note(SEARCH_NOTE.format(count=self._web_searches))
            self._trace.event("search_note", f"{self._web_searches} web searches: told to stop", problem=False)

    async def _closing_answer(self) -> str:
        """At the step limit of a chat turn, or of a run delegated from one (its report: what it found, not the bare
        notice), or when the turn's time is over: written by the model ("" = the plain notice)."""
        if self._config.coding and self._config.stream_to_user:      # the user's own coding turn: the honest report
            try:
                from engine.agents.loop import coding_close
                return (await self.side_query(coding_close.report_request(self), CLOSING_TOKENS,
                                              with_tools=False)).strip()
            except Exception as exc:
                logger.warning("Coding report at the step limit failed: %s", exc)
                return ""
        if not chat_budget.chat_run(self):
            return ""
        from engine.agents.loop import claimed_files, failure_report
        failed = failure_report.open_failures(self)
        try:
            have = live_pages.have_list(self)            # what was read and what was not: honest even if the model errs
            request = f"{CLOSING_REQUEST} {CLOSING_HAVE}\n{have}" if have else CLOSING_REQUEST
            if failed:                                   # what failed is said, and nothing it should have made is
                request = f"{request} {CLOSING_FAILED.format(failed=failure_report.note_items(failed))}"
            text = (await self.side_query(request, CLOSING_TOKENS, with_tools=False)).strip()
        except Exception as exc:                      # the notice still closes the turn
            logger.warning("Closing answer at the step limit failed: %s", exc)
            return ""
        if text and (untold := failure_report.untold(self, text, failed)):     # a failed receipt told as done too
            text = failure_report.closing(self, text, untold)
        if text and (absent := claimed_files.missing(self, text)):    # live 2026-11-08: a PDF that never existed
            text = f"{text}\n\n{claimed_files.correction(self, absent)}"
        from engine.agents.loop.closing_promise import as_question   # 25 November: "correggo l'import e ricorro",
        return as_question(text, getattr(getattr(self, "_ctx", None), "language", "") or "") if text else text   # ended

    async def _close_at_limit(self) -> str:
        """The run left its step loop (steps, chat time, the caller's deadline): the closing text, saved and shown."""
        self.stop_reason = "step_limit"
        self._trace.event("step_limit", chat_budget.stop_text(self))  # the trace is written: steps, or the turn's time
        return await self._finish_with(await self._step_limit_text())   # notice, answer or report

    async def _step_limit_text(self) -> str:
        """
        The closing text at the step limit: a chat turn's own answer, else the notice in the person's language; the
        user's coding turn gets the notice (the run's status) and the honest report (coding_close.py), never the
        notice alone (live 2026-11-06).
        """
        from engine.agents.loop.common import STEP_LIMIT_NOTICE
        from engine.core.i18n import localized, msg
        if getattr(self, "_closed_by_deadline", False) is True:    # the caller's time budget: the state of the work
            from engine.agents.loop.deadline_close import closing_text
            return await closing_text(self)
        from engine.agents.loop.visual_claims import cleaned
        closing = cleaned(self, await self._closing_answer())      # what no look saw: not told (visual_claims.py)
        language = getattr(self._ctx, "language", "") or ""        # closed by its time: plain words, never "8 steps"
        notice = chat_budget.closing_notice(self, language) or msg(STEP_LIMIT_NOTICE, steps=self._config.max_steps)
        text = localized(notice, language) if self._config.stream_to_user else str(notice)
        coding_turn = bool(self._config.coding and self._config.stream_to_user)
        if closing and not coding_turn and getattr(self, "_closed_by_time", False):
            if not chat_budget.incomplete(closing):      # a complete answer that met the timer: no notice (2026-11-16)
                self._trace.event("chat_turn_closed", "closed by time, the answer complete: no notice", problem=False)
                return closing
            return f"{localized(msg(chat_budget.TIME_NOTICE), language)}\n\n{closing}"   # stopped: said, then what is
        if closing:
            return f"{text}\n\n{closing}" if coding_turn else closing
        if coding_turn:
            from engine.agents.loop.coding_close import fallback
            return fallback(text, self)
        return text

    def _note_delivered_messages(self) -> None:
        """Messages the person sent while the turn ran: confirmed in the next text; a rule they state is saved."""
        hook = getattr(self, "_on_safe_point", None)
        if not getattr(hook, "user_delivered", 0) or not self._config.stream_to_user:
            return
        from engine.agents.loop.common import INTERJECTION_NOTE
        self.add_note(INTERJECTION_NOTE)                 # never ignored in silence (live 2026-11-06)
        for note in getattr(hook, "rule_notes", None) or []:
            self.add_note(note)                          # a rule it stated: already saved, the text confirms it

    def _note_wrap_up(self, step: int) -> None:
        try:
            max_steps = int(self._config.max_steps or 0)
            steps_left = max_steps - step
            by_steps = not self._wrap_up_noted and max_steps >= MIN_STEP_LIMIT and steps_left <= WRAP_UP_STEPS
            seconds_left = None
            budget = self._request_budget()
            chat_time = chat_budget.time_left(self) if budget is None and self._delegated_wrap_up() else None
            if budget is not None and not getattr(self, "_wrap_up_time_noted", False):
                left = float(budget.remaining())
                if left <= WRAP_UP_TIME_SHARE * float(budget.budget_s):
                    seconds_left = left
            elif chat_time is not None and not getattr(self, "_wrap_up_time_noted", False):
                if chat_time[0] <= WRAP_UP_TIME_SHARE * chat_time[1]:      # the chat turn's time (delegated run)
                    seconds_left = chat_time[0]
            if not by_steps and seconds_left is None:
                return
            if by_steps:
                self._wrap_up_noted = True
            if seconds_left is not None:
                self._wrap_up_time_noted = True
            shown_steps = steps_left if max_steps >= MIN_STEP_LIMIT else max_steps   # short limits: no step count
            self.add_note(wrap_up_note(shown_steps, max_steps, seconds_left, bool(self._config.coding)))
            self._trace.event("wrap_up_note", f"wrap-up note at step {step + 1} of {max_steps}"
                              + (f", {round(seconds_left)} s left" if seconds_left is not None else ""), problem=False)
        except Exception as exc:                          # a help: never a reason to fail the turn
            logger.warning("Wrap-up note skipped: %s", exc)

    def _note_exited_processes(self) -> None:
        try:
            shells = getattr(self._services, "shells", None)
            if shells is None or not hasattr(shells, "take_exited"):
                return
            from engine.coding.analysis.output_digest import tail_view
            for process in shells.take_exited(self._ctx.conversation_id):
                try:
                    data = process.log_path.read_bytes()
                except OSError:
                    data = b""
                tail = tail_view(data, TAIL_LINES * 4) if data else ""
                self.add_note(exit_note(process.name, process.command, process.process.returncode,
                                        time.time() - process.started, process.log_path, tail))
                self._trace.event("background_exit", f"{process.name} exited with code {process.process.returncode}",
                                  problem=False)
        except Exception as exc:
            logger.warning("Background exit notices skipped: %s", exc)

    def _note_watch_events(self) -> None:
        try:
            registry = getattr(self._services, "background_tasks", None)
            if registry is None or not hasattr(registry, "with_events"):
                return
            watched = registry.with_events(self._ctx.conversation_id)
            notes = [note for note in (task.events.take_note() for task in watched) if note]
            if notes:
                self.add_note("\n".join(notes))
                self._trace.event("background_watch", f"{len(notes)} watch note(s)", problem=False)
        except Exception as exc:
            logger.warning("Watch notes skipped: %s", exc)

    def _note_finished_agents(self) -> None:
        """Background sub-agent runs of the chat that finished: one note each, to the chat's main run only."""
        if not self._config.stream_to_user:
            return
        try:
            registry = getattr(self._services, "background_tasks", None)
            if registry is None:
                return
            from engine.agents.delegation.background import agent_line
            from engine.agents.runs.background_registry import KIND_AGENT
            for task in registry.unnoticed(self._ctx.conversation_id):
                if task.kind == KIND_AGENT:
                    task.mark_noticed()
                    self.add_note(agent_line(task))
                    self._trace.event("background_agent", f"{task.command} finished", problem=False)
        except Exception as exc:
            logger.warning("Background agent notices skipped: %s", exc)

    def _note_user_runs(self) -> None:
        try:
            shells = getattr(self._services, "shells", None)
            if shells is None or not hasattr(shells, "take_user_runs"):
                return
            from engine.coding.workspace.terminal_feed import user_run_note
            for run in shells.take_user_runs(self._ctx.conversation_id):
                self.add_note(user_run_note(run))
                self._trace.event("user_terminal", f"the user ran {run.command[:80]}", problem=False)
        except Exception as exc:
            logger.warning("Terminal notes of the user skipped: %s", exc)
