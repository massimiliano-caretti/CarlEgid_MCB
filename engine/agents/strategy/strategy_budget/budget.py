"""TurnBudget: what a turn may still afford from its measured speeds."""

from __future__ import annotations

import time
from typing import Any, Callable

from engine.agents.strategy.speed_identity import plain

from engine.agents.strategy.strategy_budget.common import (
    LABELS,
    MODE_AUTO,
    NODE_SCORING_S,
    NO_CHANGE_ACTIONS,
    SCORING_S,
    SHARE,
    SIMPLE_WORDS,
    logger,
)
from engine.agents.strategy.strategy_budget import common as _common_module   # patched names: read at call time
from engine.agents.strategy.strategy_budget.speeds import Speeds
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.agents.strategy.strategy_budget.speeds import SpeedStore


def simple_task(text: str, score: int | None = None, action: str | None = None) -> str:
    """Why the task is simple ("" = it is not): the Intent Contract needs no change, a low score or short request."""
    if action in NO_CHANGE_ACTIONS:
        return f"the request asks to {action}, not to change code"
    if score is not None:
        return f"simple task (difficulty score {score})" if score <= 0 else ""
    from engine.agents.strategy.difficulty import request_features
    f = request_features(text or "")
    if (f["words"] <= SIMPLE_WORDS and f["files"] <= 1 and f["steps"] <= 1 and not f["large_change"]
            and not f["wide_scope"] and not f["failure_words"] and not f["research"]):
        return f"simple task ({f['words']} words, {f['files']} file named)"
    return ""


def split_budget(steps: int, seconds: float, attempts: int) -> tuple[int, int, float]:
    """
    One attempt's budget shared by `attempts` attempts (best_of_n_budget split, F113b): (attempts, steps each, seconds
    each), never more in total than the single attempt's steps and seconds. Fewer attempts when the steps do not allow
    one each; (1, steps, seconds) when no split is possible (the single attempt as it is).
    """
    steps, seconds = max(0, int(steps or 0)), max(0.0, float(seconds or 0))
    count = max(1, int(attempts or 1))
    if steps:
        count = min(count, steps)
    if count < 2:
        return 1, steps, seconds
    return count, steps // count, seconds / count


# --------------------------------------------------------------------------- #
# The budget of one turn
# --------------------------------------------------------------------------- #

class _CallObserver:
    """Turn trace observer: every model call feeds the store; the turn totals feed finish_turn."""

    def __init__(self, budget: "TurnBudget"):
        self.budget = budget
        self.steps = 0
        self.model_s = 0.0
        self.first_prompt = 0
        # steps of another model (an escalation, architect -> editor): the turn totals mix two models, so
        # finish_turn records no turn profile for it (review 2026-10-29)
        self.other_model_steps = 0

    def on_trace_call(self, summary: dict) -> None:
        if summary.get("error"):
            return
        durations = summary.get("durations_ns") or {}
        prompt_s = (durations.get("prompt_eval_duration") or 0) / 1e9
        eval_s = (durations.get("eval_duration") or 0) / 1e9
        prompt_tokens, eval_tokens = int(summary.get("prompt_eval_count") or 0), int(summary.get("eval_count") or 0)
        step = summary.get("kind", "step") == "step"
        if step:
            self.steps += 1
            if self.steps == 1:
                self.first_prompt = prompt_tokens
        self.model_s += (durations.get("total_duration") or 0) / 1e9 or (prompt_s + eval_s)
        model = str(summary.get("model") or self.budget.model)
        model = self.budget.model if plain(model) == plain(self.budget.model) else model     # its identity
        if step and model != self.budget.model:
            self.other_model_steps += 1
        new_tokens = summary.get("prefill_new_tokens")
        self.budget.store.record_call(model, self.budget.machine, prompt_tokens, prompt_s, eval_tokens, eval_s,
                                      step=step and model == self.budget.model,
                                      new_prompt_tokens=int(new_tokens) if isinstance(new_tokens, int) else None,
                                      load_s=(durations.get("load_duration") or 0) / 1e9)

    def on_trace_event(self, kind: str, text: str, problem: bool, data: dict) -> None:
        return None


class TurnBudget:
    """The estimator of one turn (loop.strategy_budget). Inactive = every gate returns today's decision."""

    def __init__(self, *, store: SpeedStore, model: str, machine: str, mode: str, budget_s: float,
                 budget_source: str, started: float, max_steps: int = 0, text: str = "", score: int | None = None,
                 clock: Callable[[], float] = time.monotonic, cold_prefill: bool = False):
        self.store, self.model, self.machine, self.mode = store, model, machine, mode
        self.budget_s, self.budget_source = float(budget_s or 0), budget_source
        self.started, self.max_steps, self.text, self.score = started, int(max_steps or 0), text, score
        self.clock = clock
        self.cold_prefill = cold_prefill            # performance.cold_prefill_stats: uncached reading speed
        # Measured at the START of the turn: the first turns of a model only measure (nothing changes)
        self.measured = Speeds.from_entry(store.entry(model, machine), cold_prefill) is not None
        self.decisions: list[dict] = []
        self.trace = None
        self.recorder = None
        self.loop = None
        self.observer = _CallObserver(self)

    @property
    def active(self) -> bool:
        return self.mode == MODE_AUTO and self.measured and self.budget_s > 0

    def speeds(self, model: str | None = None) -> Speeds | None:
        """The latest measurements of the turn's model, or of `model` (this turn's calls included)."""
        return Speeds.from_entry(self.store.entry(model or self.model, self.machine), self.cold_prefill)

    def remaining(self) -> float:
        return max(0.0, self.budget_s - (self.clock() - self.started))

    def _simple(self, after_loop: bool = False) -> str:
        loop = self.loop
        intent = getattr(loop, "intent", None) if loop is not None else None
        why = simple_task(self.text, self.score, getattr(intent, "action", None))
        if not why and after_loop and loop is not None:
            steps = int(getattr(loop, "steps", 0) or 0)
            files = len(getattr(loop, "modified_files", None) or [])
            if 0 < steps <= _common_module.SIMPLE_TURN_STEPS and files <= 1:
                why = f"simple task (done in {steps} steps, {files} file changed)"
        return why

    # ------------------------------------------------------------------ recording
    def _record(self, strategy: str, action: str, text: str, est_s: float | None = None,
                left_s: float | None = None, **extra: Any) -> None:
        decision = {"strategy": strategy, "action": action, "text": text,
                    "est_s": None if est_s is None else round(est_s, 1),
                    "left_s": None if left_s is None else round(left_s, 1), "share": SHARE, **extra}
        self.decisions.append(decision)
        logger.info("Adaptive strategies: %s", text)
        if self.trace is not None:
            try:
                self.trace.event("strategy_budget", text, problem=False, strategy=strategy, action=action,
                                 est_s=decision["est_s"], left_s=decision["left_s"], share=SHARE)
            except Exception as exc:
                logger.debug("Strategy decision not traced: %s", exc)
        if self.recorder is not None:
            try:
                speeds = self.speeds()
                self.recorder.set_part("strategy_budget", {
                    "budget_s": round(self.budget_s), "budget_source": self.budget_source, "model": self.model,
                    "speeds": speeds.describe() if speeds else None, "decisions": list(self.decisions)})
            except Exception as exc:
                logger.debug("Strategy decision not recorded: %s", exc)

    def _over(self, strategy: str, est: float, left: float, prefix: str = "") -> str:
        label = prefix or f"{LABELS.get(strategy, strategy)} skipped"
        return f"{label}: est. {est:.0f} s > {SHARE:.0%} of {left:.0f} s left"

    def _fits(self, strategy: str, est: float, left: float) -> str:
        return f"{LABELS.get(strategy, strategy)} kept: est. {est:.0f} s <= {SHARE:.0%} of {left:.0f} s left"

    # ------------------------------------------------------------------ gates
    def best_of_n(self, count: int, *, attempt_s: float, turn_steps: int, why: str, mode: str) -> int:
        """Attempts of best-of-N (the turn's own included) after the estimate: never more than `count`."""
        if not self.active or count < 2:
            return count
        speeds = self.speeds()
        if speeds is None:
            return count
        simple = self._simple(after_loop=True) if why == "effort" and mode != "on" else ""
        if simple:
            self._record("best_of_n", "skipped", f"best-of-N skipped: {simple}")
            return 1
        per_attempt = max(float(attempt_s or 0), speeds.run_s(turn_steps or speeds.turn_steps)) + SCORING_S
        left = self.remaining()
        allowance = SHARE * left
        estimate = (count - 1) * per_attempt
        fitting = 1 + int(allowance // per_attempt) if per_attempt > 0 else count
        result = max(1, min(count, fitting))
        if result >= count:
            self._record("best_of_n", "kept", self._fits("best_of_n", estimate, left), est_s=estimate, left_s=left,
                         attempts=count)
        elif result >= 2:
            self._record("best_of_n", "reduced", self._over("best_of_n", estimate, left,
                                                            f"best-of-N reduced to {result} attempts"),
                         est_s=estimate, left_s=left, attempts=result)
        else:
            self._record("best_of_n", "skipped", self._over("best_of_n", estimate, left), est_s=estimate, left_s=left)
        return result

    def arena(self, attempts: int, *, turn_steps: int = 0) -> int:
        """Attempts of an arena after the estimate (each one is a full agent run plus its tests); 0 = skip it."""
        if not self.active or attempts < 1:
            return attempts
        speeds = self.speeds()
        if speeds is None:
            return attempts
        per_attempt = speeds.run_s(turn_steps or speeds.turn_steps) + SCORING_S
        left = self.remaining()
        allowance = SHARE * left
        estimate = attempts * per_attempt
        fitting = int(allowance // per_attempt) if per_attempt > 0 else attempts
        result = max(0, min(attempts, fitting))
        if result >= attempts:
            self._record("arena", "kept", self._fits("arena", estimate, left), est_s=estimate, left_s=left, attempts=attempts)
        elif result >= 2:
            self._record("arena", "reduced", self._over("arena", estimate, left, f"arena reduced to {result} attempts"),
                         est_s=estimate, left_s=left, attempts=result)
        else:
            self._record("arena", "skipped", self._over("arena", estimate, left), est_s=estimate, left_s=left)
            result = 0
        return result

    def tree_search(self, nodes: int, *, steps: int) -> int:
        """Expansions of the tree search after the estimate: never more than `nodes` (0 = skipped)."""
        if not self.active or nodes < 1:
            return nodes
        speeds = self.speeds()
        if speeds is None:
            return nodes
        per_node = speeds.run_s(steps) + NODE_SCORING_S
        left = self.remaining()
        estimate = nodes * per_node
        result = max(0, min(nodes, int(SHARE * left // per_node)))
        if result >= nodes:
            self._record("tree_search", "kept", self._fits("tree_search", estimate, left), est_s=estimate, left_s=left,
                         nodes=nodes)
        elif result >= 1:
            self._record("tree_search", "reduced", self._over("tree_search", estimate, left,
                                                              f"tree search reduced to {result} expansions"),
                         est_s=estimate, left_s=left, nodes=result)
        else:
            self._record("tree_search", "skipped", self._over("tree_search", estimate, left), est_s=estimate,
                         left_s=left)
        return result

    def agentless(self, samples: int, max_s: float) -> bool:
        """The safe mode runs (before the loop): its cost must leave the time the agent loop itself needs."""
        if not self.active:
            return True
        speeds = self.speeds()
        if speeds is None:
            return True
        # Only a request that changes nothing skips it for simplicity: a short bug report ("fix the off-by-one in
        # calc.py") is exactly where the safe mode helps small models, so it is judged on its cost alone
        action = getattr(getattr(self.loop, "intent", None), "action", None) if getattr(self, "loop", None) else None
        if action in NO_CHANGE_ACTIONS:
            self._record("agentless", "skipped", f"safe mode skipped: the request changes nothing ({action})")
            return False
        per_sample = speeds.agentless_s(1)
        estimate = min(speeds.agentless_s(samples), max(0.0, float(max_s or 0)) + per_sample)
        loop_steps = min(self.max_steps, speeds.turn_steps) if self.max_steps else speeds.turn_steps
        reserve = speeds.run_s(loop_steps)
        left = max(0.0, self.remaining() - reserve)
        if estimate > SHARE * left:
            self._record("agentless", "skipped", self._over("agentless", estimate, left)
                         + f" after the agent loop's {reserve:.0f} s", est_s=estimate, left_s=left)
            return False
        self._record("agentless", "kept", self._fits("agentless", estimate, left), est_s=estimate, left_s=left)
        return True

    def heavy_gate(self, step: str, estimate_s: float | None) -> str:
        """
        Verification session (thorough): "" = the heavy step runs as today; else the reason it is skipped. Only
        "mutation" and "full_suite" ask; an unknown estimate changes nothing.
        """
        if not self.active or estimate_s is None or estimate_s <= 0:
            return ""
        left = self.remaining()
        if estimate_s > SHARE * left:
            text = self._over(step, float(estimate_s), left)
            self._record(step, "skipped", text, est_s=float(estimate_s), left_s=left)
            return text
        self._record(step, "kept", self._fits(step, float(estimate_s), left), est_s=float(estimate_s), left_s=left)
        return ""

    def escalation(self, target: str, prompt_tokens: int, steps_left: int) -> str:
        """
        Escalation to a bigger model (performance.cost_aware_escalation): "" = it may go ahead, else why not. The rest
        of the turn on `target` is predicted from ITS measured speeds: its load, a first read of the current prompt
        from scratch and the steps left (at most its learned steps per turn) x its step cost. Above the time left in
        the turn's budget it is skipped. Unmeasured target, no budget or "off" mode: "" (today's behaviour).
        """
        if self.mode != MODE_AUTO or self.budget_s <= 0:
            return ""
        speeds = self.speeds(target)
        if speeds is None:
            return ""
        steps = max(1.0, min(float(max(1, steps_left)), speeds.turn_steps))
        estimate = (speeds.load_s or 0.0) + max(0, prompt_tokens) / speeds.prefill_tps + steps * speeds.step_s()
        left = self.remaining()
        if estimate > left:
            text = f"escalation to {target} skipped: est. {estimate:.0f} s > {left:.0f} s left"
            self._record("escalation", "skipped", text, est_s=estimate, left_s=left, model=target)
            return text
        self._record("escalation", "kept", f"escalation to {target} kept: est. {estimate:.0f} s <= {left:.0f} s left",
                     est_s=estimate, left_s=left, model=target)
        return ""

    def record_agentless(self, seconds: float, samples: int) -> None:
        """Measured cost of a safe-mode run (per sample): the next estimate uses it."""
        if seconds > 0 and samples > 0:
            self.store.record_strategy(self.model, self.machine, "agentless_per_sample", seconds / samples)
