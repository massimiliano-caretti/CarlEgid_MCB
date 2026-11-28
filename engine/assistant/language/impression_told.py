"""
What a message tells of SOMEONE ELSE (impressions.py's second-hand impressions; the owner, 2026-11-06: the friend knows
him through the main person, and the other way round): pure rules, no I/O, no model, no text kept.

    split(text) -> (own_text, told)    told = [{"who", "key", "role", "cues": {label: x}}]

A sentence that describes a third person ("Luca è molto gentile", "mio fratello è impaziente", "la persona per cui
lavoro è curiosa", "Anna is really kind") is taken OUT of the teller's own text before the teller's cues are read:
spontaneous trait transference (Skowronski, Carlston, Mae & Crawford 1998) is the listener's error of giving the
TELLER the traits they describe, so "Luca è stupido" never makes the teller rude. Only a referent followed by a copula
and a known trait word counts (a name, a relative or colleague of the teller, the person the teller works for);
pronouns are never resolved (a wrong person is worse than none). Whitelisted labels only (impression_words.TRAITS).
"""

from __future__ import annotations

import re
from engine.assistant.style.abbreviations import safe

# trait words of a description -> labels (both genders in Italian; English)
ADJECTIVES = (
    (r"gentil[ei]|kind|nice", {"kind": 1.0, "warmth": 0.6}),
    (r"generos[oaie]|generous", {"kind": 0.8, "warmth": 0.6}),
    (r"simpatic[oaie]|affettuos[oaie]|dolc[ei]|friendly|warm|sweet|lovely", {"warmth": 0.8}),
    (r"scortes[ei]|maleducat[oaie]|cattiv[oaie]|rude|mean|nasty", {"rude": 1.0, "kind": -1.0, "warmth": -0.8}),
    (r"fredd[oaie]|distant[ei]|cold|distant", {"warmth": -0.6, "caring": -0.6}),
    (r"premuros[oaie]|attent[oaie] agli altri|caring|thoughtful", {"caring": 1.0, "warmth": 0.6}),
    (r"curios[oaie]|curious|inquisitive", {"curious": 1.0}),
    (r"precis[oaie]|meticolos[oaie]|pignol[oaie]|precise|meticulous", {"precise": 1.0, "competence": 0.3}),
    (r"pazient[ei]|patient", {"patient": 1.0}),
    (r"impazient[ei]|frettolos[oaie]|impatient", {"patient": -1.0}),
    (r"scherzos[oaie]|spiritos[oaie]|divertent[ei]|funny|playful|witty", {"playful": 1.0, "warmth": 0.3}),
    (r"riconoscent[ei]|grat[oaie]|grateful", {"grateful": 1.0}),
    (r"stupid[oaie]|idiot[ai]?|cretin[oaie]|incapac[ei]|stupid|idiotic|dumb|incompetent", {"competence": -0.6,
                                                                                          "warmth": -0.3}),
    (r"intelligent[ei]|brillant[ei]|competent[ei]|espert[oaie]|capac[ei]|brav[oaie]|smart|clever|competent|skilled|"
     r"expert|brilliant", {"competence": 0.8}),
)
_ADJECTIVE = "|".join(f"(?:{words})" for words, _ in ADJECTIVES)
ROLES = (r"fratello|sorella|madre|mamma|padre|pap[àa]|capo|amic[oa]|collega|figli[oa]|marito|moglie|compagn[oa]|"
         r"vicin[oa]|nonn[oa]|zi[oa]|brother|sister|mother|mum|mom|father|dad|boss|friend|colleague|son|daughter|"
         r"husband|wife|partner|neighbou?r|grand(?:mother|father)")
OWNER_OF = r"la persona per cui lavor(?:o|i|a)|il mio proprietario|il tuo proprietario|the person (?:i|you|she) works? for"
_REFERENT = (rf"(?P<owner>(?i:{OWNER_OF}))|(?P<role>(?i:(?:(?:il|la|lo)\s+)?(?:mio|mia|tuo|tua|suo|sua|my|your|his|her)\s+"
             rf"(?:{ROLES})))|(?P<name>\b[A-Z][a-zà-ÿ]{{2,}}(?:[A-Z][a-zà-ÿ]+)*(?:\s+[A-Z][a-zà-ÿ]{{2,}}(?:[A-Z][a-zà-ÿ]+)*)?)")
DESCRIBED = re.compile(rf"(?:{_REFERENT})\s+(?P<neg>non\s+|is\s+not\s+|isn't\s+|was\s+not\s+)?"
                       rf"(?:è|e'|sembra|mi sembra|era|is|seems|was)\s+(?P<neg2>not\s+)?"
                       rf"(?:(?:molto|proprio|davvero|un po'|così|sempre|really|very|so|always|quite)\s+)*"
                       rf"(?:(?:un|una|a|an)\s+)?(?:(?:persona|person|tipo|ragazz[oa]|uomo|donna|signor[ae]?|guy|woman|man|lady)\s+)?"
                       rf"(?:(?:molto|davvero|really|very)\s+)?(?P<adj>{_ADJECTIVE})\b"
                       rf"(?P<more>(?:\s*(?:,|e|ed|and)\s+(?:(?:molto|davvero|really|very)\s+)?(?:{_ADJECTIVE})\b)*)")
_ONE = re.compile(rf"\b(?:{_ADJECTIVE})\b", re.IGNORECASE)
# capitalised words that are never a person (pronouns, greetings, the start of a sentence's common words)
NOT_NAMES = {"Lui", "Lei", "Io", "Tu", "Noi", "Voi", "Loro", "Questo", "Questa", "Quello", "Quella", "Ciao", "Sono",
             "Anche", "Oggi", "Ieri", "Domani", "Che", "Chi", "Non", "She", "He", "They", "This", "That", "It", "The",
             "Today", "Yesterday", "Everyone", "Tutto", "Tutti", "Qui", "Here", "There", "Dio", "God"}
_SENTENCES = safe(re.compile(r"[^.!?;\n]+[.!?;\n]*"))
def _labels(adjective: str) -> dict:
    for words, labels in ADJECTIVES:
        if re.fullmatch(words, adjective, re.IGNORECASE):
            return dict(labels)
    return {}


def split(text: str, acts: bool = False) -> tuple[str, list[dict]]:
    """The teller's own text (the descriptions of others taken out) and what it tells of each other person; `acts`
    (personality.impressions_told, R26.3): also the acts told (impression_told_acts.py), the same sentence out."""
    own, told, before = [], [], []
    for sentence in _SENTENCES.findall(str(text or "")):
        if acts:
            from engine.assistant.language import impression_told_acts

            acted = impression_told_acts.read(sentence, before)
            before += impression_told_acts.referents(sentence)
            if acted:
                told += acted
                continue
        found = [match for match in DESCRIBED.finditer(sentence)
                 if not (match.group("name") and match.group("name").split()[0] in NOT_NAMES)]
        if not found:
            own.append(sentence)
            continue
        for match in found:
            sign = -1.0 if (match.group("neg") or match.group("neg2")) else 1.0
            cues: dict[str, float] = {}
            for adjective in [match.group("adj"), *_ONE.findall(match.group("more") or "")]:
                for label, value in _labels(adjective).items():
                    cues[label] = round(max(-1.0, min(1.0, cues.get(label, 0.0) + sign * value)), 3)
            if match.group("owner"):
                who, key, role = "the person they work for", "owner_of", "owner_of"
            elif match.group("role"):
                role = re.sub(r"^(?:il|la|lo)\s+", "", match.group("role").lower()).split()[-1]
                who, key = f"their {role}", f"role:{role}"
            else:
                who = match.group("name")
                key, role = f"name:{who.lower()}", "name"
            if cues:
                told.append({"who": who, "key": key, "role": role, "cues": cues})
    return " ".join(own).strip(), told


__all__ = ["ADJECTIVES", "split"]
