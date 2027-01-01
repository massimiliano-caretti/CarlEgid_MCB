# ask_agent as a 2026-07-28 task (TODO item 70 MCPP-D, task part of item 68)

Date: 2026-12-01. Area: coding_agent (MCP server mode, `carlegid mcp-serve`).

## What was missing

`ask_agent` (engine/integrations/mcp_agents.py) answered only synchronously: a client that declares the
`io.modelcontextprotocol/tasks` extension could not follow an agent run as a task. Two obstacles:

1. `carlegid_cli/mcp_tasks.py` turns into a task only the calls of a tool whose `mcp_job` names offered status and
   cancel tools (the fine-tuning jobs); ask_agent had no job, nothing to poll and nothing to stop.
2. `task_status()` read the job's `structuredContent.status`, which in ask_agent is the agent's own outcome
   (COMPLETE, PARTIAL, BLOCKED, ...): reading it as a task state would mix the two.

## What was built

- `ask_agent` gets `background: true`: the run goes to the background of the MCP session's chat through the
  existing `BackgroundAgents.start` (engine/agents/delegation/background.py): the chat's background tasks list, the
  agents map (agent_board, through `install_background`), the GPU slots and the "chat model first" waits. The call
  answers at once with an opaque handle (`aaj_` + 192 random bits, valid 24 h). The finished run never wakes the
  chat's model (`notify_on_exit` off): its result is read through the handle.
- Two companion tools, offered only together with ask_agent (and dropped with it in a read-only API-key session
  when ask_agent itself may change files): `ask_agent_status {handle}` and `ask_agent_stop {handle}`.
  Their status row is the agent's own result (agent, status, report, files, refused) plus `task_state` (working,
  completed, failed, cancelled), a field of its own, `handle`, `progress`, `job_issued_at`, `job_expires_at`.
- `AskAgentTool.mcp_job = {operations: (), prefix: "aaj_", status: (ask_agent_status, ""), cancel:
  (ask_agent_stop, ""), background: "background"}`. `mcp_server.jobs()` passes `background` on; an empty operation
  means the companion takes `{handle}` alone.
- CLI (`mcp_tasks.py`): `task_status()` reads `task_state` first (failed -> completed with an isError result, as
  for the fine-tuning jobs; the agent's `status` is never read); `as_task()` accepts a job with no operations;
  `engine_arguments()` sets `background: true` for a 2026-07-28 request that declares the extension unless the
  client set the argument itself (one line in `mcp_modern.call_tool`). tasks/get calls ask_agent_status,
  tasks/cancel calls ask_agent_stop.
- Unchanged: without the extension, or with `background: false`, ask_agent answers its result as before; every
  older revision can use `background: true` and the two companions directly (useful for clients with a short tool
  timeout). The jobs live in the engine process (at most 32 kept, at most 4 working at once): an engine restart
  forgets them, as it forgets every background run; tasks/get then answers "Task not found".

Note on the SDK: the installed `mcp` 2.3.0 / `mcp_types` carries the 2025-11-25 core task types (`tasks/result`
among them, "removed from the core spec in 2026-07-28"), not the 2026-07-28 tasks extension; CarlEgid's bridge
follows the extension (SEP-2663: the result is inlined in tasks/get), so "tasks/result" of the plan is the `result`
field of tasks/get here.

## Checks (no GPU, scripted model)

| check | where | result |
|---|---|---|
| companions and job table only with ask_agent; read-only key session | test_platform_mcp_ask_agent.py | pass |
| background run: start answers a job at once, status until completed, agent status COMPLETE kept, task_state completed, schemas valid, entry in the chat's background tasks with notify_on_exit off, audit rows | same | pass |
| stop (cancelled, cooperative second stop), MAX_WORKING refusal, unknown handle, expired handle, run raising (failed + reason), run ending in ERROR (failed, agent status kept) | same | pass |
| end to end: the real CLI McpServer (2026-07-28, extension declared) in front of the real engine in process: tools/call -> CreateTaskResult (aaj_ handle) -> tasks/get working -> completed with the agent's structured result; unknown task -> -32602 | same | pass |
| CLI: background set only with the extension and only when the client did not set it; tasks/get mapping (PARTIAL stays the agent's, failed -> isError); tasks/cancel -> ask_agent_stop {handle}; -32021 without the extension | test_clients_mcp_serve_protocol.py | pass |
| task_status() with task_state rows | test_mcp_finetune_jobs.py | pass |

The first end-to-end attempt also showed the failure path working through the real CLI: with no model for the
session's chat the task ended `completed` with "FAILED (no model with tool support)" as the agent's status.

## Measurements (before -> after)

Minimal set, no GPU: the affected test files (test_platform_mcp_ask_agent.py, test_clients_mcp_serve_protocol.py,
test_mcp_finetune_jobs.py, test_platform_mcp_serve.py, test_tool_inventory_coverage.py).

| measure | before | after |
|---|---|---|
| tests in the set | 64 passed, 74.5 s | 77 passed, see the commit run (about the same wall time: the new cases take ~15 s together) |
| tools/list bytes with ask_agent ON (JSON of the descriptors) | ask_agent 1722 | ask_agent 2067 (+345, the `background` property and `job`), ask_agent_status 1437, ask_agent_stop 1422: +3204 bytes (~800 tokens) in the client's context |
| tools/list bytes with ask_agent OFF (the default) | unchanged | unchanged (the companions are offered only with ask_agent) |
| engine start-up | unchanged | unchanged: mcp_agents is imported only by `carlegid mcp-serve` calls |

The output schemas were kept small on purpose: the start's job fields and the row's times are allowed but not
declared (no `additionalProperties: false`), which saved ~800 bytes per tools/list against the first draft.

## Left

- A real client's task view (a 2026-07-28 client with the extension) is not available on this machine; the official
  SDK has the claim mechanism only, as for the fine-tuning interop test. The in-process end-to-end test drives the
  real CLI server instead.
- Domain agents stay off (owner, 2026-12-01); the custom agents are the ones offered first.
