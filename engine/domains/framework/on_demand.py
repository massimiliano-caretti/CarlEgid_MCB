"""
Agents offered to delegate_task only in the turns that need them ("on demand").

Two kinds of candidates use this module:
  - custom agents (agent files and custom assistants, engine/agents/custom) with agent.custom_agents_delegate:
    on_demand (false = never offered, true = always listed as before);
  - CarlEgid's built-in domain agents (engine/domains/framework), with agent.domain_agents (default true).

A candidate is offered in a turn when the request matches it, in this order (the first that decides wins):
  1. an explicit mention: "@name" at the start of the message or an "@agent:name" token (domain agents; a custom
     agent named this way already becomes the agent of the whole turn, engine/agents/custom/turn.py). The named
     agent is then the ONLY offer of the turn: the user chose it, no other agent is offered next to it. A built-in
     specialist named this way ("@coder", "@researcher", "@email"...) gets the same treatment: the turn note asks
     to delegate to it, nothing else is offered;
  1b. named in words: "chiedi all'agente bioinformatico", "agenti di chimica e biologia", "the chemistry agent"
     (engine/domains/framework/agent_names.py: the field word against the agent's name, label, one-word triggers and its
     names in five languages, by stem). Not exclusive: every agent the user named is offered, first;
  2. a file of its kinds: attached to the message, or a file name written in it (`files`: extensions ".fit", globs
     "*.fit", "*_events.xml");
  2b. the scientific topic of the request (the domain playbooks' detection, engine/domains/framework/playbooks.py):
     the topic's agent (bioinformatics, chemistry for FTIR, biology for histology, physics for astrophysics, analyst
     for data science; the topic's `owner` in playbooks.py, which also carries the method of the first three). Found live: the bioinformatics playbook matched while three unrelated agents were offered by
     similarity, so the right agent was missing and its playbook was dropped too;
  3. one of its trigger words / phrases (`triggers`, several languages; matched on whole words, case-insensitive; a
     trigger written as "re:<pattern>" is a regular expression);
  4. similarity between the request and its description (+ example requests for domain agents), with the embeddings
     of the memory's embedding model (cached; the request vector is the one the turn already computed). The score
     must be above an absolute floor AND above the median score of a reference set (the built-in specialists and
     every candidate) by a clear margin: a score is compared with how similar the same request is to everything
     else. With agent.similarity_offers: calibrated (the default) the margin is measured in units of the SPREAD of
     the other scores (the reference set without the candidate's own score: similarity_offer_z robust standard
     deviations, spread(), never less than MARGIN), so the scale of the embedding model does not matter: measured
     live with bge-m3, a greeting, a "thanks", a "repeat the code word" or a "which file did you read?" sits at
     0.50-0.60 against EVERY agent (the old fixed 0.08 over the median let three quarters of such messages
     through), while a real request stands several deviations above the rest. A
     request shorter than similarity_min_words words is never offered by similarity alone (a short follow-up carries
     no topic of its own), at most similarity_max_offers agents come from it, and only an offer at least
     similarity_directive_z deviations above the median is "confident": the only kind a directive line or the
     harness's top-offer fallback may name. legacy = the fixed margin as before. A score within half the margin of
     the bar is "unsure": not offered, recorded as such on the run page. No model call (the decision is taken before
     the first request of the turn and must not cost a model swap).
A message that asks for an agent or a delegation ("chiedi all'agente ...", "delegalo") without saying what about is
read with the chat's previous user messages (CONTEXT_MESSAGES, CONTEXT_CHARS): the topic is there, not in "cosa ne
pensa". Only for the offer, never sent to the model.
At most MAX_OFFERS candidates per turn, the strongest reasons first; among the trigger offers, the candidate matched
by more distinct triggers first (a request full of 3D-printing words is about 3D printing even when it also names a
gear), never the order in which the agents happen to be declared.

Prompt-cache contract: the decision is taken ONCE before the first request of the turn; the offered agents are named
ONLY in the turn note (the delegate_task / delegate_parallel schemas are the same fixed definitions in every turn, so
the tool definitions at the start of the prompt never change from one turn to the next). A turn that offers nothing
(no candidate, no match, no delegation tool among the turn's tools) changes nothing: the prompt and the tool schemas
are byte-identical to the same turn with the feature off.

With agent.agent_request_directive (default on) the section ends with a literal call
(delegate_task({"agent": "<name>", "task": "..."})), and a request that EXPLICITLY asks for an agent (an "@name"
mention, or the request detector of engine/agents/loop/harness_delegation.py) gets a directive line instead of the
soft one: call delegate_task with that agent now, do not answer yourself first. Off: the section as before.

The decision is recorded on the run page (decision "on_demand_agents": offered with the reason, unsure ones and the
scores); the agent the model chooses is the delegate_task call that follows.

The matching and the turn's decision run in the Agent Gate (agent_gate.py): decide() and for_turn() here are its
callers, kept for the routing corpus, the evals and the chat runner; this module keeps the matching primitives
(triggers, files, mentions, names, similarity) and the rendering of the turn note.
"""

from __future__ import annotations

import fnmatch
import logging
import re
from dataclasses import dataclass, field
from statistics import median
from typing import Any

from engine.domains.framework import trigger_scan
from engine.domains.framework.playbooks import OWNERS as playbook_owners_map
from engine.llm.backends import embedding_prompts
from engine.domains.framework.similarity import (  # noqa: F401  (re-exported: the gate and the tests)
    MARGIN, MIN_SIMILARITY, SIMILARITY_CALIBRATED, SIMILARITY_DIRECTIVE_Z, SIMILARITY_LEGACY,
    SIMILARITY_MAX_OFFERS, SIMILARITY_MIN_WORDS, SIMILARITY_Z, SimilarityRule, Vector, spread,
)
from engine.domains.framework.similarity import text_cosines
from engine.core.service_views import ConversationStorage, GateTurn, ModelAccess

logger = logging.getLogger(__name__)

MAX_OFFERS = 3
QUERY_CHARS = 2000                       # same prefix of the request the tool selector embeds (cache shared)
MAX_CACHED_VECTORS = 2048
DECISION = "on_demand_agents"            # name of the run-page decision

R_MENTION, R_FILE, R_TRIGGER, R_SIMILARITY = "mention", "file", "trigger", "similarity"
R_NAMED, R_TOPIC = "named", "topic"     # named in words (agent_names.py); the playbooks' scientific topic
R_AUTONOMOUS = "autonomous"              # CarlEgid's own unattended work: agent.domain_agents_autonomous
REASON_ORDER = {R_MENTION: 0, R_NAMED: 1, R_FILE: 2, R_TOPIC: 3, R_TRIGGER: 4, R_SIMILARITY: 5, R_AUTONOMOUS: 6}
# The playbook topic -> the domain agent that owns it (declared with the topic: engine/domains/framework/playbooks.py)
TOPIC_AGENTS = dict(playbook_owners_map)
CONTEXT_MESSAGES = 3                     # previous user messages read when the message only asks for an agent
CONTEXT_CHARS = 1500
# Multilingual user-text data: a message that asks for an agent or a delegation
ASKS_FOR_AGENT = re.compile(r"\b(?:agent[ei]?|agents?|specialist\w*|espert[oaie]|experts?|deleg\w*|"
                            r"spécialiste\w*|especialista\w*|experte\w*)\b", re.IGNORECASE)

# Multilingual user-text data: a short follow-up about something already in the chat (found live 2026-10-23: "Che idea
# vedi?" / "descrivi l'idea compreso le sigle" about whiteboard photos of a graph neural network; the topic was in the
# pictures and in the previous answer, so no agent was offered and the answer invented what the acronyms meant)
FOLLOW_UP = re.compile(r"\b(?:idea|immagin\w*|foto\w*|schem\w*|lavagna|disegn\w*|sigl\w*|spieg\w*|descriv\w*|"
                       r"dettagl\w*|approfond\w*|picture\w*|photo\w*|image\w*|diagram\w*|sketch\w*|whiteboard|"
                       r"explain\w*|describ\w*|detail\w*|acronym\w*)\b", re.IGNORECASE)      # never a bare "this" / "that"
FOLLOW_UP_WORDS = 30                     # a longer message carries its own topic

DELEGATION_TOOLS = ("delegate_task", "delegate_parallel")

# A file name written in the message: "clip.mp4", "~/data/run_01.FIT", "automations.yaml", "board.kicad_pcb"
FILE_NAME = re.compile(r"(?<![\w.])([\w~./\\-]*\w\.[A-Za-z0-9][A-Za-z0-9_]{0,9})(?=$|[\s,;:!?)\]'\"])")
MENTION = re.compile(r"^\s*@(?:agent:)?([A-Za-z0-9][\w-]{0,39})(?=\s|$)|(?:^|\s)@agent:([A-Za-z0-9][\w-]{0,39})")


@dataclass(frozen=True)
class Candidate:
    """Something delegate_task can be offered: a custom agent or a domain agent."""
    name: str
    description: str
    kind: str = "custom"                                  # custom | domain
    triggers: tuple[str, ...] = ()
    files: tuple[str, ...] = ()
    examples: tuple[str, ...] = ()                        # example requests embedded next to the description
    summary: str = ""                                     # line shown to the model ("" = the description)
    boundary: str = ""                                    # what it owns vs its neighbours (tie-break, 2+ offers)
    label: str = ""                                       # its display name (words it is called by)


@dataclass
class Offer:
    name: str
    kind: str
    reason: str
    detail: str = ""
    score: float | None = None
    summary: str = ""
    strength: int = 0                                     # distinct triggers matched (orders the trigger offers)
    confident: bool = True                                # False: a similarity offer below similarity_directive_z

    def to_dict(self) -> dict:
        return {"name": self.name, "kind": self.kind, "reason": self.reason, "detail": self.detail,
                "score": None if self.score is None else round(self.score, 3)}


@dataclass
class Decision:
    offered: list[Offer] = field(default_factory=list)
    unsure: list[Offer] = field(default_factory=list)
    scores: dict[str, float] = field(default_factory=dict)
    reference: float | None = None

    @property
    def names(self) -> list[str]:
        return [offer.name for offer in self.offered]


# --------------------------------------------------------------------------- #
# Deterministic matches
# --------------------------------------------------------------------------- #

_compiled: dict[tuple[str, ...], tuple[re.Pattern, trigger_scan.TriggerScan | None] | None] = {}


def _triggers(triggers: tuple[str, ...]) -> tuple[re.Pattern, trigger_scan.TriggerScan | None] | None:
    """The combined pattern of the triggers and its fast scan (engine/domains/framework/trigger_scan.py); cached."""
    if triggers in _compiled:
        return _compiled[triggers]
    parts = []
    for trigger in triggers:
        text = str(trigger or "").strip()
        if not text:
            continue
        if text.startswith("re:"):
            part = f"(?:{text[3:]})"
            try:                                  # checked as it is combined: "(?i)x" alone compiles, not inside
                re.compile(part, re.IGNORECASE)
            except re.error:
                logger.info("Invalid trigger pattern ignored: %s", text)
                continue
            parts.append(("r", part, ""))
        else:
            words = r"\s+".join(re.escape(word) for word in text.split())
            parts.append(("w", rf"(?<!\w){words}(?!\w)", text.split()[0]))
    compiled = None
    if parts:
        combined = re.compile("|".join(source for _, source, _ in parts), re.IGNORECASE)
        compiled = (combined, trigger_scan.build(combined, parts))
    if len(_compiled) > 512:
        _compiled.clear()
    _compiled[triggers] = compiled
    return compiled


def precompile(candidates: list[Candidate]) -> int:
    """Compiles every candidate's triggers (engine start, in a thread: 44 agents, 6808 triggers took 264 ms on the
    loop at the first turn after each start, 15 logged stalls on 2026-10-24). The number of trigger sets."""
    for candidate in candidates:
        _triggers(candidate.triggers)
    return len(candidates)


def trigger_pattern(triggers: tuple[str, ...]) -> re.Pattern | None:
    """One case-insensitive pattern for the triggers (whole words; "re:..." = a regular expression); cached."""
    compiled = _triggers(triggers)
    return compiled[0] if compiled else None


def trigger_match(candidate: Candidate, text: str) -> str:
    """The trigger the request contains ("" = none)."""
    compiled = _triggers(candidate.triggers)
    if compiled is None:
        return ""
    pattern, scan = compiled
    try:
        match = next(scan.matches(text or ""), None) if scan else pattern.search(text or "")
    except trigger_scan.EmptyMatch:                       # the first match is empty: search would give it
        match = pattern.search(text or "")
    return match.group(0) if match else ""


def trigger_hits(candidate: Candidate, text: str) -> list[str]:
    """The distinct triggers the request contains, in order (lower-case): how strongly it belongs to the candidate."""
    compiled = _triggers(candidate.triggers)
    if compiled is None:
        return []
    pattern, scan = compiled
    found = None
    if scan is not None:
        try:
            found = [match.group(0) for match in scan.matches(text or "")]
        except trigger_scan.EmptyMatch:                   # finditer's empty-match rules: the combined pattern itself
            found = None
    if found is None:
        found = [match.group(0) for match in pattern.finditer(text or "") if match.group(0)]
    return list(dict.fromkeys(hit.lower() for hit in found))


def file_names_in(text: str) -> list[str]:
    """File names written in a message (basenames, lower-case)."""
    names = []
    for match in FILE_NAME.finditer(text or ""):
        name = re.split(r"[\\/]", match.group(1))[-1].lower()
        if name and not re.fullmatch(r"[\d.]+", name):          # "3.5" is a number, not a file
            names.append(name)
    return names


def _file_rule(rule: str) -> str:
    """".fit" / "fit" -> "*.fit"; a glob stays as it is (lower-case)."""
    text = str(rule or "").strip().lower()
    if not text:
        return ""
    if any(char in text for char in "*?["):
        return text
    return f"*{text}" if text.startswith(".") else f"*.{text}"


def file_match(candidate: Candidate, names: list[str]) -> str:
    """The first file name matching one of the candidate's file rules ("" = none)."""
    if not names:
        return ""
    rules = [rule for rule in (_file_rule(r) for r in candidate.files) if rule]
    for name in names:
        base = name.lower()
        if any(fnmatch.fnmatchcase(base, rule) for rule in rules):
            return name
    return ""


def mentioned(text: str) -> str:
    """The agent name an explicit "@name" / "@agent:name" invokes ("" = none)."""
    match = MENTION.search(text or "")
    return (match.group(1) or match.group(2)).lower() if match else ""


# --------------------------------------------------------------------------- #
# Similarity
# --------------------------------------------------------------------------- #

_vectors: dict[tuple[str, str], Vector] = {}        # each with its norm (similarity.Vector)


async def _embed_all(services: ModelAccess, model: str, texts: list[str]) -> dict[str, list[float]]:
    """Vectors of the texts (descriptions cached here; the client also caches the turn's request)."""
    missing = sorted({text for text in texts if (model, text) not in _vectors})
    if missing:
        for text, vector in zip(missing, await services.ollama.embed(model, missing)):
            _vectors[(model, text)] = Vector(vector)
        while len(_vectors) > MAX_CACHED_VECTORS:
            _vectors.pop(next(iter(_vectors)))
    return {text: _vectors[(model, text)] for text in texts if (model, text) in _vectors}


def _texts_of(candidate: Candidate) -> list[str]:
    return [text for text in (candidate.description, *candidate.examples) if str(text or "").strip()]


async def similarity(services: ModelAccess, text: str, candidates: list[Candidate],
                     reference_texts: list[str]) -> tuple[dict[str, float], float | None]:
    """
    ({candidate: best cosine of its description / examples}, median score of the reference set), or ({}, None) when
    the embeddings are not available (then only the deterministic matches offer anything).
    """
    scores, reference = await similarity_scores(services, text, candidates, reference_texts)
    return scores, (median(reference) if reference else None)


async def similarity_scores(services: ModelAccess, text: str, candidates: list[Candidate],
                            reference_texts: list[str]) -> tuple[dict[str, float], list[float]]:
    """
    ({candidate: best cosine of its description / examples}, the reference scores: the request against the reference
    texts and every candidate), or ({}, []) when the embeddings are not available.
    """
    model = getattr(getattr(getattr(services, "settings", None), "memory", None), "embedding_model", "")
    ollama = getattr(services, "ollama", None)
    if not model or ollama is None or not (text or "").strip() or not candidates:
        return {}, []
    query = text[:QUERY_CHARS]
    texts = [t for c in candidates for t in _texts_of(c)] + [t for t in reference_texts if t.strip()]
    try:
        request_vector = Vector((await ollama.embed(model, [embedding_prompts.query_text(model, query)]))[0])
        vectors = await _embed_all(services, model, texts)
    except Exception as exc:
        logger.info("On-demand agents: embeddings not available (%s)", exc)
        return {}, []
    cosines = text_cosines(request_vector, vectors, [t for c in candidates for t in _texts_of(c) if t in vectors]
                           + [t for t in reference_texts if t in vectors])
    scores = {}
    for candidate in candidates:
        found = [cosines[t] for t in _texts_of(candidate) if t in vectors]
        if found:
            scores[candidate.name] = max(found)
    reference = [cosines[t] for t in reference_texts if t in vectors]
    reference += [scores[c.name] for c in candidates if c.name in scores]
    return scores, reference


def similarity_offers(rule: SimilarityRule, rest: list[Candidate], scores: dict[str, float],
                      reference: list[float], decision: Decision) -> list[Offer]:
    """
    The similarity offers of a request (SimilarityRule: the bar over the median of the other scores, at most
    rule.max_offers in calibrated mode, each marked confident or not); the scores just under the bar go to
    decision.unsure.
    """
    offers, unsure = [], []
    for candidate in rest:
        score = scores.get(candidate.name)
        if score is None:
            continue
        background = rule.background(reference, score)
        bar, margin = rule.bar(background), rule.margin(background)
        offer = Offer(candidate.name, candidate.kind, R_SIMILARITY, f"{score:.2f} vs {bar:.2f}", score,
                      summary=candidate.summary or candidate.description,
                      confident=rule.confident(score, background))
        if score >= bar:
            offers.append(offer)
        elif score >= bar - margin / 2:
            unsure.append(offer)
    offers.sort(key=lambda o: -(o.score or 0.0))
    if not rule.legacy and len(offers) > rule.max_offers:
        unsure = offers[rule.max_offers:] + unsure
        offers = offers[:rule.max_offers]
    decision.unsure.extend(unsure)
    return offers


# --------------------------------------------------------------------------- #
# Decision of a turn
# --------------------------------------------------------------------------- #

def named_candidates(text: str, candidates: list[Candidate]) -> list[str]:
    """The candidates the message names in words (engine/domains/framework/agent_names.py)."""
    from engine.domains.framework import agent_names

    return agent_names.named_in(text, [(c.name, agent_names.vocabulary(c.name, c.label, c.triggers))
                                       for c in candidates])


def topic_candidates(domains: list[str], candidates: list[Candidate]) -> list[str]:
    """The domain agents owning the playbook topics of the request (in the topics' order)."""
    names = {c.name for c in candidates if c.kind == "domain"}
    return [TOPIC_AGENTS[key] for key in domains if TOPIC_AGENTS.get(key) in names]


async def decide(services: ModelAccess, candidates: list[Candidate], text: str, files: list[str] | None = None,
                 reference_texts: list[str] | None = None, max_offers: int = MAX_OFFERS,
                 topics: list[str] | None = None, context: str = "") -> Decision:
    """
    Which candidates this request matches (the rules of the module docstring), strongest reasons first. The matching
    runs in the Agent Gate (agent_gate.gather), which also tiers the result for a turn; this is the plain matching
    (the routing corpus and the evals call it).
    """
    from engine.domains.framework.agent_gate import gather

    return await gather(services, candidates, text, files, reference_texts, max_offers, topics, context)


def autonomous_offers(settings: Any, candidates: list[Candidate], decision: Decision) -> None:
    """
    CarlEgid's own unattended work (scheduled tasks, goals, loops: request.autonomous) may use the agents listed in
    agent.domain_agents_autonomous even when the text does not match them; turns with a user are never affected.
    """
    wanted = list(getattr(getattr(settings, "agent", None), "domain_agents_autonomous", None) or [])
    for candidate in candidates:
        if candidate.name in wanted and candidate.name not in decision.names:
            decision.offered.append(Offer(candidate.name, candidate.kind, R_AUTONOMOUS, "CarlEgid's own work",
                                          summary=candidate.summary or candidate.description))


def offers_delegation(tools: list) -> bool:
    """The turn can delegate at all (delegate_task / delegate_parallel among its tools)."""
    return any(getattr(tool, "name", "") in DELEGATION_TOOLS for tool in tools)


GUIDED_FILE_LINE = ('The request concerns a file of the "{name}" agent: delegate it to {name} with delegate_task '
                    "(it reads the file and computes the results with its own tools); answer yourself only for a "
                    "question ABOUT the file that needs no computation.")
GUIDED_TRIGGER_LINE = ('This request belongs to the "{name}" agent: delegate it to {name} with delegate_task; answer '
                       "yourself only when it needs no computation and no tool of that agent.")
STRONG_TRIGGER_LINE = ('"{name}" computes these results with its own tools: delegate to it rather than computing '
                       "numbers yourself.")


def guided_line(decision: Decision, mode: str = "off", action: str = "") -> str:
    """
    The guided-delegation line (I187, D51) when EXACTLY one agent is offered for sure and the request is a task (not
    an explanation): a file of its format -> "delegate it" (files_mentions, all); a trigger word -> "delegate it" with
    mode all, a strengthened recommendation otherwise. A mention already has its own line; a similarity offer, two
    offers or mode off -> "" (the note as before).
    """
    from engine.agents.delegation.options import GUIDED_ALL, GUIDED_OFF
    from engine.agents.intent.detectors import EXPLAIN

    if mode == GUIDED_OFF or len(decision.offered) != 1 or action == EXPLAIN:
        return ""
    offer = decision.offered[0]
    if offer.reason == R_FILE:
        return GUIDED_FILE_LINE.format(name=offer.name)
    if offer.reason == R_TRIGGER:
        return (GUIDED_TRIGGER_LINE if mode == GUIDED_ALL else STRONG_TRIGGER_LINE).format(name=offer.name)
    return ""


BUILTIN_MENTION_NOTE = ('## Agent requested for this request (delegate_task)\nThe user asked for the "{name}" agent: '
                        'delegate this request to it with delegate_task(agent="{name}", task=...) (a complete, '
                        "self-contained task).")


def builtin_mention(text: str) -> str:
    """The built-in specialist ("coder", "researcher", "email"...) an "@name" at the start of the message names."""
    from engine.agents.specialists.specialists import SPECIALISTS

    name = mentioned(text)
    return name if name in SPECIALISTS else ""


# agent.agent_request_directive: the user EXPLICITLY asked for an agent (an "@name" mention, or the request
# detector of engine/agents/loop/harness_delegation.py: "usa l'agente", "ask the physics agent"). The soft "delegate
# this request to it" line becomes an order to call now, like the @mention note of a built-in specialist; every
# agents section ends with a literal call (small models copy a call they see far better than they follow a sentence)
DIRECTIVE_LINE = ('The user asked for an agent: call delegate_task with agent="{name}" and a complete, self-contained '
                  "task now; do not answer yourself first.")
DIRECTIVE_MANY_LINE = ("The user asked for agents: call delegate_task (or delegate_parallel) with agent={names} and a "
                       "complete, self-contained task now; do not answer yourself first.")
CALL_EXAMPLE = 'Call: delegate_task({{"agent": "{name}", "task": "..."}})'


def directive_enabled(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "agent", None), "agent_request_directive", True))


def directive_targets(decision: Decision, explicit: bool) -> list[str]:
    """The agents the directive line names: the ones the user named (a mention, in words), else the top offer when it
    is confident; [] when the user did not explicitly ask for an agent."""
    if not decision.offered:
        return []
    mention = [offer.name for offer in decision.offered if offer.reason == R_MENTION]
    if not (explicit or mention):
        return []
    asked = [offer.name for offer in decision.offered if offer.reason in (R_MENTION, R_NAMED)]
    if asked:
        return asked
    # a similarity guess is never named as THE agent to call unless it is confident (the soft note lists it)
    return [decision.offered[0].name] if decision.offered[0].confident else []


def turn_note(decision: Decision, guided: str = "off", action: str = "", boundaries: dict[str, str] | None = None,
              directive: bool = False, explicit: bool = False) -> str:
    """
    The turn-note section listing the offered agents ("" when none: the note is unchanged). directive
    (agent.agent_request_directive): an explicit request (`explicit`, or a mention) gets the directive line instead of
    the soft one, and the section ends with a literal call; False = the section as before.
    """
    from engine.agents.delegation.offers import tie_break_lines

    if not decision.offered:
        return ""
    lines = [f"- {offer.name}: {offer.summary}" if offer.summary else f"- {offer.name}" for offer in decision.offered]
    lines += tie_break_lines(decision.offered, boundaries or {})
    asked = [offer.name for offer in decision.offered if offer.reason in (R_MENTION, R_NAMED)]
    text = ("## Agents available for this request (delegate_task)\n"
            "These agents fit this request; delegate to one of them with delegate_task (a complete, self-contained "
            "task) when the request needs its expertise or its tools, otherwise answer as usual.\n" + "\n".join(lines))
    targets = directive_targets(decision, explicit) if directive else []
    if len(targets) == 1:
        text += "\n" + DIRECTIVE_LINE.format(name=targets[0])
    elif targets:
        text += "\n" + DIRECTIVE_MANY_LINE.format(names=" / ".join(f'"{name}"' for name in targets))
    elif asked:
        text += "\n" + " ".join(f'The user asked for the "{name}" agent: delegate this request to it.' for name in asked)
    line = guided_line(decision, guided, action)
    if line:
        text += "\n" + line
    if directive and (targets or decision.offered[0].confident):
        text += "\n" + CALL_EXAMPLE.format(name=(targets or decision.names)[0])
    return text


def record(recorder: Any, decision: Decision, considered: int) -> None:
    """The decision on the run page (never sent to the model)."""
    if recorder is None or not considered:
        return
    try:
        offered = ", ".join(f"{o.name} ({o.reason})" for o in decision.offered) or "none"
        recorder.decision(DECISION, f"agents offered: {offered}", offered=[o.to_dict() for o in decision.offered],
                          unsure=[o.to_dict() for o in decision.unsure], scores=decision.scores,
                          reference=None if decision.reference is None else round(decision.reference, 3),
                          considered=considered)
    except Exception as exc:                      # the run page is a help: never a reason to fail the turn
        logger.debug("On-demand decision not recorded: %s", exc)


# --------------------------------------------------------------------------- #
# The turn (called once by engine/agents/chat/runner.py, before the first request)
# --------------------------------------------------------------------------- #

def request_context(services: ConversationStorage, conversation_id: str, user_text: str) -> str:
    """
    The chat's previous user messages (at most CONTEXT_MESSAGES, CONTEXT_CHARS) when the message asks for an agent or
    a delegation; for a short follow-up about something already in the chat (FOLLOW_UP) also the last answer, where
    the topic of a picture he sent is named; "" otherwise (the decision reads the message alone, as before).
    """
    asks = bool(ASKS_FOR_AGENT.search(user_text or ""))
    follow_up = not asks and len((user_text or "").split()) <= FOLLOW_UP_WORDS and bool(FOLLOW_UP.search(user_text or ""))
    if not (asks or follow_up) or not conversation_id:
        return ""
    try:
        messages = services.conversations.list_messages(conversation_id)
    except Exception as exc:                      # a help for the offer: never a reason to fail the turn
        logger.debug("On-demand agents: the chat could not be read: %s", exc)
        return ""
    current = (user_text or "").strip()
    earlier = [str(m.get("content") or "") for m in messages
               if m.get("role") == "user" and not m.get("hidden") and str(m.get("content") or "").strip()]
    if earlier and earlier[-1].strip() == current:
        earlier = earlier[:-1]                    # the message of this turn, already saved
    if follow_up or asks:                         # "usa gli agenti che servono": the topic is in the last answer too
        answer = next((str(m.get("content") or "") for m in reversed(messages) if m.get("role") == "assistant"
                       and not m.get("hidden") and str(m.get("content") or "").strip()), "")
        earlier.append(answer[-CONTEXT_CHARS:])   # only for the offer, never sent to the model
    return "\n".join(earlier[-CONTEXT_MESSAGES:])[-CONTEXT_CHARS:]


def coding_offers(settings: Any, user_text: str) -> str:
    """agent.coding_agent_offers for a coding turn -> "all" (mode all, or the user asks for an agent: "@name", the
    explicit-request detector), "certain" (mode certain: a name, a file, a trigger only; see for_turn) or "none"."""
    mode = str(getattr(getattr(settings, "agent", None), "coding_agent_offers", "certain") or "certain").lower()
    from engine.agents.loop.harness_delegation import explicit_request
    if mode == "all" or mentioned(user_text) or explicit_request(user_text):
        return "all"
    return "certain" if mode == "certain" else "none"


async def for_turn(services: GateTurn, request: Any, conversation_id: str, user_text: str, tools: list,
                   project_root: Any, turn_agent: Any = None, recorder: Any = None,
                   delegation: Any = None, coding: bool = False) -> tuple[list, str]:
    """
    (tools, turn-note section) of a turn: the note lists the offered agents (the delegation tools keep their schema).
    Nothing to offer (no candidate, no match, no delegation tool): (tools, "") unchanged. The decision is the Agent
    Gate's (agent_gate.for_turn: candidates, tier, chosen agent), kept on `delegation`, the turn's DelegationTurn
    (engine/agents/delegation/turn.py), for the loop and the end-of-turn record.
    A coding turn with agent.coding_agent_offers "certain" (the default) offers only what a name, a file or a trigger
    matches; "explicit" only what the user asks for ("@name", "usa l'agente ..."); no topic, similarity, learned or
    autonomous offer, no embedding of the agents' descriptions (bench 2026-12-12: "teacher" on every coding task).
    """
    from engine.domains.framework.agent_gate import for_turn as gate_turn

    offers = coding_offers(getattr(services, "settings", None), user_text) if coding else "all"
    if offers == "none":
        return tools, ""
    return await gate_turn(services, request, conversation_id, user_text, tools, project_root, turn_agent, recorder,
                           delegation, certain_only=offers == "certain")
