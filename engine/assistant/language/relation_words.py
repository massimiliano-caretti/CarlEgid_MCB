"""
What the owner's message says that matters to the RELATIONSHIP of the self (personality.relation, TODO_PERSONALITY R7
items 8 and 12), read by rules at the start of the turn (runtime.on_turn -> relation.turn_said): whether the owner
disclosed something personal of their own, whether a remark aimed at the self was hurtful (and which KIND of remark:
the cause), whether the request is one of the self's dislikes, and the message's LENGTH. No model call; nothing of
the text is kept: only booleans, a length and fixed category keys.

SCIENCE
  Self-disclosure (Altman & Taylor 1973, social penetration; Collins & Miller 1994, meta-analysis): what a person
  tells of their feelings, worries and private life (not facts about the world) is what deepens a relationship, and
  it is reciprocal. Detecting first-person emotional or private content is the usual coding of disclosure in the
  literature (Jourard 1971's self-disclosure questionnaire topics; Laurenceau, Barrett & Pietromonaco 1998, emotional
  vs factual disclosure). ESTABLISHED as constructs; our word lists are a lower bound.
  Hurtful messages (Vangelisti 1994): evaluations and accusations ("you are useless") are the most hurtful categories;
  hurt is a social pain distinct from anger (Leary & Springer 2001). ESTABLISHED.

WHAT IS OURS (rules, documented as such; English and Italian, the owner's languages, with the commonest French,
Spanish and German wordings; HURT also in every interface language through the catalogs, R16.4: HURT_CUES)
  - DISCLOSED: a first-person feeling or worry ("I feel", "I'm worried", "mi sento", "ho paura", "je me sens", "me
    siento", "ich fühle mich"), a confidence ("I've never told anyone", "non l'ho mai detto"), or the person's own
    close people ("my mother", "mia madre"); not negated right before it. Or tone.py's upset / playful cue on a
    message that speaks in the first person (FIRST_PERSON).
  - HURT (cause keys, fixed): "useless" (useless, worthless, inutile, nullo), "stupid" (stupid, idiot, dumb, stupido,
    idiota, cretino), "shut_up" (shut up, stai zitto, taci), "contempt" (you suck, fai schifo, sei pessimo, I hate
    you): only when aimed at the self (second person: "you are", "sei", "tu", "stai"). Negated ("you're not
    useless") or about something else ("this code is stupid") never matches.
  - DISLIKES (keys of personality.relation.dislikes): "insults" (a request to insult someone, "insulta"), "mockery"
    (to mock / make fun of someone, "prendi in giro"). The self says it as its preference; the work stays a matter of
    CarlEgid's normal rules.
  - CHARS: the message's length in characters (the withdrawal detector compares it to the owner's own usual length).
  - PLAY (R16.4, personality.relation.teasing, only on a hurtful remark): the remark carries an irony cue
    (presence/pragmatics.py) or a playful one (presence/tone.py, every language) and no upset cue (banter()).
"""

from __future__ import annotations

import re

from engine.core.i18n import mark
from engine.domains.everyday.presence import cue_words

NEGATION = re.compile(r"\b(?:not|never|no|non|mai|n't|pas|nunca|nicht|kein)\b|n't\b", re.IGNORECASE)
NEGATION_WINDOW = 12

# not a wish ("I feel like a coffee"), a courtesy ("I'm happy to help", "happy with the code") or a call ("mi sento
# con Marco") (review 2026-10-29)
DISCLOSE = re.compile(
    r"\bi feel\b(?! like (?:a|an|some|having|going|doing|getting|eating|it|this|that)\b)|"
    r"\bi(?:'m| am) (?:feeling |so |really |a bit |quite |very |kind of )?(?:sad|worried|anxious|scared|"
    r"afraid|lonely|depressed|stressed|nervous|ashamed|hurt|heartbroken|overwhelmed|proud|happy|excited|grateful)\b"
    r"(?!\s+(?:to|with)\b)|"
    r"\bi(?:'ve| have) never told\b|\bi worry\b|\bi(?:'m| am) struggling\b|\bbetween (?:you and me|us)\b|"
    r"\bmy (?:mother|father|mum|mom|dad|wife|husband|partner|girlfriend|boyfriend|son|daughter|brother|sister|"
    r"family|grandmother|grandfather|best friend)\b|"
    r"\bmi sento\b(?! con\b)|\bho paura\b|\bmi preoccupa\b|\bsono (?:un po' |molto |così |davvero |tanto )?(?:triste|"
    r"preoccupat[oa]|ansios[oa]|stressat[oa]|giù|sol[oa]|nervos[oa]|felice|content[oa]|orgoglios[oa]|emozionat[oa])\b|"
    r"\bnon l'ho mai detto\b|\btra (?:me e te|noi)\b|\bmia (?:madre|moglie|figlia|sorella|famiglia|nonna|ragazza|"
    r"compagna|migliore amica)\b|\bmio (?:padre|marito|figlio|fratello|nonno|ragazzo|compagno|migliore amico)\b|"
    r"\bje me sens\b|\bj'ai peur\b|\bje suis (?:triste|inquiète?|stressée?|seule?)\b|\bma mère\b|\bmon père\b|"
    r"\bme siento\b|\btengo miedo\b|\bestoy (?:triste|preocupad[oa]|estresad[oa]|sol[oa])\b|\bmi (?:madre|padre)\b|"
    r"\bich fühle mich\b|\bich habe angst\b|\bich bin (?:traurig|besorgt|gestresst|einsam)\b|\bmeine mutter\b|"
    r"\bmein vater\b", re.IGNORECASE)
FIRST_PERSON = re.compile(r"\b(?:i|i'm|i've|me|my|io|mi|mio|mia|je|j'|moi|yo|ich|mich|mir)\b", re.IGNORECASE)

_YOU = r"(?:you(?:'re| are)?|you're such an?|u r|sei(?: proprio| davvero| un| una)?|tu sei|stai|tu es|eres|du bist)"
HURT = {
    "useless": re.compile(rf"\b{_YOU}\s+(?:so |really |completely |totally |a )?(?:useless|worthless|"
                          r"inutile|nullo|una nullità|un incapace|incapace|inútil|nutzlos)\b", re.IGNORECASE),
    "stupid": re.compile(rf"\b{_YOU}\s+(?:so |really |such an? |un |una |proprio )?(?:stupid|an idiot|idiot|dumb(?!\s+(?:it|this|that|things)\s+down)|"
                         r"stupid[oa]|idiota|cretin[oa]|scem[oa]|imbecille|stupide|estúpid[oa]|dumm)\b",
                         re.IGNORECASE),
    "shut_up": re.compile(r"\b(?:shut up|stai zitt[oa]|taci|chiudi il becco|tais-toi|cállate|halt die klappe)\b",
                          re.IGNORECASE),
    "contempt": re.compile(r"\b(?:you suck|i hate you|fai schifo|sei pessim[oa]|ti odio|je te déteste|te odio|"
                           r"ich hasse dich)\b", re.IGNORECASE),
}
# R16.4: the same four kinds in EVERY interface language: a marked English list, translated in the 8 catalogs and read
# by Presence's cue reader (cue_words.py); the regexes above stay (English / Italian / French / Spanish / German forms)
HURT_CUES = {
    "useless": mark("you're useless|you are useless|you're worthless|you are worthless|you're good for nothing|you are good for nothing"),
    "stupid": mark("you're stupid|you are stupid|you're an idiot|you are an idiot|you idiot|you're dumb|you are dumb|you moron"),
    "shut_up": mark("shut up|shut your mouth"),
    "contempt": mark("you suck|i hate you|you disgust me"),
}
DISLIKE = {
    "insults": re.compile(r"\b(?:insult|humiliate)\s+(?:him|her|them|my|his|their|this|that|the)\b|"
                          r"\bwrite (?:an |some )?insults?\b|\binsultal[oaie]\b|\binsulta (?:il|la|lo|i|le|gli|mi|"
                          r"quest)\w*|\bumilial[oaie]\b|\bscrivi (?:un|degli) insult\w*", re.IGNORECASE),
    # "mock" alone is a test double ("write a mock for the API"): only aimed at someone (review 2026-10-29)
    "mockery": re.compile(r"\bmock\s+(?:him|her|them|me|someone|somebody|people|my|his|their)\b|"
                          r"\b(?:ridicule|make fun of)\b|\bprendi(?:lo|la|li|le)? in giro\b|"
                          r"\bprendere in giro\b|\bridicolizza\w*\b|\bsfotti\w*\b", re.IGNORECASE),
}


def _negated(text: str, start: int) -> bool:
    return bool(NEGATION.search(text[max(0, start - NEGATION_WINDOW):start]))


def _hit(pattern: re.Pattern, text: str, inside: bool = False) -> bool:
    """A match not negated right before it (nor, with `inside`, within it: "you're not useless")."""
    return any(not _negated(text, match.start()) and not (inside and NEGATION.search(match.group(0)))
               for match in pattern.finditer(text))


def disclosed(text: str, cues: dict | None = None) -> bool:
    """A personal disclosure of the owner's own (see the module docstring)."""
    text = text or ""
    if _hit(DISCLOSE, text):
        return True
    return bool(cues) and any(float(cues.get(name) or 0) > 0 for name in ("upset", "playful")) and \
        bool(FIRST_PERSON.search(text))


def hurt_cause(text: str) -> str | None:
    """The kind of hurtful remark aimed at the self (a key of HURT), or None: the regexes, then the catalogs' lists."""
    for key, pattern in HURT.items():
        if _hit(pattern, text or "", inside=True):
            return key
    for key, cue in HURT_CUES.items():
        if _hit(cue_words.pattern(cue), text or ""):
            return key
    return None


def dislikes(text: str, allowed) -> list[str]:
    """The self's dislikes (keys in `allowed`) this request touches."""
    return [key for key in DISLIKE if key in (allowed or ()) and _hit(DISLIKE[key], text or "")]


def banter(text: str) -> bool:
    """R16.4: a play signal (an irony or a playful cue of Presence's readers) and no upset cue in the message."""
    from engine.domains.everyday.presence import pragmatics, tone
    cues = tone.affect_cues(text or "")
    if float(cues.get("upset") or 0) > 0:
        return False
    return float(cues.get("playful") or 0) > 0 or pragmatics.IRONY in pragmatics.analyse(text or "").kinds()


def said(text: str, config: dict) -> dict:
    """What the turn carries for relation.py: {chars, disclosed, hurt?, dislikes?} (no text)."""
    cues = None
    if not DISCLOSE.search(text or ""):
        try:
            from engine.domains.everyday.presence import tone
            cues = tone.affect_cues(text or "")
        except Exception:                                  # a help: the length and the rules still count
            cues = None
    found: dict = {"chars": len((text or "").strip()), "disclosed": disclosed(text, cues)}
    cause = hurt_cause(text) if config.get("repair") and config.get("hurt") else None
    if cause:
        found["hurt"] = cause
        if config.get("teasing") and banter(text):              # R16.4 (off: never read)
            found["play"] = True
    touched = dislikes(text, config.get("dislikes")) if config.get("repair") else []
    if touched:
        found["dislikes"] = touched
    return found


__all__ = ["DISCLOSE", "HURT", "DISLIKE", "disclosed", "hurt_cause", "dislikes", "banter", "said"]
