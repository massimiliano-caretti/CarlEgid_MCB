"""
Optional YaRN extension of the context (agent.yarn: auto | off, off by default).

When the context NEEDED (the prompt, or the manual choice of the model menu) exceeds the NATIVE context of a model
whose family documents YaRN (Qwen 2/2.5/3: factor up to 4), and the memory allows more than the native context,
the model is served by llama-server with --rope-scaling yarn (Ollama does not expose it reliably). Never when the
VRAM is the binding limit, never for vision models, and not when llama-server is missing (said so).

decide_yarn is the pure decision; YarnMixin holds the planner side (engine/llm/residency/memory_planner/ MemoryPlanner):
the models served with YaRN, kept in step with the llama-server backend and the context builder.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from typing import TYPE_CHECKING

from engine.core.i18n import msg
from engine.llm.context.context_builder import set_extended_context
from engine.llm.context.context_plan import round_context
from engine.llm.context.kv_cache import _info_value, architecture_of

if TYPE_CHECKING:
    from engine.llm.context.context_plan import ContextPlan
    from engine.llm.catalogue.model_registry import ModelInfo

logger = logging.getLogger(__name__)

YARN_MODES = ("auto", "off")
YARN_MAX_FACTOR = 4
# Families whose model cards document YaRN context extension (static, factor up to 4)
YARN_ARCHITECTURES = ("qwen2", "qwen2moe", "qwen3", "qwen3moe")


@dataclass
class YarnDecision:
    factor: int = 0                       # 0 = not extended
    num_ctx: int = 0
    native: int = 0
    note: str = ""                        # why not (or the quality warning when extended)


def yarn_supported(model_info: dict | None, family: str | None = None) -> bool:
    """A family that documents YaRN extension, and a model not already rope-scaled."""
    info = model_info or {}
    arch = (architecture_of(info) or family or "").lower()
    if arch not in YARN_ARCHITECTURES:
        return False
    scaling = str(_info_value(info, arch, "rope.scaling.type") or "").lower()
    return scaling in ("", "none") and not _info_value(info, arch, "rope.scaling.original_context_length")


def decide_yarn(*, mode: str, needed: int, native: int, memory_ctx: int, supported: bool, vision: bool,
                backend_available: bool) -> YarnDecision:
    """
    YaRN only when it is useful and possible: the context needed exceeds the native one, the family supports it,
    the memory allows more than the native context (the VRAM is not the binding limit) and llama-server exists.
    """
    if mode != "auto" or not native or needed <= native:
        return YarnDecision(native=native)
    if not supported or vision:
        return YarnDecision(native=native, note="unsupported")
    if memory_ctx <= native:
        return YarnDecision(native=native, note="memory")
    target = min(needed, memory_ctx, native * YARN_MAX_FACTOR)
    factor = min(YARN_MAX_FACTOR, math.ceil(target / native))
    if factor < 2:
        return YarnDecision(native=native)
    if not backend_available:
        return YarnDecision(native=native, note="no_backend")
    return YarnDecision(factor, min(round_context(target), native * factor), native, "extended")


def yarn_note(decision: YarnDecision) -> str:
    if decision.note == "extended":
        return msg("Extended with YaRN x{factor} through llama-server (native context {native}): the answers may be "
                   "a little less accurate", factor=decision.factor, native=decision.native)
    if decision.note == "no_backend":
        return msg("The model would need YaRN beyond its native context ({native}) but llama-server is not "
                   "available: not extended", native=decision.native)
    return ""


class YarnMixin:
    """
    The YaRN side of MemoryPlanner: uses its policy, yarn_backend, _yarn (model -> YarnDecision), _redecide and
    _remember (all set up by MemoryPlanner).
    """

    async def _apply_yarn(self, model: ModelInfo, options: dict, plan: ContextPlan | None, info: dict,
                          needed: int) -> bool:
        """
        Extends the context with YaRN when it is useful and possible (see decide_yarn). True when the decision was
        remembered here (extended, or needed but llama-server is missing): the caller then does not remember its own.
        """
        backend = self.yarn_backend
        native = model.context_length or 0
        if self.policy.yarn != "auto" or not native or needed <= native:
            self._drop_yarn(model.name)
            return False
        available = bool(backend is not None and backend.yarn_available(model.name))
        memory_ctx = plan.memory_ctx if plan is not None else 0
        decision = decide_yarn(mode=self.policy.yarn, needed=needed, native=native, memory_ctx=memory_ctx,
                               supported=yarn_supported(info, model.family), vision=model.has_vision,
                               backend_available=available)
        if not decision.factor:
            self._drop_yarn(model.name)
            if decision.note == "no_backend":
                self._remember(model.name, options["num_ctx"], plan.limit if plan else "native", plan=plan,
                               note=yarn_note(decision))
                logger.warning("%s needs %d tokens, beyond its native %d: YaRN needs llama-server, not available",
                               model.name, needed, native)
                return True
            return False
        options["num_ctx"] = decision.num_ctx
        self._yarn[model.name] = decision
        backend.set_yarn(model.name, decision.factor, decision.native, decision.num_ctx)
        set_extended_context(model.name, decision.native * decision.factor)
        self._remember(model.name, decision.num_ctx, "yarn", plan=plan, note=yarn_note(decision))
        logger.info("Context of %s extended with YaRN x%d to %d tokens (native %d) through llama-server",
                    model.name, decision.factor, decision.num_ctx, native)
        return True

    def _active_yarn(self, name: str) -> YarnDecision | None:
        """The YaRN extension of a model, if llama-server still serves it (a failure drops it: decided again)."""
        decision = self._yarn.get(name)
        if decision is None:
            return None
        backend = self.yarn_backend
        if backend is None or not backend.yarn_plan(name):
            self._yarn.pop(name, None)
            set_extended_context(name, None)
            self._redecide.add(name)
            return None
        return decision

    def _drop_yarn(self, name: str) -> None:
        if self._yarn.pop(name, None) is not None:
            set_extended_context(name, None)
            if self.yarn_backend is not None:
                self.yarn_backend.clear_yarn(name)
