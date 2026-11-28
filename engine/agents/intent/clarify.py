"""
P8: material unknowns and at most ONE targeted question per task (deterministic, no model call).

CarlEgid must not become an assistant that asks too much: a useless question is a regression. The decision is
"ask" only when ALL of these hold:

  1. agent.ask_clarification is not "never" (auto | never; default auto);
  2. somebody can answer: the turn is not autonomous (automation, benchmark, specialist, arena, team role,
     explorer: AgentLoop.intent_is_autonomous);
  3. it is the first turn of the task: no question was asked for it yet (the turn right after a question is its
     answer, a follow-up continues the task: contract.clarify_asked / follows_up);
  4. at least one MATERIAL unknown remains: the references that could not be resolved (resolve.py, only when the
     request cannot be done without them), a name that does not exist but has a close match (P7), a missing detail
     of a short request of a well-known kind (a trip without dates, a meeting without day and time, a message without
     a purpose, a presentation without a topic: only on a fresh chat, never in coding turns), and the model's
     unknowns only when the request names nothing concrete that exists (files, symbols, commands, examples, code,
     links) and no project is open (the agent can find out from the project instead of asking) - unknowns answered by
     the request, the resolved references or the recent chat are dropped first (builder.answered_by);
  5. the request is not trivially executable: a change / creation that names its file is done, not discussed.

Otherwise, when unknowns remain, the note says to make reasonable assumptions for them and state them.
"""

from __future__ import annotations

import re
from typing import Any

from engine.agents.intent import detectors as D
from engine.agents.intent.builder import answered_by
from engine.agents.intent.contract import MAX_UNKNOWNS
from engine.agents.intent.resolve import (CODE_REF, DISCUSSED_REF, ERROR_REF, PAST_REF, PROJECT_REF, THE_FILE_REF,
                                          Resolution, mentions)
from engine.agents.modes.requirements import files_in, prose_of

ASK, ASSUME = "ask", "assume"
NEVER = "never"
SLOT_MAX_WORDS = 14           # missing details are looked for only in short requests (long ones carry them)

# --------------------------------------------------------------------------- #
# Missing details of short requests of well-known kinds (multilingual user-facing data, matched lower-cased)
# --------------------------------------------------------------------------- #

_DAY = (r"today|tomorrow|tonight|monday|tuesday|wednesday|thursday|friday|saturday|sunday|oggi|domani|dopodomani|stasera|"
        r"luned[iì]|marted[iì]|mercoled[iì]|gioved[iì]|venerd[iì]|sabato|domenica|aujourd'hui|demain|lundi|mardi|mercredi|"
        r"jeudi|vendredi|samedi|dimanche|hoy|mañana|lunes|martes|miércoles|jueves|viernes|sábado|domingo|heute|morgen|"
        r"montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonntag|hoje|amanhã|segunda|terça|quarta|quinta|sexta")
_MONTH = (r"jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|"
          r"nov(?:ember)?|dec(?:ember)?|gennaio|febbraio|marzo|aprile|maggio|giugno|luglio|agosto|settembre|ottobre|"
          r"novembre|dicembre|janvier|février|mars|avril|mai|juin|juillet|août|septembre|octobre|novembre|décembre|"
          r"enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|octubre|noviembre|diciembre")
DATE = re.compile(r"\b(?:" + _DAY + r"|" + _MONTH + r")\b|\b\d{1,2}[/.-]\d{1,2}(?:[/.-]\d{2,4})?\b|\b\d{4}-\d{2}-\d{2}\b",
                  re.IGNORECASE)
TIME_OF_DAY = re.compile(r"\b\d{1,2}[:.]\d{2}\b|\b\d{1,2}\s*(?:am|pm)\b|\b(?:at|alle|ore|à|a las|um|às)\s+\d{1,2}\b"
                         r"|\b(?:morning|afternoon|evening|noon|lunch|mattina|mattinata|pomeriggio|sera|mezzogiorno|pranzo|"
                         r"matin|après-midi|soir|mañana|tarde|noche|vormittag|nachmittag|abend|manhã)\b", re.IGNORECASE)
DURATION = re.compile(r"\b\d+\s*-?\s*(?:days?|nights?|weeks?|giorni|giorno|notti|notte|settimane?|gg|jours?|nuits?|"
                      r"semaines?|días?|noches?|semanas?|tage?n?|nächte|wochen?|dias?|noites?)\b"
                      r"|\b(?:one|two|three|four|five|six|seven|ten|a|un|una|due|tre|quattro|cinque|sei|sette|dieci)[- ]"
                      r"(?:day|days|night|nights|week|weeks|giorni|notti|settimana|settimane)\b"
                      r"|\b(?:weekend|week-end|fine settimana|ponte|long weekend)\b|\b(?:dal|from|du|del|vom|de)\s+\d",
                      re.IGNORECASE)

TRIP = re.compile(r"\b(?:trip|travel|journey|vacation|holiday|itinerary|tour|viaggio|vacanza|vacanze|itinerario|gita|"
                  r"voyage|séjour|viaje|vacaciones|reise|urlaub|viagem|férias)\b", re.IGNORECASE)
MEETING = re.compile(r"\b(?:meeting|appointment|video ?call|riunione|appuntamento|incontro|videochiamata|"
                     r"réunion|rendez-vous|reunión|cita|termin|besprechung|reunião|consulta)\b", re.IGNORECASE)
MEETING_VERB = re.compile(r"\b(?:book|schedule|set up|arrange|organi[sz]e|plan|add|fissa\w*|prenota\w*|"
                          r"organizza\w*|programma\w*|metti|segna\w*|aggiungi|crea|planifie|organise|réserve|programa|"
                          r"organiza|reserva|agenda|plane|vereinbare|buche|marca|agende)\b", re.IGNORECASE)
MESSAGE = re.compile(r"\b(?:e-?mail|mail|message|letter|messaggio|lettera|sms|whatsapp|courriel|lettre|"
                     r"correo|mensaje|carta|nachricht|brief|mensagem)\b", re.IGNORECASE)
WRITE_VERB = re.compile(r"\b(?:write|send|draft|compose|prepare|reply|answer|scrivi\w*|manda\w*|invia\w*|prepara\w*|"
                        r"rispondi|componi|bozza|écris|envoie|rédige|escribe|envía|redacta|schreib\w*|sende|"
                        r"escreva|envie|redija)\b", re.IGNORECASE)
PURPOSE = re.compile(
    r"\b(?:about|regarding|re|concerning|on the subject|saying|that says|which says|telling|asking|to (?:tell|inform|ask|"
    r"confirm|thank|remind|announce|let|invite|apologi[sz]e|cancel|request|say|explain|notify|update|follow up|"
    r"propose|reschedule|complain|accept|decline)|riguardo|riguardante|circa|in merito|a proposito|sul|sulla|sui|"
    r"sugli|sull'|per (?:comunicare|dire|chiedere|informare|ringraziare|ricordare|annunciare|invitare|scusarmi|"
    r"scusarci|confermare|disdire|annullare|avvisare|sollecitare|spiegare|proporre|rispondere|rimandare|"
    r"accettare|rifiutare|segnalare)|che (?:dic[ea]|comunic[ah]|spieg[ah]|chied[ae])|dicendo|chiedendo|"
    r"pour (?:dire|demander|annoncer|confirmer|remercier)|sur|au sujet|para (?:decir|pedir|anunciar|confirmar|"
    r"agradecer|informar|comunicar)|sobre|über|wegen|um zu)\b|[:\"«“]",
    re.IGNORECASE)
PRESENTATION = re.compile(r"\b(?:presentation|slides?|slide deck|deck|talk|speech|presentazione|relazione|discorso|"
                          r"intervento|exposé|présentation|diapositives|presentación|diapositivas|charla|vortrag|"
                          r"präsentation|apresentação|palestra)\b", re.IGNORECASE)
MAKE_VERB = re.compile(r"\b(?:prepare|make|create|write|build|draft|do|give|prepara\w*|fai|fammi|crea\w*|scrivi\w*|"
                       r"realizza\w*|prépare|fais|crée|écris|prepara|haz|crea|escribe|erstelle|mach|schreib\w*|"
                       r"prepare|faça|crie|escreva)\b", re.IGNORECASE)
TOPIC = re.compile(r"\b(?:on|about|regarding|covering|introducing|explaining|su|sul|sulla|sui|sugli|sull'|riguardo|"
                   r"del|della|dei|degli|dello|delle|di|sur|du|de la|des|sobre|del|de|über|zum|zur|sobre|do|da)\b|[:\"«“]",
                   re.IGNORECASE)


def missing_details(request: str, action: str) -> list[str]:
    """Missing details of a SHORT request of a well-known kind (one unknown at most per kind; [] when complete)."""
    prose = prose_of(request).strip()
    if not prose or len(prose.split()) > SLOT_MAX_WORDS or files_in(prose) or "`" in prose:
        return []
    found: list[str] = []
    if TRIP.search(prose) and action in (D.PLAN, D.CREATE, D.ACT_OUTSIDE, D.MODIFY) or \
            TRIP.search(prose) and re.search(r"\b(?:organi[sz]\w*|pianifica\w*|plan)\b", prose, re.IGNORECASE):
        if not DURATION.search(prose) and not DATE.search(prose):
            found.append("dates or length of the trip, budget and who is travelling")
    if MEETING.search(prose) and (action == D.ACT_OUTSIDE or MEETING_VERB.search(prose)):
        if not (DATE.search(prose) and TIME_OF_DAY.search(prose)):
            found.append("day and time of the meeting (and how long it lasts)")
    if MESSAGE.search(prose) and WRITE_VERB.search(prose) and not PURPOSE.search(prose):
        found.append("what the message should say (purpose and key points)")
    if PRESENTATION.search(prose) and MAKE_VERB.search(prose) and not TOPIC.search(prose):
        found.append("topic, audience and length of the presentation")
    return found


# --------------------------------------------------------------------------- #
# Decision
# --------------------------------------------------------------------------- #

def trivially_executable(contract: Any, request: str) -> bool:
    """A change / creation whose file is named in the request: the work is clear, assumptions are enough."""
    if contract.action not in (D.MODIFY, D.CREATE):
        return False
    return bool(files_in(prose_of(request)))


def anchored(contract: Any, request: str, resolution: Resolution | None) -> bool:
    """The request names something concrete: existing files / symbols, commands, examples, code or a link to read."""
    return bool((resolution is not None and resolution.anchors) or contract.commands or contract.examples
                or "```" in (request or "") or getattr(contract, "urls", None))


def worth_checking(request: str, previous: Any = None) -> bool:
    """
    Cheap pre-check for turns that would otherwise get no contract (short requests): a reference, a known kind of
    request with details to check, identifier-like names, or the answer to the previous turn's question.
    """
    if previous is not None and getattr(previous, "clarify", "") == ASK:
        return True
    prose = prose_of(request)
    if not prose.strip():
        return False
    if any(p.search(prose) for p in (CODE_REF, ERROR_REF, PAST_REF, DISCUSSED_REF, PROJECT_REF, THE_FILE_REF)):
        return True
    if mentions(request):
        return True
    # Something the contract would act on even in a short request: a command / example to verify, a requested answer
    # format or language, a "don't change anything" (all deterministic regexes: microseconds)
    commands, _ = D.commands_of(request)
    if commands or D.examples_of(request) or D.answer_format_of(request) or D.answer_language_of(request) \
            or D.read_only_of(request):
        return True
    # A link to read first, or links the user wants verified (the contract's link lines)
    if D.urls_of(request) or D.wants_verified_links(request):
        return True
    action = D.action_of(request)
    return bool(missing_details(request, action))


def decide(contract: Any, request: str, *, resolution: Resolution | None = None, slots: list[str] | None = None,
           setting: str = "auto", recent_text: str = "", project_open: bool = False) -> str:
    """
    Fills contract.unknowns (material first, at most MAX_UNKNOWNS) and returns the decision: ASK, ASSUME (unknowns to
    assume and state) or "" (nothing unknown). See the module doc for the rules.
    """
    resolution = resolution or Resolution()
    context = " ".join([prose_of(request), " ".join(resolution.refs), " ".join(contract.context_refs), recent_text])
    model_unknowns = [u for u in contract.unknowns if not answered_by(u, context)]
    own = list(resolution.unknowns) + [s for s in slots or [] if s not in resolution.unknowns]
    is_anchored = project_open or anchored(contract, request, resolution)
    material = own + ([] if is_anchored else model_unknowns)
    minor = model_unknowns if is_anchored else []
    unknowns: list[str] = []
    for item in material + minor:
        if item not in unknowns:
            unknowns.append(item)
    contract.unknowns = unknowns[:MAX_UNKNOWNS]
    if not contract.unknowns:
        return ""
    blocked = (str(setting or "auto").lower() == NEVER or contract.autonomous or contract.clarify_asked
               or bool(contract.follows_up) or trivially_executable(contract, request))
    return ASK if material and not blocked else ASSUME
