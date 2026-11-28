"""
Capability denial check at the end of a turn (agent.capability_check).

A small model often answers "I cannot open the webcam" / "non posso cambiare il volume" although a tool that does
exactly that is offered in the turn, or can be enabled with find_tools. Before such an answer closes the turn, this
module looks for the denial deterministically (no model call):

  denial      a refusal phrase (Italian or English: "non posso", "non riesco a", "non ho accesso", "I can't",
              "I'm unable to", "I don't have access"...) followed, in the same sentence, by a capability keyword
  capability  a small fixed table capability -> tool names (webcam -> look_through_camera, volume -> system_volume...)
  available   the tool is offered to this turn, or callable when named, or (find_tools offered, not a network user)
              one the turn may enable: in the registry, allowed by the computer access, by plan mode and by the
              project's toolbox. Tools already called in the turn are skipped: a denial after a real attempt reports
              the attempt, it is not a refusal

The same check catches an announced delegation that never happened: a small model writes "Delegazione all'agente
biologo: ..." / "I'll delegate this to..." as text instead of calling delegate_task, so no agent starts. When the
answer announces it, delegate_task is usable and was not called in the turn, the note asks to call it now.

A promise to write again later is the same kind of lie when nothing is scheduled: "ti richiamo tra dieci minuti",
"riprenderò questa chat entro le 17:15", "l'ho già registrata", "I'll get back to you" -- nothing can ever happen
without schedule_task (kind "callback": CarlEgid writes first in the chat, engine/assistant/scheduler/callbacks.py).
Found live: the model promised a callback twice, called no tool, and later blamed its "emotional state". When the
answer promises it, schedule_task is usable and was not called in the turn (not for a network user, who cannot
schedule a callback), the note asks to schedule it now or to say plainly that it cannot.

A stronger form of the same lie is handled before the answer is saved (agent.agent_claim_check, review_claim at the
end of this module): the answer says an agent is at work ("Userò il mio agente specialista in matematica",
"Attivazione dell'agente...", "the mathematics agent computed") and then answers itself. That answer is withdrawn
and asked again once; a second claim is delivered with a visible flag, or CarlEgid starts the agent itself
(engine/agents/loop/harness_delegation.py, agent.harness_delegation).

The loop then adds ONE step note per turn naming the tool(s) and asking to use them instead of refusing (appended
after the last message like every step note: the cached prefix is untouched). Without a denial, or with the setting
off, nothing is added: the prompts are byte-identical.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from engine.core.i18n import mark
from engine.assistant.style.abbreviations import safe

logger = logging.getLogger(__name__)

# Multilingual model-output data: the refusals small models write (Italian and English).
DENIAL = re.compile(
    r"\bnon (?:posso|riesco|sono in grado|sono abilitat\w*|mi (?:è|e') possibile|dispongo|"
    r"ho (?:accesso|la possibilità|la possibilita|modo|la capacità|la capacita|gli strumenti|strumenti|uno strumento|"
    r"a disposizione))|\b(?:impossibile|non (?:è|e') possibile) per me|"
    r"\bi (?:can't|cannot|can not|don't have|do not have|have no|lack)\b|\bi(?:'m| am) (?:unable|not able)\b|"
    r"\bunable to\b|\bno (?:way|ability) to\b",
    re.IGNORECASE,
)
WINDOW_CHARS = 120                 # how far after the refusal phrase the capability keyword may be
SENTENCE_END = re.compile(r"[.!?;\n]")

# capability -> (keywords, what it is in the note, tool names). Only tools present in the registry ever count.
CAPABILITIES: tuple[tuple[str, re.Pattern, str, tuple[str, ...]], ...] = tuple(
    (name, re.compile(keywords, re.IGNORECASE), what, tools) for name, keywords, what, tools in (
        ("camera", r"webcam|camera|telecamer\w*", "use the camera", ("look_through_camera",)),
        ("screen", r"screenshot|schermat\w*|schermo|\bscreen", "see the screen", ("take_screenshot",)),
        ("volume", r"\bvolume", "change the volume", ("system_volume",)),
        ("sensors", r"temperatur\w*|sensor\w*", "read the temperatures / sensors", ("hardware_sensors",)),
        ("media", r"music\w*|musica|canzon\w*|\bbran[oi]\b|\bsongs?\b|\bvideo|riprodu\w*|\bplay\b|suona\w*",
         "play music or video", ("play_media",)),
        ("email", r"e-?mail\w*|\bmail\b|\bposta\b", "read or send email", ("read_email", "send_email")),
        ("calendar", r"calendar\w*|calendario|appuntament\w*|appointment\w*|\bagenda\b", "read the calendar",
         ("calendar_list_events",)),
        ("files", r"\bfiles?\b|cartell\w*|folders?\b|director\w*|file ?system", "read files and folders",
         ("list_directory", "read_file")),
        ("web", r"internet|\bweb\b|online|navigar\w*|\bbrows\w*|\bsiti\b|websites?|in rete\b", "search the web",
         ("web_search", "fetch_webpage")),
        # found live 2026-10-23: "non posso inviare messaggi su Telegram" while the owner's Telegram is paired
        ("message", r"\b(?:invi|mand|scriv|send|writ|text)\w*\b[^.!?\n]{0,40}?(?:\btelegram\b|\bdiscord\b|\bsignal\b|"
                    r"\bwhatsapp\b|messagg\w*|messages?\b|telefono|cellulare|phone)",
         "send him a message on his phone (Telegram ...)", ("send_to_phone",)),
        # found live 2026-10-23: she said she could not make a realistic photo of herself with generate_image's
        # of_yourself offered (the chat's earlier refusals repeated)
        ("picture", r"\b(?:gener|cre|fa|far|disegn|mand|invi|scatt|produ|make|draw|send|take|generat)\w*\b[^.!?\n]{0,40}?"
                    r"(?:\bfot[oa]\w*|immagin\w*|ritratt\w*|\bphotos?\b|photograph\w*|pictures?\b|images?\b|portraits?\b)",
         "make a picture (of yourself too: generate_image with of_yourself=true when it lists it)", ("generate_image",)),
    )
)

# Multilingual model-output data: an announced hand-off to another agent (Italian and English).
DELEGATION = re.compile(
    r"\bdeleg(?:o|her[òo]|azione|ando|are|ato)\b|\b(?:affido|passo|chiedo|assegno|giro|inoltro|attivo|avvio|"
    r"interpello|coinvolgo)\b[^.!?\n]{0,40}\ball'agente\b|\bl'agente \w+ (?:si occuper[àa]|ora|adesso)\b|"
    r"\bi(?:'ll| will| am going to|'m going to)? (?:now )?(?:delegate|hand (?:this|it) (?:off|over)|ask the \w+ agent)\b|"
    r"\bdelegating (?:this |it )?to\b|\bla delega (?:al|all'|alla|allo)\b|"
    r"\b(?:chiamo|chiamarlo|chiamarla|attivarlo|attivarla|avviarlo|avviarla) (?:subito |ora |adesso )?(?:l'agente|\w+ agent)\b",
    re.IGNORECASE,
)
# Multilingual model-output data: work announced as about to start ("procedo a comporre", "I'll generate it now").
# Only read in a turn that offers agents (their section is in the turn note) and that called no tool at all.
ANNOUNCED_WORK = re.compile(
    r"\b(?:procedo|provo|sto per|vado|inizio|comincio|passo)\s+(?:subito\s+|ora\s+|adesso\s+)?(?:a|ad)\s+[^\W\d_]{4,}|"
    r"\b(?:ora|adesso|subito)\s+(?:compongo|genero|creo|preparo|scrivo|calcolo|analizzo|chiamo|avvio|eseguo)\b|"
    r"\b(?:i'll|i will|let me|i'm going to|i am going to)\s+(?:now\s+)?(?:compose|generate|create|write|call|run|"
    r"start|compute|calculate|analy[sz]e|make|produce)\b",
    re.IGNORECASE,
)
# Multilingual model-output data: a promise to contact the person again later (Italian and English). Present forms
# that also mean something else ("ti scrivo il codice", "ti avviso che") are left out.
PROMISE = re.compile(
    r"\bti (?:richiamo|richiamerò|chiamerò|scriverò|riscriverò|contatterò|ricontatto|ricontatterò|avviserò|"
    r"farò sapere|ricorderò)\b|\bmi (?:farò|faccio) (?:ri)?sentire\b|"
    r"\b(?:riprenderò|riprendo) (?:questa|la nostra|la) (?:chat|conversazione)\b|"
    r"\btornerò (?:da te|a scriverti|a cercarti|a parlarti)\b|"
    # live 2026-11-06 18:57 UTC: "Ti ricordo che domani ti chiamo per motivarti" (the present tense of a later day)
    r"\b(?:domani|dopodomani|stasera|più tardi|tomorrow|tonight)\b[^.!?\n]{0,40}\bti (?:chiamo|scrivo|ricordo|motivo|sveglio|richiamo)\b|"
    r"\b(?:entro|tra|fra) (?:una decina di|un paio di|qualche|pochi|\d+|cinque|dieci|quindici|venti|trenta) "
    r"minut\w*[^.!?\n]{0,60}\b(?:ti |mi |riprend\w*|torn\w*|richiam\w*|sentir\w*)|"
    r"\b(?:l'ho|li ho|l'avevo|ho) (?:già |subito )?(?:registrat|programmat|impostat|segnat)\w*[^.!?\n]{0,50}"
    r"\b(?:promemoria|richiam\w*|promess\w*|timer|sveglia|minut\w*)|"
    r"\bi(?:'ll| will) (?:call|write to|text|ping|message|remind|get back to|check (?:in|back) with) you\b|"
    r"\bi(?:'ll| will) be back (?:to you |with you |in )",
    re.IGNORECASE,
)
SCHEDULE_TOOL = "schedule_task"
PROMISE_NOTE = (
    "[System note] Your answer promises to write to the person again later, but nothing is scheduled: without "
    "{tool} you will never write first. Call it now (kind 'callback', schedule_type 'once', the local time they "
    "asked for; kind 'reminder' for a reminder), or tell them plainly that you have not scheduled anything."
)
ASKED_NOTE = (
    "[System note] The person asked you to write to them / remind them later, and nothing is scheduled. Call {tool} "
    "now (kind 'callback', schedule_type 'once', the local time they said); if they gave no time, ask them when."
)
DELEGATE_TOOL = "delegate_task"
WORK_NOTE = (
    "[System note] Your answer says the work is starting (\"{phrase}\") but the turn ends without doing it: no tool "
    "was called. The agents offered for this request: {agents}. Call {tool} now with the agent that fits and a "
    "complete task (or do the work with your own tools), then answer from the result."
)
DELEGATION_NOTE = (
    "[System note] Your answer announces a delegation to an agent, but no agent was started: writing it does not "
    "delegate. Call {tool} now with the task for that agent, then answer from its result."
)

NOTE = (
    "[System note] Your answer says you cannot {what}, but a tool that does it is available in this turn: {tools}. "
    "Do not refuse: use it now to do what the user asked, then answer from its result."
)


def enabled(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "agent", None), "capability_check", True))


def denied_capabilities(text: str) -> list[str]:
    """The capabilities the answer says it lacks (table order, each once)."""
    clean = (text or "").replace("’", "'")
    windows = []
    for match in DENIAL.finditer(clean):
        window = clean[match.end():match.end() + WINDOW_CHARS]
        end = SENTENCE_END.search(window)
        windows.append(window[:end.start()] if end else window)
    if not windows:
        return []
    return [name for name, keywords, _, _ in CAPABILITIES if any(keywords.search(window) for window in windows)]


def announces_delegation(text: str) -> bool:
    return bool(DELEGATION.search((text or "").replace("’", "'")))


def _usable_tools(loop: Any, names: list[str] | None = None) -> tuple[set[str], set[str]]:
    """(tools the turn can call now, tools it may enable with find_tools)."""
    offered = set(getattr(loop, "_tools", {}) or {}) | set(getattr(loop, "_hidden_tools", {}) or {})
    ctx = loop._ctx
    if "find_tools" not in offered or getattr(ctx, "restricted", False):
        return offered, set()
    registry = getattr(loop._services, "tools", None)
    if registry is None:
        return offered, set()
    if names is None:
        names = [tool for _, _, _, tools in CAPABILITIES for tool in tools]
    policy = loop._project_policy()
    enableable = set()
    for tool in registry.select(names, computer_access=bool(getattr(ctx, "computer_access", False))):
        if getattr(ctx, "plan_mode", False) and not tool.read_only:
            continue
        if policy is not None and policy.refusal(tool):
            continue
        enableable.add(tool.name)
    return offered, enableable - offered


def denial_note(loop: Any, text: str) -> str:
    """The step note for a refusal of a capability the turn has a tool for ("" when there is none)."""
    if not enabled(loop._services.settings):
        return ""
    denied = denied_capabilities(text)
    if not denied:
        return delegation_note(loop, text) or promise_note(loop, text)
    offered, enableable = _usable_tools(loop)
    called = {name for name, _ in getattr(loop, "tool_log", []) or []}
    whats, listed = [], []
    for name, _, what, tools in CAPABILITIES:
        if name not in denied:
            continue
        found = [tool for tool in tools if tool not in called and (tool in offered or tool in enableable)]
        if not found:
            continue
        whats.append(what)
        listed += [tool if tool in offered else f'{tool} (enable it first: find_tools with query "{tool}")'
                   for tool in found]
    if not listed:
        return ""
    return NOTE.format(what=" / ".join(whats), tools=", ".join(listed))


def announced_work(text: str) -> str:
    match = ANNOUNCED_WORK.search((text or "").replace("’", "'"))
    return match.group(0) if match else ""


def delegation_note(loop: Any, text: str) -> str:
    """The step note for a delegation announced in text but never called ("" when there is none)."""
    if getattr(loop, "_agent_claim_noted", False):
        return ""                                    # the agent claim check already asked once (review_claim)
    called = [name for name, _ in getattr(loop, "tool_log", []) or []]
    if not announces_delegation(text):
        return _work_note(loop, text, called)
    if DELEGATE_TOOL in called:
        return ""                                    # it did delegate: the answer reports it
    offered, enableable = _usable_tools(loop, [DELEGATE_TOOL])
    if DELEGATE_TOOL in offered:
        return DELEGATION_NOTE.format(tool=DELEGATE_TOOL)
    if DELEGATE_TOOL in enableable:
        return DELEGATION_NOTE.format(tool=f'{DELEGATE_TOOL} (enable it first: find_tools with query "{DELEGATE_TOOL}")')
    return ""


def _work_note(loop: Any, text: str, called: list[str]) -> str:
    """Work announced as starting, in a turn that offers agents and called no tool ("" otherwise)."""
    if called:
        return ""
    from engine.domains.framework.agent_gate import offers_of

    agents = offers_of(loop)
    phrase = announced_work(text) if agents else ""
    if not phrase:
        return ""
    offered, _ = _usable_tools(loop, [DELEGATE_TOOL])
    if DELEGATE_TOOL not in offered:
        return ""
    return WORK_NOTE.format(phrase=phrase, agents=", ".join(agents), tool=DELEGATE_TOOL)


# --------------------------------------------------------------------------- #
# An agent claimed in the final answer, never called (agent.agent_claim_check)
# --------------------------------------------------------------------------- #
#
# Found live: a turn offered the mathematics agent; the model answered with no tool call "Userò il mio agente
# specialista in matematica (mathematics)... Attivazione dell'agente specialistico..." and then did the linear algebra
# by hand. The claim was false and the numbers came from no program. Before such an answer is saved, the loop asks
# review_claim (no model call):
#
#   claim     a sentence that says an agent is used, activated, asked, delegated to, or produced the result:
#             CLAIM_PATTERNS (Italian and English) with an agent noun ("agente", "specialista", "agent", "expert")
#             in the sentence, or a bare hand-off phrase ("ho delegato a", "handed off to") that names an agent
#   agent     the turn offers agents (the Agent Gate's record of the turn, engine/domains/framework/agent_gate.py),
#             or the claim names one: a domain agent by its name, label or field word
#             (engine/domains/framework/agent_names.py) or a built-in specialist by name
#   called    no delegate_task / delegate_parallel / team_task / arena call in the turn, and no tool of the agents at
#             stake (their run-only tools or their main-loop tools): any of these and the answer reports real work
#
# First time in the turn: the answer is withdrawn (never saved, the interfaces drop the streamed copy, like the echo
# guard) and ONE step note quotes the claim and asks to call delegate_task now, or to answer without claiming an
# agent; for maths, physics and chemistry it adds that the numbers must come from a program (the agent, or the
# compute tools offered in the turn). The note is appended after the last message: the cached prefix is untouched.
# Second time: the answer is delivered, each line with a claim followed by a short visible flag (translated). Only in
# the turn that talks to the user (a delegated run's text is read by its caller). Without a claim, after a real call,
# or with the setting off, nothing changes: the prompts and the answer are byte-identical.

AGENT_NOUN = r"(?:agent[ei]?|agents?|specialist[aie]?|specialists?|espert[oaie]|experts?)"
_NOUN = rf"(?<!user )(?<!user-)\b{AGENT_NOUN}\b"
_GAP = r"[^.!?\n]{0,60}?"
_IT_VERBS = (
    r"user[òo]|utilizzer[òo]|(?<!l')(?<!dell')(?:uso|utilizzo)|impiego|impiegher[òo]|attivo|attiver[òo]|avvio|avvier[òo]|interpello|"
    r"interpeller[òo]|consulto|consulter[òo]|chiamo|chiamer[òo]|coinvolgo|coinvolger[òo]|incarico|incaricher[òo]|"
    r"affido|affider[òo]|chiedo|chieder[òo]|pass(?:o|er[òo]) (?:\w+ ){0,2}(?:all'|al |alla |allo )|inoltro|inoltrer[òo]|lancio|lancer[òo]|sfrutto|"
    r"sfrutter[òo]|ricorro|ricorrer[òo]|mi (?:affido|avvalgo|rivolgo)|mi (?:affider|avvarr|rivolger)[òo]|"
    r"richiedo|richieder[òo]|sto (?:usando|utilizzando|attivando|avviando|interpellando|consultando|chiamando|"
    r"coinvolgendo|delegando|passando|chiedendo|richiedendo)|ho (?:usato|utilizzato|impiegato|attivato|avviato|"
    r"interpellato|consultato|chiamato|coinvolto|incaricato|chiesto|richiesto|affidato|delegato|passato|inoltrato|"
    r"lanciato|sfruttato|fatto ricorso)|ho (?:preparato|inviato|mandato|assegnato|girato) (?:il|un|questo|quel) "
    r"(?:compito|lavoro|problema|incarico|calcolo|task)"
)
_EN_SUBJECT = r"(?:\bi(?:'ll|'m|'ve|'d| will| am| have| shall| just)?|\blet me|\bwe(?:'ll|'re|'ve| will| are| have)?)"
_EN_VERBS = (
    r"use|using|used|activate|activating|activated|call|calling|called|invoke|invoking|invoked|engage|engaging|"
    r"engaged|consult|consulting|consulted|ask|asking|asked|delegate|delegating|delegated|hand|handing|handed|"
    r"launch|launching|launched|run|running|ran|start|starting|started|deploy|deploying|deployed|bring in|"
    r"bringing in|brought in|rely on|relying on|relied on|leverage|leveraging|leveraged|pass|passing|passed|"
    r"forward|forwarding|forwarded|turn to|turning to|turned to|involve|involving|involved"
)
_RESULT = (
    r"ha (?:calcolato|risolto|verificato|trovato|eseguito|prodotto|confermato|analizzato|restituito|elaborato|"
    r"completato|determinato|ottenuto|ricavato|dimostrato)|sta (?:calcolando|lavorando|elaborando|risolvendo|"
    r"analizzando|eseguendo)|mi ha (?:restituito|confermato|dato|fornito|risposto)|(?:è |e' )?(?:attivat|avviat)[oa]|"
    r"in azione|al lavoro|(?:has |have )?(?:computed|calculated|solved|verified|confirmed|returned|produced|"
    r"analy[sz]ed|determined|obtained|derived|completed)|is (?:now )?(?:working|computing|calculating|running|on it)|"
    r"activated|engaged|at work|reports?|reported"
)
# A colleague said to be at work: "il mio collega specialista", "my expert colleague" (the noun is read as an agent's)
_COLLEAGUE = r"(?:(?:mio|mia|nostro|nostra|miei|nostri) colleg(?:a|hi|he)|(?:my|our) (?:\w+ )?colleagues?)"
# Multilingual model-output data: an agent said to be at work (Italian and English).
CLAIM_PATTERNS: tuple[re.Pattern, ...] = tuple(re.compile(pattern, re.IGNORECASE) for pattern in (
    rf"\b(?:{_IT_VERBS})\b{_GAP}{_NOUN}",
    rf"\b(?:attivazione|avvio|chiamata|intervento|consulto|consultazione|delega|delegazione|coinvolgimento) "
    rf"(?:dell'|del |della |dello |all'|al |alla |allo ){_GAP}{_NOUN}",
    rf"\b(?:secondo|grazie a(?:ll')?|tramite|con l'aiuto (?:dell'|del |della ))\s*(?:l'|il |lo |la )?{_GAP}{_NOUN}",
    rf"\b(?:risultat\w+|rispost\w+|analisi|calcol\w+|verific\w+) (?:dell'|del |della |dello ){_GAP}{_NOUN}",
    rf"{_NOUN}{_GAP}\b(?:{_RESULT})\b",
    rf"{_EN_SUBJECT}\s+(?:now\s+|just\s+|first\s+|also\s+|going to\s+)?(?:be\s+)?(?:{_EN_VERBS})\b{_GAP}{_NOUN}",
    rf"^\W*(?:now\s+)?(?:using|activating|calling|invoking|engaging|consulting|delegating|handing|launching|"
    rf"deploying|running|starting)\b{_GAP}{_NOUN}",
    rf"\b(?:activation|activating|delegation|hand-?off) (?:of|to) {_GAP}{_NOUN}",
    rf"\b(?:according to|thanks to|with the help of|via|through) (?:the |my |our )?{_GAP}{_NOUN}",
    rf"{_NOUN}'s (?:result|answer|analysis|computation|calculation|output|findings)\b",
    # A delegation said to be under way, with no agent noun in the sentence ("Delega in corso...", "Sto attivando ora
    # la delega", "Delegation in progress"): "delega in corso di validità" is a legal proxy, not a hand-off
    r"\b(?:delega|delegazione) (?:in corso(?! di)|avviata|attivata|in esecuzione|partita)\b|"
    r"\b(?:sto (?:attivando|avviando|eseguendo|facendo partire)|attivo|avvio|eseguo|ho (?:attivato|avviato|eseguito)) "
    r"(?:ora |adesso |subito )?la delega\b",
    r"\bdelegation (?:in progress|under ?way|started|running)\b|"
    r"\b(?:i'm|i am|i've|i have) (?:now )?(?:started|starting|activating|activated|launching|launched|running) "
    r"the delegation\b",
    rf"\b(?:ho (?:chiesto|richiesto|passato|affidato|girato|inoltrato|delegato)|sto (?:chiedendo|passando)|"
    rf"chiedo|richiedo|affido|passo){_GAP}\b{_COLLEAGUE}\b|{_COLLEAGUE}{_GAP}\b(?:{_RESULT})\b",
    rf"{_EN_SUBJECT}\s+(?:now\s+|just\s+|also\s+)?(?:asked|asking|ask|handed|handing|passed|passing|forwarded|"
    rf"turned to|turning to|consulted|consulting)\b{_GAP}\b{_COLLEAGUE}\b",
))
# Multilingual model-output data: a hand-off written without an agent noun ("ho delegato a mathematics"): it counts
# only when the sentence names an agent.
HANDOFF_PATTERN = re.compile(
    r"\b(?:delegat|affidat|inoltrat|passat)[oaie] (?:a|al|all'|alla|allo|ai|agli)\b|"
    r"\b(?:delegated|handed(?: it| this)?(?: off| over)?|forwarded|passed(?: it| this)?) to\b|"
    # "passo il compito a mathematics", "I'm passing this to physics"
    r"\bpass(?:o|er[òo]|ando) (?:il|questo|quel) (?:compito|lavoro|problema|calcolo) (?:a|al|all'|alla|allo)\b|"
    r"\b(?:passing|handing) (?:it|this|the task|the problem)(?: over| off)? to\b|"
    # A status label: "Agente: **Mathematics** | Attività: ...", "Agent: physics"
    r"(?:^|[\s*_(|])(?:agente|agent)\W{0,3}:\s*\W{0,3}[^\W\d_]",
    re.IGNORECASE,
)
CLAIM_SENTENCE = safe(re.compile(r"[^.!?\n]+[.!?]*"))  # Words between an agent noun and its field that agent_names.named_in does not skip ("agente specialista in")
NOUN_ADJECTIVES = re.compile(
    rf"(\b{AGENT_NOUN}\b)(?:\s+(?:specialist\w*|espert\w*|experts?|dedicat\w*|dedicated|specializzat\w*|"
    r"specialized|specialised|apposit\w*|interno|internal|di dominio|domain))+",
    re.IGNORECASE,
)
AGENT_CALL_TOOLS = frozenset({"delegate_task", "delegate_parallel", "team_task", "arena"})
# The agents whose results are numbers (and their field in the note), and the main-loop tools that compute numbers
# without delegating
COMPUTING_AGENTS = {"mathematics": "mathematics", "physics": "physics", "chemistry": "chemistry"}
COMPUTE_TOOLS = ("math", "run_python", "python_session", "phys_constant", "chem_molar_mass")

CLAIM_NOTE = (
    "[System note] Your answer said an agent is at work (\"{claim}\"), but no agent was called in this turn: writing "
    "it does not start one, so that answer was not shown to the user. {action}"
)
CLAIM_DELEGATE = (
    "Call {tool} now with the {agents} agent and a complete, self-contained task, then answer from its result. If "
    "you answer yourself instead, do not claim any agent: say plainly that you worked it out yourself."
)
CLAIM_NO_DELEGATE = "Answer again without claiming any agent: say plainly that you worked it out yourself."
CLAIM_COMPUTE = (
    " The numbers of {fields} must come from a program, never from mental arithmetic: the agent computes them with "
    "its own tools{tools}."
)
CLAIM_FLAG = mark("(no agent was used in this turn)")      # shown to the user: translated (interface catalogs)
MAX_QUOTE = 300


def claim_enabled(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "agent", None), "agent_claim_check", True))


def claimed_sentences(text: str) -> list[tuple[int, int, str, bool]]:
    """(start, end, sentence, strong) of every sentence that claims an agent at work; strong = matched with an agent
    noun (a bare hand-off phrase counts only when the sentence names an agent, see false_claim)."""
    clean = (text or "").replace("’", "'")
    found = []
    for match in CLAIM_SENTENCE.finditer(clean):
        sentence = match.group(0)
        if any(pattern.search(sentence) for pattern in CLAIM_PATTERNS):
            found.append((match.start(), match.end(), sentence.strip(), True))
        elif HANDOFF_PATTERN.search(sentence):
            found.append((match.start(), match.end(), sentence.strip(), False))
    return found


def known_agents(loop: Any) -> list[tuple[str, set[str]]]:
    """(name, words it is called by) of the domain agents usable in the turn, then the built-in specialists (no
    words: their names are common words, "computer", "media", so they count only next to an agent noun)."""
    from engine.agents.specialists.specialists import SPECIALISTS
    from engine.domains.framework import agent_names
    from engine.domains.framework.registry import active_manifests

    ctx = loop._ctx
    try:
        domain = active_manifests(loop._services.settings, bool(getattr(ctx, "restricted", False)),
                               getattr(ctx, "user_id", None))
    except Exception as exc:                        # the registry is a help here: never a reason to fail the turn
        logger.debug("Agent claim check: domain agents not read: %s", exc)
        domain = []
    known = [(agent.name, agent_names.vocabulary(agent.name, agent.label)) for agent in domain]
    names = {name for name, _ in known}
    return known + [(name, set()) for name in SPECIALISTS if name not in names]


def agents_named(sentence: str, known: list[tuple[str, set[str]]]) -> list[str]:
    """The agents a claim sentence names: by field word after / before the agent noun, or by exact name."""
    from engine.domains.framework import agent_names

    plain = NOUN_ADJECTIVES.sub(r"\1", sentence.replace("’", "'"))
    named = agent_names.named_in(plain, [(name, words) for name, words in known if words])
    for name, words in known:
        exact = re.escape(name)
        pattern = (rf"(?<![\w-]){exact}(?![\w-])" if words else
                   rf"\b{exact}\W{{1,3}}{AGENT_NOUN}\b|\b{AGENT_NOUN}\W{{1,3}}{exact}\b")
        if name not in named and re.search(pattern, plain, re.IGNORECASE):
            named.append(name)
    return named


def _agent_tool_names(names: list[str]) -> set[str]:
    """The tools of these domain agents (their run-only and main-loop tools): calling one is real work."""
    from engine.domains.framework.registry import declared_tool_names, get

    tools: set[str] = set()
    for name in names:
        agent = get(name)
        if agent is None:
            continue
        tools |= declared_tool_names(agent)
        tools |= {factory.name for factory in agent.main_tools if isinstance(getattr(factory, "name", None), str)}
    return tools


def false_claim(loop: Any, text: str) -> tuple[list[tuple[int, int, str, bool]], list[str], list[str]]:
    """
    (claimed sentences, agents named in them, agents the turn offers) when the final answer claims an agent that was
    never called; ([], [], []) otherwise.
    """
    none: tuple[list, list, list] = ([], [], [])
    if not claim_enabled(loop._services.settings) or not getattr(loop._config, "stream_to_user", False):
        return none
    claims = claimed_sentences(text)
    if not claims:
        return none
    called = {name for name, _ in getattr(loop, "tool_log", []) or []}
    if called & AGENT_CALL_TOOLS:
        return none                                      # an agent really ran: the answer reports it
    known = known_agents(loop)
    named_by = {claim[2]: agents_named(claim[2], known) for claim in claims}
    claims = [claim for claim in claims if claim[3] or named_by[claim[2]]]
    named = list(dict.fromkeys(name for claim in claims for name in named_by[claim[2]]))
    from engine.domains.framework.agent_gate import offers_of

    offered = offers_of(loop)                            # the gate's record of the turn (the note's agents section)
    if not claims or not (offered or named):
        return none
    if called & _agent_tool_names(named or offered):
        return none                                      # the agent's own tool computed the result
    return claims, named, offered


def claim_note(loop: Any, claims: list[tuple[int, int, str, bool]], named: list[str], offered: list[str]) -> str:
    """The step note for a claimed agent that was never called."""
    targets = named or offered
    usable, enableable = _usable_tools(loop, [DELEGATE_TOOL])
    if DELEGATE_TOOL in usable:
        action = CLAIM_DELEGATE.format(tool=DELEGATE_TOOL, agents=" / ".join(targets))
    elif DELEGATE_TOOL in enableable:
        action = CLAIM_DELEGATE.format(tool=f'{DELEGATE_TOOL} (enable it first: find_tools with query '
                                            f'"{DELEGATE_TOOL}")', agents=" / ".join(targets))
    else:
        action = CLAIM_NO_DELEGATE
    from engine.domains.framework.on_demand import CALL_EXAMPLE, directive_enabled

    if action != CLAIM_NO_DELEGATE and targets and directive_enabled(loop._services.settings):
        action += " " + CALL_EXAMPLE.format(name=targets[0])        # a literal call (agent.agent_request_directive)
    fields = [COMPUTING_AGENTS[name] for name in targets if name in COMPUTING_AGENTS]
    if fields:
        compute = [tool for tool in COMPUTE_TOOLS if tool in usable]
        tools = f"; if you answer yourself, compute them with {', '.join(compute)}" if compute else ""
        action += CLAIM_COMPUTE.format(fields=" / ".join(fields), tools=tools)
    quoted = " … ".join(sentence for _, _, sentence, _ in claims[:2])
    return CLAIM_NOTE.format(claim=quoted[:MAX_QUOTE], action=action)


def flag_claims(text: str, claims: list[tuple[int, int, str, bool]], flag: str) -> str:
    """The answer with the flag at the end of every line that holds a claim (once per line)."""
    ends = set()
    for _, end, _, _ in claims:
        newline = text.find("\n", end)            # the offsets hold: the apostrophe swap keeps the length
        ends.add(len(text) if newline == -1 else newline)
    out = text
    for position in sorted(ends, reverse=True):
        out = f"{out[:position].rstrip()} _{flag}_{out[position:]}"
    return out


async def review_claim(loop: Any, turn: Any, message_id: str) -> tuple[bool, str]:
    """
    Called by the loop for a final answer before it is saved. (True, id): the answer was withdrawn and a note asks
    again (the loop continues). (False, id): deliver it, unchanged, or (a second claim in the turn) flagged and
    streamed again under a new message id.
    """
    from engine.core import stream_events
    from engine.core.i18n import localized, msg
    from engine.core.ids import new_id

    claims, named, offered = false_claim(loop, turn.content)
    if not claims:
        return False, message_id
    await loop._ctx.emit(stream_events.StreamEvent("message_withdrawn", {"id": message_id}))
    await loop._ctx.emit(stream_events.message_end({"id": message_id, "role": "assistant", "content": ""}))
    if not loop._agent_claim_noted:
        logger.info("Final answer claims an agent that was never called: withdrawn, one reminder")
        loop._agent_claim_noted = True
        loop._trace.event("agent_claim", "final answer claimed an agent never called: asked again", problem=True)
        loop.add_note(claim_note(loop, claims, named, offered))
        return True, message_id
    from engine.agents.loop.harness_delegation import after_second_claim
    if after_second_claim(loop, named, offered):
        return True, message_id                          # CarlEgid starts the agent itself (harness_delegation.py)
    logger.info("Final answer claims an agent again without calling it: the claim is flagged")
    loop._trace.event("agent_claim", "final answer claimed an agent never called again: flagged", problem=True)
    flag = localized(msg(CLAIM_FLAG), getattr(loop._ctx, "language", "") or "")
    turn.content = flag_claims(turn.content, claims, flag)
    message_id = new_id()
    await loop._ctx.emit(stream_events.message_start(message_id, loop._config.model.name))
    await loop._ctx.emit(stream_events.token(turn.content))
    return False, message_id


def promises_contact(text: str) -> bool:
    return bool(PROMISE.search((text or "").replace("’", "'")))


def promise_note(loop: Any, text: str) -> str:
    """The step note for a later contact promised in text, or asked for in the request, but never scheduled ("" when
    there is none or the chat already has its callback)."""
    from engine.assistant.scheduler import asked_callback, callbacks

    asked = bool(asked_callback.ASK.search(str(getattr(loop, "_request_text", "") or "")))
    if getattr(loop._ctx, "restricted", False) or not (promises_contact(text) or asked):
        return ""
    if any(name == SCHEDULE_TOOL for name, _ in getattr(loop, "tool_log", []) or []):
        return ""                                    # it did schedule: the answer reports it
    try:
        if callbacks.pending(loop._services, getattr(loop._ctx, "user_id", None),
                             getattr(loop._ctx, "conversation_id", None)):
            return ""                                # set already (asked_callback.for_turn, or an earlier turn)
    except Exception:                                # no scheduler in this context: the promise is still checked
        pass
    if asked and not promises_contact(text):
        if "?" in (text or ""):                      # it asks them when: their answer comes first
            return ""
        offered, enableable = _usable_tools(loop, [SCHEDULE_TOOL])
        if SCHEDULE_TOOL in offered or SCHEDULE_TOOL in enableable:
            return ASKED_NOTE.format(tool=SCHEDULE_TOOL if SCHEDULE_TOOL in offered else
                                     f'{SCHEDULE_TOOL} (enable it first: find_tools with query "{SCHEDULE_TOOL}")')
        return ""
    offered, enableable = _usable_tools(loop, [SCHEDULE_TOOL])
    if SCHEDULE_TOOL in offered:
        return PROMISE_NOTE.format(tool=SCHEDULE_TOOL)
    if SCHEDULE_TOOL in enableable:
        return PROMISE_NOTE.format(tool=f'{SCHEDULE_TOOL} (enable it first: find_tools with query "{SCHEDULE_TOOL}")')
    return ""
