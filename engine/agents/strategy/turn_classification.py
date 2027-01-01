"""
One record of how a chat turn was classified: the router, the difficulty estimate, the coding detection, the
instruction packs, the domain playbooks, the agents offered on demand and where each tool of the turn came from.

Six families of IT/EN rules decide parts of a turn (engine/llm/catalogue/model_router.py, engine/agents/strategy/difficulty.py,
engine/coding/turn/conversation_detection.py + task_detection.py, engine/agents/prompts/instruction_packs.py,
engine/domains/framework/playbooks.py, engine/domains/framework/on_demand.py). This module never changes what they decide: it reads
their results through one function each, derives the few turn-wide facts that depend on more than one of them, and
keeps everything in ONE TurnClassification that the chat runner fills as the turn is prepared:

  complex_task   from the difficulty decision and the router's reason (complex_task_of), never from which model
                 happens to answer: a model chosen by hand is not a reason to run the complex-task mode, the skill
                 search and the result verifier on every turn;
  coding         the coding detector's decision, or the keyword rules when the detector did not run (coding_of);
  playbook       a domain playbook and an agent offer never reach the same turn: when an agent is offered, the
                 playbook's method guide ("compute it with library X") would contradict the offer ("delegate it, do
                 not compute numbers yourself"), so the offer wins (without_offers);
  tools          the provenance of every tool of the turn: base (the mode's core set), keyword, semantic, sticky (kept
                 from the chat's earlier turns), turn (added by the turn itself: project, media, packs, plan...) and
                 the ones left out to fit a small context (fitted);
  gate           the Agent Gate's decision (engine/domains/framework/agent_gate.py): the tier (A certain, B probable,
                 C nothing), the chosen agent, whether CarlEgid delegates as the first move, the reasons; its token
                 ends the log line and is absent when the gate did not run (no delegation tool in the turn).

At the end of the preparation the record is written as ONE INFO line of engine.log per turn and as a
"turn_classification" decision on the Run page. Nothing here is sent to a model: prompts and tool schemas are
exactly what the classifiers decided.
"""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field
from typing import Any, Callable

from engine.core.service_views import SettingsView

logger = logging.getLogger(__name__)

DECISION = "turn_classification"           # name of the Run-page decision

# Router reasons (engine/llm/catalogue/model_router.py, engine/agents/chat/preparation.py) that judge the request itself as a
# multi-step task. The others ("simple request", "model already loaded", "chosen", "fast effort", a model not
# installed...) say nothing about the task.
COMPLEX_ROUTE_REASONS = frozenset({
    "attached files to process", "follow-up of a task in progress", "multi-step task", "detailed request",
    "judged complex", "in-depth answer",
})
# Difficulty reasons (engine/agents/strategy/difficulty.py REASONS) of a task that needs several steps
COMPLEX_DIFFICULTY_REASONS = frozenset({
    "code_change", "bug_fix", "multi_step", "detailed", "files", "follow_up_normal", "follow_up_deep",
    "multi_file_refactor", "large_change", "repeated_failures", "complex_code", "research", "complex_task",
})

# Provenance of a tool
BASE, KEYWORD, SEMANTIC, STICKY, TURN, FITTED = "base", "keyword", "semantic", "sticky", "turn", "fitted"
PROVENANCES = (BASE, KEYWORD, SEMANTIC, STICKY, TURN)


@dataclass
class TurnClassification:
    """How this turn was classified (filled by the chat runner while it prepares the turn)."""
    effort: str = ""
    effort_reason: str = ""                  # difficulty reason of the "auto" effort ("" = an explicit effort)
    effort_score: int | None = None
    model: str = ""
    route_reason: str = ""
    route_auto: bool = False
    escalated: str = ""                      # cause of a router escalation ("" = none)
    complex_task: bool = False
    kind: str = ""                           # the coding detector's kind ("" = it did not run: keyword rules)
    coding: bool = False
    plan: bool = False
    read_only: bool = False
    packs: list[str] = field(default_factory=list)
    playbooks: list[str] = field(default_factory=list)
    playbook_dropped: bool = False           # a playbook matched but an agent was offered (the offer wins)
    offers: list[str] = field(default_factory=list)
    gate_tier: str = ""                      # the Agent Gate's tier ("" = no gate record: no delegation tool)
    gate_agent: str = ""                     # its chosen agent (tier A)
    gate_auto: bool = False                  # CarlEgid delegates as the first move
    gate_sources: dict[str, str] = field(default_factory=dict)   # candidate -> source (mention, file, trigger...)
    gate_reasons: list[str] = field(default_factory=list)
    tools: dict[str, str] = field(default_factory=dict)    # name -> provenance (PROVENANCES)
    fitted_out: list[str] = field(default_factory=list)    # left out to fit a small context
    # The model's measured tool-call reliability on this machine (engine/llm/catalogue/tool_reliability.py; None =
    # not measured yet): reported, never a decision of this record
    tool_reliability: float | None = None

    def to_dict(self) -> dict:
        return asdict(self)

    def tool_counts(self) -> dict[str, int]:
        counts = {name: 0 for name in PROVENANCES}
        for source in self.tools.values():
            counts[source] = counts.get(source, 0) + 1
        return {name: count for name, count in counts.items() if count}

    def log_line(self) -> str:
        """The one INFO line of the turn (engine.log)."""
        counts = " ".join(f"{name}={count}" for name, count in self.tool_counts().items()) or "none"
        effort = self.effort + (f" ({self.effort_reason}, score {self.effort_score})" if self.effort_reason else "")
        route = f"{self.model} ({self.route_reason}{', auto' if self.route_auto else ''}" \
                f"{', escalated: ' + self.escalated if self.escalated else ''})"
        kind = self.kind or ("coding" if self.coding else "chat")
        playbooks = ",".join(self.playbooks) or "-"
        if self.playbook_dropped:
            playbooks += " (dropped: agent offered)"
        parts = [f"effort {effort}", f"route {route}", f"kind {kind}", f"complex {'yes' if self.complex_task else 'no'}",
                 f"packs {','.join(self.packs) or '-'}", f"playbooks {playbooks}", f"offers {','.join(self.offers) or '-'}",
                 f"tools {counts}"]
        if self.plan or self.read_only:
            parts.append("plan" if self.plan else "read-only")
        if self.fitted_out:
            parts.append(f"fitted out {len(self.fitted_out)} ({','.join(self.fitted_out)})")
        if self.tool_reliability is not None:
            parts.append(f"tool-reliability {self.tool_reliability:.2f}")
        if self.gate_tier:                               # the Agent Gate's token, last; absent when the gate did not run
            gate = self.gate_tier + (f" {self.gate_agent}" if self.gate_agent else "") + (" auto" if self.gate_auto else "")
            parts.append(f"gate {gate}" + (f" ({'; '.join(self.gate_reasons)})" if self.gate_reasons else ""))
        return "Turn classification: " + "; ".join(parts)


# --------------------------------------------------------------------------- #
# Derived facts
# --------------------------------------------------------------------------- #

def complex_task_of(fast: bool, deep: bool, routing: dict | None, difficulty: Any = None) -> bool:
    """
    The turn is a complex task (complex-task mode of the prompt, skill search, result verification): never with the
    fast effort; always with deep / heavy; otherwise when the router's reason ("auto" model) or the difficulty reason
    ("auto" effort) judged the request as a multi-step task. The model that answers plays no part: a model chosen by
    hand with an explicit normal effort is a normal turn.
    """
    if fast:
        return False
    if deep:
        return True
    routing = routing or {}
    if routing.get("escalated") or str(routing.get("reason") or "") in COMPLEX_ROUTE_REASONS:
        return True
    return difficulty is not None and str(getattr(difficulty, "reason", "") or "") in COMPLEX_DIFFICULTY_REASONS


def coding_of(turn_kind: Any, user_text: str, project_open: bool, has_tools: bool,
              keyword_rules: Callable[..., bool] | None = None) -> bool:
    """
    The coding decision of the turn: the coding detector's (engine/coding/turn/conversation_detection.py) when it ran,
    otherwise the keyword rules (engine/coding/task_detection.is_coding_request, or the `keyword_rules` given). A
    model without tools never codes.
    """
    if not has_tools:
        return False
    if turn_kind is not None:
        return bool(turn_kind.coding)
    if keyword_rules is None:
        from engine.coding.turn.task_detection import is_coding_request as keyword_rules
    return bool(keyword_rules(user_text, project_open=project_open))


def without_offers(playbook_section: str, offers_note: str) -> str:
    """The playbook section of the turn, or "" when the turn offers an agent (never both: the offer wins)."""
    return "" if offers_note and playbook_section else playbook_section


def _tool_reliability(services: SettingsView, model: str) -> float | None:
    """The measured tool-call reliability of the turn's model (None when not measured; never raises)."""
    try:
        from engine.llm.catalogue.tool_reliability import tool_call_reliability
        return tool_call_reliability(model, services)
    except Exception as exc:                 # a reader of a statistic: never a reason to fail the turn
        logger.debug("Tool-call reliability of %s not read: %s", model, exc)
        return None


# --------------------------------------------------------------------------- #
# The record of a turn
# --------------------------------------------------------------------------- #

def begin(effort: str, difficulty: Any, routing: dict | None, complex_task: bool) -> TurnClassification:
    routing = routing or {}
    return TurnClassification(
        effort=effort or "", effort_reason=str(getattr(difficulty, "reason", "") or ""),
        effort_score=getattr(difficulty, "score", None), model=str(routing.get("model") or ""),
        route_reason=str(routing.get("reason") or ""), route_auto=bool(routing.get("auto")),
        escalated=str(routing.get("escalated") or ""), complex_task=complex_task)


def tool_provenance(selected: dict[str, str] | None, tools: list) -> dict[str, str]:
    """{tool: provenance} of the turn's tools: what the selector recorded, TURN for the tools the turn added."""
    selected = selected or {}
    return {tool.name: selected.get(tool.name, TURN) for tool in tools}


def finish(classification: TurnClassification, *, kind: str = "", coding: bool = False, plan: bool = False,
           read_only: bool = False, packs: list | None = None, playbooks: list | None = None,
           playbook_dropped: bool = False, offers: list | None = None, selected: dict[str, str] | None = None,
           tools_before_fit: list | None = None, tools: list | None = None, recorder: Any = None,
           services: SettingsView | None = None, gate: Any = None) -> TurnClassification:
    """
    Completes the record once the turn's tools are final; logs it (one INFO line) and records it on the Run page.
    services: given, the model's measured tool-call reliability joins the record (a reader of the store, never a change).
    gate: the Agent Gate's record of the turn (None = the turn had no delegation tool).
    """
    tools = list(tools or [])
    if services is not None and classification.model:
        classification.tool_reliability = _tool_reliability(services, classification.model)
    if gate is not None:
        classification.gate_tier, classification.gate_agent = str(gate.tier), str(gate.chosen or "")
        classification.gate_auto, classification.gate_reasons = bool(gate.auto), list(gate.reasons)
        classification.gate_sources = dict(gate.sources)
    classification.kind, classification.coding = kind or "", bool(coding)
    classification.plan, classification.read_only = bool(plan), bool(read_only)
    classification.packs = [str(getattr(pack, "name", pack)) for pack in packs or []]
    classification.playbooks = [str(name) for name in playbooks or []]
    classification.playbook_dropped = bool(playbook_dropped)
    classification.offers = [str(getattr(offer, "name", offer)) for offer in offers or []]
    classification.tools = tool_provenance(selected, tools)
    kept = {tool.name for tool in tools}
    classification.fitted_out = [tool.name for tool in tools_before_fit or [] if tool.name not in kept]
    logger.info("%s", classification.log_line())
    if recorder is not None:
        try:
            data = classification.to_dict()
            data["turn_kind"] = data.pop("kind")          # "kind" is the event's own field on the Run page
            recorder.decision(DECISION, classification.log_line(), **data)
        except Exception as exc:                 # the Run page is a help: never a reason to fail the turn
            logger.debug("Turn classification not recorded: %s", exc)
    return classification
