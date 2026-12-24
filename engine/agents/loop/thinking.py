"""
Adaptive thinking of the agentic loop (mixin of AgentLoop): the think flag of every request, decided per step
by engine/agents/loop/adaptive_thinking.py.
"""

from __future__ import annotations

from engine.agents.loop import adaptive_thinking, visual_check



class ThinkingMixin:
    """think flag of every request of the turn (state in AgentLoop.__init__)."""

    # ------------------------------------------------------------------ adaptive thinking

    def _think_mode(self) -> str | None:
        """always / never / adaptive (engine/agents/loop/adaptive_thinking.py); None: no thinking capability."""
        config = self._config
        from engine.llm.catalogue.model_families import thinking_supported
        from engine.agents.loop.dialect_hooks import thinking_off
        if thinking_off(self) and thinking_supported(config.model, getattr(self._services, "settings", None)):
            return adaptive_thinking.NEVER               # a tool dialect trained with thinking off (pi-adapted)
        return adaptive_thinking.think_mode(
            has_thinking=thinking_supported(config.model, getattr(self._services, "settings", None)), coding=config.coding, effort=getattr(self._ctx, "effort", "normal"),
            explicit_think=config.think and getattr(self._ctx, "effort", "normal") not in ("deep", "heavy"),
            adaptive_enabled=bool(self._agent_setting("adaptive_thinking", True)),
            fast_mode=bool(getattr(self._ctx, "fast_mode", False)),
            program=bool(getattr(config, "program", False) and self._agent_setting("program_request_thinking", True)))

    def _turn_think(self) -> bool | None:
        """think flag of the requests that are not steps (side questions, heavy-mode answers): the turn setting."""
        mode = self._think_mode()
        return None if mode is None else mode == adaptive_thinking.ALWAYS

    def _analysis_think(self) -> bool | None:
        """Initial analysis and requirements question: thinking also in adaptive mode."""
        mode = self._think_mode()
        return None if mode is None else mode in (adaptive_thinking.ALWAYS, adaptive_thinking.ADAPTIVE)

    def _step_think(self) -> bool | None:
        if getattr(self, "_think_budget_off", False):     # the step asked again after its thinking budget
            return False
        decision = self._think_decision
        return decision.think if decision is not None else self._turn_think()

    def _decide_think(self, first_step: bool) -> None:
        """The think flag of the next step, from what happened since the previous one (trace + activity line)."""
        mode = self._think_mode()
        resets = self.attempts.resets if self.attempts is not None else 0
        outcome = adaptive_thinking.StepOutcome(
            first_step=first_step, had_tool_calls=self._think_prev_calls,
            tools=list(self.tool_log[self._think_log_mark:]), strategy_reset=resets > self._think_resets_seen,
            no_progress=self._steps_without_progress > 0, quick_streak=self._think_quick_streak,
            repair_asked=visual_check.take_repair(self))
        self._think_log_mark, self._think_resets_seen = len(self.tool_log), resets
        decision = adaptive_thinking.decide(mode, outcome)
        # Thinking per role (agent.family_sampling on): the family's editor-step flag; planning steps keep thinking
        from engine.llm.catalogue.model_families import editor_thinking
        decision = adaptive_thinking.for_role(
            decision, outcome, editor_thinking(self._config.model, getattr(self._services, "settings", None)))
        if mode is not None and decision.think is not True:
            # The delegation step thinks (agent.delegation_step_thinking, off by default): a request option only
            from engine.agents.loop import delegation_thinking
            reason = delegation_thinking.wanted(self, first_step)
            if reason:
                decision = adaptive_thinking.ThinkDecision(True, f"delegation step: {reason}", decision.mode)
        if getattr(self, "desk_turn", None) is not None:     # a desktop request: its given steps (desk_turn.py)
            decision = self.desk_turn.think(self, decision, outcome)
        from engine.agents.loop import think_carry
        if decision.think is True and think_carry.spent(self):   # agent.think_budget_carry (off): budget passed twice
            decision = adaptive_thinking.ThinkDecision(False, "the thinking budget stopped this turn's steps too often",
                                                       decision.mode)
        self._think_decision = decision
        self._think_quick_streak = self._think_quick_streak + 1 if decision.think is False else 0
        if mode is None:
            return
        self.think_decisions.append(decision.as_trace())
        self._trace.event("think", f"think {'on' if decision.think else 'off'}: {decision.reason}", problem=False,
                          **decision.as_trace())
