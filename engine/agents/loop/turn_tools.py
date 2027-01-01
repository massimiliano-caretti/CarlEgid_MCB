"""
Tools that exist only inside one turn of the agent loop, behind settings that are OFF by default:

  run_helper  (agent.helper_tools, engine/tools/code/helpers.py)   helpers the agent writes and runs in the sandbox
  code_mode   (agent.code_mode, engine/tools/code/code_mode.py)   several read / search / test calls in one script

  run_skill   (agent.forked_skills, engine/tools/personal/skills.py)  skill folders marked `context: fork` / `agent:`
              run as a sub-agent (main-agent turns that offer delegate_task, coding or not; only when such skills exist)

  think       (agent.think_tool, engine/tools/orchestration/turn_control.py)  scratchpad for the reasoning of a model
              WITHOUT the thinking capability (auto: also size class small / medium, not lean, tools not fitted to a
              small context), in coding turns; the first turn of a chat that offers it gets THINK_NOTE (one sentence,
              a step note like the edit note)

offer_turn_tools() runs once, at the first request of the turn (engine/agents/loop/prompting.py, right after the
recall_context decision): the tool list is fixed from there, so the stable prefix of every later request of the turn
is byte-identical. None of these tools is in the registry: the tool selector, find_tools and the embeddings never
see them, and with their settings off nothing here changes what is sent to the model.

run_inner_call() is code mode's door into the loop: an inner call is checked against the tools OFFERED in this turn
(so computer access, plan mode, find_tools and the coding tool set apply), limited to read-only tools and run_tests,
then executed by the loop's own _run_tool_safely (restrictions, injection caution, path rules, permission dialog;
the destructive guard runs inside the tools) and recorded like a direct call in the audit log and the turn trace.
A run_tests record it produces is CarlEgid's own run and counts as verification evidence; the script's text never does.
InnerCalls is that door as code mode sees it (ctx.call_tool): the call itself, and for a program (agent.code_mode_programs,
engine/tools/code/code_program.py) the same refusal before anything runs, the resources a call writes (the tool and its
target paths: two writers of one resource run one after the other) and the chat's open approval dialogs (the program's
clock stops while one is open). With programs on, the first turn of a chat that offers code mode gets PROGRAM_NOTE.
"""

from __future__ import annotations

import logging
import time
from collections import OrderedDict

from engine.core.i18n import msg
from engine.core.ids import new_id
from engine.core.service_views import SettingsView
from engine.tools.framework.base import ToolResult

logger = logging.getLogger(__name__)

HELPER_TOOL = "run_helper"
CODE_MODE_TOOL = "code_mode"
SKILL_TOOL = "run_skill"
DELEGATE_TOOL = "delegate_task"
THINK_TOOL = "think"
# Not callable inside code mode even if read-only: they end the turn, enable tools, start sub-agents / protocols or
# change the turn's own state (the model calls them directly)
CODE_MODE_EXCLUDED = {CODE_MODE_TOOL, HELPER_TOOL, "find_tools", "ask_user", "load_instructions", "explore",
                      "delegate_task", "delegate_parallel", "update_todos", "update_working_memory", "start_debugging",
                      "recall_context", "remember", "forget", "team_task", "arena", "try_candidates", SKILL_TOOL,
                      THINK_TOOL}
CODE_MODE_EXTRA = {"run_tests"}         # not read-only (runs the project's tests in the sandbox) but a "test" call
THINK_NOTE = (
    "[Scratchpad] think(thought) is for your own reasoning between tool calls (what you learned, the cause, the next "
    "step and why): it changes nothing and answers \"Noted.\"; never call it twice in a row or instead of acting."
)
MAX_THINK_NOTED_CHATS = 256
_think_noted: OrderedDict[str, None] = OrderedDict()    # chats that already got THINK_NOTE (most recent last)
_program_noted: OrderedDict[str, None] = OrderedDict()  # chats that already got code_program.PROGRAM_NOTE


def think_tool_wanted(agent, config, services: SettingsView, fitted: bool = False) -> bool:
    """
    agent.think_tool for this turn: on, off, or auto = a model without the thinking capability (as the adaptive
    thinking of the loop detects it), of size class small or medium, in a turn that is not lean and whose tools were
    not `fitted` to a small context (engine/agents/tool_choice/tool_fit.py dropped tools so that the request fits the
    model's largest context: a definition and a note added after the fit could make the turn refused, D35).
    """
    from engine.coding.assist.model_profile import AUTO, MEDIUM, ON, SMALL, mode_setting, profile_of

    mode = mode_setting(agent, "think_tool")
    if mode != AUTO:
        return mode == ON
    if getattr(config, "lean", False) or fitted:
        return False
    from engine.llm.catalogue.model_families import thinking_supported
    if thinking_supported(config.model, getattr(services, "settings", None)):
        return False
    return profile_of(config.model, agent).size_class in (SMALL, MEDIUM)


def _first_think_offer(conversation_id: str, noted: OrderedDict | None = None) -> bool:
    """True the first time the think tool (or code mode's programs) is offered in this chat (its note goes once)."""
    noted = _think_noted if noted is None else noted
    key = conversation_id or ""
    first = key not in noted
    noted[key] = None
    noted.move_to_end(key)
    while len(noted) > MAX_THINK_NOTED_CHATS:
        noted.popitem(last=False)
    return first


def forget_think_notes() -> None:
    """Tests: no chat has been given THINK_NOTE (nor the programs note)."""
    _think_noted.clear()
    _program_noted.clear()


def offer_turn_tools(loop) -> None:
    """
    Adds run_helper / code_mode / think (coding turns whose tool set is not an allowlist) and run_skill to this turn's
    tools when their settings are on.
    Never raises.
    """
    offer_skill_tool(loop)
    try:
        from engine.agents.strategy.strategy_overrides import agent_of

        agent = agent_of(loop._services.settings)     # helper_tools / code_mode, or the model's override of the turn
        ctx = loop._ctx
        config = loop._config
        if not config.coding or ctx.plan_mode or not getattr(config.model, "has_tools", False) \
                or getattr(config, "fixed_tools", False):
            return
        added = False
        if getattr(agent, "helper_tools", False) is True and ctx.computer_access and not ctx.restricted \
                and HELPER_TOOL not in loop._tools:
            from engine.tools.code.helpers import RunHelperTool, reset_helpers
            reset_helpers(ctx)                         # the previous turn's helpers are gone
            loop._tools[HELPER_TOOL] = RunHelperTool(on_success=loop.successful_scripts.append,
                                                     max_helpers=int(getattr(agent, "helper_max_per_turn", 8) or 8))
            added = True
        if getattr(agent, "code_mode", False) is True and CODE_MODE_TOOL not in loop._tools:
            from engine.tools.code.code_mode import CodeModeTool

            ctx.call_tool = InnerCalls(loop)
            loop._tools[CODE_MODE_TOOL] = CodeModeTool()
            added = True
            if getattr(agent, "code_mode_programs", False) is True and _first_think_offer(ctx.conversation_id,
                                                                                          _program_noted):
                from engine.tools.code.code_program import PROGRAM_NOTE, max_seconds
                loop.add_note(PROGRAM_NOTE.format(seconds=max_seconds(agent)))   # once per chat, like THINK_NOTE
        fitted = getattr(ctx, "tool_budget", None) is not None          # tools fitted to a small context this turn
        if THINK_TOOL not in loop._tools and think_tool_wanted(agent, config, loop._services, fitted):
            from engine.tools.orchestration.turn_control import ThinkTool
            loop._tools[THINK_TOOL] = ThinkTool()
            permissions = getattr(loop._services, "permissions", None)
            if hasattr(permissions, "set_default_policy"):
                permissions.set_default_policy(THINK_TOOL, "auto")   # a settings.yaml without the entry: never a dialog
            added = True
            if _first_think_offer(ctx.conversation_id):
                loop.add_note(THINK_NOTE)                 # once per chat, with the first request that offers it
        if added:
            ctx.active_tools = list(loop._tools)
    except Exception as exc:
        logger.warning("Turn tools not offered: %s", exc)


def offer_skill_tool(loop) -> None:
    """
    run_skill for the main agent when skill folders that run as sub-agents exist (agent.forked_skills). Only in turns
    that already offer delegate_task: a custom agent's allowlist, an assistant's tools, the lean profile, a read-only
    or remote-channel turn that leave sub-agents out leave run_skill out too (restrict-only). Never raises.
    """
    try:
        ctx = loop._ctx
        if ctx.agent_label or ctx.plan_mode or ctx.restricted or SKILL_TOOL in loop._tools \
                or DELEGATE_TOOL not in loop._tools or not getattr(loop._config.model, "has_tools", False):
            return
        from engine.memory.agent_skills import forked_skills
        names = sorted(skill.name for skill in forked_skills(loop._services, ctx.project_root, ctx.restricted))
        if not names:
            return
        from engine.tools.personal.skills import RunSkillTool
        loop._tools[SKILL_TOOL] = RunSkillTool(names)
        ctx.active_tools = list(loop._tools)
    except Exception as exc:
        logger.warning("run_skill not offered: %s", exc)


class InnerCalls:
    """Code mode's door into the loop (ctx.call_tool; module docstring)."""

    def __init__(self, loop):
        self._loop = loop

    async def __call__(self, name: str, arguments: dict) -> ToolResult:
        return await run_inner_call(self._loop, name, arguments)

    def refusal(self, name: str) -> str:
        return inner_call_allowed(self._loop, name)

    def resources(self, name: str, arguments: dict) -> list[str] | None:
        """What the call writes: None for a read-only tool, else the tool itself and each target path it names."""
        tool = self._loop._tools.get(name)
        if tool is None or tool.read_only:
            return None
        keys = [f"tool:{name}"]                          # its own files (run_tests: the chat's one test report)
        try:
            from engine.tools.framework.call_paths import call_target_paths
            keys += [f"path:{path}" for path in call_target_paths(tool, arguments, self._loop._ctx)]
        except Exception as exc:                         # a malformed path: the tool's own lock still holds
            logger.debug("Targets of %s not resolved for the program's locks: %s", name, exc)
        return keys

    def waiting(self) -> int:
        """Approval dialogs of the chat open now (PermissionManager.waiting)."""
        waiting = getattr(getattr(self._loop._services, "permissions", None), "waiting", None)
        try:
            return len(waiting(self._loop._ctx.conversation_id)) if callable(waiting) else 0
        except Exception:
            return 0


def inner_call_allowed(loop, name: str) -> str:
    """"" when code mode may call this tool, else the reason (shown to the model)."""
    tool = loop._tools.get(name)
    if name in CODE_MODE_EXCLUDED or (tool is not None and not (tool.read_only or name in CODE_MODE_EXTRA)):
        return (f"{name} cannot be called inside code mode (only read / search / test tools): call it directly as a "
                "normal tool call")
    if tool is None:
        callable_names = sorted(n for n, t in loop._tools.items()
                                if n not in CODE_MODE_EXCLUDED and (t.read_only or n in CODE_MODE_EXTRA))
        return f"no tool named {name!r} in this turn. Callable inside code mode: {', '.join(callable_names)}"
    return ""


async def run_inner_call(loop, name: str, arguments: dict) -> ToolResult:
    """One tool call of a code-mode script, through the loop's normal permission path (see the module docstring)."""
    from engine.tools.code.code_mode import InnerCallRefused

    reason = inner_call_allowed(loop, name)
    if reason:
        raise InnerCallRefused(reason)
    if not isinstance(arguments, dict):
        raise InnerCallRefused("tool arguments must be keyword arguments")
    call = {"id": f"code-mode-{new_id()}", "name": name, "arguments": arguments}
    await loop._ctx.status(msg("Code mode: {name}", name=name))
    started = time.monotonic()
    result, denied = await loop._run_tool_safely(call)
    from engine.coding.verification.loop_hooks import mask_tool_output
    mask_tool_output(result)                             # secrets never given back, inside a batch too
    loop._record_audit(call, result, denied)
    try:
        loop._trace.tool(name, loop._public_arguments(call), result.ok, time.monotonic() - started,
                         len(result.output or ""), denied)
    except Exception as exc:
        logger.debug("Turn trace of an inner call not written: %s", exc)
    if name == "run_tests" and loop.verification is not None:
        from engine.coding.verification.loop_hooks import observe
        observe(loop, call, result)                      # the RunRecord of CarlEgid's own run (never the script text)
    return result
