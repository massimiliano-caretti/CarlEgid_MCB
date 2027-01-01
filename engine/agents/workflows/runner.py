"""
The execution of one workflow (definition.py) on a run state (state.py), with the work itself injected:

  agent(agent, task)       one sub-agent run -> AgentResult (starter.py: the background machinery; tests: fakes)
  command(command)         a verify / until command -> (passed, detail), None when it could not run
  structure(text, schema)  the JSON of a report that broke its schema, rewritten by the model (None = not possible)
  width(requested)         how many sub-agents may work at once for a fan-out (starter.py: the residency policy)
  save(state)              after every change of a step

Steps run in the workflow's dependency order. A step already done (a resumed run) is skipped with its output, a
parallel child or pipeline item already done too. An agent step with a schema must report JSON that follows it
(read_json, then one structuring call, then a retry while `retries` lasts). A verify judges its target: a fail runs the
target again with the reasons (max_retries), then judges again; still failing, the run stops (on_fail: stop) or goes on
with the verdict as the output (continue). A loop repeats its step until its judge passes, at most max_iterations
rounds. A failed step stops the run: the report says where and how to resume. Cancelling (stop) saves "stopped".
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from engine.agents.workflows import templates
from engine.agents.workflows.definition import (AGENT, PARALLEL, PIPELINE, VERDICT_SCHEMA, VERIFY, Step,
                                                 Workflow)
from engine.agents.workflows.state import DONE, FAILED, RUNNING, STOPPED, RunState, StepState

logger = logging.getLogger(__name__)

JUDGE_TASK = ("Judge the result below against the criteria. Answer ONLY with JSON: {{\"pass\": true or false, "
              "\"reasons\": [\"short reason\", ...]}}.\nCriteria: {criteria}\n\nResult to judge:\n{output}")
SCHEMA_NOTE = "\n\nAnswer with ONLY one JSON value that follows this JSON schema:\n{schema}"
RETRY_NOTE = "\n\n[The previous attempt failed: {error}. Do the task again and avoid that.]"
REPORT_KEY = "_report"                  # the report agent's cost (never a step id: those start with a letter)
FEEDBACK_NOTE = "\n\n[Verifier feedback] The previous result did not pass the check: {reasons}. Fix these points."


@dataclass
class AgentResult:
    text: str = ""
    ok: bool = True
    error: str = ""
    run_id: str = ""
    seconds: float = 0.0
    steps: int = 0
    tool_calls: int = 0


AgentFn = Callable[[str, str], Awaitable[AgentResult]]
CommandFn = Callable[[str], Awaitable["tuple[bool, str] | None"]]
StructureFn = Callable[[str, dict], Awaitable[Any]]


class StepFailed(Exception):
    """A step that cannot complete: the run stops on it."""


def _schema_text(schema: dict) -> str:
    import json

    return json.dumps(schema, ensure_ascii=False, separators=(",", ":"))


# --------------------------------------------------------------------------- #
# The runner
# --------------------------------------------------------------------------- #

class WorkflowRunner:
    def __init__(self, workflow: Workflow, state: RunState, *, agent: AgentFn, command: CommandFn | None = None,
                 structure: StructureFn | None = None, width: Callable[[int], int] | None = None,
                 save: Callable[[RunState], None] | None = None):
        self.workflow, self.state = workflow, state
        self._agent, self._command, self._structure = agent, command, structure
        self._width = width or (lambda requested: max(1, requested or 1))
        self._save = save or (lambda state: None)
        self.scope: dict[str, Any] = {"inputs": dict(state.inputs), "steps": {}}
        for step_id, step_state in state.steps.items():
            if step_state.status == DONE:
                self.scope["steps"][step_id] = step_state.output

    def save(self) -> None:
        self._save(self.state)

    async def run(self) -> RunState:
        state = self.state
        state.status, state.error, state.failed_step = RUNNING, "", ""
        state.order = list(self.workflow.order)
        self.save()
        try:
            for step_id in self.workflow.order:
                step = self.workflow.step(step_id)
                if state.step(step_id).status == DONE:
                    continue
                try:
                    await self.run_step(step)
                except StepFailed as exc:
                    self._fail(step_id, str(exc))
                    return state
            state.report = await self._report()
            state.status = DONE
            self.save()
            return state
        except asyncio.CancelledError:
            state.status = STOPPED
            for step_state in state.steps.values():
                if step_state.status == RUNNING:
                    step_state.status = STOPPED
            self.save()
            raise

    def _fail(self, step_id: str, error: str) -> None:
        state = self.state
        state.status, state.failed_step, state.error = FAILED, step_id, error
        state.step(step_id).status, state.step(step_id).error = FAILED, error
        done = [key for key in state.order if state.step(key).status == DONE]
        state.report = (f"Workflow {self.workflow.name} stopped at step {step_id}: {error}. Completed steps: "
                        f"{', '.join(done) or 'none'}. Resuming the run (run {state.run_id}) starts again from "
                        f"step {step_id}, reusing the completed steps.")
        self.save()

    # ------------------------------------------------------------------ one step
    async def run_step(self, step: Step, feedback: str = "") -> None:
        record = self.state.step(step.id)
        record.status, record.error = RUNNING, ""
        self.save()
        if step.kind == AGENT:
            output = await self._agent_step(step, self.scope, record, feedback)
        elif step.kind == PARALLEL:
            output = await self._parallel(step, feedback)
        elif step.kind == PIPELINE:
            output = await self._pipeline(step, record, feedback)
        elif step.kind == VERIFY:
            output = await self._verify(step, record)
        else:
            output = await self._loop(step, record)
        self._done(step.id, output)

    def _done(self, step_id: str, output: Any) -> None:
        record = self.state.step(step_id)
        record.status, record.output, record.error = DONE, output, ""
        self.scope["steps"][step_id] = output
        self.save()

    async def _call(self, agent: str, task: str, record: StepState) -> AgentResult:
        result = await self._agent(agent, task)
        record.attempts += 1
        record.seconds += result.seconds
        record.steps += result.steps
        record.tool_calls += result.tool_calls
        if result.run_id:
            record.runs.append(result.run_id)
        return result

    async def _agent_step(self, step: Step, scope: dict, record: StepState, feedback: str = "") -> Any:
        """One agent step (also a pipeline item or a loop round): its output, or StepFailed."""
        task = templates.render(step.task, scope) + feedback
        if step.schema is not None:
            task += SCHEMA_NOTE.format(schema=_schema_text(step.schema))
        error = ""
        for attempt in range(step.retries + 1):
            result = await self._call(step.agent, task + (RETRY_NOTE.format(error=error) if error else ""), record)
            if not result.ok:
                error = result.error or "the agent did not complete"
                continue
            if step.schema is None:
                return result.text
            value, problems = await self._structured(result.text, step.schema)
            if not problems:
                return value
            error = "its JSON does not follow the schema: " + "; ".join(problems[:3])
        raise StepFailed(f"{step.agent} failed after {step.retries + 1} attempt(s): {error}")

    async def _structured(self, text: str, schema: dict) -> tuple[Any, list[str]]:
        from engine.agents.chat.structured_output import read_json, validation_errors

        found, value = read_json(text)
        problems = validation_errors(value, schema) if found else ["the report is not JSON"]
        if problems and self._structure is not None:
            try:
                repaired = await self._structure(text, schema)
            except Exception as exc:                  # the repair is a help: the step's own retry still follows
                logger.info("Workflow output not structured: %s", exc)
                repaired = None
            if repaired is not None and not validation_errors(repaired, schema):
                return repaired, []
        return value, problems

    # ------------------------------------------------------------------ fan-outs
    async def _fan_out(self, jobs: list[Callable[[], Awaitable[Any]]], requested: int) -> list[Any]:
        """The jobs at most width(requested) at a time, in order; exceptions returned in place."""
        gate = asyncio.Semaphore(max(1, self._width(requested)))

        async def gated(job):
            async with gate:
                return await job()

        return await asyncio.gather(*(gated(job) for job in jobs), return_exceptions=True)

    async def _parallel(self, step: Step, feedback: str) -> dict[str, Any]:
        children = [child for child in step.children if self.state.step(child.id).status != DONE or feedback]

        def job(child: Step):
            async def work():
                record = self.state.step(child.id)
                record.status = RUNNING
                output = await self._agent_step(child, self.scope, record, feedback)
                self._done(child.id, output)
            return work

        results = await self._fan_out([job(child) for child in children], step.max_concurrency)
        failures = []
        for child, result in zip(children, results):
            if isinstance(result, asyncio.CancelledError):
                raise result
            if isinstance(result, BaseException):
                self.state.step(child.id).status, self.state.step(child.id).error = FAILED, str(result)
                failures.append(f"{child.id}: {result}")
        if failures:
            self.save()
            raise StepFailed("; ".join(failures))
        return {child.id: self.state.step(child.id).output for child in step.children}

    async def _pipeline(self, step: Step, record: StepState, feedback: str) -> list[Any]:
        try:
            items = templates.resolve(step.over, self.scope)
        except (KeyError, IndexError, TypeError):
            raise StepFailed(f"{step.over} has no value") from None
        if not isinstance(items, list):
            raise StepFailed(f"{step.over} is not a list")
        items = items[:step.max_items]
        if feedback:
            record.items = {}

        def job(index: int, item: Any):
            async def work():
                scope = {**self.scope, "item": item, "index": index + 1}
                record.items[str(index)] = await self._agent_step(step.body, scope, record, feedback)
                self.save()
            return work

        pending = [index for index in range(len(items)) if str(index) not in record.items]
        results = await self._fan_out([job(index, items[index]) for index in pending], step.max_concurrency)
        failures = []
        for index, result in zip(pending, results):
            if isinstance(result, asyncio.CancelledError):
                raise result
            if isinstance(result, BaseException):
                failures.append(f"item {index + 1}: {result}")
        if failures:
            raise StepFailed("; ".join(failures))
        return [record.items[str(index)] for index in range(len(items))]

    # ------------------------------------------------------------------ judgement
    async def judge(self, judge: Step, output: Any, record: StepState) -> dict:
        """{"pass": bool, "reasons": [...]} of an agent with criteria or of a command."""
        if judge.command:
            outcome = await self._command(judge.command) if self._command is not None else None
            if outcome is None:
                raise StepFailed(f"the check `{judge.command}` could not run")
            passed, detail = outcome
            verdict = {"pass": bool(passed), "reasons": [detail] if detail else []}
        else:
            task = JUDGE_TASK.format(criteria=judge.criteria, output=templates.as_text(output))
            result = await self._call(judge.agent, task, record)
            value, problems = await self._structured(result.text, VERDICT_SCHEMA) if result.ok else (None, ["failed"])
            verdict = ({"pass": bool(value.get("pass")), "reasons": [str(r) for r in value.get("reasons") or []]}
                       if not problems else {"pass": False, "reasons": ["the judge gave no verdict"]})
        record.verdict = verdict
        return verdict

    async def _verify(self, step: Step, record: StepState) -> dict:
        target_id = self.workflow.owner_of(step.target)
        target = self.workflow.step(target_id)
        verdict = await self.judge(step, self.scope["steps"].get(step.target), record)
        for _ in range(step.max_retries):
            if verdict["pass"]:
                break
            reasons = "; ".join(verdict["reasons"]) or "no reason given"
            await self.run_step(target, FEEDBACK_NOTE.format(reasons=reasons))
            record.status = RUNNING
            verdict = await self.judge(step, self.scope["steps"].get(step.target), record)
        if not verdict["pass"] and step.on_fail == "stop":
            raise StepFailed(f"the check of {step.target} did not pass: " + ("; ".join(verdict["reasons"]) or "-"))
        return verdict

    async def _loop(self, step: Step, record: StepState) -> Any:
        previous: Any = ""
        for iteration in range(1, step.max_iterations + 1):
            scope = {**self.scope, "iteration": iteration, "previous": previous}
            previous = await self._agent_step(step.body, scope, record)
            self.save()
            if (await self.judge(step.until, previous, record))["pass"]:
                return previous
        raise StepFailed(f"its check did not pass within {step.max_iterations} iterations: "
                         + ("; ".join((record.verdict or {}).get("reasons") or []) or "-"))

    # ------------------------------------------------------------------ the report
    async def _report(self) -> str:
        report = self.workflow.report
        if report.agent:
            record = self.state.step(REPORT_KEY)
            result = await self._call(report.agent, templates.render(report.task, self.scope), record)
            record.status = DONE if result.ok else FAILED
            if result.ok and result.text.strip():
                record.output = result.text
                return result.text.strip()
        if report.task:
            return templates.render(report.task, self.scope).strip()
        last = self.workflow.order[-1]
        return f"Workflow {self.workflow.name} completed.\n\n{templates.as_text(self.scope['steps'].get(last))}"
