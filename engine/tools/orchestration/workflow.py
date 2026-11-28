"""
run_workflow: starts a scripted multi-agent workflow (engine/agents/workflows) as a background run of the chat.

Keyword-only (offered when the request speaks of workflows): its schema is in no default set. name "format" answers
the file format, so the model can WRITE a workflow file for a big task when the user asks for one (a normal
write_file of .carlegid/workflows/<name>.yaml; the user starts it, or asks the model to). Every start asks
(agent.permissions run_workflow: ask); each step's tools keep the chat's own policy (starter.py).
"""

from __future__ import annotations

from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

FORMAT_NAME = "format"
FORMAT = """Workflow file: .carlegid/workflows/<name>.yaml (project) or ~/.carlegid/workflows/<name>.yaml. YAML only:
description: one line
inputs: [{name: area, description: what it is, default: src}]     # no default = required
steps:                                       # run in dependency order; ${...} references
  - id: list                                 # agent step
    agent: explorer                          # explorer, coder, researcher, ... (delegate_task's agents)
    task: List the modules under ${inputs.area}
    schema: {type: object, required: [files], properties: {files: {type: array, items: {type: string}}}}
    retries: 1                               # 0-3
  - id: reviews                              # map a step over a list made earlier
    pipeline: {over: "${steps.list.output.files}", max_concurrency: 2, max_items: 20,
               step: {agent: coder, task: "Review ${item}"}}
  - id: check                                # judge a step: pass/fail + reasons; a fail re-runs it with them
    verify: {target: reviews, agent: explorer, criteria: "...", max_retries: 1, on_fail: stop}   # or command: "pytest -q"
  - id: both                                 # independent steps at once (each child has an id)
    parallel: {max_concurrency: 2, steps: [{id: a, agent: coder, task: "..."}, {id: b, agent: explorer, task: "..."}]}
  - id: polish                               # bounded loop: max_iterations is required (1-10)
    loop: {max_iterations: 3, step: {agent: coder, task: "Round ${iteration}: ${previous}"},
           until: {agent: explorer, criteria: "..."}}
report: {agent: researcher, task: "Summarise ${steps.reviews.output} and ${steps.check.output}"}   # or a template text
References: ${inputs.x}, ${steps.<id>.output}, ${steps.<id>.output.<key>}; ${item} ${index} in a pipeline; ${iteration}
${previous} in a loop. The user starts it with /workflow:<name> key=value (or asks you: run_workflow)."""


class RunWorkflowTool(Tool):
    name = "run_workflow"
    group = "agents"
    description = ("Starts a workflow (.carlegid/workflows/<name>.yaml: agent steps, fan-outs, checks) in the "
                   "background; reported when done. name 'format': the file format, to write one when asked.")
    input_schema = {
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "Workflow name, or 'format'"},
            "inputs": {"type": "object", "description": "Input values by name",
                       "additionalProperties": {"type": "string"}},
            "resume": {"type": "string", "description": "Failed or stopped run id to resume"},
        },
        "required": ["name"],
    }
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=True)

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return str(arguments.get("name") or "").strip().lower() != FORMAT_NAME

    def permission_summary(self, arguments: dict) -> str:
        from engine.core.i18n import msg

        if arguments.get("resume"):
            return msg("Resume the workflow {name} (run {run}) in the background", name=str(arguments.get("name")),
                       run=str(arguments.get("resume")))
        return msg("Run the workflow {name} in the background: its agents work with this chat's permissions",
                   name=str(arguments.get("name")))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.agents.workflows.starter import launch

        name = str(arguments.get("name") or "").strip()
        if not name:
            return ToolResult.failure("empty name")
        if name.lower() == FORMAT_NAME:
            return ToolResult(FORMAT)
        inputs = arguments.get("inputs") or {}
        if not isinstance(inputs, dict):
            return ToolResult.failure("inputs: an object of values by name")
        started, text = await launch(context, name, inputs, str(arguments.get("resume") or "").strip())
        return ToolResult(text) if started else ToolResult.failure(text)
