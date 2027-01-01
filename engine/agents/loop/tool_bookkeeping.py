"""
The bookkeeping of every tool call of the agentic loop (a mixin of ToolExecutionMixin, tools.py): tools enabled during
a turn, the audit log, edit outcomes, repeated actions, the snapshot before side effects, the long outputs folder and
the marking of external content for the injection guard.
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import nullcontext

from engine.agents.loop.common import COMMAND_SNAPSHOT_TOOLS, offered_tools
from engine.core.i18n import msg
from engine.security.guards.injection_guard import is_external_file
from engine.security.permissions.rule_sources import without_denied_tools
from engine.tools.framework.access_guard import unavailable_reason
from engine.tools.framework.base import Tool, ToolResult, saving_long_outputs
from engine.tools.framework.call_paths import call_target_paths

logger = logging.getLogger("engine.agents.loop.tools")

LONG_OUTPUTS_FOLDER = "outputs"          # <chat working folder>/scratch/outputs: full texts of shortened tool outputs


class ToolBookkeepingMixin:
    def _record_edit_outcome(self, name: str, result: ToolResult) -> None:
        """Per-model edit outcomes (edit_format.py): a fast-applied edit is a miss, a near-matched one has its own key."""
        from engine.coding.assist.edit_format import EDIT_STAT_TOOLS, NEAR_MATCH_OUTCOME, record_outcome
        if name in EDIT_STAT_TOOLS and self._config.coding:      # coding turns: the edits the format is about
            near = bool(result.ok) and bool(getattr(result, "near_matched", False))   # engine/tools/files/near_match.py
            ok = bool(result.ok) and not getattr(result, "fast_applied", None)       # merged by the apply model: a miss
            record_outcome(self._services, getattr(self._config.model, "name", ""), NEAR_MATCH_OUTCOME if near else name, ok)

    def _enable_tools(self, names: list[str], listing: str = "") -> str:
        """
        Enables more tools (requested with find_tools) for the following steps, respecting the computer access.
        In a turn fitted to a small context the definitions keep their size (engine/agents/tool_choice/tool_fit.py make_room):
        returns the find_tools result `listing` as the model must read it (tool_fit.fitted_listing; unchanged otherwise).
        """
        policy = self._project_policy()
        candidates = []
        for tool in offered_tools(self._services.tools.select(names, computer_access=self._ctx.computer_access),
                                         self._ctx):                  # a remote chat: its remote tools
            # The one availability policy of find_tools and of the run-time checks (access_guard.unavailable_reason):
            # computer access, a network user's limits, plan mode / read-only turn, the project's toolbox
            if unavailable_reason(tool, self._ctx, policy) is None and tool.name not in self._tools \
                    and tool.name not in getattr(self, "withheld_tools", ()):    # an artifact turn's rivals
                candidates.append(tool)
        candidates = without_denied_tools(self._services, self._ctx, candidates)    # the user's whole-tool deny rules
        budget = getattr(self._ctx, "tool_budget", None)
        removed: list = []
        refused: list = []
        if budget is None:
            for tool in candidates:
                self._tools[tool.name] = tool
        else:
            from engine.agents.tool_choice.tool_fit import make_room
            tools, removed, refused = make_room(list(self._tools.values()), candidates, budget,
                                                {name for name, _ in self.tool_log},
                                                getattr(self._config.model, "name", ""))
            self._tools.clear()
            self._tools.update((tool.name, tool) for tool in tools)
        self._ctx.active_tools = list(self._tools)
        if self._config.stream_to_user:
            # agent.stable_tool_set (off: nothing): this list is what the chat's next turn keeps (engine/agents/tool_choice/tool_stability.py)
            from engine.agents.tool_choice import tool_list_state, tool_stability
            tool_stability.remember(self._services.settings, self._ctx.conversation_id, list(self._tools),
                                    tool_list_state.of(getattr(self._services, "tool_selector", None)))
            if budget is not None:
                from engine.agents.tool_choice.tool_fit import remember_turn_tools
                remember_turn_tools(self._services, self._ctx.conversation_id, list(self._tools))
        selector = getattr(self._services, "tool_selector", None)
        if selector and hasattr(selector, "remember_enabled"):
            left_off = {tool.name for tool in refused}
            selector.remember_enabled(self._ctx.conversation_id, [name for name in names if name not in left_off])
        from engine.agents.tool_choice.tool_fit import fitted_listing
        return fitted_listing(listing, removed, refused)

    def _record_audit(self, call: dict, result: ToolResult, denied: bool) -> None:
        """Records the action in the audit log (an error of the log must not stop the agent)."""
        from engine.maintenance.audit_log import OUTCOME_DENIED, OUTCOME_ERROR, OUTCOME_OK

        outcome = OUTCOME_DENIED if denied else (OUTCOME_OK if result.ok else OUTCOME_ERROR)
        tool = self._tools.get(call["name"]) or self._hidden_tools.get(call["name"])
        try:
            summary = tool.audit_summary(result) if tool is not None else result.output
            from engine.agents.loop.rule_check import taken

            self._services.audit.record(call["name"], self._public_arguments(call), outcome, summary,
                                        self._ctx.conversation_id, self._ctx.user_id, self._config.agent_label,
                                        decided_by=taken(self, call))
        except Exception as exc:
            logger.warning("Audit log not updated: %s", exc)

    def _project_policy(self):
        """Preset / toolbox of the chat's project (engine/agents/tool_choice/toolbox.py); None = no restriction."""
        from engine.agents.tool_choice.toolbox import policy_for_conversation
        return policy_for_conversation(self._services, self._ctx.conversation_id)

    def _long_outputs(self, tool_name: str):
        """
        agent.save_long_outputs on: a tool output shortened by truncate() is saved in full in the chat's
        scratch/outputs folder (engine/tools/framework/base.py saving_long_outputs); off: a no-op context, outputs unchanged.
        """
        if getattr(self._services.settings.agent, "save_long_outputs", False) is not True:
            return nullcontext()
        def folder():
            from engine.coding.workspace.scratch import scratch_dir
            return scratch_dir(self._ctx) / LONG_OUTPUTS_FOLDER
        return saving_long_outputs(folder, tool_name)

    def _repeats_completed_action(self, call: dict) -> bool:
        """Repeat of a side-effecting action already done before an interruption (resume turns)."""
        return self._repeats_recorded(call, self.completed_actions)

    def _repeats_unknown_action(self, call: dict) -> bool:
        """Repeat of a side-effecting action that was running when the engine stopped (outcome unknown)."""
        return self._repeats_recorded(call, self.unknown_outcome_actions)

    def _repeats_recorded(self, call: dict, recorded: dict) -> bool:
        """
        The call is one of the recorded actions: the same arguments, or (agent.resume_equivalent_actions) the same
        action spelled differently, e.g. "./app.py" for "app.py" or git_push without the branch it pushed (T40).
        """
        if not recorded:
            return False
        from engine.agents.runs.task_store import action_key, action_signature, equivalent_actions, keys_of
        if action_signature(call["name"], call.get("arguments")) in recorded:
            return True
        keys = keys_of(recorded, call["name"]) if equivalent_actions(self._services.settings) else set()
        if not keys:
            return False
        tool = self._tools.get(call["name"]) or self._hidden_tools.get(call["name"]) \
            or self._services.tools.get(call["name"])
        return action_key(call["name"], call.get("arguments"), tool, self._ctx) in keys

    def _repeat_warning(self, call: dict, default: str) -> str:
        """Warning of the permission dialog for an action of an interrupted turn repeated exactly."""
        if self._repeats_unknown_action(call):
            return msg("Outcome unknown: this action was running when CarlEgid stopped. Check its effect before "
                       "repeating it: it may have been done already")
        if self._repeats_completed_action(call):
            return msg("This exact action was already done before the interruption: repeating it "
                       "may duplicate its effects")
        return default

    def _repeat_fields(self, call: dict, extra_fields: dict | None) -> dict | None:
        """The request's extra fields, marked when the call repeats an action of the interrupted turn (REPEAT_FIELD)."""
        if not (self._repeats_completed_action(call) or self._repeats_unknown_action(call)):
            return extra_fields
        from engine.security.permissions.permission_manager import REPEAT_FIELD
        return {**(extra_fields or {}), REPEAT_FIELD: True}

    async def _before_side_effect(self, call: dict, tool: Tool) -> None:
        """Right before a permitted call runs: durable pending record (crash-safe) and the commands snapshot."""
        if self.task_recorder is not None:
            self.task_recorder.side_effect_starting(call, tool)
        if tool.name in COMMAND_SNAPSHOT_TOOLS and not getattr(self, "_commands_snapshot_tried", False):
            self._commands_snapshot_tried = True                 # once per turn (the first command)
            try:
                from engine.coding.workspace.command_snapshot import snapshot_before_commands
                snapshot = await asyncio.to_thread(snapshot_before_commands, self._ctx)
                if snapshot and snapshot.get("skipped"):
                    self._commands_snapshot_note = snapshot.get("note") or ""   # one line in the command's result
                elif snapshot and self.task_recorder is not None:
                    self.task_recorder.decision("commands_snapshot", "project snapshot before the commands of the turn",
                                                ref=snapshot["ref"])
            except Exception as exc:                              # a help: never blocks the command
                logger.warning("Snapshot before the commands not taken: %s", exc)

    def _mark_external_content(self, tool: Tool, arguments: dict, result: ToolResult, guard) -> None:
        """Wraps content coming from outside in delimiters and flags the sentences that look like instructions."""
        external_file = False
        if tool.reads_external_files:
            paths = self._services.settings.paths
            workspaces, bases = [paths.workspace_dir / self._ctx.conversation_id], ()
            from engine.storage import media_home
            if media_home.governs(paths.data_dir):        # the chat's folders in its home's media folder
                workspaces.append(self._ctx.workspace)
                bases = tuple(media_home.chat_bases(paths.data_dir, "files"))
            is_guard_external = getattr(guard, "is_external_path", None)
            try:
                targets = call_target_paths(tool, arguments, self._ctx)      # args.path included
            except Exception as exc:                      # a malformed path: nothing to classify
                logger.debug("Paths of %s not resolved for the injection guard: %s", tool.name, exc)
                targets = []
            external_file = any(any(is_external_file(target, workspace, paths.files_dir, bases) for workspace in workspaces)
                                or bool(is_guard_external and is_guard_external(target)) for target in targets)
        was_suspicious = guard.suspicious
        result.output = guard.process_output(tool.name, tool.group, arguments, result.output, external_file, ok=result.ok)
        if guard.suspicious and not was_suspicious:
            logger.warning("Possible instruction injection in the result of %s (%s)", tool.name, guard.sources[-1])
