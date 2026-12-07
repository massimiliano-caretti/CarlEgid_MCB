"""
Architect -> editor: one model describes the change, another one writes the edits (OFF by default).

Aider's measurements: a reasoning "architect" that describes the change + a coder "editor" that turns the description
into edits beat the single model in every pair tested (well-formed edits 67.6% -> 100% for QwQ + Qwen2.5-Coder); the
gain is ~0 for frontier models and two models rarely fit together on a small GPU. So it is adaptive and opt-in:

  agent.architect_editor   off (default: nothing changes, prompts byte-identical) | auto | on
  agent.editor_model       the editor; "" = the best installed coder-tuned model (model_profile.coder, ranked by the
                           dense-equivalent size like the escalation) other than the architect
  architect                agent.planner_model when set (today it only writes the initial analysis), else the turn's model

  on    every coding turn (not fast effort, not Plan first) whose two models differ
  auto  only when (a) the turn model's MEASURED edit-reject share on this machine (engine/coding/assist/edit_format.py
        EditStats, at least agent.edit_format_min_samples edits) is at least agent.architect_editor_reject_rate and
        the editor's own measured share (when measured) is lower, or (b) the residency policy says both models can
        stay loaded together (engine/llm/residency/residency.py can_coexist: no swapping at every step) and the editor was
        chosen explicitly or the architect is not itself a coder model

How it runs (engine/agents/loop/prompting.py _initial_analysis): the initial analysis becomes the architect's request
ARCHITECT_REQUEST (files, functions, the exact change, how to verify; no tools), written by the architect; then the
loop hands the turn to the editor (loop._adopt_model: tool schemas, window, thinking recomputed) with EDITOR_NOTE, and
the editor runs every step. If the architect writes nothing, the turn continues on its own model as before.
The decision is a "architect_editor" event of the run.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from engine.core.i18n import msg
from engine.core.service_views import ModelAccess, SettingsView

logger = logging.getLogger(__name__)

OFF, AUTO, ON = "off", "auto", "on"
OFF_VALUES = {"off", "false", "no", "none", "never", "disabled", "0", ""}

ARCHITECT_REQUEST = (
    "[Before using the tools] You are the ARCHITECT. Another model, the EDITOR, will make the edits from your "
    "description. Without calling tools, write (at most 350 words):\n"
    "1. Goal: what exactly the user wants.\n2. Files and functions to change (paths and names; what to read first if "
    "unsure).\n3. The exact change in each place: what to add, remove or replace (short code only where it helps).\n"
    "4. How to verify that it works (tests to run or write)."
)
EDITOR_NOTE = (
    "[Architect -> editor] The plan above was written by the architect model {architect}. You are the EDITOR: carry it "
    "out with the tools - read the files it names, make exactly those changes, run the tests. If the code contradicts "
    "the plan, follow the code and say so in your final answer."
)
ARCHITECT_PREDICT = 900
ARCHITECT_PREDICT_THINKING = 2000
MAX_PLAN_CHARS = 4000


def mode(settings: Any) -> str:
    """agent.architect_editor: off | auto | on (an unquoted YAML `off` arrives as False); the model's override wins."""
    from engine.agents.strategy.strategy_overrides import agent_of

    value = getattr(agent_of(settings), "architect_editor", OFF)
    if isinstance(value, bool):
        return ON if value else OFF
    text = str(value or "").strip().lower()
    if text in OFF_VALUES:
        return OFF
    return text if text in (AUTO, ON) else OFF


@dataclass
class ArchitectPlan:
    architect: Any            # ModelInfo
    editor: Any               # ModelInfo
    reason: str

    def as_dict(self) -> dict:
        return {"architect": self.architect.name, "editor": self.editor.name, "reason": self.reason}


def reject_rate(services: SettingsView, model_name: str, min_samples: int) -> float | None:
    """The measured share of rejected edits of the model on this machine (None below min_samples)."""
    try:
        from engine.coding.assist.edit_format import stats_for

        snapshot = stats_for(services).snapshot(model_name)
    except Exception:
        return None
    ok = sum(counts[0] for counts in snapshot.values())
    failed = sum(counts[1] for counts in snapshot.values())
    if ok + failed < max(1, min_samples):
        return None
    return failed / (ok + failed)


async def resolve_editor(services: ModelAccess, architect: Any) -> tuple[Any | None, bool]:
    """(editor model, chosen explicitly): agent.editor_model, or the best installed coder model other than the architect."""
    from engine.coding.assist.escalation import capability_score, is_language_model
    from engine.coding.assist.model_profile import profile_of

    agent = services.settings.agent
    name = str(getattr(agent, "editor_model", "") or "").strip()
    if name:
        info = await services.models.get(name)
        if info is None or not info.has_tools or info.name == architect.name:
            return None, True
        return info, True
    try:
        installed = await services.models.list_models()
    except Exception as exc:
        logger.debug("Editor candidates not listed: %s", exc)
        return None, False
    best, best_score = None, -1.0
    for model in installed or []:
        if getattr(model, "name", None) == architect.name or not is_language_model(model):
            continue
        profile = profile_of(model, agent)
        if not profile.coder:
            continue
        score = capability_score(profile)
        if score > best_score:
            best, best_score = model, score
    return best, False


_warned: set[tuple[str, str]] = set()


def _warn_no_editor(architect: str, configured: str) -> None:
    """architect_editor "on" with no editor (once per pair): no coder-named model installed, or the one named is
    missing, has no tools or is the architect itself."""
    if (architect, configured) in _warned:
        return
    _warned.add((architect, configured))
    logger.warning("architect_editor is on but %s: the turns of %s run on that model alone",
                   f"agent.editor_model {configured!r} is not usable" if configured else
                   "no coder model is installed (set agent.editor_model)", architect)


async def decide(services: ModelAccess, model: Any, *, coding: bool, fast: bool = False, plan_turn: bool = False) -> ArchitectPlan | None:
    """The pair for this turn, or None (off, not a coding turn, one model only, or auto found no reason). Never raises."""
    try:
        chosen = mode(services.settings)
        if chosen == OFF or not coding or fast or plan_turn or not getattr(model, "has_tools", False):
            return None
        agent = services.settings.agent
        planner_name = str(getattr(agent, "planner_model", "") or "").strip()
        architect = model
        if planner_name and planner_name != model.name:
            architect = await services.models.get(planner_name) or model
        editor, explicit = await resolve_editor(services, architect)
        if editor is None or editor.name == architect.name:
            if chosen == ON:                                  # asked for, yet nothing changes: say why (T29)
                _warn_no_editor(architect.name, str(getattr(agent, "editor_model", "") or ""))
            return None
        if chosen == ON:
            return ArchitectPlan(architect, editor, "architect_editor: on")
        min_samples = int(getattr(agent, "edit_format_min_samples", 8) or 8)
        threshold = float(getattr(agent, "architect_editor_reject_rate", 0.35) or 0.35)
        rate = reject_rate(services, model.name, min_samples)
        if rate is not None and rate >= threshold and editor.name != model.name:
            editor_rate = reject_rate(services, editor.name, min_samples)
            if editor_rate is None or editor_rate < rate:
                return ArchitectPlan(architect, editor, f"{model.name} had {rate:.0%} of its edits rejected "
                                                        f"(threshold {threshold:.0%})")
        from engine.coding.assist.model_profile import profile_of

        residency = getattr(services, "residency", None)
        if residency is not None and (explicit or not profile_of(architect, agent).coder):
            if await residency.can_coexist([architect.name, editor.name]) is True:
                return ArchitectPlan(architect, editor, "both models can stay loaded together")
        return None
    except Exception as exc:                                  # a help: never a reason to fail the turn
        logger.warning("Architect -> editor not decided: %s", exc)
        return None


async def hand_to_editor(loop: Any, plan: ArchitectPlan) -> None:
    """After the architect's description: the rest of the turn runs on the editor model."""
    loop._adopt_model(plan.editor)
    if loop.assist is not None:
        loop.assist.use_model(plan.editor)                   # model-gap help sized to the editor
    loop.add_note(EDITOR_NOTE.format(architect=plan.architect.name))
    loop._trace.event("architect_editor", f"{plan.architect.name} -> {plan.editor.name}: {plan.reason}", problem=False)
    if loop.task_recorder is not None:
        loop.task_recorder.decision("architect_editor", f"{plan.architect.name} -> {plan.editor.name}: {plan.reason}",
                                    **plan.as_dict())
    await loop._ctx.status(msg("The editor model {editor} carries out the plan of {architect}",
                               editor=plan.editor.name, architect=plan.architect.name))
