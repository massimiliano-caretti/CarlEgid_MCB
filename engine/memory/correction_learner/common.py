"""The correction learner's patterns and limits."""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING


if TYPE_CHECKING:
    pass


logger = logging.getLogger("engine.memory.correction_learner")

MERGE_SIMILARITY = 0.80          # two feedback rules this similar are the same rule (the newer wording wins)
MAX_RULE_CHARS = 220
MAX_PENDING_NOTICES = 10
LEARNED_MARK = "Learned from a correction on"

# --------------------------------------------------------------------------- #
# Detection (multilingual data: phrases as users type them)
# --------------------------------------------------------------------------- #

# Durable intent about HOW to work: a provisional rule is saved at once
STRONG_MARKERS = [re.compile(p, re.IGNORECASE) for p in (
    # English
    r"\bfrom now on\b", r"\bgoing forward\b", r"\bnext time\b", r"\bin (the )?future\b,? (please )?(always|never|don'?t|do not|use|write)",
    r"\b(i|i've) (already )?told you\b", r"\bhow many times\b",
    r"\bremember (to|that)\b.{0,60}\b(always|never)\b", r"\bstop (doing|using|adding|writing|putting|making|calling)\b", r"\bdon'?t ever\b", r"\bnever again\b",
    r"^\s*(please\s+)?(always|never)\s+(use|write|add|put|do|reply|answer|run|make|call|include|ask|leave|keep|commit|delete|format)\b",
    r"\b(please\s+)?(always|never)\s+(use|write|add|put|reply|answer|include|leave|commit)\b",
    # Italian
    r"\bd'ora in (poi|avanti)\b", r"\bda (ora|adesso|oggi|qui) in (poi|avanti)\b", r"\bla prossima volta\b",
    r"\bte l'ho (già )?detto\b", r"\bquante volte\b", r"\bsmetti(la)? di\b",
    r"\bnon (usare|scrivere|fare|mettere|aggiungere|rispondere|chiamare|toccare|cancellare|lasciare) mai\b",
    r"\bricorda(ti)? (di|che)\b.{0,60}\b(sempre|mai)\b", r"\bmai più\b", r"\b(usa|scrivi|metti|rispondi|fai|aggiungi|lascia) sempre\b", r"^\s*(per favore\s+)?(sempre|mai)\s+\w+",
    # Spanish
    r"\ba partir de ahora\b", r"\bde ahora en adelante\b", r"\bla próxima vez\b", r"\bya te (lo )?(he )?dije\b",
    r"\bdeja de\b", r"\bnunca (uses|escribas|hagas|pongas|añadas|respondas)\b",
    r"\bsiempre (usa|escribe|pon|responde|haz|añade)\b",
    # French
    r"\bà partir de maintenant\b", r"\bdésormais\b", r"\bdorénavant\b", r"\bla prochaine fois\b",
    r"\bje te l'ai (déjà )?dit\b", r"\barrête de\b",
    r"\bne (fais|mets|utilise|écris|réponds|ajoute) jamais\b", r"\b(utilise|écris|mets|réponds|ajoute) toujours\b",
    # German
    r"\bab (jetzt|sofort|nun)\b", r"\bvon nun an\b", r"\bkünftig\b", r"\bnächstes mal\b",
    r"\bhab(e)? ich (dir )?(doch )?(schon )?gesagt\b", r"\bhör auf\b",
    r"\b(benutze|verwende|schreib|schreibe|mach|füge) (immer|nie|niemals)\b",
    # Portuguese
    r"\ba partir de agora\b", r"\bde agora em diante\b", r"\bda próxima vez\b", r"\bjá te disse\b",
    r"\bpare de\b", r"\bnunca (use|escreva|faça|coloque|responda)\b",
    r"\bsempre (use|escreva|faça|responda|coloque)\b",
    # Russian
    r"с этого момента", r"отныне", r"впредь", r"в следующий раз", r"я же (тебе )?говорил", r"перестань",
    r"никогда не (используй|пиши|делай|добавляй)", r"всегда (используй|пиши|отвечай|делай|добавляй)",
    # Japanese
    r"これからは", r"今後は", r"次からは", r"言ったでしょ", r"二度と",
    r"(常に|いつも)[^。]{0,20}(して|使って|書いて)", r"[^。]{0,20}(しないで|使わないで|書かないで)",
    # Chinese
    r"从现在开始", r"从今以后", r"今后", r"以后(都|请|要|不要|别)", r"下次", r"我(已经)?说过",
    r"别再", r"不要再", r"永远不要", r"总是(用|使用|写)", r"始终",
)]

# Explicit but softer durable intent ("remember that..."): the model tells a lasting rule from a fact, then it is saved
DURABLE_WEAK_MARKERS = [re.compile(p, re.IGNORECASE) for p in (
    r"\bremember (that|to)\b", r"\bkeep in mind\b",
    r"\bricorda(ti)? (che|di)\b", r"\btieni (a mente|presente)\b",
    r"\brecuerda (que|de)\b", r"\bacuérdate\b",
    r"\bsouviens-toi\b", r"\brappelle-toi\b", r"\bretiens que\b",
    r"\bmerk dir\b", r"\bdenk daran\b",
    r"\blembr(e|a)-se\b", r"\blembra que\b",
    r"запомни", r"覚えておいて", r"记住",
)]

# Corrections WITHOUT a durable marker ("no, not like that", "that's wrong", "don't use X"): implicit -> proposal
CORRECTION_MARKERS = [re.compile(p, re.IGNORECASE) for p in (
    r"\bno,? not like (that|this)\b", r"\b(don'?t|do not) (use|write|add|put|do|change|touch)\b",
    r"\bthat'?s (wrong|not what i (asked|wanted))\b", r"^\s*no[,.!]\s",
    r"\bno,? non così\b", r"\bnon (fare|usare|scrivere|mettere|toccare)\b",
    r"\bnon è quello che (ho chiesto|volevo)\b", r"\bsbagliato\b",
    r"\bno,? así no\b", r"\bno hagas\b",
    r"\bpas comme ça\b", r"\bne fais pas\b",
    r"\bnein,? nicht so\b", r"\bmach das nicht\b",
    r"\bassim não\b", r"\bnão faça\b",
    r"не делай", r"не так",
    r"そうじゃな(い|くて)", r"やめて",
    r"不是这样", r"不要(用|写|加|做|改|删)", r"别(用|写|加|做|改|删)",
)]

# A rule stated with "should/must always" and no strong marker ("dovresti sempre controllare giorno e orario", audit
# 2026-10-31: stored nowhere): the user's own words, so a proposal in any case, never a silent rule
STATED_RULE = "the user stated a lasting rule"
RULE_MARKERS = [re.compile(p, re.IGNORECASE) for p in (
    r"\byou (should|must|need to|have to|ought to) (always|never)\b", r"\balways (check|verify|ask|remember|look)\b",
    r"\b(dovresti|devi|dovrai|dovete|dovreste)(\s+\w+)?\s+(sempre|mai)\b",
    r"\b(controlla|verifica|ricorda|ricordati|chiedi|cerca|leggi|guarda)(ti)? sempre\b",
    r"\bsiempre (debes|deberías|tienes que)\b", r"\b(debes|deberías|tienes que) siempre\b",
    r"\btu (dois|devrais) toujours\b", r"\b(vérifie|demande|regarde) toujours\b",
    r"\bdu (solltest|musst|sollst) (immer|nie)\b", r"\b(prüfe|frag) immer\b",
)]

# A greeting passed on is never a rule, whatever marker it carries (audit 2026-10-30: "la prossima volta fagli i miei
# saluti" became a confirmed rule, in 14 of 36 prompts). "non mettere i saluti in fondo" stays a rule: only sending them
GREETING_MARKERS = [re.compile(p, re.IGNORECASE) for p in (
    r"\bmiei saluti\b", r"\bsalutam[ie]\b",
    r"\b(fagli|falle|mandagli|mandale|portagli|portale|dagli|dalle)\b.{0,15}\bsaluti\b",
    r"\bsalutal[aoie]\b.{0,20}\bda parte mia\b",
    r"\bsay (hi|hello)\b", r"\bmy (best )?regards\b", r"\bgive (him|her|them) my\b",
    r"\bmes salutations\b", r"\bpasse-lui le bonjour\b", r"\bmis saludos\b", r"\bdale saludos\b",
    r"\bgrüße? (ihn|sie|ihm|ihr)\b", r"\bmeus cumprimentos\b",
)]

# Every non-strong explicit or corrective marker (kept for callers of the previous version)
WEAK_MARKERS = DURABLE_WEAK_MARKERS + CORRECTION_MARKERS

UNDO_MARKERS = [re.compile(p, re.IGNORECASE) for p in (
    r"\b(undo|revert|roll ?back)\b", r"\bput (it|them|that) back\b", r"\bgo back to (the|how)\b",
    r"\bannulla\b", r"\btorna indietro\b", r"\bripristina\b", r"\brimetti (com'era|come prima|a posto)\b",
    r"\bdeshaz\b", r"\brevierte\b", r"\bvuelve a como estaba\b",
    r"\bannule\b", r"\breviens en arrière\b", r"\bremets comme avant\b",
    r"\brückgängig\b", r"\bmach das zurück\b",
    r"\bdesfa(ça|z)\b", r"\breverta\b", r"\bvolte como estava\b",
    r"отмени", r"верни как было", r"откати",
    r"元に戻して", r"取り消して",
    r"撤销", r"还原", r"改回去", r"恢复原样",
)]

# Phrases removed from the user's sentence to get the provisional rule
LEAD_IN = re.compile(
    r"^\s*(no[,.!]?\s+)?(please\s+|per favore\s+|por favor\s+|s'il te plaît\s+|bitte\s+)?"
    r"(from now on|going forward|next time|in the future|d'ora in (poi|avanti)|da (ora|adesso|oggi|qui) in (poi|avanti)|"
    r"la prossima volta|a partir de ahora|de ahora en adelante|la próxima vez|à partir de maintenant|désormais|"
    r"dorénavant|la prochaine fois|ab (jetzt|sofort|nun)|von nun an|künftig|nächstes mal|a partir de agora|"
    r"de agora em diante|da próxima vez|с этого момента|отныне|впредь|в следующий раз|これからは|今後は|次からは|"
    r"从现在开始|从今以后|今后|下次)[,:]?\s*",
    re.IGNORECASE)


# A leading correction phrase that carries no rule by itself ("No, not like that.", "Undo it.")
CORRECTION_LEAD = re.compile(
    r"^\s*(no[,.!:;]?\s*)?(not like (that|this)|non così|así no|pas comme ça|nicht so|assim não|that'?s wrong|"
    r"sbagliato|this is wrong)?[.,!:;]*\s*", re.IGNORECASE)
MIN_PROPOSAL_WORDS = 3


ORIGIN_EXPLICIT, ORIGIN_CONFIRMED = "explicit", "confirmed"
ORIGIN_PATTERN = re.compile(r"origin: (explicit|confirmed)")


# --------------------------------------------------------------------------- #
# Model step: from the context to a well-formed rule
# --------------------------------------------------------------------------- #

LEARN_PROMPT = """You maintain the lasting working rules an assistant follows for this user.
Decide whether the user's latest message is a DURABLE correction or preference about HOW the assistant should work
(language, style, format, tools, coding conventions, things to avoid), as opposed to a one-off instruction for the
current task, a question, or a personal fact.

Signal: {signal}
Assistant's previous message (excerpt): {previous}
User's message: {user}
Assistant's reply (excerpt): {reply}
Open project: {project}
Similar rules already saved:
{existing}

The rule must hold for every case of the same kind, not only this one (e.g. "in any 3D scene, ..." rather than "the
horse ..."): keep the user's own words and intent, name nothing that belongs only to this exchange, and never add a
duty the user did not state.

Answer ONLY with JSON:
{{"durable": true, "rule": "the general rule as one imperative sentence", "why": "the reason, from the context",
"how_to_apply": "when and how to apply it", "scope": "user"}}
scope = "project" only when the rule concerns this specific project or codebase, otherwise "user".
If it is not a durable rule: {{"durable": false}}
Write rule, why and how_to_apply in the language the user writes in."""
