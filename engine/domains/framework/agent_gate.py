"""
The Agent Gate: ONE deterministic decision per turn (and per delegated run) about the agents.

Before the gate, the agent decision was spread over four places: the on-demand matching offered candidates
(on_demand.py), the turn note argued for them, and two loop-time checks (harness_delegation.py,
capability_check.py) re-derived "which agent" from the note's text and the user's words. The traces showed the result:
the offer was right in every corpus case and the hand-off was the weak link (0 spontaneous delegate_task calls in
every trace). The gate owns the decision end to end; the model is never a router.

One GateRecord per turn, built once before the first request (for_turn) and kept on the turn's DelegationTurn
(`delegation.gate`), read at loop time by everyone (record_of, offers_of): the candidates with their sources, the
tier, the chosen agent, the reasons, the guards and a model hint. A delegated run gets its own record for its helper
agents (open_run). The log says it in the turn's one "Turn classification" line (engine/agents/strategy/turn_classification.py);
the Run page keeps it as the "agent_gate" decision.

Candidates and their sources (on_demand.py matching, unchanged: mention, named in words, file, topic, trigger,
similarity, autonomous), plus `learned` (a miss the user taught, see below) and, at loop time, `claim` (an agent the
model claimed to use).

Tiers (rules first, in this order; the first that holds decides):
  A  certain. One of: an explicit request ("usa l'agente di...", "ask the physics agent", "@name") that names ONE
     known agent, or an explicit request for "an agent" when exactly one fits; a file whose format is owned by
     exactly ONE agent; a strong trigger (two distinct triggers, or a phrase) owned by exactly one agent when the
     request asks for something the agent OWNS (a computed result, a document, a device action: an imperative of the
     request or a result word, never an explanation) and the agent produces results with its own tools; a second
     false claim naming an agent (loop time, capability_check.review_claim). "Exactly one" counts the agents matched
     by a deterministic source (a name, a file, a topic, a trigger): the probable tail (similarity, learned,
     autonomous) never blocks a certain match. With agent.gate_auto_delegate CarlEgid delegates a match certain
     enough (gate_certainty.py: agent.gate_auto_certainty; never a network user, never a coding turn for a non-coding
     agent) as the FIRST move (harness_delegation.schedule: the model's own tool path), the model answers from the
     report. Guards that keep a certain match at tier B: a trivial or very short request (fewer than
     MIN_REQUEST_WORDS words), a simple read the agent's own main-loop tool answers (its main_keywords: the request
     stays in the main loop), plan mode, an autonomous turn, fixed tools, a remote channel, a network user (only
     agents opened to them; never a built-in specialist), the harness off, an agent whose required dependency is
     missing on this computer, a false positive the user taught, and at loop time: one per turn, a delegated run, a
     model without tools.
  B  probable: several candidates, a similarity-only match, a trigger without an owned result, a certain match
     held back by a guard. The offer in the turn note, the directive line when the request is explicit
     (agent.agent_request_directive), and the loop's harness fallbacks (an explicit request the model ignores, a
     second false claim) as before.
  C  nothing offered: the prompt is byte-identical to a turn without agents.
"Playbook or offer, never both" (review B6): the gate's offers drop the domain playbook of the turn
(turn_classification.without_offers); a tier-C turn keeps its playbook.

Sub-agents: a delegated run whose agent declares helpers (DomainAgent.can_call, engine/agents/delegation/helpers.py)
gets the same record for its task against ITS helpers (deterministic sources only, no embeddings), tier A/B by the
same rules, the first move the same way. Depth at most 2 (a helper never delegates), never the caller (helpers_for
leaves the caller out of the run's enum; a run never delegates to itself), and at most agent.gate_helper_budget helper
calls per run (0 = no cap). The helpers' own delegate_task enum stays as it is: it is fixed per run, not per turn.

Learning from use, per user, deterministic (gate_learning.py; a small table like the "not a code word" marks of the
turn kind, removed with the account):
  miss            the user explicitly asks for an agent right after a turn that did not delegate: (the strong terms
                  of that earlier request, the agent) is recorded; later, a request sharing enough of those terms
                  gets the agent as a `learned` candidate (never above tier B on its own);
  false positive  a thumbs-down on an answer of a turn CarlEgid delegated by itself: (the request's terms, the
                  agent) is recorded; later, a certain match of that agent on such terms is demoted to tier B.
Nothing of this reaches the model: the prompts of a turn are the ones the offers decide.

Optional LLM tie-break (agent.gate_tie_break: on; off by default): a tier-B turn with 2-3 candidates, when the
chat's resident model is fast by its MEASURED speeds (strategy_budget.SpeedStore), asks it ONE short continuation of
the turn's own first request (same prefix, warm cache; never a separate cold call) to name the agent among the
listed ones; a single name becomes the first move. Anything else changes nothing.

Model hint: the model a delegated run should use, from the measured tool-call reliability of the installed models
(engine/llm/catalogue/tool_reliability.py, imported lazily: absent = no hint).
This module holds the rules and the turn's decision; the tie-break, the delegated runs' helper gate and the feedback
hook in gate_moves.py, the per-user marks in gate_learning.py, the certainty of an automatic move in gate_certainty.py.
With agent.gate_auto_delegate off (the default) every prompt is byte-identical to the offers alone (only logged).
"""

from __future__ import annotations

import copy
import logging
import re
from dataclasses import asdict, dataclass, field
from statistics import median
from typing import Any

from engine.domains.framework import gate_certainty, offer_order, on_demand
from engine.domains.framework.on_demand import (
    DELEGATION_TOOLS, MAX_OFFERS, R_AUTONOMOUS, R_FILE, R_MENTION, R_NAMED, R_SIMILARITY,
    R_TRIGGER, Candidate, Decision, Offer,
)
from engine.core.service_views import GateTurn, ModelAccess, SettingsView

logger = logging.getLogger(__name__)

TIER_A, TIER_B, TIER_C = "A", "B", "C"
R_LEARNED, R_CLAIM = "learned", "claim"
PROBABLE_SOURCES = frozenset({R_SIMILARITY, R_LEARNED, R_AUTONOMOUS})   # the tail that never blocks a certain match
DECISION = "agent_gate"                   # the Run-page decision
SCOPE_TURN, SCOPE_RUN = "turn", "run"
MIN_REQUEST_WORDS = 4                     # a shorter request is never certain
TIE_BREAK_ON, TIE_BREAK_OFF = "on", "off"
FIRST_MOVE_NOTE = (
    "[System note] CarlEgid delegated this request to the {agent} agent as the first step (the {tool} call above): "
    "the request clearly belongs to it. Answer the user from its result: report what the agent did and found, do "
    "not redo the work yourself and do not claim anything the result does not show."
)
# Multilingual user-text data: a request for a result an agent produces (a computed value, a document, an action)
RESULT_WORDS = re.compile(
    r"\b(?:calcol\w+|comput\w+|determin\w+|risolv\w+|solv\w+|stim\w+|estimat\w+|verific\w+|check\w*|convert\w+|"
    r"quant[oaie]|how (?:many|much|long|far|fast)|what is the|what's the|qual (?:è|e') (?:il|la|lo)|misur\w+|"
    r"measur\w+|disegn\w+|draw\w*|plot\w*|grafic\w+|graph\w*|genera\w*|generat\w+|crea\w*|creat\w+|scriv\w+|writ\w+|"
    r"prepar\w+|produc\w+|analizz\w+|analy[sz]\w+|simul\w+|progett\w+|design\w*|dimension\w+|size\b|"
    r"accend\w+|spegn\w+|turn (?:on|off)|switch (?:on|off)|imposta\w*|set the|avvia\w*|start the|apri|open the|"
    r"chiudi|close the|invia|send|traduc\w+|translat\w+|trasform\w+|esport\w+|export\w*|import\w*)\b",
    re.IGNORECASE,
)


@dataclass
class GateRecord:
    """The agent decision of one turn (or of one delegated run: scope "run")."""
    scope: str = SCOPE_TURN
    candidates: list[Offer] = field(default_factory=list)   # what the note lists, strongest first (capped)
    builtin: str = ""                        # a built-in specialist named with "@" (the only agent of the turn)
    explicit: bool = False                   # the request explicitly asks for an agent
    tier: str = TIER_C
    chosen: str = ""                         # the tier-A agent ("" otherwise)
    reasons: list[str] = field(default_factory=list)
    guards: list[str] = field(default_factory=list)         # why a certain match stays at tier B
    learned: list[str] = field(default_factory=list)        # candidates added by the user's misses
    demoted: list[str] = field(default_factory=list)        # agents demoted by the user's false positives
    model_hint: str | None = None
    auto: bool = False                       # CarlEgid delegates as the first move (agent.gate_auto_delegate)
    certainty: float | None = None           # of a tier-A match with auto delegation on (gate_certainty.py)

    @property
    def names(self) -> list[str]:
        return [offer.name for offer in self.candidates]

    @property
    def sources(self) -> dict[str, str]:
        return {offer.name: offer.reason for offer in self.candidates}

    def listed(self, include_builtin: bool = False) -> list[str]:
        """The agents the turn note lists under "Agents available" (the built-in specialist of a mention aside)."""
        if self.builtin:
            return [self.builtin] if include_builtin else []
        return self.names

    def to_dict(self) -> dict:
        data = asdict(self)
        data["candidates"] = [offer.to_dict() for offer in self.candidates]
        return data

    def summary(self) -> str:
        """The gate part of the turn's log line: "A mathematics auto (explicit request)", "B (trigger)", "C"."""
        if self.tier == TIER_C:
            return TIER_C
        text = self.tier + (f" {self.chosen}" if self.chosen else "") + (" auto" if self.auto else "")
        return text + (f" ({'; '.join(self.reasons)})" if self.reasons else "")


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #

def _agent_settings(settings: Any) -> Any:
    return getattr(settings, "agent", None)


def auto_delegate_enabled(settings: Any) -> bool:
    return bool(getattr(_agent_settings(settings), "gate_auto_delegate", False))


def learning_enabled(settings: Any) -> bool:
    return bool(getattr(_agent_settings(settings), "gate_learning", True))


def tie_break_mode(settings: Any) -> str:
    value = getattr(_agent_settings(settings), "gate_tie_break", TIE_BREAK_OFF)
    if isinstance(value, bool):
        return TIE_BREAK_ON if value else TIE_BREAK_OFF
    return TIE_BREAK_ON if str(value or "").strip().lower() in (TIE_BREAK_ON, "true", "yes", "1") else TIE_BREAK_OFF


def helper_budget(settings: Any) -> int:
    try:
        return max(0, int(getattr(_agent_settings(settings), "gate_helper_budget", 3) or 0))
    except (TypeError, ValueError):
        return 3


# --------------------------------------------------------------------------- #
# Candidates (the matching rules of on_demand.py: mention, named, file, topic, trigger, similarity)
# --------------------------------------------------------------------------- #

async def gather(services: ModelAccess, candidates: list[Candidate], text: str, files: list[str] | None = None,
                 reference_texts: list[str] | None = None, max_offers: int = MAX_OFFERS,
                 topics: list[str] | None = None, context: str = "", similarity: bool = True) -> Decision:
    """
    Which candidates this request matches, strongest reasons first (on_demand.py explains each rule). topics: the
    playbook topics found in the request (and its context); context: the previous user messages read with a message
    that only asks for an agent (triggers and similarity read both, a name is read from the message alone).
    """
    decision = Decision()
    if not candidates:
        return decision
    names = [str(name).lower() for name in (files or []) if name] + on_demand.file_names_in(text)
    wanted = on_demand.mentioned(text)
    # An agent named with "@" is the user's choice: it is the only offer of the turn (no file, trigger or similarity
    # offer competes with it, no embedding is computed)
    for candidate in candidates:
        if wanted and wanted == candidate.name and candidate.kind != "custom":
            decision.offered = [Offer(candidate.name, candidate.kind, R_MENTION, f"@{wanted}",
                                      summary=candidate.summary or candidate.description)]
            return decision
    found: dict[str, Offer] = {}
    by_name = {c.name: c for c in candidates}
    for name in on_demand.named_candidates(text, candidates):
        candidate = by_name[name]
        found[name] = Offer(name, candidate.kind, R_NAMED, "named in words",
                            summary=candidate.summary or candidate.description)
    for name in on_demand.topic_candidates(list(topics or []), candidates):
        if name not in found:
            candidate = by_name[name]
            found[name] = Offer(name, candidate.kind, on_demand.R_TOPIC, "topic of the request",
                                summary=candidate.summary or candidate.description)
    read = f"{text}\n{context}" if context else text
    for candidate in candidates:
        if candidate.name in found:
            continue
        summary = candidate.summary or candidate.description
        matched_file = on_demand.file_match(candidate, names)
        if matched_file:
            found[candidate.name] = Offer(candidate.name, candidate.kind, R_FILE, matched_file, summary=summary)
            continue
        hits = on_demand.trigger_hits(candidate, read)
        if hits:
            found[candidate.name] = Offer(candidate.name, candidate.kind, R_TRIGGER, hits[0], summary=summary,
                                          strength=len(hits))
    rest = [c for c in candidates if c.name not in found and on_demand._texts_of(c)]
    rule = on_demand.SimilarityRule.of(getattr(services, "settings", None))
    if rest and similarity and not rule.too_short(read):
        scores, reference = await on_demand.similarity_scores(services, read, rest, list(reference_texts or []))
        decision.scores = {k: round(v, 3) for k, v in scores.items()}
        decision.reference = median(reference) if reference else None
        if reference:
            similar = on_demand.similarity_offers(rule, rest, scores, reference, decision)
            for offer in similar:
                found[offer.name] = offer
    ordered = offer_order.ordered(list(found.values()), text, context, files, candidates)  # his words first
    decision.offered = ordered[:max_offers]
    return decision


def add_learned(decision: Decision, candidates: list[Candidate], learned: list[str], max_offers: int = MAX_OFFERS) -> list[str]:
    """The user's recorded misses add their agents as candidates (after the matched ones, within the cap)."""
    added = []
    by_name = {c.name: c for c in candidates}
    for name in learned:
        if name in by_name and name not in decision.names and len(decision.offered) < max_offers:
            candidate = by_name[name]
            decision.offered.append(Offer(name, candidate.kind, R_LEARNED, "learned from the user's requests",
                                          summary=candidate.summary or candidate.description))
            added.append(name)
    return added


# --------------------------------------------------------------------------- #
# Tiers
# --------------------------------------------------------------------------- #

def single_owner_file(offer: Offer, candidates: list[Candidate], names: list[str]) -> bool:
    """A file offer whose file matches the rules of no other candidate (the format belongs to one agent)."""
    if offer.reason != R_FILE:
        return False
    return not any(c.name != offer.name and on_demand.file_match(c, names) == offer.detail for c in candidates)


def strong_trigger(offer: Offer) -> bool:
    """Two distinct triggers, or a trigger phrase of several words."""
    return offer.reason == R_TRIGGER and (offer.strength >= 2 or len(str(offer.detail or "").split()) >= 2)


def producing_agent(name: str) -> bool:
    """A domain agent that computes or produces results with tools of its own (a custom agent never is)."""
    from engine.domains.framework.registry import get

    agent = get(name)
    return agent is not None and bool(agent.agent_tools)


def asks_owned_result(text: str, action: str) -> bool:
    """The request asks for something to be produced or acted on (never an explanation)."""
    from engine.agents.intent.detectors import ACT_OUTSIDE, CREATE, EXPLAIN, MODIFY

    if action == EXPLAIN:
        return False
    return action in (CREATE, MODIFY, ACT_OUTSIDE) or bool(RESULT_WORDS.search(text or ""))


def main_loop_request(name: str, text: str) -> bool:
    """A simple read the agent's own keyword-only main-loop tool answers without delegating (its main_keywords)."""
    from engine.domains.framework.registry import get

    agent = get(name)
    if agent is None or not agent.main_keywords:
        return False
    try:
        return bool(re.search(agent.main_keywords, (text or "").lower(), re.IGNORECASE))
    except re.error:
        return False


def usable_now(name: str, settings: Any) -> bool:
    """No REQUIRED dependency of the agent is known to be missing (cached probes only: nothing started here)."""
    from engine.domains.framework.dependencies import check
    from engine.domains.framework.registry import get

    agent = get(name)
    if agent is None or not agent.dependencies:
        return True
    try:
        return not any(not status.installed and not status.dependency.optional
                       for status in check(agent.dependencies, settings, cached_only=True))
    except Exception as exc:                          # a probe that fails is not a reason to hold the turn
        logger.debug("Agent gate: dependencies of %s not read: %s", name, exc)
        return True


def request_words(text: str) -> int:
    return len(re.findall(r"\w+", on_demand.MENTION.sub(" ", text or "")))


def turn_guards(request: Any, settings: Any, name: str, text: str, builtin: bool, demoted: list[str]) -> list[str]:
    """The guards that keep a certain match at tier B (every one that applies, in a fixed order)."""
    from engine.agents.loop.harness_delegation import enabled as harness_enabled

    guards = []
    if request_words(text) < MIN_REQUEST_WORDS:
        guards.append("short request")
    if main_loop_request(name, text):
        guards.append("simple read of the main loop")
    if getattr(request, "plan_mode", False):
        guards.append("plan mode")
    if getattr(request, "autonomous", False):
        guards.append("autonomous turn")
    if getattr(request, "fixed_tools", None) is not None:
        guards.append("fixed tools")
    if getattr(request, "channel", None):
        guards.append("remote channel")
    if builtin and getattr(request, "restricted", False):
        guards.append("network user")
    if not harness_enabled(settings):
        guards.append("harness delegation off")
    if not usable_now(name, settings):
        guards.append("missing dependency")
    if name in demoted:
        guards.append("user's false positive")
    return guards


def certain(decision: Decision, candidates: list[Candidate], text: str, names: list[str], explicit: bool,
            action: str) -> tuple[str, str]:
    """(agent, reason) of a certain match, or ("", "")."""
    from engine.agents.intent.detectors import EXPLAIN

    offered = decision.offered
    asked = [o.name for o in offered if o.reason in (R_MENTION, R_NAMED)]
    if explicit and len(asked) == 1:
        return asked[0], "explicit request"
    # The probable tail (similarity, learned, autonomous) never blocks a certain match: only another agent matched by a
    # deterministic source (a name, a file, a topic, a trigger) does
    strong = [o for o in offered if o.reason not in PROBABLE_SOURCES]
    if explicit and not asked and len(strong) == 1:
        return strong[0].name, "explicit request, one agent fits"
    if explicit or len(strong) != 1 or strong[0] is not offered[0]:
        return "", ""
    offer = strong[0]
    if single_owner_file(offer, candidates, names) and action != EXPLAIN:
        return offer.name, f"file {offer.detail} owned by one agent"
    if strong_trigger(offer) and producing_agent(offer.name) and asks_owned_result(text, action):
        return offer.name, f"owned result (trigger {offer.detail})"
    return "", ""


def classify(record: GateRecord, decision: Decision, candidates: list[Candidate], text: str, names: list[str],
             explicit: bool, action: str, request: Any, settings: Any) -> GateRecord:
    """Fills tier, chosen, reasons, guards and auto of a record whose candidates are decided."""
    record.candidates = list(decision.offered)
    record.explicit = explicit
    if not record.candidates:
        record.tier = TIER_C
        return record
    agent, reason = certain(decision, candidates, text, names, explicit, action)
    if agent:
        record.guards = turn_guards(request, settings, agent, text, bool(record.builtin), record.demoted)
        record.reasons.append(reason)
        if record.guards:
            record.tier = TIER_B
            record.reasons.append("held: " + ", ".join(record.guards))
        else:
            record.tier, record.chosen = TIER_A, agent
            record.auto = auto_delegate_enabled(settings) and gate_certainty.auto_allowed(record, request, settings)
        return record
    record.tier = TIER_B
    kinds = ",".join(sorted({o.reason for o in record.candidates}))
    record.reasons.append(f"several candidates: {kinds}" if len(record.candidates) > 1 else f"{kinds} only")
    return record


def model_hint(agent: str, services: SettingsView | None = None, chat_model: str = "") -> str | None:
    """
    The model a run of the agent should use by its MEASURED tool-call reliability (engine/llm/catalogue/tool_reliability.py
    preferred_run_model: the agent's preferred models and the chat's; None = keep today's choice, or no catalogue).
    """
    try:
        from engine.llm.catalogue.tool_reliability import preferred_run_model
    except Exception:
        return None
    try:
        from engine.domains.framework.registry import get

        spec = get(agent)
        models = [*(spec.models if spec is not None else ()), *([chat_model] if chat_model else [])]
        return preferred_run_model(agent, models, chat_model=chat_model or None, services=services)
    except Exception as exc:
        logger.debug("Agent gate: model hint of %s not read: %s", agent, exc)
        return None


# --------------------------------------------------------------------------- #
# The turn (called by on_demand.for_turn, once before the first request)
# --------------------------------------------------------------------------- #

def record_gate(recorder: Any, record: GateRecord) -> None:
    if recorder is None:
        return
    try:
        recorder.decision(DECISION, f"agent gate: tier {record.summary()}", **record.to_dict())
    except Exception as exc:                          # the Run page is a help: never a reason to fail the turn
        logger.debug("Agent gate decision not recorded: %s", exc)


def _mark_tools(tools: list) -> list:
    """The delegation tools of the turn marked as never dropped to fit a small context (a copy carries the mark)."""
    from engine.agents.tool_choice.tool_fit import keep_when_fitted

    return [keep_when_fitted(copy.copy(tool)) if tool.name in DELEGATION_TOOLS else tool for tool in tools]


def _keep(delegation: Any, record: GateRecord, decision: Decision) -> None:
    """The record on the turn's DelegationTurn: `gate` for the loop, `gate_tier` for the delegation-step thinking."""
    if delegation is not None:
        delegation.set_offers(decision.offered)
        delegation.gate = record
        delegation.gate_tier = record.tier if record.tier in (TIER_A, TIER_B) else ""


async def for_turn(services: GateTurn, request: Any, conversation_id: str, user_text: str, tools: list,
                   project_root: Any, turn_agent: Any = None, recorder: Any = None,
                   delegation: Any = None, certain_only: bool = False) -> tuple[list, str]:
    """
    (tools, turn-note section) of a turn (certain_only, a coding turn: names, files, triggers); the record goes to
    `delegation.gate`. Nothing to offer (no candidate, no match, no delegation tool): (tools, "") unchanged.
    """
    from engine.agents.custom import turn as custom_turn
    from engine.agents.loop.harness_delegation import explicit_request
    from engine.domains.framework import gate_learning
    from engine.domains.framework import registry as domain_registry

    if not on_demand.offers_delegation(tools):
        return tools, ""
    settings = services.settings
    # "@coder", "@researcher"...: a built-in specialist named by the user is the only agent of the turn's note
    builtin = on_demand.builtin_mention(user_text)
    if builtin:
        decision = Decision([Offer(builtin, "builtin", R_MENTION, f"@{builtin}")])
        record = GateRecord(builtin=builtin)
        classify(record, decision, [], user_text, [], True, "", request, settings)
        on_demand.record(recorder, decision, 1)
        record_gate(recorder, record)
        _keep(delegation, record, decision)
        return _mark_tools(tools), on_demand.BUILTIN_MENTION_NOTE.format(name=builtin)
    restricted = bool(getattr(request, "restricted", False))
    user_id = getattr(request, "user_id", None)
    candidates = domain_registry.candidates(settings, restricted, user_id)
    candidates += custom_turn.on_demand_candidates(services, restricted, project_root, turn_agent)
    if not candidates:
        return tools, ""
    from engine.agents.intent.detectors import action_of
    from engine.domains.framework.playbooks import attachment_names, detect_domains

    attached = attachment_names(services, conversation_id)
    context = on_demand.request_context(services, conversation_id, user_text)
    topics = [] if certain_only else detect_domains(f"{user_text}\n{context}" if context else user_text, attached)
    decision = await gather(services, candidates, user_text, attached, domain_registry.reference_texts(),
                            topics=topics, context=context, similarity=not certain_only)
    record = GateRecord()
    mention = any(o.reason == R_MENTION for o in decision.offered)    # a named agent stays the only offer
    misses, record.demoted = gate_learning.learned(services, user_id, user_text) if learning_enabled(settings) \
        else ([], [])
    if misses and not mention and not certain_only:
        record.learned = add_learned(decision, candidates, misses)
    if getattr(request, "autonomous", False) and not restricted and not mention and not certain_only:
        on_demand.autonomous_offers(settings, candidates, decision)
    names = frozenset(c.name for c in candidates)
    explicit = explicit_request(user_text, names)
    file_names = [str(name).lower() for name in attached if name] + on_demand.file_names_in(user_text)
    classify(record, decision, candidates, user_text, file_names, explicit, action_of(user_text), request, settings)
    if record.chosen:
        record.model_hint = model_hint(record.chosen, services, str(getattr(request, "model", "") or ""))
    if explicit and learning_enabled(settings):
        asked = [o.name for o in decision.offered if o.reason in (R_MENTION, R_NAMED)] or [record.chosen]
        gate_learning.note_miss(services, user_id, conversation_id, asked[0], user_text,
                                getattr(recorder, "run_id", None))
    on_demand.record(recorder, decision, len(candidates))
    record_gate(recorder, record)
    _keep(delegation, record, decision)
    if not decision.offered:
        return tools, ""
    from engine.agents.delegation.options import guided_mode

    boundaries = {c.name: c.boundary for c in candidates if c.boundary}
    directive = on_demand.directive_enabled(settings)
    note = on_demand.turn_note(decision, guided_mode(settings), action_of(user_text), boundaries, directive,
                               explicit if directive else False)
    return _mark_tools(tools), note


# --------------------------------------------------------------------------- #
# Loop time: the record consulted by the loop, the harness and the claim check
# --------------------------------------------------------------------------- #

def record_of(loop: Any) -> GateRecord | None:
    """The record this loop works with: a delegated run's own (open_run), else the turn's (delegation.gate)."""
    own = getattr(loop, "gate_record", None)
    if own is not None:
        return own
    ctx = getattr(loop, "_ctx", None)
    if int(getattr(ctx, "delegation_depth", 0) or 0):
        return None                                   # a run without a record never reads the main turn's
    return getattr(getattr(ctx, "delegation", None), "gate", None)


def offers_of(loop: Any, include_builtin: bool = False) -> list[str]:
    """The agents the turn offered (the names of the note's agents section), in its order."""
    record = record_of(loop)
    if record is not None:
        return record.listed(include_builtin)
    turn = getattr(getattr(loop, "_ctx", None), "delegation", None)
    return [str(o.name) for o in getattr(turn, "offers", None) or [] if getattr(o, "name", "")]


def top_offer_confident(loop: Any) -> bool:
    """
    The turn's top offer may be started by the harness's fallback: True unless it is a similarity guess below
    agent.similarity_directive_z (the soft note lists it; nothing names it as THE agent to call).
    """
    record = record_of(loop)
    if record is None or record.builtin or not record.candidates:
        return True
    return bool(getattr(record.candidates[0], "confident", True))


def escalate(loop: Any, agent: str, reason: str) -> None:
    """A loop-time decision (harness delegation) raises the record to tier A for this agent."""
    record = record_of(loop)
    if record is None:
        return
    if agent not in record.names:
        record.candidates.append(Offer(agent, "domain", R_CLAIM, reason))
    record.tier, record.chosen = TIER_A, agent
    record.reasons.append(reason)
    turn = getattr(getattr(loop, "_ctx", None), "delegation", None)
    if record.scope == SCOPE_TURN and turn is not None:
        turn.gate_tier = TIER_A


async def open_turn(loop: Any) -> None:
    """
    The first move of a turn (step 0, before any model call): tier A with agent.gate_auto_delegate schedules the
    delegation (run by the loop like a harness call); a tier-B turn with the tie-break on asks the model one name.
    """
    if getattr(loop, "_gate_opened", False):
        return
    loop._gate_opened = True
    record = record_of(loop)
    if record is None or record.scope != SCOPE_TURN or not record.candidates:
        return
    from engine.agents.loop import harness_delegation as harness

    if record.auto and record.chosen:
        held = gate_certainty.coding_hold(loop, record) or ("" if harness.allowed(loop) else "loop guards")
        if held:
            record.guards.append(held)
        else:
            harness.schedule(loop, record.chosen, "agent gate tier A: " + "; ".join(record.reasons),
                             note=FIRST_MOVE_NOTE)
        return
    if record.tier == TIER_B and tie_break_mode(loop._services.settings) == TIE_BREAK_ON \
            and 2 <= len(record.candidates) <= 3 and harness.allowed(loop):
        from engine.domains.framework.gate_moves import tie_break

        await tie_break(loop, record)
