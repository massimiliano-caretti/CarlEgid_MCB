"""
The workflow file: a declarative YAML document (no code runs from it), parsed and validated before anything starts.

    description: Review every changed module and report
    inputs:
      - {name: area, description: folder to review, default: engine}
    steps:
      - id: list                                   # an AGENT step: one sub-agent run
        agent: explorer
        task: List the Python files under ${inputs.area} changed this week
        schema: {type: object, required: [files], properties: {files: {type: array, items: {type: string}}}}
        retries: 1                                 # further runs when it fails or its JSON breaks the schema (max 3)
      - id: reviews                                # a PIPELINE: the step mapped over a list produced earlier
        pipeline:
          over: ${steps.list.output.files}
          max_concurrency: 2                       # never above what the hardware allows (runner.py)
          max_items: 20
          step: {agent: coder, task: "Review ${item} (file ${index}) and list concrete problems"}
      - id: check                                  # a VERIFY: a judge of a step's output, pass / fail + reasons
        verify:
          target: reviews
          agent: explorer                          # or command: "pytest -q" (screened, in the sandbox)
          criteria: every file has a review with at least one concrete finding or 'no issue'
          max_retries: 1                           # the target runs again with the reasons, then it is judged again
          on_fail: stop                            # stop | continue
      - id: both                                   # PARALLEL: independent steps at the same time
        parallel:
          max_concurrency: 2
          steps:
            - {id: docs, agent: documents, task: ...}
            - {id: tests, agent: coder, task: ...}
      - id: polish                                 # a LOOP: a step repeated until a judge says pass (bounded)
        loop:
          max_iterations: 3                        # required
          step: {agent: coder, task: "Round ${iteration}: improve ${previous}"}
          until: {agent: explorer, criteria: the module has no TODO left}
    report:                                        # the final report: a template, or an agent that writes it
      agent: researcher
      task: Summarise ${steps.reviews.output} and ${steps.check.output}

Steps run in dependency order (the references and `needs: [ids]`; the listed order breaks ties); a cycle, a reference
to an unknown step or input, ${item} outside a pipeline, a loop without max_iterations or a value above the limits is
refused with every problem listed (WorkflowError). A step that uses a step's output also waits for every verify of
that step. Unknown keys are refused too: a typo never silently changes what runs.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any

import yaml

from engine.agents.workflows import templates

MAX_FILE_BYTES = 64 * 1024
MAX_STEPS = 40
MAX_CHILDREN = 8
MAX_CONCURRENCY = 8
MAX_ITEMS = 50
DEFAULT_ITEMS = 20
MAX_RETRIES = 3
MAX_ITERATIONS = 10
MAX_TASK_CHARS = 8000
MAX_INPUTS = 20
STEP_ID = re.compile(r"[a-z][a-z0-9_-]{0,39}")
NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
AGENT, PARALLEL, PIPELINE, VERIFY, LOOP = "agent", "parallel", "pipeline", "verify", "loop"
KINDS = (PARALLEL, PIPELINE, VERIFY, LOOP)
TOP_KEYS = {"name", "description", "inputs", "steps", "report", "version"}
STEP_KEYS = {"id", "agent", "task", "schema", "retries", "needs", "description", *KINDS}
VERDICT_SCHEMA = {"type": "object", "required": ["pass"],
                  "properties": {"pass": {"type": "boolean"}, "reasons": {"type": "array", "items": {"type": "string"}}}}


class WorkflowError(ValueError):
    """The workflow cannot run; .problems lists every reason."""

    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = list(problems)


# --------------------------------------------------------------------------- #
# The model of a workflow
# --------------------------------------------------------------------------- #

@dataclass
class WorkflowInput:
    name: str
    description: str = ""
    default: Any = None

    @property
    def required(self) -> bool:
        return self.default is None


@dataclass
class Step:
    id: str
    kind: str = AGENT
    agent: str = ""
    task: str = ""
    schema: dict | None = None
    retries: int = 0
    needs: list[str] = field(default_factory=list)
    children: list["Step"] = field(default_factory=list)       # parallel
    max_concurrency: int = 0                                     # parallel / pipeline (0 = the hardware's width)
    over: str = ""                                               # pipeline
    body: "Step | None" = None                                   # pipeline / loop
    max_items: int = DEFAULT_ITEMS
    target: str = ""                                             # verify
    command: str = ""                                            # verify / a loop's until
    criteria: str = ""
    max_retries: int = 0
    on_fail: str = "stop"
    until: "Step | None" = None                                  # loop: a judge (kind verify, no target)
    max_iterations: int = 0

    def texts(self) -> list[str]:
        """Every text of the step that may hold references (its body's and judge's included)."""
        own = [self.task, self.over, self.criteria, self.command]
        for inner in [*self.children, self.body, self.until]:
            if inner is not None:
                own += inner.texts()
        return [text for text in own if text]


@dataclass
class Report:
    agent: str = ""
    task: str = ""


@dataclass
class Workflow:
    name: str
    description: str = ""
    inputs: list[WorkflowInput] = field(default_factory=list)
    steps: list[Step] = field(default_factory=list)
    report: Report = field(default_factory=Report)
    path: str = ""
    source: str = ""
    digest: str = ""                                  # of the parsed document: a resume refuses a changed file
    order: list[str] = field(default_factory=list)    # top-level step ids in execution order

    def step(self, step_id: str) -> Step | None:
        for step in self.steps:
            if step.id == step_id:
                return step
            for child in step.children:
                if child.id == step_id:
                    return child
        return None

    def owner_of(self, step_id: str) -> str:
        """The top-level step that produces `step_id` (a parallel child belongs to its parallel)."""
        for step in self.steps:
            if step.id == step_id or any(child.id == step_id for child in step.children):
                return step.id
        return ""

    def input_values(self, given: dict[str, Any] | None) -> dict[str, Any]:
        """The run's inputs: given, else the default; WorkflowError for a missing required one or an unknown one."""
        given = dict(given or {})
        known = {item.name for item in self.inputs}
        problems = [f"unknown input {name}" for name in given if name not in known]
        values: dict[str, Any] = {}
        for item in self.inputs:
            if given.get(item.name) not in (None, ""):
                values[item.name] = given[item.name]
            elif item.required:
                problems.append(f"input {item.name} is required" + (f" ({item.description})" if item.description else ""))
            else:
                values[item.name] = item.default
        if problems:
            raise WorkflowError(problems)
        return values

    def summary(self) -> dict[str, Any]:
        return {"name": self.name, "description": self.description, "path": self.path, "source": self.source,
                "inputs": [{"name": i.name, "description": i.description, "default": i.default, "required": i.required}
                           for i in self.inputs],
                "steps": [{"id": step.id, "kind": step.kind} for step in self.steps]}


# --------------------------------------------------------------------------- #
# Parsing
# --------------------------------------------------------------------------- #

def _bounded(value: Any, name: str, low: int, high: int, problems: list[str], default: int = 0) -> int:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        problems.append(f"{name}: a whole number from {low} to {high}")
        return default
    return value


def _schema(value: Any, where: str, problems: list[str]) -> dict | None:
    if value is None:
        return None
    from engine.agents.chat.structured_output import StructuredOutputError, check_schema

    try:
        return check_schema(value)
    except StructuredOutputError as exc:
        problems.append(f"{where}: {exc.message}")
        return None


def _text(value: Any, where: str, problems: list[str], required: bool = True) -> str:
    if value is None or value == "":
        if required:
            problems.append(f"{where}: missing")
        return ""
    if not isinstance(value, (str, int, float)):
        problems.append(f"{where}: must be text")
        return ""
    text = str(value).strip()
    if len(text) > MAX_TASK_CHARS:
        problems.append(f"{where}: longer than {MAX_TASK_CHARS} characters")
    return text


def _judge(data: Any, where: str, problems: list[str]) -> Step:
    """The judging part of a verify step or of a loop's until: an agent with criteria, or a command."""
    judge = Step(id="", kind=VERIFY)
    if not isinstance(data, dict):
        problems.append(f"{where}: a mapping with agent + criteria, or command")
        return judge
    extra = set(data) - {"agent", "criteria", "command", "target", "max_retries", "on_fail"}
    if extra:
        problems.append(f"{where}: unknown keys {', '.join(sorted(extra))}")
    judge.command = _text(data.get("command"), f"{where}.command", problems, required=False)
    judge.agent = _text(data.get("agent"), f"{where}.agent", problems, required=False)
    judge.criteria = _text(data.get("criteria"), f"{where}.criteria", problems, required=False)
    if bool(judge.command) == bool(judge.agent):
        problems.append(f"{where}: exactly one of agent (with criteria) or command")
    elif judge.agent and not judge.criteria:
        problems.append(f"{where}: an agent judge needs criteria")
    return judge


def _agent_step(data: dict, where: str, problems: list[str], step_id: str) -> Step:
    step = Step(id=step_id, agent=_text(data.get("agent"), f"{where}.agent", problems),
                task=_text(data.get("task"), f"{where}.task", problems))
    step.schema = _schema(data.get("schema"), f"{where}.schema", problems)
    step.retries = _bounded(data.get("retries"), f"{where}.retries", 0, MAX_RETRIES, problems)
    return step


def _step(data: Any, where: str, problems: list[str], nested: bool = False) -> Step | None:
    if not isinstance(data, dict):
        problems.append(f"{where}: a step is a mapping")
        return None
    extra = set(data) - STEP_KEYS
    if extra:
        problems.append(f"{where}: unknown keys {', '.join(sorted(extra))}")
    step_id = str(data.get("id") or "")
    if not nested or "id" in data:
        if not STEP_ID.fullmatch(step_id):
            problems.append(f"{where}: id must be lower-case letters, digits, - or _ (got {step_id or 'none'})")
    where = f"step {step_id}" if step_id else where
    kinds = [kind for kind in KINDS if kind in data]
    if len(kinds) > 1 or (kinds and "agent" in data):
        problems.append(f"{where}: one kind per step (agent, {', '.join(KINDS)})")
        return None
    needs = data.get("needs") or []
    if not isinstance(needs, list) or not all(isinstance(item, str) for item in needs):
        problems.append(f"{where}.needs: a list of step ids")
        needs = []
    if not kinds:
        step = _agent_step(data, where, problems, step_id)
    else:
        kind, body = kinds[0], data[kinds[0]]
        if nested:
            problems.append(f"{where}: a {kind} cannot be nested in another step")
            return None
        if not isinstance(body, dict):
            problems.append(f"{where}.{kind}: a mapping")
            return None
        step = _KIND_PARSERS[kind](body, where, problems, step_id)
    step.needs = list(needs)
    return step


def _parallel(body: dict, where: str, problems: list[str], step_id: str) -> Step:
    step = Step(id=step_id, kind=PARALLEL)
    extra = set(body) - {"steps", "max_concurrency"}
    if extra:
        problems.append(f"{where}.parallel: unknown keys {', '.join(sorted(extra))}")
    children = body.get("steps")
    if not isinstance(children, list) or not 2 <= len(children) <= MAX_CHILDREN:
        problems.append(f"{where}.parallel.steps: a list of 2 to {MAX_CHILDREN} agent steps")
        children = []
    for index, child in enumerate(children):
        parsed = _step(child, f"{where}.parallel.steps[{index}]", problems, nested=True)
        if parsed is not None and not parsed.id:
            problems.append(f"{where}.parallel.steps[{index}]: an id (its output is addressed by it)")
        elif parsed is not None:
            step.children.append(parsed)
    step.max_concurrency = _bounded(body.get("max_concurrency"), f"{where}.max_concurrency", 1, MAX_CONCURRENCY,
                                    problems)
    return step


def _pipeline(body: dict, where: str, problems: list[str], step_id: str) -> Step:
    step = Step(id=step_id, kind=PIPELINE)
    extra = set(body) - {"over", "step", "max_concurrency", "max_items"}
    if extra:
        problems.append(f"{where}.pipeline: unknown keys {', '.join(sorted(extra))}")
    step.over = _text(body.get("over"), f"{where}.pipeline.over", problems)
    if step.over and not templates.REFERENCE.fullmatch(step.over):
        problems.append(f"{where}.pipeline.over: one reference to a list, e.g. ${{steps.<id>.output.<key>}}")
    step.body = _step(body.get("step"), f"{where}.pipeline.step", problems, nested=True)
    step.max_concurrency = _bounded(body.get("max_concurrency"), f"{where}.max_concurrency", 1, MAX_CONCURRENCY,
                                    problems)
    step.max_items = _bounded(body.get("max_items"), f"{where}.max_items", 1, MAX_ITEMS, problems, DEFAULT_ITEMS)
    return step


def _verify(body: dict, where: str, problems: list[str], step_id: str) -> Step:
    step = _judge(body, f"{where}.verify", problems)
    step.id = step_id
    step.target = _text(body.get("target"), f"{where}.verify.target", problems)
    step.max_retries = _bounded(body.get("max_retries"), f"{where}.max_retries", 0, MAX_RETRIES, problems)
    step.on_fail = str(body.get("on_fail") or "stop")
    if step.on_fail not in ("stop", "continue"):
        problems.append(f"{where}.on_fail: stop or continue")
    return step


def _loop(body: dict, where: str, problems: list[str], step_id: str) -> Step:
    step = Step(id=step_id, kind=LOOP)
    extra = set(body) - {"step", "until", "max_iterations"}
    if extra:
        problems.append(f"{where}.loop: unknown keys {', '.join(sorted(extra))}")
    if body.get("max_iterations") is None:
        problems.append(f"{where}.loop.max_iterations: required (1 to {MAX_ITERATIONS}): an unbounded loop never runs")
    step.max_iterations = _bounded(body.get("max_iterations"), f"{where}.loop.max_iterations", 1, MAX_ITERATIONS,
                                   problems)
    step.body = _step(body.get("step"), f"{where}.loop.step", problems, nested=True)
    if body.get("until") is None:
        problems.append(f"{where}.loop.until: required (the judge that ends the loop)")
    else:
        step.until = _judge(body.get("until"), f"{where}.loop.until", problems)
    return step


_KIND_PARSERS = {PARALLEL: _parallel, PIPELINE: _pipeline, VERIFY: _verify, LOOP: _loop}


def _inputs(value: Any, problems: list[str]) -> list[WorkflowInput]:
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > MAX_INPUTS:
        problems.append(f"inputs: a list of at most {MAX_INPUTS} entries")
        return []
    found = []
    for index, item in enumerate(value):
        if isinstance(item, str):
            item = {"name": item}
        name = str(item.get("name") or "") if isinstance(item, dict) else ""
        if not STEP_ID.fullmatch(name):
            problems.append(f"inputs[{index}]: a name of lower-case letters, digits, - or _")
            continue
        found.append(WorkflowInput(name, str(item.get("description") or "")[:300], item.get("default")))
    return found


def _report(value: Any, problems: list[str]) -> Report:
    if value is None:
        return Report()
    if isinstance(value, str):
        return Report(task=_text(value, "report", problems))
    if not isinstance(value, dict) or set(value) - {"agent", "task"}:
        problems.append("report: a template text, or a mapping with agent and task")
        return Report()
    return Report(agent=_text(value.get("agent"), "report.agent", problems, required=False),
                  task=_text(value.get("task"), "report.task", problems))


def parse_workflow(text: str, name: str, *, path: str = "", source: str = "") -> Workflow:
    """The validated workflow of a YAML text; WorkflowError with every problem found."""
    if len(str(text or "").encode("utf-8", errors="replace")) > MAX_FILE_BYTES:
        raise WorkflowError([f"file larger than {MAX_FILE_BYTES // 1024} KB"])
    try:
        data = yaml.safe_load(text or "")
    except yaml.YAMLError as exc:
        raise WorkflowError([f"not valid YAML: {str(exc).splitlines()[0]}"]) from exc
    if not isinstance(data, dict):
        raise WorkflowError(["a workflow is a YAML mapping with steps"])
    return build(data, name, path=path, source=source)


def build(data: dict, name: str, *, path: str = "", source: str = "") -> Workflow:
    """The validated workflow of a parsed document (also the in-memory plans of the ultra effort)."""
    problems: list[str] = []
    extra = set(data) - TOP_KEYS
    if extra:
        problems.append(f"unknown keys {', '.join(sorted(extra))}")
    name = str(data.get("name") or name or "").strip().lower()
    if not NAME.fullmatch(name):
        problems.append("name: lower-case letters, digits, - or _")
    steps_data = data.get("steps")
    if not isinstance(steps_data, list) or not 1 <= len(steps_data) <= MAX_STEPS:
        problems.append(f"steps: a list of 1 to {MAX_STEPS} steps")
        steps_data = []
    workflow = Workflow(name=name, description=" ".join(str(data.get("description") or "").split())[:300],
                        inputs=_inputs(data.get("inputs"), problems), path=path, source=source,
                        report=_report(data.get("report"), problems))
    for index, item in enumerate(steps_data):
        step = _step(item, f"steps[{index}]", problems)
        if step is not None:
            workflow.steps.append(step)
    problems += _reference_problems(workflow)
    if not problems:
        order, cycle = _order(workflow)
        if cycle:
            problems.append(f"the steps {' -> '.join(cycle)} depend on each other in a cycle")
        workflow.order = order
    if problems:
        raise WorkflowError(problems)
    workflow.digest = hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:16]
    return workflow


# --------------------------------------------------------------------------- #
# References and order
# --------------------------------------------------------------------------- #

def _ids(workflow: Workflow) -> list[str]:
    return [item.id for step in workflow.steps for item in (step, *step.children)]


def _reference_problems(workflow: Workflow) -> list[str]:
    problems: list[str] = []
    ids = _ids(workflow)
    problems += [f"step id {step_id} is used twice" for step_id in sorted({i for i in ids if ids.count(i) > 1})]
    inputs = {item.name for item in workflow.inputs}
    known = set(ids)

    def check(texts: list[str], where: str, local: str = "", siblings: set[str] = frozenset()) -> None:
        for text in texts:
            for path in templates.references(text):
                problem = templates.problem_of(path, inputs, local)
                target = templates.step_of(path)
                if not problem and target and target not in known:
                    problem = f"${{{path}}}: no step {target}"
                elif not problem and target in siblings:
                    problem = f"${{{path}}}: step {target} runs beside it (parallel): its output is not ready"
                if problem:
                    problems.append(f"{where}: {problem}")

    for step in workflow.steps:
        where = f"step {step.id}"
        if step.kind == PARALLEL:
            siblings = {child.id for child in step.children}
            for child in step.children:
                check(child.texts(), f"step {child.id}", siblings=siblings)
        elif step.kind == PIPELINE:
            check([step.over], where)
            check(step.body.texts() if step.body else [], where, local=PIPELINE)
        elif step.kind == LOOP:
            check(step.texts(), where, local=LOOP)
        else:
            check(step.texts(), where)
        if step.kind == VERIFY and step.target and step.target not in known:
            problems.append(f"{where}: verify target {step.target} is not a step")
        if step.kind == VERIFY and step.target == step.id:
            problems.append(f"{where}: a verify cannot judge itself")
        problems += [f"{where}: needs {need}: no such step" for need in step.needs if need not in known]
    check([workflow.report.task], "report")
    return problems


def dependencies(workflow: Workflow) -> dict[str, set[str]]:
    """Top-level step -> the top-level steps it waits for (references, needs, verify targets, verifies of its inputs)."""
    depends: dict[str, set[str]] = {}
    for step in workflow.steps:
        found = {workflow.owner_of(templates.step_of(path)) for text in step.texts()
                 for path in templates.references(text) if templates.step_of(path)}
        found |= {workflow.owner_of(need) for need in step.needs}
        if step.kind == VERIFY:
            found.add(workflow.owner_of(step.target))
        found.discard(step.id)
        found.discard("")
        depends[step.id] = found
    verifies = {step.id: workflow.owner_of(step.target) for step in workflow.steps if step.kind == VERIFY}
    for step_id, needs in depends.items():          # a user of a verified step waits for its verdict
        for verify_id, target in verifies.items():
            if target in needs and verify_id != step_id:
                needs.add(verify_id)
    return depends


def _order(workflow: Workflow) -> tuple[list[str], list[str]]:
    """(execution order, the steps of a cycle if any): topological, the listed order breaking ties."""
    depends = dependencies(workflow)
    listed = [step.id for step in workflow.steps]
    done: list[str] = []
    pending = list(listed)
    while pending:
        ready = next((step_id for step_id in pending if depends[step_id] <= set(done)), None)
        if ready is None:
            return done, _cycle(pending, depends)
        done.append(ready)
        pending.remove(ready)
    return done, []


def _cycle(pending: list[str], depends: dict[str, set[str]]) -> list[str]:
    """One cycle among the steps that never became ready, for the message."""
    path, current = [], pending[0]
    while current not in path:
        path.append(current)
        current = next(iter(sorted(depends[current] & set(pending))), current)
    return path[path.index(current):] + [current]
