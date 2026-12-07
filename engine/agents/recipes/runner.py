"""
A recipe run: turns in one chat, shell checks in the sandbox, retries while they fail.

  1. the recipe (rendered with its parameters) becomes the AGENT of every turn of the run (engine/agents/custom/
     turn.py): its instructions in a labelled prompt section, its extensions as a restrict-only tool allowlist, its
     model when installed, max_turns as a lower step budget. Permissions, confirmations and CarlEgid's verification
     of coding turns are the normal ones (a scheduled run is unattended: permission requests are denied unless the
     task granted the tool, as for every scheduled task);
  2. after the turn the retry.checks run one by one in the chat's sandbox (network off, never without isolation;
     the same screening as the Intent Contract command checks: a destructive command or one acting outside the
     project is not run, engine/coding/verification/intent_checks.py), from the open project or the chat's folder;
  3. a failed check -> the on_failure command (screened the same way) and a further turn in the SAME chat with the
     failures (goose starts a fresh conversation instead: keeping the chat lets the model see what it did), up to
     retry.max_retries; a check that could not run stops the retries (the result is "not verified", never "passed").
The stream is the one of the chat turns plus status lines for the checks and a final "recipe_result" event; when
the checks still fail at the end an "error" event closes it (the CLI exits with 1).

Sub-recipes (agent.recipe_sub_recipes, on; a recipe without sub_recipes runs exactly as above): before step 1 every
sub-recipe runs in order as a recipe of its own (its own new chat, its checks and retries, same project, model and
permissions), and the prompt's turn receives their final answers in a labelled block (fan-out, check each finding,
reduce). A sub-recipe that does not succeed stops the run. Each successful step is cached (step_cache.py): running
the same recipe with the same values again after an interruption or a failure reuses the finished steps, in the same
order with the same results; the cache goes away when the whole run ends well.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, AsyncIterator, Awaitable, Callable

from engine.agents.recipes.recipe import (SUB_RECIPES_OFF_NOTE, RecipeError, RenderedRecipe, SubRecipe,
                                          agent_definition, fill, parse_recipe, render)
from engine.agents.recipes.step_cache import StepCache, run_key, step_key
from engine.core import stream_events
from engine.core.service_views import ModelAccess
from engine.core.i18n import msg
from engine.core.service_views import SettingsView

logger = logging.getLogger(__name__)

PASSED, FAILED, NOT_RUN = "passed", "failed", "not_run"
NO_CHECKS = "no_checks"
MAX_OUTPUT_CHARS = 1500
MAX_STEP_RESULT_CHARS = 4000            # each sub-recipe's answer in the prompt's turn
RECIPES_DIR_NAME = "recipes"            # data/recipes: where sub-recipe files are looked up (owner only)
CheckRunner = Callable[[str, Path, float], Awaitable[tuple[int, str, str]]]
# Events of a sub-recipe's turns passed on to the caller of the run: its status lines and its permission dialogs (the
# CLI and the scheduler answer those from the run's stream; dropped, a sub-recipe would wait for an answer that cannot
# come and every permission would expire as a denial)
FORWARDED_STEP_EVENTS = ("status", "permission_request", "permission_resolved")


def check_context(services, conversation: dict, user_id: str | None, restricted: bool):
    """The ToolContext of the checks: the chat's folders and its open project (never for a network user)."""
    from engine.tools.framework.base import ToolContext

    async def ignore(event) -> None:
        return None

    folder = conversation.get("code_folder") if not restricted else None
    return ToolContext(conversation_id=conversation["id"], model_name="", services=services, emit=ignore,
                       computer_access=not restricted, user_id=user_id, restricted=restricted,
                       project_root=Path(folder) if folder else None)


def _tail(text: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    text = str(text or "").strip()
    return text if len(text) <= limit else "...\n" + text[-limit:]


async def run_command(command: str, context, timeout_s: float, runner: CheckRunner | None = None) -> dict[str, Any]:
    """One screened command in the sandbox: {command, status, exit_code, output, detail}."""
    from engine.coding.verification.intent_checks import SandboxUnavailable, sandbox_runner, screen_command

    root = context.code_root
    result: dict[str, Any] = {"command": command, "status": NOT_RUN, "exit_code": None, "output": "", "detail": ""}
    if context.restricted or not context.computer_access:
        result["detail"] = msg("Command `{command}` not run: it needs access to the computer", command=command[:120])
        return result
    problem = screen_command(command, context, root)
    if problem:
        result["detail"] = problem
        return result
    try:
        code, output, reason = await (runner or sandbox_runner(context))(command, root, timeout_s)
    except SandboxUnavailable:
        result["detail"] = msg("Command `{command}` not run: no sandbox isolation available", command=command[:120])
        return result
    except Exception as exc:                          # a broken check is reported, never a crash of the run
        logger.warning("Recipe check failed to start (%s): %s", command[:80], exc)
        result["detail"] = f"{type(exc).__name__}: {exc}"
        return result
    if reason == "timeout" or (code == -1 and str(output or "").startswith("Timed out")):
        # Killed by the time budget: "not run" (it proved nothing), never "failed" (metrics convention)
        result.update(exit_code=code, output=_tail(output),
                      detail=msg("Command `{command}` did not finish within {seconds} s", command=command[:120],
                                 seconds=int(timeout_s)))
        return result
    result.update(status=PASSED if code == 0 else FAILED, exit_code=code, output=_tail(output), detail=reason or "")
    return result


def retry_message(results: list[dict], attempt: int, attempts: int) -> str:
    """The message of the next turn: which checks failed and how (the model fixes, the checks run again)."""
    lines = [f"[Recipe checks failed after attempt {attempt} of {attempts}] The recipe's checks ran after your work "
             "and these failed:"]
    for item in results:
        if item["status"] != FAILED:
            continue
        lines.append(f"$ {item['command']}\n(exit code {item['exit_code']})")
        if item["output"]:
            lines.append(f"```\n{item['output']}\n```")
    lines.append("Fix the cause and finish the task; the checks run again after this turn.")
    return "\n".join(lines)


async def model_note(services: ModelAccess, definition, model: str | None) -> str:
    """
    Why the recipe's settings.goose_model does not run it ("" = it does, or the recipe names none). Without this line
    a goose recipe's cloud model (gpt-4o, claude-...) was dropped with a log line only: the user saw the run start on
    another model with no word about it (T34, 2026-12-01).
    """
    if not definition.model:
        return ""
    from engine.llm.catalogue.model_router import AUTO_MODEL

    if model and model != AUTO_MODEL and model != definition.model:     # the same model chosen: it does run it
        return msg("settings.goose_model {name} not used: the model chosen for this run is {model}",
                   name=definition.model, model=model)
    from engine.agents.custom.turn import agent_model

    if await agent_model(services, definition) is None:
        return msg("settings.goose_model {name} is not installed here or does not fit this computer: the chat's "
                   "model runs the recipe", name=definition.model)
    return ""


def _status_line(item: dict) -> str:
    if item["status"] == PASSED:
        return msg("Recipe check passed: {command}", command=item["command"][:120])
    if item["status"] == FAILED:
        return msg("Recipe check failed (exit code {code}): {command}", code=item["exit_code"], command=item["command"][:120])
    return item["detail"] or msg("Recipe check not run: {command}", command=item["command"][:120])



# --------------------------------------------------------------------------- #
# Sub-recipes: steps before the prompt's turn, cached per step
# --------------------------------------------------------------------------- #

def sub_recipes_enabled(settings) -> bool:
    return bool(getattr(getattr(settings, "agent", None), "recipe_sub_recipes", True))


def load_sub_recipe(sub: SubRecipe, services: SettingsView, restricted: bool):
    """The sub-recipe: inline, or a file of data/recipes (owner only, never outside that folder); RecipeError."""
    if sub.recipe is not None:
        return sub.recipe
    if restricted:
        raise RecipeError(msg("Sub-recipe {name}: recipe files are reserved for the owner of CarlEgid", name=sub.name))
    folder = (Path(services.settings.paths.data_dir) / RECIPES_DIR_NAME).resolve()
    target = (folder / sub.path).resolve()
    if not target.is_relative_to(folder) or target.suffix.lower() not in (".yaml", ".yml") or not target.is_file():
        raise RecipeError(msg("Sub-recipe {name}: no recipe file {path} in data/recipes", name=sub.name, path=sub.path))
    try:
        text = target.read_text(encoding="utf-8")
    except OSError as exc:
        raise RecipeError(msg("Sub-recipe {name}: {error}", name=sub.name, error=str(exc))) from exc
    return parse_recipe(text)


def last_answer(store, conversation_id: str) -> str:
    """The final answer of a chat: its last assistant message with text."""
    for message in reversed(store.list_messages(conversation_id) or []):
        if message.get("role") == "assistant" and str(message.get("content") or "").strip():
            return str(message["content"]).strip()
    return ""


def results_block(steps: list[dict]) -> str:
    """The sub-recipes' answers handed to the prompt's turn (in the declared order)."""
    parts = ["[Results of the sub-recipes, in order: use them for the task above]"]
    for step in steps:
        text = step["result"] or "(no answer)"
        if len(text) > MAX_STEP_RESULT_CHARS:
            text = text[:MAX_STEP_RESULT_CHARS].rstrip() + "\n[... cut]"
        parts.append(f"### {step['name']}: {step['title']}\n{text}")
    return "\n\n".join(parts)


async def _sub_steps(chat_runner, services, rendered: RenderedRecipe, cache: StepCache, state: dict,
                     run_options: dict) -> AsyncIterator[str]:
    """Runs (or reuses) every sub-recipe in order; fills state["steps"] and, on the first failure, state["failure"]."""
    subs = rendered.recipe.sub_recipes
    for index, sub in enumerate(subs):
        try:
            recipe = load_sub_recipe(sub, services, run_options["restricted"])
            sub_rendered = render(recipe, {key: fill(value, rendered.values) for key, value in sub.values.items()})
        except RecipeError as exc:
            state["failure"] = (sub.name, str(exc.args[0]))
            return
        key = step_key(index, sub.name, recipe.normalized_yaml(), sub_rendered.values)
        cached = cache.get(key)
        if cached is not None:
            state["steps"].append({**cached, "cached": True})
            yield stream_events.status(msg("Sub-recipe {name}: result reused from the previous run", name=sub.name)).to_sse()
            continue
        yield stream_events.status(msg("Sub-recipe {index} of {count}: {name}", index=index + 1, count=len(subs),
                                       name=sub.name)).to_sse()
        outcome, conversation_id = None, ""
        async for sse in run_recipe(chat_runner, services, sub_rendered, nested=True, **run_options):
            event = stream_events.from_sse(sse)
            if event.get("type") == "recipe_result":
                outcome, conversation_id = event.get("outcome"), event.get("conversation_id") or ""
            elif event.get("type") in FORWARDED_STEP_EVENTS:   # its turns stay in its own chat
                yield sse
        entry = {"name": sub.name, "title": recipe.title, "conversation_id": conversation_id, "outcome": outcome}
        if outcome not in (PASSED, NO_CHECKS):
            state["steps"].append({**entry, "result": "", "cached": False})
            state["failure"] = (sub.name, msg("result: {outcome}", outcome=outcome or "interrupted"))
            return
        entry["result"] = last_answer(services.conversations, conversation_id) if conversation_id else ""
        if conversation_id and not str(entry["result"] or "").strip():   # its chat answered nothing: never cached
            state["steps"].append({**entry, "cached": False})
            state["failure"] = (sub.name, msg("result: {outcome}", outcome="empty"))
            return
        cache.put(key, entry)
        state["steps"].append({**cache.get(key), "cached": False})


async def run_recipe(chat_runner, services, rendered: RenderedRecipe, *, user_id: str | None,
                     user_display_name: str | None = None, restricted: bool = False, conversation_id: str | None = None,
                     project_folder: Path | None = None, model: str | None = None, autonomous: bool = False,
                     language: str | None = None, check_runner: CheckRunner | None = None,
                     on_conversation: Callable[[str], None] | None = None, nested: bool = False) -> AsyncIterator[str]:
    """Runs the recipe; yields the SSE events (see the module docstring). nested: a sub-recipe's run."""
    from engine.agents.chat.runner import ChatTurnRequest

    from engine.agents.chat import interlocutors

    # its chat's space; a new chat in CarlEgid's (storage.chat_spaces: a recipe is the system's work)
    interlocutors.enter(services, conversation_id, user_id, interlocutors.CarlEgid)
    recipe = rendered.recipe
    definition = agent_definition(rendered, services.tools.all())
    store = services.conversations
    conversation = store.get_conversation(conversation_id) if conversation_id else None
    if conversation is not None and not store.belongs_to(conversation, user_id):
        conversation = None
    if conversation is None:
        conversation = store.create_conversation(title=f"📜 {recipe.title}"[:120], user_id=user_id, model=model)
    if project_folder is not None and not restricted:
        conversation = store.update_conversation(conversation["id"], code_folder=str(project_folder)) or conversation
    if on_conversation is not None:
        on_conversation(conversation["id"])
    yield stream_events.status(msg("Recipe: {title}", title=recipe.title)).to_sse()
    # what the recipe file asked and CarlEgid does not use (unknown keys, goose_provider, response...): only the web
    # page's validation showed it, so `carlegid run --recipe` and a scheduled run ran without a word about it (T34)
    for note in recipe.report:
        yield stream_events.status(note).to_sse()
    for note in definition.ignored:
        yield stream_events.status(note).to_sse()
    note = await model_note(services, definition, model)
    if note:
        yield stream_events.status(note).to_sse()

    message, cache, state = rendered.message, None, {"steps": [], "failure": None}
    if recipe.sub_recipes and nested:
        yield stream_events.status(msg("sub_recipes of a sub-recipe are not run (one level only)")).to_sse()
    elif recipe.sub_recipes and not sub_recipes_enabled(services.settings):
        yield stream_events.status(msg(SUB_RECIPES_OFF_NOTE)).to_sse()
    elif recipe.sub_recipes:
        cache = StepCache(services.settings.paths.data_dir,
                          run_key(recipe.normalized_yaml(), rendered.values, user_id, project_folder, model))
        run_options = {"user_id": user_id, "user_display_name": user_display_name, "restricted": restricted,
                       "project_folder": project_folder, "model": model, "autonomous": autonomous,
                       "language": language, "check_runner": check_runner, "on_conversation": on_conversation}
        async for sse in _sub_steps(chat_runner, services, rendered, cache, state, run_options):
            yield sse
        if state["failure"] is not None:
            name, detail = state["failure"]
            yield stream_events.StreamEvent("recipe_result", {
                "title": recipe.title, "conversation_id": conversation["id"], "attempts": 0, "outcome": FAILED,
                "checks": [], "steps": state["steps"], "failed_step": name}).to_sse()
            yield stream_events.error(msg("Sub-recipe {name} did not succeed ({detail}): the run stops. Run the recipe "
                                          "again with the same values to resume from the finished steps",
                                          name=name, detail=detail)).to_sse()
            return
        message = f"{message}\n\n{results_block(state['steps'])}"

    attempts = recipe.max_retries + 1
    outcome, results, attempt = None, [], 0
    for attempt in range(1, attempts + 1):
        request = ChatTurnRequest(conversation_id=conversation["id"], message=message, model=model, user_id=user_id,
                                  user_display_name=user_display_name, computer_access=not restricted,
                                  restricted=restricted, autonomous=autonomous, language=language,
                                  agent_definition=definition)
        errored = False
        async for sse in chat_runner.stream_turn(request):
            errored = errored or stream_events.from_sse(sse).get("type") == "error"
            yield sse
        if not recipe.checks:
            # a turn that ended in an error is never "done" without checks (review 2026-10-29)
            outcome = FAILED if errored else None
            break
        conversation = store.get_conversation(conversation["id"]) or conversation
        context = check_context(services, conversation, user_id, restricted)
        results = []
        for command in recipe.checks:
            item = await run_command(command, context, recipe.check_timeout_s, check_runner)
            results.append(item)
            yield stream_events.status(_status_line(item)).to_sse()
        if any(item["status"] == NOT_RUN for item in results):
            outcome = NOT_RUN                         # a check that cannot run never becomes "passed"
            break
        if all(item["status"] == PASSED for item in results):
            outcome = PASSED
            break
        outcome = FAILED
        if attempt < attempts:
            if recipe.on_failure:
                cleanup = await run_command(recipe.on_failure, context, recipe.check_timeout_s, check_runner)
                yield stream_events.status(msg("Recipe cleanup (on_failure): {state}",
                                               state=cleanup["status"] if cleanup["status"] != NOT_RUN
                                               else cleanup["detail"])).to_sse()
            message = retry_message(results, attempt, attempts)
    result = {"title": recipe.title, "conversation_id": conversation["id"], "attempts": attempt,
              "outcome": outcome or NO_CHECKS, "checks": results}
    if cache is not None:
        result["steps"] = state["steps"]
        if outcome in (None, PASSED):                 # the whole run ended well: nothing left to resume
            cache.clear()
    yield stream_events.StreamEvent("recipe_result", result).to_sse()
    if outcome == FAILED:
        yield stream_events.error(msg("Recipe checks still failing after {count} attempts", count=attempt)).to_sse()
    elif outcome == NOT_RUN:
        yield stream_events.error(msg("Recipe not verified: a check could not run")).to_sse()
