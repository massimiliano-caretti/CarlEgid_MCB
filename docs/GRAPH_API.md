# Graphs over CarlEgid (carlegid_sdk.graph)

A small Python API, part of carlegid-sdk since 1.2.0, to write a program as a graph of steps over CarlEgid: nodes,
edges and conditional edges, a typed shared state, a checkpoint after every step, resume after a crash, and pauses
that the owner decides in a CarlEgid permission dialog. It is the "Python graph API over the recipes" of PC-6.2.

The graph runs in your script. Its CarlEgid steps (a turn, a recipe, one tool) go through the engine's HTTP API like
every other SDK call, so permissions, sandbox and network gate stay the engine's. CarlEgid's tools inside LangGraph
itself are a different thing: see `integrations/langgraph-example/` (PC-6.1).

## A complete example

`fix_with_review.py`: plan a fix, let the owner approve (or edit) the plan, apply it with a recipe whose checks run
the tests, and plan again while they fail, at most three rounds. Run it again with the same `--run-id` after a crash
or after a pause, and it goes on from where it stopped.

```python
"""
fix_with_review.py: plan a fix, approve the plan, apply it with a recipe that runs the tests, plan again while they
fail (at most three rounds). Every step is checkpointed: the same --run-id goes on from the last finished step.

    python fix_with_review.py ~/my-project "the date parser rejects 2026-02-29" --run-id fix-dates
"""

import argparse
import asyncio
from typing import TypedDict

from carlegid_sdk import CarlEgidOptions
from carlegid_sdk.graph import END, START, Graph, recipe_step, terminal_approver, turn_step

RECIPE = """\
title: Apply a reviewed plan
instructions: You carry out an approved plan exactly, with the smallest change that does it.
prompt: |
  Apply this plan in the open project, then run the tests:
  {{ plan }}
parameters:
  - key: plan
    input_type: string
    requirement: required
retry:
  max_retries: 1
  timeout_seconds: 600
  checks:
    - type: shell
      command: python -m pytest -q
"""


class Fix(TypedDict, total=False):
    task: str
    plan: str
    result: dict
    rounds: int


def after_apply(state: Fix) -> str:
    if state["result"]["outcome"] == "passed":
        return "done"
    return "again" if state["rounds"] < 3 else "give_up"


def build_graph() -> Graph:
    graph = Graph("fix-with-review", state=Fix)
    graph.add_node("plan", turn_step("In this project: {task}. Read the code and write a short numbered plan for "
                                     "the fix. Do not change any file yet.", into="plan"))
    graph.add_node("apply", recipe_step(RECIPE, params=lambda state: {"plan": state["plan"]}, into="result"),
                   interrupt_before=True, editable=["plan"], question="Apply this plan?")
    graph.add_node("count", lambda state: {"rounds": state.get("rounds", 0) + 1})
    graph.add_edge(START, "plan")
    graph.add_edge("plan", "apply")
    graph.add_edge("apply", "count")
    graph.add_conditional_edges("count", after_apply, {"done": END, "again": "plan", "give_up": END})
    return graph


async def main(argv=None, transport=None, approver=terminal_approver) -> int:
    parser = argparse.ArgumentParser(description="Plan, approve and apply a fix with CarlEgid")
    parser.add_argument("folder", help="the project")
    parser.add_argument("task", help="what to fix")
    parser.add_argument("--run-id", default="fix", help="the run to start, or to go on with")
    parser.add_argument("--checkpoints", default=None, help="checkpoint folder (default ~/.carlegid/graph_runs)")
    args = parser.parse_args(argv)
    options = CarlEgidOptions(cwd=args.folder)             # dialogs not answered here wait in CarlEgid
    app = build_graph().compile(checkpoints=args.checkpoints, options=options, transport=transport,
                                approver=approver)
    if app.store.exists(args.run_id):
        run = await app.resume(args.run_id)
    else:
        run = await app.run({"task": args.task}, run_id=args.run_id)
    print(f"{run.run_id}: {run.status} after {run.steps} steps")
    if run.interrupt is not None:
        print(f"paused before {run.interrupt.node}: run the same command again to decide it")
    if run.error:
        print(run.error)
    if "result" in run.state:
        print(f"tests: {run.state['result']['outcome']}; chat: {run.state['result']['conversation_id']}")
    return 0 if run.status == "done" else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
```

What happens:

1. `plan` runs a turn in the run's own chat (created at the first CarlEgid step, titled "Graph fix-with-review:
   <run id>", with the project as its code folder). The answer goes into `state["plan"]`.
2. Before `apply` the run pauses. The pause is saved first, then a permission dialog opens in the run's chat. With
   `terminal_approver` you answer at the terminal: approve, reject, or edit `plan` (the only editable key) and
   approve. The decision is written to CarlEgid's audit log (tool `graph_interrupt`, agent `graph`).
3. `apply` runs the recipe: its turn, its `pytest` check in the sandbox, one retry while it fails. Every tool call
   of that turn asks its own permission as usual (the plan's approval approves nothing else). The outcome goes into
   `state["result"]`.
4. `count` and the conditional edge decide: finished, plan again, or give up.

This example is tested as written against a fake engine (tests/clients/test_sdk_graph_engine.py).

## Building a graph

```python
graph = Graph("name", state=MyState)
graph.add_node("step", action, interrupt_before=False, interrupt_after=False, question="", editable=(), on_reject=None)
graph.add_edge(START, "step")                      # the entry point (also graph.set_entry_point("step"))
graph.add_edge("step", "next")                     # or END
graph.add_conditional_edges("next", route, {"yes": "step", "no": END})   # route(state) -> a key
graph.add_conditional_edges("other", route)        # route(state) -> a node name or END
app = graph.compile(checkpoints=None, options=None, transport=None, approver=None, max_steps=100)
```

- **A node** is `action(state)` or `action(state, ctx)`, a function or a coroutine function. It returns the keys it
  changes (a dict), `None` for no change, or, with a dataclass schema, a whole new state. It gets a copy of the
  state: changing it in place changes nothing.
- **`ctx`** (`NodeContext`): `run_id`, `node`, `step`, `attempt` (1, or more when an earlier attempt was cut off),
  `resumed`, `idempotency_key` (the same for every attempt of this step: give it to anything outside that can
  recognise a repeated request), `options`, `transport`, `await ctx.conversation()` (the run's chat).
- **Edges**: every node has exactly one way out, a plain edge or a conditional one. A route that returns a key the
  map does not have fails the run with that key in the error.
- `compile()` checks the whole graph and lists every problem at once (`GraphError.problems`): unknown nodes, a node
  with no way out, a node no edge reaches, an `on_reject` without a pause, editable keys the state does not have.
- `max_steps` bounds a run (a loop that never ends fails with "max_steps reached").

## The state

The schema is a `TypedDict` (its required and optional keys as declared), a dataclass (a field with a default is
optional; nodes then receive an instance) or a plain `{key: type}` mapping (every key optional).

Types: `str`, `int`, `float`, `bool`, `None`, `Any`, `list[X]`, `dict[str, X]`, `X | None`, `Union`, `Literal`, a
nested `TypedDict`. The state is saved as JSON, so anything else (a tuple, a set, an object) is refused when the
graph is built. The state is checked when the run starts, after every step and on every edit made at a pause; an
unknown key or a wrong type is refused with its path (`files[0].lines: expected int, got str`). A step whose update
breaks the schema fails, uncommitted.

## Checkpoints and resume

A checkpoint is one JSON file per run in the checkpoint folder (`~/.carlegid/graph_runs` by default, or
`CARLEGID_GRAPH_RUNS`, or `compile(checkpoints=...)`). The folder is private (0700, files 0600).

A step's life:

1. before it runs, the checkpoint records it as started (`in_flight`);
2. it runs;
3. its result is committed in one atomic write: the new state, the step count, the next node.

A crash before 3 leaves the step uncommitted: `resume()` runs it again (`ctx.attempt` 2, `ctx.resumed` True). A crash
after 3 never runs it again: `resume()` starts from the next node. A step runs at least once and is committed
exactly once; a step that talks to something outside should use `ctx.idempotency_key` (the CarlEgid tool step sends
it as the call's id) or check what its earlier attempt did.

```python
run = await app.run({"task": "..."}, run_id="fix-dates")   # CheckpointError if the run exists
run = await app.resume("fix-dates")                          # after a crash, a failure or a pause
run = app.get("fix-dates")                                   # as saved, nothing runs
app.runs()                                                   # this graph's runs, newest first
```

`GraphRun`: `status` (running, interrupted, done, rejected, failed), `state`, `steps`, `next`, `interrupt`, `error`,
`conversation_id`, `history` (one entry per committed step and per decision). `done` and `rejected` are final:
`resume()` returns them as they are. A step that raises ends the run `failed`, uncommitted: `resume()` runs it again.

Refused, with a message, never resumed from:

- a checkpoint changed outside the SDK: every file carries an HMAC-SHA256 made with the store's own random key
  (`.key` in the folder), so an edited file, or one copied from another store, does not match;
- a checkpoint of another graph, or of the same graph whose structure changed (nodes, edges, pauses, state schema:
  the graph's digest). A change of a node's code alone keeps its runs resumable;
- a checkpoint of a newer format than this SDK reads ("update carlegid-sdk").

Format versions: a field may be added within a version (older SDKs ignore what they do not know, so they still read
the file). An incompatible change raises the version and adds a migration step; an older checkpoint is migrated in
memory when it is read, the same way every time, and written in the new format only at the run's next step.

One process at a time per run: a second one gets "already running in another process" (the lock is released by the
system when a process dies, so a crash leaves none behind).

## Pauses (human in the loop)

`interrupt_before=True` pauses before the node runs; `interrupt_after=True` pauses after it committed, and the route
out of it is chosen after the decision (the owner's edits can steer it). `question` is shown in the dialog,
`editable` lists the state keys the owner may change there, `on_reject` names the node that runs when the pause is
refused (without it the run ends `rejected`).

The pause is saved before its dialog opens. The dialog is a CarlEgid permission dialog of the run's chat
(`POST /api/graphs/interrupt`), always asked: full access, "always allow", rules, hooks and the permission guardian
never answer it, and nothing of its answer is remembered. Its decision is written to the audit log. The graph's
`approver` answers it:

```python
def approver(request: InterruptRequest) -> Approve | Reject | None:   # or an async function
    ...                                     # request.node, .when, .question, .state, .editable
    return Approve(edits={"plan": "..."})   # go on (edits: only editable keys, checked against the schema)
    return Reject("not now")                # refuse
    return None                             # leave the dialog to anybody else who can answer it
```

- `terminal_approver` asks at the terminal that runs the script; its answers are recorded as the owner's (`user`).
  Any other approver's answers are recorded as a script's (`script`).
- `approver=None` (the default): the run stops paused without opening any dialog; resume it later with
  `await app.resume(run_id, approver=...)`.
- A dialog nobody answers (it expires after the engine's permission time-out, the chat is stopped, the owner is away
  and the away desk holds it) is no decision: the run stays paused and asks again at the next `resume()`. It is never
  taken as a refusal. A held pause that the owner approves on the away return card is approved when the run asks it
  again.
- Edits outside the editable keys, or of the wrong type, are refused (`GraphStateError`); the run stays paused.
- An approver that raises refuses the dialog at once (the engine is never left waiting); the error reaches your
  script and the run stays paused.
- An approval covers the pause only. Every tool call of the steps after it keeps its own policy and dialogs.

While the dialog waits, CarlEgid's web interface shows it wherever the owner is, not only in the run's chat: a card
under the top bar (the graph, the step, the chat, the question, the state with long values clipped, a small form for
the editable keys, Approve or Reject with an optional reason) and a notice in the bell, both gone when the dialog is
answered, expires or is withdrawn. The SDK sends the JSON Schema of each editable key with the pause, so the card's
form checks an edit as the graph will (the graph checks it again). An approver that returns `None` leaves the pause to
that card. The card answers through the same permission endpoint, `allow_once` or `deny`, never an "always allow".

## CarlEgid steps

```python
turn_step("Explain {topic}", into="answer", options=None, new_chat=False)
recipe_step(recipe_text_or_path, into="result", params=None, project_folder=None, model=None, in_run_chat=False)
tool_step("search_code", {"query": "{topic}"}, into="found")
```

- `turn_step`: a turn in the run's chat (`new_chat=True`: a chat of its own); its answer's text goes into
  `state[into]`.
- `recipe_step`: a recipe run (`POST /api/recipes/run`): its turns, its checks in the sandbox, its retries, its
  sub-recipes' step cache. `state[into]` = `{outcome, conversation_id, attempts, checks, answer}`. A failing outcome
  (`failed`, `not_run`) is a value to route on, not an error. A recipe with checks or a project folder is for the
  owner only, as in the interface.
- `tool_step`: one tool of `carlegid mcp-serve` (`POST /api/mcp-serve/call`, owner only): the read-only tools, plus
  the ones `integrations.mcp_serve.allow_modifying` names. `state[into]` = `{ok, output, structured?, error_kind?}`;
  a refused or failed call is a value (`ok` false), not an error.
- A prompt, or a string value of `params` / `arguments`, may name state keys (`"Fix {task}"`; `{{` and `}}` for
  literal braces); or pass a function of the state.
- Their permission dialogs are answered like a session's: the options' `can_use_tool`, else their
  `permission_fallback` (`"ask"`, the default, leaves the dialog to the owner in CarlEgid's interface; `"deny"`
  refuses it, for unattended runs). A destructive action is never approved by a script.
- A CarlEgid call that does not complete (an engine error, a stream that ends before its result) raises `NodeError`:
  the run fails there, uncommitted, and `resume()` runs the step again.

## Limits

- The graph runs in one process, one step at a time (no parallel branches).
- A pause's dialog waits at most the engine's permission time-out (10 minutes) while the script is connected; after
  that the run stays paused until the next `resume()`.
- With `approver=None` no dialog opens, so the web card has nothing to show: give an approver that returns `None`
  (or `terminal_approver` with no terminal) to leave the decision to the web interface.
