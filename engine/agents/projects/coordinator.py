"""
The coordinator of a project run by several agents (PC-7.1): it runs the ready tasks, as many at once as the
hardware allows, and keeps the project's state in the database after every change.

  ready        a task whose dependencies are all done (plan.refresh); a blocked or failed task holds back only its
               own branch (the tasks that wait for it): the other branches go on
  one task     a one-step workflow on the resumable workflow engine (workflows/runner.py: the step's retries are the
               task's attempts, its cost and its failure handling), whose agent is the injected Executor (roles.py;
               workers.py runs the real sub-agents). Its brief (briefs.py) is the role's first message, its answer is
               read as a RoleResult (handoff.py): done only with evidence; blocked waits for a decision; failed is
               tried again while the attempts of its share last; no result block = blocked, never done
  budget       each task runs within its share (budget.py): spent, it stops cleanly ("budget: ..."); the project's
               budget spent, no further task starts and the project says so. Seconds are working seconds: the time a
               task waits for the model is kept apart (usage.Clock); tokens are what the attempt's agents registry
               counted for every model call of its sub-agents (usage.attempt), or the role's own figure if higher;
               a stopped or timed-out attempt is charged what it used
  order        two writing tasks that may change the same files and do not wait for each other: the later in plan
               order waits for the earlier (ordering.py), so their changes never conflict; logged with the files
  replan       a task that says it is blocked gets its branch replanned once by the planner role (or the user's
               plan, POST .../replan): only the blocked task and the ones waiting for it are replaced
  resume       run() again after a stop or a crash: done tasks are never run again; a task the user or a restart
               stopped starts again, unless it has side effects outside its worktree (then it waits for a reopen)
  log          every change of the plan goes to the decisions log with who and why
  checks       at the end, a ready integrated patch gets its integration checks (verify, checks.py: the project's
               tests on exactly the combined change, in a scratch worktree); stopped or broken = unverified, logged
  long run     with a LongRun (long_run.py, A63-01, off by default): a checkpoint at every safe point, the deadline
               (the running tasks stop and are saved), no new task while yield_to() says a chat turn runs, and a task
               with side effects cut in the middle blocked as "needs reconciliation". Without one: as before

Nothing here applies a change to the user's project: the done tasks' changes wait in the integrated patch
(integration.py) for the user's decision.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import replace
from typing import TYPE_CHECKING, Awaitable, Callable

from engine.agents.projects import base, budget, ordering, perimeter, plan, usage
from engine.agents.projects.briefs import brief_of, safe
from engine.agents.projects.concurrency import Gate
from engine.agents.projects.handoff import NOT_MET, RoleResult, TaskBrief
from engine.agents.projects.integration import CLASH
from engine.agents.projects.model import (BLOCKED, BUDGET_NOTE, DEADLINE_NOTE, DONE, FAILED, P_BLOCKED, P_DONE,
                                          P_FAILED, P_RUNNING, P_STOPPED, READY, RECONCILE_NOTE, RUNNING, STOPPED,
                                          USER_NOTE, WAITING, Project, Task)
from engine.agents.projects.roles import (EMPTY_DIFF_NOTE, PLANNER, Assignment, Execution, Executor, TaskRun, assign,
                                          empty_done)
from engine.agents.projects.store import ProjectStore
from engine.agents.workflows import definition
from engine.agents.workflows.runner import AgentResult, WorkflowRunner
from engine.agents.workflows.state import DONE as STEP_DONE, RunState
from engine.core.ids import utc_now_iso

if TYPE_CHECKING:
    from engine.agents.projects.long_run import LongRun

logger = logging.getLogger(__name__)

MARKER = "project-task"                 # the step's own text: the brief is the executor's, never a template
MAX_REPLANS = 1                         # a branch is replanned by the planner at most once (then the user decides)
NOTE_CHARS = 600
LEFT_OUT_SHOWN = 40
TRIED_SHOWN = 3
NOT_REPLANNED = (perimeter.BLOCKER, CLASH)     # what no other plan fixes: a rule's refusal, two tasks' conflict
YIELD_POLL_S = 2.0                      # a long run yielding to a chat turn looks again this often
Room = Callable[[], Awaitable[int]]


def _one_line(text: str, limit: int = NOTE_CHARS) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _kept(result: RoleResult, execution: Execution) -> dict:
    """The result as the task keeps it, with the version of the earlier work a reviewer read (outcome.py)."""
    return {**result.to_dict(), **({"reviewed": execution.given} if execution.given else {})}


def _honour_criteria(task: Task, result: RoleResult) -> None:
    """A "done" that says itself one of the task's criteria is not met is a failed attempt (tried again while the
    attempts last); one it did not answer stays open and the outcome names it (outcome.py)."""
    unmet = [f"{number}. {text} ({said})" for number, text, state, said in result.criteria_of(task.success)
             if state == NOT_MET]
    if result.status == "done" and unmet:
        result.status = "failed"
        result.summary = f"said done, but not met: {'; '.join(unmet)}. {result.summary}"


def _tried(store: ProjectStore, project_id: str, task_id: str) -> str:
    """What the earlier attempts of the task ended with (the decisions log), for its next one."""
    ended = [item.why for item in store.decisions(project_id)
             if item.task_id == task_id and item.kind in ("failed", "blocked") and item.why
             and not item.why.startswith(NOT_REPLANNED)]
    lines = "\n".join(f"- {why}" for why in list(dict.fromkeys(ended))[-TRIED_SHOWN:])
    return f"\nAlready tried on this task, and how it ended (do not repeat it as it was):\n{lines}" if lines else ""


def requeue(store: ProjectStore, project: Project, tasks: list[Task]) -> list[Task]:
    """Before a run: the tasks the user or a restart stopped start again, unless they act outside their worktree
    (side effects: they wait for the user's reopen) or their budget share was spent."""
    again = [task for task in tasks if task.status == STOPPED and not task.side_effects
             and not task.note.startswith(BUDGET_NOTE)]
    for task in again:
        task.status, task.note = WAITING, ""
        store.save_task(task)
    return again


class Coordinator:
    def __init__(self, store: ProjectStore, project_id: str, executor: Executor, *, gate: Gate | None = None,
                 room: Room | None = None, known: Callable[[str], bool] | None = None,
                 changes: Callable[[Project, Task, list], list[str]] | None = None,
                 integrate: Callable[[Project, list[Task]], None] | None = None, auto_replan: bool = True,
                 verify: Callable[[Project, list[Task]], Awaitable[dict]] | None = None,
                 long_run: LongRun | None = None, yield_to: Callable[[], bool] | None = None):
        self.store, self.project_id, self.executor = store, project_id, executor
        self.gate = gate or Gate()
        self._room = room
        self.known = known or (lambda name: False)
        self._changes = changes
        self._integrate = integrate
        self._verify = verify
        self.auto_replan = auto_replan
        self.flights: dict[str, asyncio.Task] = {}
        self.user_stops: set[str] = set()
        self.wake = asyncio.Event()
        self.project: Project | None = None
        self.long_run = long_run
        self._yield_to = yield_to
        self.stop_note = USER_NOTE              # why the running tasks stop when the run is cancelled (pause...)

    # ------------------------------------------------------------------ control from the routes
    def stop_task(self, task_id: str) -> bool:
        """Stops one worker (its task ends "stopped by the user"); False when that task is not running here."""
        flight = self.flights.get(task_id)
        if flight is None or flight.done():
            return False
        self.user_stops.add(task_id)
        flight.cancel()
        return True

    def poke(self) -> None:
        """A task was reopened or replanned while the project runs: look at the ready tasks again."""
        self.wake.set()

    # ------------------------------------------------------------------ the run
    async def run(self) -> Project:
        project = self.store.load(self.project_id)
        if project is None:
            raise LookupError(self.project_id)
        self.project = project
        if self.long_run is not None:
            self.long_run.begin(project)
        requeue(self.store, project, self.store.tasks(project.id))
        project.status, project.note = P_RUNNING, ""
        self.store.save_project(project)
        self._safe_point()
        try:
            await self._loop()
        except asyncio.CancelledError:
            await self._land()
            project.status, project.note = P_STOPPED, self.stop_note
            self.store.save_project(project)
            self._safe_point()
            raise
        return await self._finish()

    def _safe_point(self) -> None:
        """A long run's checkpoint (long_run.py); a write that fails is logged, the run goes on."""
        if self.long_run is None:
            return
        try:
            self.long_run.safe_point(self.project, self.store.tasks(self.project.id))
        except Exception as exc:
            logger.warning("Project %s: long-run checkpoint not written: %s", self.project_id, exc)

    def _yielding(self) -> bool:
        """A long run gives way to interactive work: no new task while a chat turn runs."""
        if self.long_run is None or self._yield_to is None:
            return False
        try:
            return bool(self._yield_to())
        except Exception:
            return False

    async def _deadline(self) -> None:
        """The long run's deadline passed: its running tasks stop and are saved, nothing new starts."""
        hours = self.long_run.state.hours
        self.stop_note = DEADLINE_NOTE + f"the long run's {hours:g} h are over"
        await self._land()
        self.project.note = self.stop_note
        self.store.log(self.project.id, "coordinator", "deadline", "the long run reached its deadline",
                       why=f"{hours:g} h after its window opened")

    async def _room_now(self) -> int:
        """How many tasks may work at once now: the first always starts; the others as the hardware allows."""
        if self._room is None or not self.flights:
            return 1
        try:
            return max(1, int(await self._room()))
        except Exception:
            return 1

    async def _loop(self) -> None:
        project = self.project
        while True:
            tasks = self.store.tasks(project.id)
            for task in plan.refresh(tasks):
                self.store.save_task(task)
            spent = budget.spent_kinds(project)
            ready = [task for task in tasks if task.status == READY and task.id not in self.flights]
            if spent and ready and not self.flights:
                project.note = BUDGET_NOTE + "the project's " + " and ".join(spent) + " are spent"
                self.store.log(project.id, "coordinator", "budget", "no further task starts: the project's budget "
                               "is spent", why=", ".join(spent))
                break
            if self.long_run is not None and self.long_run.expired():
                await self._deadline()
                break
            holding = bool(ready) and not spent and self._yielding()
            while ready and not spent and not holding and len(self.flights) < await self._room_now():
                task = ready.pop(0)
                self.flights[task.id] = asyncio.create_task(self._flight(task), name=f"project-{task.id}")
            if not self.flights and not holding:
                break
            self.wake.clear()
            waker = asyncio.create_task(self.wake.wait())
            look = None if self.long_run is None else max(0.05, self.long_run.seconds_left())
            if holding:
                look = min(look or YIELD_POLL_S, YIELD_POLL_S)
            try:
                await asyncio.wait({*self.flights.values(), waker}, timeout=look,
                                   return_when=asyncio.FIRST_COMPLETED)
            finally:
                waker.cancel()
            for task_id, flight in list(self.flights.items()):
                if flight.done():
                    del self.flights[task_id]
                    if not flight.cancelled() and flight.exception() is not None:
                        logger.warning("Project %s task %s: %s", project.id, task_id, flight.exception())

    async def _land(self) -> None:
        """The project is stopped: its running tasks are stopped and saved before it ends."""
        for task_id, flight in self.flights.items():
            self.user_stops.add(task_id)
            flight.cancel()
        if self.flights:
            await asyncio.gather(*self.flights.values(), return_exceptions=True)
        self.flights.clear()

    async def _finish(self) -> Project:
        project = self.project
        tasks = self.store.tasks(project.id)
        statuses = {task.status for task in tasks}
        if tasks and statuses == {DONE}:
            project.status, project.note = P_DONE, ""
        elif project.note.startswith((BUDGET_NOTE, DEADLINE_NOTE)):
            project.status = P_STOPPED
        elif statuses & {BLOCKED, STOPPED}:
            project.status = P_BLOCKED
            project.note = project.note or "waiting for your decision on a blocked or stopped task"
        elif FAILED in statuses:
            project.status, project.note = P_FAILED, project.note or "a task failed and nothing else can run"
        else:
            project.status = P_BLOCKED
        if self._integrate is not None:
            try:
                self._integrate(project, tasks)
            except Exception as exc:            # the tasks' results stay: the patch can be prepared again
                logger.warning("Project %s: integrated patch not prepared: %s", project.id, exc)
                project.integration = {**project.integration, "status": "error", "error": _one_line(str(exc))}
        self.store.save_project(project)
        if self.long_run is not None:
            self.long_run.finish(project, tasks)
        if self._verify is not None and project.integration.get("status") == "ready":
            from engine.agents.projects import checks

            await checks.run_and_log(self.store, project, tasks, self._verify)
        elif project.integration.get("status") in ("ready", "conflict"):
            from engine.agents.projects import outcome

            outcome.log(self.store, project, tasks)
        return project

    # ------------------------------------------------------------------ one task
    def _end(self, task: Task, status: str, note: str = "") -> None:
        task.status, task.note, task.ended_at = status, _one_line(note), utc_now_iso()
        self.store.save_task(task)
        self.store.save_project(self.project)
        self._safe_point()

    async def _flight(self, task: Task) -> None:
        project = self.project
        if project.folder:                      # the fixed base still there; a change pinned again and logged
            await base.ensure_async(self.store, project, task.id)
        tasks = self.store.tasks(project.id)
        earlier = plan.ancestors(tasks, task.id)
        share = budget.share(project, task)
        assignment = assign(task.role, self.known)
        run_id = f"{task.id}-{task.spent.attempts + 1}"
        brief = brief_of(project, task, tasks, earlier, share)
        brief.context += safe(_tried(self.store, project.id, task.id))
        task.status, task.started_at, task.ended_at, task.note = RUNNING, utc_now_iso(), None, ""
        task.assignee, task.brief, task.result = f"{assignment.agent} · {run_id}", brief.to_dict(), {}
        self.store.save_task(task)
        self._safe_point()                      # a long run: the earlier attempt's evidence is already in its ledger
        workflow = definition.build({"name": "project-task", "steps": [
            {"id": task.id, "agent": "worker", "task": MARKER,
             "retries": min(definition.MAX_RETRIES, max(0, share.attempts - 1))}]}, "project-task")
        state = RunState(run_id=f"{project.id}-{task.id}", workflow="project-task",
                         conversation_id=project.conversation_id)
        outcomes: list[tuple[RoleResult, Execution]] = []
        clock = usage.Clock()

        async def agent(_name: str, text: str) -> AgentResult:
            budget.check(task, share, len(outcomes))
            extra = text[len(MARKER):].strip() if text.startswith(MARKER) else ""
            given = replace(brief, context=(brief.context + "\n" + extra).strip()) if extra else brief
            run = TaskRun(project, task, assignment, self.gate, share, len(outcomes) + 1,
                          [item for item in tasks if item.id in earlier], run_id)
            execution = await self._metered(project, task, clock, given, run)
            result = (RoleResult.from_text(execution.text, evidence=execution.evidence) if execution.ok
                      else RoleResult("failed", summary=execution.error or "the run did not complete"))
            _honour_criteria(task, result)
            outcomes.append((result, execution))
            task.result = _kept(result, execution)
            self.store.save_task(task)
            self.store.save_project(project)
            self._safe_point()
            return AgentResult(text=result.summary, ok=result.status != "failed", run_id=execution.run_id,
                               error=_one_line(result.summary or execution.error, 300) or "failed",
                               seconds=execution.seconds, steps=execution.steps, tool_calls=execution.tool_calls)

        runner = WorkflowRunner(workflow, state, agent=agent)
        try:
            await _within(runner.run(), share.seconds, clock)
        except asyncio.TimeoutError:
            return self._stopped_by_budget(task, f"{share.seconds} s share spent")
        except budget.BudgetSpent as exc:
            return self._stopped_by_budget(task, str(exc))
        except asyncio.CancelledError:
            if task.side_effects and self.long_run is not None:     # its outside effect is unknown: never again
                self._end(task, BLOCKED, RECONCILE_NOTE)            # by itself
                self.store.log(project.id, "coordinator", "reconcile", f"{task.id} needs reconciliation",
                               why=self.stop_note, task_id=task.id)
            else:
                self._end(task, STOPPED, self.stop_note)
                self.store.log(project.id, "you" if self.stop_note == USER_NOTE else "coordinator", "stop",
                               f"{task.id} stopped", why="" if self.stop_note == USER_NOTE else self.stop_note,
                               task_id=task.id)
            if task.id in self.user_stops:
                self.user_stops.discard(task.id)
                return None
            raise
        except Exception as exc:                 # the executor broke: this task failed, the others go on
            logger.warning("Project %s task %s failed: %s", project.id, task.id, exc)
            return self._end(task, FAILED, f"{type(exc).__name__}: {exc}")
        await self._settle(task, state, outcomes, assignment, tasks)
        return None

    async def _metered(self, project: Project, task: Task, clock: usage.Clock, brief: TaskBrief,
                       run: TaskRun) -> Execution:
        """One attempt of the executor, charged with its working seconds, the time it waited for the model and the
        tokens its sub-agents' model calls used (usage.attempt), also when it is stopped or fails."""
        work, waited = clock.working(), clock.waited()
        meter = usage.TokenMeter()

        def charge(tokens: int) -> None:
            budget.charge(project, task, clock.working() - work, tokens, 1, waiting=clock.waited() - waited)

        try:
            with usage.attempt(project, clock) as meter:
                execution = await self.executor(brief, run)
        except BaseException:
            charge(meter.tokens)
            raise
        charge(max(meter.tokens, int(execution.tokens or 0)))
        return execution

    def _stopped_by_budget(self, task: Task, why: str) -> None:
        self._end(task, STOPPED, BUDGET_NOTE + why)
        self.store.log(self.project.id, "coordinator", "budget", f"{task.id} stopped: its budget share is spent",
                       why=why, task_id=task.id)

    async def _settle(self, task: Task, state: RunState, outcomes: list[tuple[RoleResult, Execution]],
                      assignment: Assignment, tasks: list[Task]) -> None:
        project = self.project
        if state.status != STEP_DONE or not outcomes:
            last = outcomes[-1][0] if outcomes else None
            self._end(task, FAILED, (last.summary if last else "") or state.error or "failed")
            self.store.log(project.id, assignment.role, "failed", f"{task.id} failed", why=task.note, task_id=task.id)
            return
        result, execution = outcomes[-1]
        if result.status == "done" and empty_done(task.role, execution):
            self._end(task, BLOCKED, EMPTY_DIFF_NOTE)
            self.store.log(project.id, "coordinator", "blocked", f"{task.id} said done with an empty diff",
                           why=_one_line(result.summary, 300), task_id=task.id)
            return
        if result.status == "done":
            if execution.changes and self._changes is not None:
                paths = self._changes(project, task, execution.changes)
                result.artifacts = list(dict.fromkeys([*result.artifacts, *paths]))
                task.result = _kept(result, execution)
            self._left_out(task, execution)
            self._end(task, DONE, "")
            if task.role == PLANNER and not plan.dependents(tasks, task.id):
                self._expand(task, execution.text, assignment)
            return
        blockers = "; ".join(result.blockers) or result.summary
        if result.status == "blocked":
            self._end(task, BLOCKED, blockers or "blocked")
            self.store.log(project.id, assignment.role, "blocked", f"{task.id} is blocked", why=blockers,
                           task_id=task.id)
            if self.auto_replan and task.replans < MAX_REPLANS and not blockers.startswith(NOT_REPLANNED):
                await self._replan(task, result)                # a rule's refusal or a conflict of the earlier
                                                                # tasks' changes is not fixed by another plan
            return
        self._end(task, BLOCKED, "no hand-off result with evidence: read its answer, then reopen or replan it")
        self.store.log(project.id, "coordinator", "blocked", f"{task.id} gave no result with evidence",
                       why=_one_line(result.summary, 300), task_id=task.id)

    def _left_out(self, task: Task, execution: Execution) -> None:
        """The files the task changed that its patch cannot hold (binary, too large), kept with the integrated patch
        (integration["left_out"], per task) so that the outcome names them."""
        kept = {key: names for key, names in (self.project.integration.get("left_out") or {}).items()
                if key != task.id}
        if execution.skipped:
            kept[task.id] = execution.skipped[:LEFT_OUT_SHOWN]
        if kept or "left_out" in self.project.integration:
            self.project.integration = {**self.project.integration, "left_out": kept}

    def _expand(self, task: Task, text: str, assignment: Assignment) -> None:
        """A planner task nobody waits for: the plan it wrote joins the project, its tasks waiting for it."""
        project = self.project
        raw = plan.plan_from_text(text)
        if raw is None:
            return
        tasks = self.store.tasks(project.id)
        try:
            added = plan.parse_plan(raw, taken={item.id for item in tasks},
                                    first_seq=max(item.seq for item in tasks) + 1,
                                    known_ids={item.id for item in tasks}, mode=project.permissions.mode,
                                    has_folder=bool(project.folder))
        except plan.PlanError as exc:
            self.store.log(project.id, assignment.role, "plan", "the planner's plan was refused",
                           why="; ".join(exc.problems)[:500], task_id=task.id)
            return
        for item in added:
            item.depends = item.depends or [task.id]
        ordered = ordering.order_overlaps([*tasks, *added])
        self.store.replace_tasks(project.id, [], ordering.changed_tasks(tasks, ordered), added)
        self.store.log(project.id, assignment.role, "plan", f"{len(added)} task(s) added by {task.id}: "
                       + ", ".join(item.id for item in added), task_id=task.id)
        ordering.record(self.store, project.id, ordered)

    async def _replan(self, task: Task, result: RoleResult) -> None:
        """The planner replaces the blocked branch (once); an unusable plan leaves it blocked for the user."""
        project = self.project
        tasks = self.store.tasks(project.id)
        branch = plan.branch(tasks, task.id)
        done = [item.id for item in tasks if item.status == DONE]
        goal = plan.fill(plan.REPLAN_GOAL, task=task.id, title=task.title, blockers="; ".join(result.blockers) or
                         result.summary, branch=", ".join(branch), taken=", ".join(item.id for item in tasks),
                         done=", ".join(done) or "none", goal=project.goal)
        planner = Task(project.id, f"{task.id}-replan", 0, f"Replan the branch of {task.id}", PLANNER, goal=goal)
        share = budget.share(project, planner)
        brief = brief_of(project, planner, tasks, plan.ancestors(tasks, task.id), share)
        assignment = assign(PLANNER, self.known)
        try:
            earlier = [item for item in tasks if item.status == DONE]
            execution = await self._metered(project, planner, usage.Clock(), brief, TaskRun(
                project, planner, assignment, self.gate, share, earlier=earlier))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            execution = Execution(ok=False, error=str(exc))
        raw = plan.plan_from_text(execution.text) if execution.ok else None
        try:
            if raw is None:
                raise plan.PlanError(["the planner gave no plan"])
            removed, changed, added = plan.replace_branch(tasks, task.id, raw, project.permissions.mode,
                                                          bool(project.folder))
        except plan.PlanError as exc:
            self.store.save_project(project)
            self.store.log(project.id, assignment.role, "replan", f"no usable replan of {task.id}: it waits for you",
                           why="; ".join(exc.problems)[:500], task_id=task.id)
            return
        for item in added:
            item.replans = task.replans + 1
        ordered = ordering.order_overlaps([*[item for item in tasks if item.id not in removed], *added])
        changed = ordering.merged(changed, ordering.changed_tasks(tasks, ordered))
        self.store.replace_tasks(project.id, removed, changed, added)
        self.store.save_project(project)
        self.store.log(project.id, assignment.role, "replan",
                       f"branch {', '.join(removed)} replaced by {', '.join(item.id for item in added)}",
                       why="; ".join(result.blockers) or result.summary, task_id=task.id)
        ordering.record(self.store, project.id, ordered)
        self.poke()


async def _within(work: Awaitable, seconds: int, clock: usage.Clock):
    """Awaits the work while the task's WORKING seconds stay within `seconds` (0 = no limit); asyncio.TimeoutError
    (the work cancelled) when they are spent. The time it waits for the model never counts (usage.Clock)."""
    if not seconds:
        return await work
    job = asyncio.ensure_future(work)
    try:
        while True:
            left = seconds - clock.working()
            if left <= 0:
                job.cancel()
                await asyncio.gather(job, return_exceptions=True)
                raise asyncio.TimeoutError
            done, _ = await asyncio.wait({job}, timeout=left)
            if done:
                return job.result()
    except asyncio.CancelledError:
        job.cancel()
        await asyncio.gather(job, return_exceptions=True)
        raise
