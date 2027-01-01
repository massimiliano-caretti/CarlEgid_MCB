"""
The workflow file format (T26, engine/agents/workflows/definition.py, templates.py, discovery.py): a valid file with
every kind of step, its dependency order, the inputs; refused with every problem listed: bad references, cycles,
unbounded or over-long loops, unknown keys, ${item} outside a pipeline, a sibling's output in a parallel; discovery
of the project's and the owner's files, the "/workflow:<name>" menu, the arguments of the slash command.
"""

from __future__ import annotations

import pytest

from engine.agents.workflows import discovery, templates
from engine.agents.workflows.definition import LOOP, PARALLEL, PIPELINE, VERIFY, WorkflowError, parse_workflow

FULL = """
description: Review every changed module and report
inputs:
  - {name: area, description: folder to review, default: engine}
  - {name: focus}
steps:
  - id: report-check
    verify: {target: reviews, agent: explorer, criteria: every file reviewed, max_retries: 1}
  - id: list
    agent: explorer
    task: List the files under ${inputs.area} about ${inputs.focus}
    schema: {type: object, required: [files], properties: {files: {type: array, items: {type: string}}}}
    retries: 1
  - id: reviews
    pipeline:
      over: ${steps.list.output.files}
      max_concurrency: 2
      step: {agent: coder, task: "Review ${item} (${index})"}
  - id: both
    parallel:
      max_concurrency: 2
      steps:
        - {id: docs, agent: documents, task: "Document ${steps.reviews.output}"}
        - {id: tests, agent: coder, task: "Test ${steps.list.output.files.0}"}
  - id: polish
    loop:
      max_iterations: 3
      step: {agent: coder, task: "Round ${iteration}: improve ${previous} with ${steps.docs.output}"}
      until: {command: "pytest -q"}
report:
  agent: researcher
  task: Summarise ${steps.reviews.output} and ${steps.report-check.output}
"""


def problems(text: str) -> list[str]:
    with pytest.raises(WorkflowError) as caught:
        parse_workflow(text, "bad")
    return caught.value.problems


# --------------------------------------------------------------------------- #
# A valid file
# --------------------------------------------------------------------------- #

def test_a_full_workflow_parses_with_every_kind_in_dependency_order():
    workflow = parse_workflow(FULL, "review-all", path="/p/review-all.yaml", source="project")
    kinds = {step.id: step.kind for step in workflow.steps}
    assert kinds == {"report-check": VERIFY, "list": "agent", "reviews": PIPELINE, "both": PARALLEL, "polish": LOOP}
    # the verify is listed first but runs after its target; the users of the target wait for its verdict
    assert workflow.order == ["list", "reviews", "report-check", "both", "polish"]
    assert workflow.step("docs").agent == "documents" and workflow.owner_of("docs") == "both"
    assert workflow.input_values({"focus": "speed"}) == {"area": "engine", "focus": "speed"}
    with pytest.raises(WorkflowError, match="input focus is required"):
        workflow.input_values({})
    with pytest.raises(WorkflowError, match="unknown input"):
        workflow.input_values({"focus": "x", "other": 1})
    assert workflow.digest and workflow.digest == parse_workflow(FULL, "review-all").digest


def test_templates_render_values_fields_and_missing_ones():
    scope = {"inputs": {"area": "src"}, "steps": {"list": {"files": ["a.py", "b.py"]}}, "item": "a.py"}
    assert templates.render("in ${inputs.area}: ${steps.list.output.files.1} ${item}", scope) == "in src: b.py a.py"
    assert templates.render("${steps.list.output}", scope) == '{"files":["a.py","b.py"]}'
    assert templates.resolve("${steps.list.output.files}", scope) == ["a.py", "b.py"]
    assert templates.render("${steps.list.output.nope}", scope) == "<missing steps.list.output.nope>"


# --------------------------------------------------------------------------- #
# Refused files
# --------------------------------------------------------------------------- #

def test_bad_references_are_refused_with_every_problem():
    found = problems("""
inputs: [area]
steps:
  - {id: a, agent: coder, task: "${steps.zz.output} ${inputs.nope} ${item} ${steps.a2}"}
  - id: p
    parallel:
      steps:
        - {id: c1, agent: coder, task: "x"}
        - {id: c2, agent: coder, task: "${steps.c1.output}"}
  - {id: v, verify: {target: ghost, agent: explorer, criteria: ok}}
report: "${steps.missing.output}"
""")
    text = "\n".join(found)
    assert "no step zz" in text and "no such input" in text and "only inside a pipeline" in text
    assert "a step reference is" in text and "runs beside it (parallel)" in text
    assert "verify target ghost is not a step" in text and "report: ${steps.missing.output}: no step missing" in text


def test_a_cycle_is_refused():
    found = problems("""
steps:
  - {id: a, agent: coder, task: "${steps.c.output}"}
  - {id: b, agent: coder, task: "${steps.a.output}"}
  - {id: c, agent: coder, task: "${steps.b.output}", needs: [a]}
""")
    assert len(found) == 1 and "in a cycle" in found[0] and "a -> " in found[0]


def test_unbounded_and_over_long_loops_are_refused():
    assert any("an unbounded loop never runs" in p for p in problems(
        "steps: [{id: l, loop: {step: {agent: coder, task: t}, until: {command: 'true'}}}]"))
    assert any("max_iterations: a whole number from 1 to 10" in p for p in problems(
        "steps: [{id: l, loop: {max_iterations: 1000, step: {agent: coder, task: t}, until: {command: 'true'}}}]"))
    assert any("until: required" in p for p in problems(
        "steps: [{id: l, loop: {max_iterations: 2, step: {agent: coder, task: t}}}]"))


def test_shapes_limits_and_typos_are_refused():
    found = "\n".join(problems("""
steps:
  - {id: A, agent: coder, task: t}
  - {id: b, agent: coder, task: t, retrys: 2}
  - {id: c, agent: coder, task: t, retries: 9}
  - {id: d, pipeline: {over: "files", step: {agent: coder, task: t}}}
  - {id: e, verify: {target: b, agent: explorer}}
  - {id: f, parallel: {steps: [{id: g, agent: coder, task: t}]}}
  - {id: h, verify: {target: b, command: "true", agent: explorer, criteria: x}}
  - {id: i, agent: coder, loop: {max_iterations: 1}}
extra: 1
"""))
    for expected in ("id must be lower-case", "unknown keys retrys", "retries: a whole number from 0 to 3",
                     "one reference to a list", "an agent judge needs criteria", "a list of 2 to 8 agent steps",
                     "exactly one of agent (with criteria) or command", "one kind per step", "unknown keys extra"):
        assert expected in found, expected
    assert problems("not: [valid") and problems("- just a list")


def test_a_schema_is_checked():
    assert any("schema" in p for p in problems("steps: [{id: a, agent: coder, task: t, schema: {type: 12}}]"))


# --------------------------------------------------------------------------- #
# Files, menu, arguments
# --------------------------------------------------------------------------- #

def test_discovery_lists_project_then_owner_and_reports_bad_files(tmp_path):
    project, home = tmp_path / "project", tmp_path / "home"
    (project / ".carlegid" / "workflows").mkdir(parents=True)
    (home / ".carlegid" / "workflows").mkdir(parents=True)
    (project / ".carlegid" / "workflows" / "review-all.yaml").write_text(FULL, encoding="utf-8")
    (project / ".carlegid" / "workflows" / "broken.yaml").write_text("steps: []", encoding="utf-8")
    (home / ".carlegid" / "workflows" / "review-all.yml").write_text("steps: [{id: a, agent: coder, task: t}]")
    (home / ".carlegid" / "workflows" / "mine.yaml").write_text("steps: [{id: a, agent: coder, task: t}]")
    workflows, errors = discovery.discover(project, home=lambda: home)
    assert [(w.name, w.source) for w in workflows] == [("review-all", "project"), ("mine", "user")]
    assert errors[0]["path"].endswith("broken.yaml") and "steps: a list of 1 to 40 steps" in errors[0]["problems"]
    assert discovery.find("workflow:mine", project, home=lambda: home).source == "user"
    with pytest.raises(WorkflowError, match="steps: a list"):
        discovery.find("broken", project, home=lambda: home)
    with pytest.raises(WorkflowError, match="available: review-all, mine"):
        discovery.find("nothing", project, home=lambda: home)


def test_menu_entries_and_slash_arguments(services, tmp_path, monkeypatch):
    from engine.agents.custom import slash_invocation

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / ".carlegid" / "workflows").mkdir(parents=True)
    (tmp_path / ".carlegid" / "workflows" / "review-all.yaml").write_text(FULL, encoding="utf-8")
    entries = slash_invocation.menu(services, tmp_path)["commands"]
    entry = next(e for e in entries if e["name"] == "workflow:review-all")
    assert entry["kind"] == "workflow" and entry["argument_hint"] == "area=... focus=..."
    invocation = slash_invocation.resolve(services, "/workflow:review-all focus=speed", tmp_path)
    assert invocation.kind == "workflow" and invocation.arguments == "focus=speed"
    assert slash_invocation.menu(services, tmp_path, restricted=True)["commands"] == []
    services.settings.agent.workflows = False
    assert not any(e["name"].startswith("workflow:") for e in slash_invocation.menu(services, tmp_path)["commands"])
    assert slash_invocation.resolve(services, "/workflow:review-all", tmp_path) is None
    assert discovery.parse_arguments("area=src 'free text' more") == ({"area": "src", "_text": "free text more"}, "")
    assert discovery.parse_arguments("resume") == ({}, "last")
    assert discovery.parse_arguments("resume workflow-3") == ({}, "workflow-3")
