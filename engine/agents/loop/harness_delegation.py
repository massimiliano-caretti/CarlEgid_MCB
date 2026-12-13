"""
Harness-driven delegation (agent.harness_delegation): CarlEgid calls delegate_task itself when the model only TALKS
about delegating.

Found live: offered the mathematics agent, with the user asking twice for the task to be redone by an expert agent,
a small model wrote "Delegating... Agent: Mathematics" twice and
never called the tool (across its traces: no delegate_task call at all). The agent claim check
(capability_check.review_claim) withdrew the first claim and asked again; the second claim could only be flagged.
Here the harness performs the call:

  (a) second claim   the claim check fires a second time in the turn and an agent is named (by the user or by the
                     claim) or exactly one is offered;
  (b) user request   the user's own message asks for an agent (EXPLICIT: "usa l'agente", "chiedi ad un agente
                     esperto", "devi usare gli agenti", "fallo fare all'agente di fisica", "ask the physics agent",
                     "use an agent", an "@name" mention) and the model's first answer of the turn calls no agent (no
                     delegate_task / team / arena call, no tool of the agent at stake), with an agent named or offered.
                     A final answer is withdrawn (like the claim check); tool calls run first, then the delegation.

The agent: the user's naming first, then the claim's, then the top offer. It must be usable in the turn: offered,
a domain agent this user may reach (network users only those the owner opened), or a built-in specialist (not for
network users). Never more than one per turn, never in plan mode, never in an autonomous turn, never in a delegated
run, never when delegate_task is not offered to the turn.

The offers, and whether the request explicitly asked for an agent, come from the turn's Agent Gate record
(engine/domains/framework/agent_gate.py, decided once before the first request): nothing is re-derived from the note's
text. The gate also uses schedule() / run_call() for its own first move (a certain agent with agent.gate_auto_delegate),
with its own note; every scheduled call raises the gate's record to tier A.

The task: the user's request verbatim, the messages written during the turn, and, when the request refers back to
an earlier problem ("rifai", "questo problema", "again", or a short request), that earlier user message with its
attached files and the start of the answer it got (marked unverified). delegate_task then adds its usual brief
(engine/agents/delegation/brief.py). The call goes through the loop's normal tool path (permissions, the agents
badge, the cards, the run page) as one assistant message with the call and its result, a prefix-extension of the
transcript; a status line says it honestly ("CarlEgid starts the <label> agent") and one step note asks the model to
answer from the result. With the setting off, or without a trigger, nothing changes: prompts and answers are
byte-identical.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from engine.core.i18n import mark

logger = logging.getLogger(__name__)

AUTO, OFF = "auto", "off"
TOOL = "delegate_task"
EARLIER_CHARS = 1500                 # the earlier message holding the problem, at most
ANSWER_CHARS = 1500                  # the start of the answer it got, at most
SHORT_REQUEST_WORDS = 8              # a request this short (without the agent phrase) refers to what came before

STATUS = mark("CarlEgid starts the {agent} agent")        # shown to the user: translated (interface catalogs)
RESULT_NOTE = (
    "[System note] The model did not call the agent, so CarlEgid started the {agent} agent itself (the {tool} call "
    "above). Answer the user from its result: report what the agent did and found, do not redo the work yourself and "
    "do not claim anything the result does not show."
)

# Multilingual user-text data: the user asks CarlEgid to use an agent (Italian and English).
_IT_ASK = (
    r"usa|usare|usi|usate|usando|utilizza|utilizzare|utilizzi|chiedi|chiedere|chiedendo|chiedilo|chiedetelo|"
    r"chiedendolo|richiedi|interpella|interpellare|consulta|consultare|consultando|delega|delegalo|delegala|delegare|"
    r"delegando|affida|affidalo|affidala|affidare|passa|passalo|passala|passare|attiva|attivare|avvia|avviare|chiama|"
    r"chiamare|coinvolgi|coinvolgere|fa(?:llo|lla|i|r(?:lo|la)?)? fare|fatti aiutare|farti aiutare|rivolgiti|"
    r"(?:lo|la|li) faccia|(?:lo|la|li) facesse"
)
_EN_ASK = (
    r"use|using|ask|asking|consult|consulting|delegate(?: it| this)?(?: to)?|hand (?:it|this|that)(?: \w+)?(?: over| off)? to|"
    r"pass (?:it|this) to|(?:get|have|let) the|call|involve|bring in"
)
EXPLICIT = re.compile(
    rf"\b(?:{_IT_ASK}|{_EN_ASK})\b[^.!?\n]{{0,30}}?(?<![\w-])"
    r"(?P<noun>(?:sub-?|sotto-?)?(?:agent[ei]|agents?)|specialist[aie]?|specialists?)\b(?P<after>[^.!?\n]{0,40})",
    re.IGNORECASE,
)
# A question about agents, or a refusal of them, is not a request to use one
QUESTION_START = re.compile(r"^\W*(?:come|cos[ae']|cosa|quale|quali|perch[eé]|what|how|why|which|is|are|does|do)\b",
                            re.IGNORECASE)
NEGATION = re.compile(r"\b(?:non|senza|mai|don't|do not|never|without|no)\s+(?:\w+\s+){0,2}$", re.IGNORECASE)
# Multilingual user-text data: agents of the world, not of CarlEgid ("agente immobiliare", "a travel agent")
FOREIGN_AGENTS = re.compile(
    r"^\W*(?:(?:di|del|della|dell'|of)\s+)?(?:immobiliar\w*|polizia|commercio|viaggi\w*|borsa|assicurazion\w*|"
    r"assicurativ\w*|segret\w*|sportiv\w*|letterari\w*|cambio|custodia|scorta|penitenziari\w*|municipale|"
    r"di\s+vendita|vendite|marittim\w*|doganal\w*|fbi|cia|police|real\s+estate|estate|travel|insurance|secret|sales|"
    r"booking|talent|sports?|literary|free|user|double|customs|border)\b",
    re.IGNORECASE,
)
FOREIGN_BEFORE = re.compile(r"\b(?:travel|insurance|secret|sales|booking|talent|sports?|literary|free|user|double|"
                            r"estate|police|fbi|cia|customs|border)\s*$", re.IGNORECASE)
# Multilingual user-text data: the request points back to an earlier problem ("rifai", "questo problema", "again")
# Multilingual user-text data: a demonstrative before a noun points at something said before ("quelli acronimi",
# "those terms"): the agent then gets the chat's summary (live 2026-10-24: "hai capito cosa significavano quelli
# acronimi?" reached mlresearch alone, which answered "which acronyms?")
DEMONSTRATIVE = re.compile(r"\b(?:quest[oaie]|quel(?:l[oaie])?|quegli|quei|this|these|those)\s+[^\W\d_]{3,}", re.IGNORECASE)
SUMMARY_CHARS = 1500                 # the chat's summary given to the agent, at most
BACK_REFERENCE = re.compile(
    r"\b(?:ri(?:fai|fallo|farlo|fare|solvi|risolvi|calcola|calcolalo|prova|provaci)|di nuovo|ancora|un'altra volta|"
    r"(?:questo|quel|lo stesso|stesso) (?:problema|esercizio|calcolo|lavoro|compito)|redo|again|"
    r"(?:this|that|the same) (?:problem|exercise|calculation|task|one))\b",
    re.IGNORECASE,
)


def mode(settings: Any) -> str:
    value = getattr(getattr(settings, "agent", None), "harness_delegation", AUTO)
    if isinstance(value, bool):
        return AUTO if value else OFF
    value = str(value or OFF).strip().lower()
    return OFF if value in (OFF, "false", "no", "0", "") else AUTO


def enabled(settings: Any) -> bool:
    return mode(settings) != OFF


# --------------------------------------------------------------------------- #
# The user's request
# --------------------------------------------------------------------------- #

def explicit_request(text: str, names: set[str] | frozenset[str] = frozenset()) -> bool:
    """The user's message asks CarlEgid to use an agent ("usa l'agente", "ask the physics agent", or "@physics" with
    physics among `names`)."""
    from engine.domains.framework.on_demand import mentioned

    clean = (text or "").replace("’", "'")
    if mentioned(clean) in names:
        return True
    for match in EXPLICIT.finditer(clean):
        start = max(clean.rfind(mark_, 0, match.start()) for mark_ in ".!?\n")
        before = clean[start + 1:match.start()]
        if QUESTION_START.match(before) or NEGATION.search(before):
            continue
        if FOREIGN_AGENTS.match(match.group("after")) or FOREIGN_BEFORE.search(clean[:match.start("noun")]):
            continue
        return True
    return False


def user_named(loop: Any, texts: list[str]) -> list[str]:
    """The agents the user's messages name: an "@name" mention, then in words (by name, label or field word)."""
    from engine.agents.loop.capability_check import agents_named, known_agents
    from engine.domains.framework.on_demand import mentioned

    known = known_agents(loop)
    names = {name for name, _ in known}
    found: list[str] = []
    for text in texts:
        wanted = mentioned(text)
        if wanted and wanted in names and wanted not in found:
            found.append(wanted)
        for name in agents_named(text, known):
            if name not in found:
                found.append(name)
    return found


def _turn_texts(loop: Any) -> list[str]:
    """The user's request of the turn and the messages written while it ran."""
    texts = [str(getattr(loop, "echo_request", "") or getattr(loop, "_request_text", "") or "")]
    updates = getattr(loop._ctx, "user_updates", None)
    if callable(updates):
        try:
            texts += [str(text) for text in updates() or []]
        except Exception as exc:                        # a help: never a reason to fail the turn
            logger.debug("Messages of the turn not read: %s", exc)
    return [text for text in texts if text.strip()]


# --------------------------------------------------------------------------- #
# Whether CarlEgid may delegate in this turn, and to whom
# --------------------------------------------------------------------------- #

def allowed(loop: Any) -> bool:
    """The loop's state lets CarlEgid delegate now (the setting, the turn's kind, once per turn, the tool offered)."""
    ctx = loop._ctx
    return (enabled(loop._services.settings) and getattr(loop._config, "stream_to_user", False)
            and not loop._harness_delegated and loop.harness_call is None
            and not getattr(ctx, "plan_mode", False) and not _unattended(loop)
            and not getattr(ctx, "delegation_depth", 0)
            and TOOL in (getattr(loop, "_tools", {}) or {}))


_allowed = allowed


def _unattended(loop: Any) -> bool:
    """An autonomous turn (automation, scheduled task, benchmark, remote channel, fixed tools): nobody at the window.
    A network user's turn is not interactive either, but a person is there: it is allowed (the agent must be open to
    that user, see _usable)."""
    ctx = loop._ctx
    if getattr(loop, "intent_autonomous", False):
        return True
    return not getattr(ctx, "interactive", False) and not getattr(ctx, "restricted", False)


def top_offer_confident(loop: Any) -> bool:
    """The top offer is not a similarity guess below agent.similarity_directive_z (agent_gate.top_offer_confident)."""
    from engine.domains.framework.agent_gate import top_offer_confident as confident

    return confident(loop)


def _offers(loop: Any) -> list[str]:
    """The agents the turn offered (the gate's record; a built-in specialist named with "@" counts)."""
    from engine.domains.framework.agent_gate import offers_of

    return offers_of(loop, include_builtin=True)


def _usable(loop: Any, name: str, offered: list[str]) -> bool:
    """The agent may run in this turn: offered, a domain agent this user may reach, or a built-in specialist (not
    for network users)."""
    from engine.agents.specialists.specialists import SPECIALISTS
    from engine.domains.framework.registry import active_manifests

    if name in offered:
        return True
    ctx = loop._ctx
    restricted = bool(getattr(ctx, "restricted", False))
    try:
        domain = {agent.name for agent in active_manifests(loop._services.settings, restricted,
                                                        getattr(ctx, "user_id", None))}
    except Exception as exc:
        logger.debug("Harness delegation: domain agents not read: %s", exc)
        domain = set()
    return name in domain or (name in SPECIALISTS and not restricted)


def choose(loop: Any, user: list[str], claimed: list[str], offered: list[str], top_offer: bool) -> str:
    """The agent to start: the user's naming, then the claim's, then the top offer (when allowed); "" = none."""
    candidates = list(dict.fromkeys(user + claimed + (offered[:1] if top_offer else [])))
    for name in candidates:
        if _usable(loop, name, offered):
            return name
    return ""


def _own_tools(name: str) -> set[str]:
    """The agent's own tools (its run-only tool classes and its main-loop tools, not the shared ones it also uses:
    a first step that reads a file has not called the agent)."""
    from engine.domains.framework.registry import get

    agent = get(name)
    if agent is None:
        return set()
    return {factory.name for factory in [*agent.agent_tools, *agent.main_tools]
            if isinstance(getattr(factory, "name", None), str)}


def _label(name: str) -> str:
    from engine.domains.framework.registry import get

    agent = get(name)
    return str(getattr(agent, "label", "") or name) if agent is not None else name


# --------------------------------------------------------------------------- #
# The task
# --------------------------------------------------------------------------- #

def _short(text: str, limit: int) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def _content(message: dict) -> str:
    content = message.get("content")
    return content if isinstance(content, str) else str(content or "")


def _refers_back(request: str) -> bool:
    if BACK_REFERENCE.search(request or ""):
        return True
    rest = EXPLICIT.sub(" ", request or "")
    return len(re.findall(r"\w+", rest)) < SHORT_REQUEST_WORDS


def earlier_problem(loop: Any, request: str) -> tuple[dict | None, str]:
    """(the earlier user message the request refers to, the start of the answer it got) or (None, "")."""
    conversations = getattr(loop._services, "conversations", None)
    conversation_id = getattr(loop._ctx, "conversation_id", None)
    if conversations is None or not conversation_id or not _refers_back(request):
        return None, ""
    try:
        messages = conversations.list_messages(conversation_id)
    except Exception as exc:
        logger.debug("Harness delegation: chat not read: %s", exc)
        return None, ""
    target = " ".join(request.split())
    current = next((i for i in range(len(messages) - 1, -1, -1) if messages[i].get("role") == "user"
                    and " ".join(_content(messages[i]).split()) == target), None)
    if current is None:
        return None, ""
    for index in range(current - 1, -1, -1):
        message = messages[index]
        if message.get("role") != "user":
            continue
        text = _content(message).strip()
        if explicit_request(text) or (len(text.split()) < 4 and not message.get("attachments")):
            continue                                     # another "use the agent", or a bare "ok"
        answer = ""
        for later in messages[index + 1:current]:
            if later.get("role") == "user":
                break
            if later.get("role") == "assistant" and _content(later).strip():
                answer = _content(later).strip()
        return message, answer
    return None, ""


def build_task(loop: Any) -> str:
    """The task for the agent: the request, the turn's later messages, and the earlier problem it refers to."""
    texts = _turn_texts(loop)
    request = texts[0] if texts else ""
    parts = [f'The user\'s request (verbatim):\n"""\n{request}\n"""']
    if len(texts) > 1:
        parts.append("Written by the user while the main assistant was working:\n"
                     + "\n".join(f"- {_short(text, 400)}" for text in texts[1:]))
    earlier, answer = earlier_problem(loop, request)
    if earlier is not None:
        parts.append(f'The request refers to this earlier message of the user (the problem to work on):\n"""\n'
                     f'{_short(_content(earlier), EARLIER_CHARS)}\n"""')
        files = [f"- {a.get('name') or ''}: {a.get('path') or ''}".rstrip(": ")
                 for a in earlier.get("attachments") or [] if isinstance(a, dict) and (a.get("name") or a.get("path"))]
        if files:
            parts.append("Files attached to that message (read them: they hold the problem):\n" + "\n".join(files))
        if answer:
            parts.append("The main assistant's earlier answer to it (UNVERIFIED, for reference only: do the work again "
                         f'from scratch with your own tools):\n"""\n{_short(answer, ANSWER_CHARS)}\n"""')
    parts += conversation_context(loop, request, answer)
    parts.append("Do the whole task with your own tools and report the complete result.")
    return "\n\n".join(parts)


def conversation_context(loop: Any, request: str, given_answer: str = "") -> list[str]:
    """The chat's summary and the last answer when the request points back at the conversation ([] otherwise)."""
    if not (DEMONSTRATIVE.search(request or "") or _refers_back(request)):
        return []
    parts = []
    memory = getattr(loop._services, "short_term_memory", None)
    try:
        summary = memory.get_summary(loop._ctx.conversation_id)[0] if memory is not None else ""
    except Exception as exc:
        logger.debug("Harness delegation: summary not read: %s", exc)
        summary = ""
    if summary.strip():
        parts.append("What the conversation was about (its summary, UNVERIFIED: what the request refers to is probably "
                     f'here):\n"""\n{_short(summary.strip(), SUMMARY_CHARS)}\n"""')
    last = (getattr(loop, "_previous_answer", "") or "").strip()
    if last and last not in given_answer:
        parts.append(f'The main assistant\'s last answer (UNVERIFIED):\n"""\n{_short(last, ANSWER_CHARS)}\n"""')
    return parts


# --------------------------------------------------------------------------- #
# Triggers (called by the loop and by the claim check)
# --------------------------------------------------------------------------- #

def schedule(loop: Any, agent: str, reason: str, task: str | None = None, note: str | None = None) -> None:
    """
    Schedules the delegate_task call the loop runs at its next step boundary (run_call). task: the delegated text
    (default: build_task, the user's request with its context); note: the step note that follows the result
    (default RESULT_NOTE). The gate's record of the loop is raised to tier A for this agent.
    """
    from engine.core.ids import new_id
    from engine.domains.framework.agent_gate import escalate

    loop.harness_call = {"id": new_id(), "name": TOOL,
                         "arguments": {"agent": agent, "task": build_task(loop) if task is None else task}}
    loop._harness_delegated = True
    loop.harness_note = note or RESULT_NOTE
    logger.info("Harness delegation to %s: %s", agent, reason)
    loop._trace.event("harness_delegation", f"CarlEgid delegates to {agent}: {reason}", problem=True, agent=agent)
    escalate(loop, agent, reason)
    recorder = getattr(getattr(loop._ctx, "delegation", None), "recorder", None)
    if recorder is not None:
        try:
            recorder.decision("harness_delegation", reason, agent=agent)
        except Exception as exc:
            logger.debug("Harness delegation not recorded: %s", exc)


def after_second_claim(loop: Any, named: list[str], offered: list[str]) -> bool:
    """
    (a) The claim check found a second false claim in the turn (the answer is already withdrawn from the interface):
    True when CarlEgid will start the agent itself (the loop goes on), False to deliver the flagged answer.
    """
    if not allowed(loop):
        return False
    offered = offered or _offers(loop)
    user = user_named(loop, _turn_texts(loop))
    agent = choose(loop, user, named, offered, top_offer=len(offered) == 1 and top_offer_confident(loop))
    if not agent:
        return False
    schedule(loop, agent, "the model claimed an agent twice without calling it")
    return True


async def review_first_step(loop: Any, turn: Any, message_id: str) -> bool:
    """
    (b) The model's first answer of the turn, when the user asked for an agent. True: a final answer was withdrawn and
    the delegation runs before the next model call. False: nothing to do, or the answer's tool calls run first (the
    delegation follows them).
    """
    loop._harness_first_seen = True
    if not allowed(loop):
        return False
    texts = _turn_texts(loop)
    from engine.agents.loop.capability_check import AGENT_CALL_TOOLS, agents_named, claimed_sentences, known_agents
    from engine.domains.framework.agent_gate import record_of
    from engine.domains.framework.on_demand import mentioned

    # The gate read the request once (record.explicit); the messages written during the turn are read here
    record = record_of(loop)
    later = texts[1:] if record is not None else texts
    asked = record is not None and record.explicit
    if not asked and not any(EXPLICIT.search(text.replace("’", "'")) or mentioned(text) for text in later):
        return False                                     # the common case: no agent asked for, nothing read
    offered = _offers(loop)
    names = frozenset(offered) | {name for name, _ in known_agents(loop)}
    if not asked and not any(explicit_request(text, names) for text in later):
        return False
    user = user_named(loop, texts)
    claimed: list[str] = []
    if not turn.tool_calls:
        known = known_agents(loop)
        for _, _, sentence, _ in claimed_sentences(turn.content):
            claimed += [name for name in agents_named(sentence, known) if name not in claimed]
    agent = choose(loop, user, claimed, offered, top_offer=top_offer_confident(loop))
    if not agent:
        return False
    called = {str(call.get("name")) for call in turn.tool_calls or []}
    if called & (AGENT_CALL_TOOLS | _own_tools(agent)):
        return False                                     # the model called the agent (or its own tools) itself
    schedule(loop, agent, "the user asked for an agent and the model's first step called none")
    if turn.tool_calls:
        return False                                     # its calls run first, the delegation follows them
    from engine.core import stream_events

    await loop._ctx.emit(stream_events.StreamEvent("message_withdrawn", {"id": message_id}))
    await loop._ctx.emit(stream_events.message_end({"id": message_id, "role": "assistant", "content": ""}))
    return True


async def run_call(loop: Any) -> bool:
    """
    Runs the scheduled delegate_task call through the loop's normal tool path, as an assistant message with the
    call and its result. True when the result ends the turn (the agent asked the user a question).
    """
    from engine.core import stream_events
    from engine.core.i18n import msg
    from engine.core.ids import new_id

    call, loop.harness_call = loop.harness_call, None
    note, loop.harness_note = getattr(loop, "harness_note", "") or RESULT_NOTE, ""
    if getattr(loop, "verification", None) is not None:   # a baseline started at step 1 ends before any other work
        from engine.coding.verification.early_baseline import settle
        await settle(loop.verification, [call])
    agent = str(call["arguments"].get("agent") or "")
    if call["name"] == TOOL:
        await loop._ctx.emit(stream_events.status(msg(STATUS, agent=_label(agent))))
    elif call["name"] == "web_search":                   # harness_search.py: a search the answer only claimed
        from engine.agents.loop.harness_search import STATUS as SEARCHING
        await loop._ctx.emit(stream_events.status(msg(SEARCHING, query=call["arguments"].get("query", ""))))
    else:                                                # harness_announced.py: a step the answer only announced
        from engine.agents.loop.harness_announced import STATUS as RUNNING
        await loop._ctx.emit(stream_events.status(msg(RUNNING, tool=call["name"])))
    message_id = new_id()
    model = loop._config.model.name
    streaming = bool(getattr(loop._config, "stream_to_user", False))
    if streaming:
        await loop._ctx.emit(stream_events.message_start(message_id, model))
    saved = loop._transcript.add_assistant("", "", [call], model, message_id)
    if streaming:
        await loop._ctx.emit(stream_events.message_end(saved))
    await loop._execute_tool_calls([call])
    loop._persist_step()
    if loop._end_turn_text:
        return True
    loop.add_note(note.format(agent=agent, tool=TOOL) if call["name"] == TOOL else note)
    return False
