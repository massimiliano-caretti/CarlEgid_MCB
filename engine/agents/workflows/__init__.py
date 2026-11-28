"""
Scripted multi-agent workflows (T26), like Claude Code's Workflow tool, local and GPU-aware.

  templates.py   ${...} references: ${inputs.x}, ${steps.<id>.output[.key...]}, ${item} / ${index} of a pipeline,
                 ${iteration} / ${previous} of a loop; the references of a text and their rendering
  definition.py  the declarative YAML format (steps of kinds agent, parallel, pipeline, verify, loop, a final report)
                 and its validation: unknown or bad references, cycles, unbounded loops and over-wide fan-outs refused
  discovery.py   the workflow files of the open project (.carlegid/workflows/*.yaml) and of the owner
                 (~/.carlegid/workflows/*.yaml), the "/workflow:<name>" menu entries, the owner's consent once for a
                 cloned or downloaded project (engine/coding/workspace/project_trust.py)
  state.py       a run's state on disk (resume from the last completed step) and its run page (Markdown + JSON)
  runner.py      the execution of one workflow: steps in dependency order, fan-outs as wide as the hardware allows,
                 verification with bounded retries, the final report
  starter.py     a run as a background task of the chat (engine/agents/delegation/background.py): sub-agents with the
                 chat's policy, unanswerable permissions refused, the chat woken with the report; stop and resume
  ultra.py       the "ultra" effort (agent.ultra_effort, off by default): a deep / heavy request fans out
Entry points: "/workflow:<name> [inputs]" (engine/agents/custom/slash_invocation.py), the keyword-only tool
run_workflow(name, inputs) (engine/tools/orchestration/workflow.py) and the routes of
engine/api/routes/chat/workflows.py (catalogue, run page, stop, resume).
"""
