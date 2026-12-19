"""
The CarlEgid steps of a graph (carlegid_sdk.graph): node actions that run a turn, a recipe or one tool in CarlEgid,
through the engine's HTTP API like every other SDK call. Nothing here approves anything: each tool call keeps its own
permission policy, and its dialogs are answered as in a session (the options' can_use_tool, else their fallback:
"ask" leaves the dialog to the owner in CarlEgid's interface, "deny" refuses it).

    turn_step(prompt, into="answer")                   a turn in the run's chat (new_chat=True: a chat of its own);
                                                       the answer's text goes into state[into]
    recipe_step(recipe, params=..., into="result")     a recipe run (POST /api/recipes/run: its turns, its checks in
                                                       the sandbox, its retries, its sub-recipes' step cache);
                                                       state[into] = {outcome, conversation_id, attempts, checks,
                                                       answer}; a failing outcome is a value the graph routes on, not
                                                       an error
    tool_step(name, arguments, into="found")           one tool of `carlegid mcp-serve` (POST /api/mcp-serve/call,
                                                       owner only: read-only tools unless integrations.mcp_serve
                                                       allows more by name) in the run's chat; state[into] =
                                                       {ok, output, structured?, error_kind?}

A prompt or a string value of params / arguments may name state keys: "Fix {task}" ({{ and }} for literal braces);
or give a function of the state. A step whose CarlEgid call does not complete (an engine error, a stream that ends
before its result) raises NodeError: the run fails there, uncommitted, and resume runs the step again.
"""

from __future__ import annotations

import os
import string
from pathlib import Path
from typing import Any, Callable

RECIPE_ROUTE = "/api/recipes/run"
TOOL_ROUTE = "/api/mcp-serve/call"
MAX_ANSWER_CHARS = 20_000


class NodeError(RuntimeError):
    """A CarlEgid step that did not complete (the run fails there; resume runs the step again)."""


class _StateKeys(dict):
    def __missing__(self, key: str) -> Any:
        raise NodeError(f"the template names {{{key}}}, which is not in the state")


def render(template: Any, state: Any) -> Any:
    """A template filled from the state: a callable gets the state, a string its {keys}; anything else as it is."""
    if callable(template):
        return template(state)
    if isinstance(template, str):
        values = state if isinstance(state, dict) else vars(state)
        return string.Formatter().vformat(template, (), _StateKeys(values))
    return template


def _values(template: Any, state: Any) -> dict:
    """params / arguments: a function's dict as it returns it, or a dict whose string values are templates."""
    values = template(state) if callable(template) else template
    if values is None:
        return {}
    if not isinstance(values, dict):
        raise NodeError(f"expected a dict of values, got {type(values).__name__}")
    if callable(template):                                 # its values are data (a plan may hold braces)
        return {str(key): value for key, value in values.items()}
    return {str(key): render(value, state) if isinstance(value, str) else value for key, value in values.items()}


def _options(ctx: Any, options: Any) -> Any:
    from carlegid_sdk.options import CarlEgidOptions

    return options or ctx.options or CarlEgidOptions()


# --------------------------------------------------------------------------- #
# A turn
# --------------------------------------------------------------------------- #

def turn_step(prompt: str | Callable[[Any], str], *, into: str, options: Any = None,
              new_chat: bool = False) -> Callable[..., Any]:
    async def turn(state: Any, ctx: Any) -> dict:
        from carlegid_sdk.session import CarlEgidClient

        chosen = _options(ctx, options)
        chat = None if new_chat else await ctx.conversation()
        async with CarlEgidClient(chosen.copy(resume=chat, continue_conversation=False),
                                  transport=ctx.transport) as client:
            result = await client.ask(str(render(prompt, state)))
        if result is None or result.is_error or result.interrupted:
            reason = getattr(result, "error", "") or ("interrupted" if getattr(result, "interrupted", False) else "")
            raise NodeError(f"the turn did not complete: {reason or 'no result'}")
        return {into: str(result.result or "")}

    turn.__name__ = f"turn_step_{into}"
    return turn


# --------------------------------------------------------------------------- #
# A recipe
# --------------------------------------------------------------------------- #

def _recipe_text(recipe: str | os.PathLike) -> str:
    """The recipe's YAML: a path to a .yaml / .yml file of this computer, or the text itself."""
    if isinstance(recipe, os.PathLike) or (isinstance(recipe, str) and "\n" not in recipe
                                            and recipe.lower().endswith((".yaml", ".yml"))):
        return Path(recipe).expanduser().read_text(encoding="utf-8")
    return str(recipe)


def recipe_step(recipe: str | os.PathLike, *, into: str, params: Any = None, project_folder: str | None = None,
                model: str | None = None, in_run_chat: bool = False, options: Any = None) -> Callable[..., Any]:
    text = _recipe_text(recipe)

    async def run_recipe(state: Any, ctx: Any) -> dict:
        from carlegid_sdk.graph_approval import answer_permission
        from carlegid_sdk.session import _events

        chosen = _options(ctx, options)
        folder = project_folder or chosen.cwd
        body = {"recipe": text, "params": _values(params, state),
                "conversation_id": await ctx.conversation() if in_run_chat else None,
                "project_folder": os.path.realpath(os.path.expanduser(folder)) if folder else None,
                "model": model or chosen.model}
        transport, result, answer, errors = ctx.transport, None, "", []
        async for event in _events(transport.stream, RECIPE_ROUTE, body):
            kind = event.get("type")
            if kind == "permission_request":
                await answer_permission(transport, chosen, event, body["conversation_id"])
            elif kind == "message_end" and isinstance(event.get("message"), dict):
                answer = str(event["message"].get("content") or "") or answer
            elif kind == "recipe_result":
                result = event
            elif kind == "error":
                errors.append(str(event.get("text") or ""))
        if result is None:
            raise NodeError(f"the recipe run ended without its result{': ' + errors[-1] if errors else ''}")
        checks = [{key: item.get(key) for key in ("command", "status", "exit_code")}
                  for item in result.get("checks") or [] if isinstance(item, dict)]
        return {into: {"outcome": str(result.get("outcome") or ""), "conversation_id": result.get("conversation_id"),
                       "attempts": int(result.get("attempts") or 0), "checks": checks,
                       "answer": answer[:MAX_ANSWER_CHARS]}}

    run_recipe.__name__ = f"recipe_step_{into}"
    return run_recipe


# --------------------------------------------------------------------------- #
# One tool
# --------------------------------------------------------------------------- #

def tool_step(name: str, arguments: Any = None, *, into: str, options: Any = None) -> Callable[..., Any]:
    async def call_tool(state: Any, ctx: Any) -> dict:
        from carlegid_sdk.graph_approval import answer_permission
        from carlegid_sdk.session import _events

        chosen = _options(ctx, options)
        chat = await ctx.conversation()
        body = {"conversation_id": chat, "name": name, "arguments": _values(arguments, state),
                "call_id": ctx.idempotency_key}
        transport, result, errors = ctx.transport, None, []
        async for event in _events(transport.stream, TOOL_ROUTE, body):
            kind = event.get("type")
            if kind == "permission_request":
                await answer_permission(transport, chosen, event, chat)
            elif kind == "tool_result":
                result = event
            elif kind == "error":
                errors.append(str(event.get("text") or ""))
        if result is None:
            raise NodeError(f"the call of {name} ended without its result{': ' + errors[-1] if errors else ''}")
        value = {"ok": bool(result.get("ok")), "output": str(result.get("output") or "")[:MAX_ANSWER_CHARS]}
        for key in ("structured", "error_kind"):
            if result.get(key) not in (None, ""):
                value[key] = result[key]
        return {into: value}

    call_tool.__name__ = f"tool_step_{name}"
    return call_tool
