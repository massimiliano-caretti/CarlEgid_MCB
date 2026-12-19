"""
Agents named in words, and near names, without a model call (engine/domains/framework/on_demand.py, delegate_task).

Found live: the user wrote "chiedi all'agente bioinformatico" and the small model called delegate_task with
"bioinformatician", then "bioinformatico": both unknown, so it fell back to a generic agent. Two rules:

  named_in     the agents a message names in words: "agente bioinformatico", "l'agente di chimica", "agenti di
               chimica e biologia", "the chemistry agent", "bioinformatics expert". The word after (or before) the
               agent noun is compared with each candidate's vocabulary (its name, the words of its label, its one-word
               triggers) by stem: a common prefix of at least STEM_MIN letters that leaves at most STEM_SLACK letters
               of the shorter word (bioinformatic-o / -a / -s, chimic-o / -a, fisic-o / -a); an equal word, then the
               longest stem wins, and two agents matching equally well name neither;
  closest      the one agent a near name means ("bioinformatician" -> bioinformatics), by the same stem rule; None
               when no agent or more than one agent fits (never a guess between two).
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Iterable

STEM_MIN = 5
STEM_SLACK = 3
WORDS_AFTER = 10                    # "agenti di chimica, fisica e biologia": the words read after the agent noun

# Multilingual user-text data: the nouns that name an agent, and the small words between the noun and its field.
AGENT_NOUN = (r"agent|agente|agenti|agents|specialista|specialisti|specialiste|specialist|specialists|esperto|esperti|"
              r"esperta|expert|experts|experte|experten|spécialiste|spécialistes|especialista|especialistas")
AFTER_NOUN = re.compile(rf"\b(?:{AGENT_NOUN})\b((?:[\s,]+[\w'-]+){{1,{WORDS_AFTER}}})", re.IGNORECASE)
BEFORE_NOUN = re.compile(rf"\b([^\W\d_]+)[\s-]+(?:{AGENT_NOUN})\b", re.IGNORECASE)
# The small words between the noun and its field ("agente DI chimica"), and the ones that join two fields
FILLER = frozenset("""
di del della dello dei degli delle dell d per in sul sulla il lo la i gli le l un una uno a al alla all
of for the an on de du des le les el los las für der die das von em do da dos a quello quella quelli quelle one
""".split())
JOINERS = frozenset("e ed and et y und o or ou oder , anche also".split())
# Words that describe the agent, not its field ("l'agente SPECIFICO per il totocalcio", "the RIGHT agent for"): skipped,
# never compared with the vocabularies (live 2026-11-14: "specifico" matched the analyst's "specificities")
QUALIFIERS = frozenset("""
specifico specifica specifici specifiche apposito apposita appositi dedicato dedicata dedicati giusto giusta giusti
adatto adatta adatti competente competenti relativo relativa preposto preposta specializzato specializzata
specializzati migliore migliori opportuno opportuna esperto esperta vero vera mio tuo suo nostro
specific dedicated right proper appropriate relevant suitable specialised specialized best own correct
spécifique spécialisé dédié approprié bon bonne específico específica dedicado dedicada adecuado adecuada
correcto especializado spezifisch spezifische passend passende richtig richtige zuständig zuständige
spezialisiert específicos adequado adequada certo certa especializada
""".split())
WORD = re.compile(r"[^\W\d_][\w-]*", re.UNICODE)

# Multilingual user-text data: what each field is called in Italian, French, Spanish, German and Portuguese (one form
# each; the stem rule covers the endings: chimica / chimico, física / físico). English comes from the agents
# themselves (name, label, one-word triggers); an agent missing here is still named by those.
FIELD_NAMES: dict[str, tuple[str, ...]] = {
    "academic": ("accademico", "académique", "académico", "akademisch"),
    "aeronautics": ("aeronautica", "aéronautique", "aeronáutica", "luftfahrt"),
    "agriculture": ("agricoltura", "giardinaggio", "giardino", "agriculture", "jardin", "agricultura", "jardín",
                    "landwirtschaft", "garten"),
    "analyst": ("analista", "analyste", "sociologia", "sociologie"),
    "architecture": ("architettura", "architettonico", "arquitectura", "arquitetura", "architektur",
                     "edilizia", "strutturista"),
    "astronautics": ("astronautica", "astronautique", "astronáutica", "raumfahrt", "spaziale"),
    "astronomy": ("astronomia", "astronomo", "astrofisica", "astronomie", "astronomía", "astrofísica"),
    "bioinformatics": ("bioinformatica", "bioinformatique", "bioinformática", "bioinformatik", "genomica"),
    "biology": ("biologia", "biologie", "biología", "biologico", "istologia", "histologie"),
    "business": ("marketing", "aziendale", "impresa", "entreprise", "empresa", "unternehmen"),
    "cameras": ("telecamere", "fotocamere", "caméras", "cámaras", "kameras", "videosorveglianza"),
    "chemistry": ("chimica", "chimie", "química", "chemie", "chemiker"),
    "cooking": ("cucina", "cuoco", "nutrizione", "cuisine", "cocina", "kochen", "küche", "culinária"),
    "electrical": ("elettrico", "elettricista", "energia", "électricité", "électrique", "eléctrico", "elektrik",
                   "elektriker", "elétrico"),
    "electronics": ("elettronica", "électronique", "electrónica", "elektronik", "eletrônica"),
    "football": ("calcio", "totocalcio", "schedina", "scommesse", "fútbol", "futebol", "fußball", "quiniela"),
    "fabrication": ("fabbricazione", "stampa3d", "fabrication", "fabricación", "fertigung"),
    "film": ("cinema", "montaggio", "cinéma", "montage", "película", "filme"),
    # "finance": not "commercialista" ("agente di commercio" is a sales agent)
    "finance": ("finanza", "finanziario", "tasse", "fiscale", "finances", "finanzas", "finanzen", "steuern", "finanças"),
    "fitness": ("palestra", "allenamento", "bodybuilding", "entraînement", "entrenamiento", "training", "treino"),
    "geography": ("geografia", "geografo", "géographie", "geografía", "geographie", "cartografia"),
    "graphics": ("grafica", "grafico", "animazione", "graphisme", "animation", "gráfico", "animación", "grafik",
                 "gráfica"),
    "health": ("salute", "medico", "sanitario", "santé", "médecin", "salud", "médico", "gesundheit",
               "saúde"),
    "history": ("storia", "storico", "histoire", "historien", "historia", "historiador", "geschichte",
                "historiker", "história"),
    "legal": ("legale", "giuridico", "avvocato", "diritto", "juridique", "avocat", "jurídico", "abogado",
              "rechtlich", "anwalt", "jurista"),
    "mathematics": ("matematica", "matematico", "mathématiques", "mathématicien", "matemática", "matemático",
                    "mathematik", "mathematiker"),
    "mechanics": ("meccanica", "meccanico", "mécanique", "mecánica", "mechanik", "mecânica"),
    "mlresearch": ("apprendimento", "intelligenza", "apprentissage", "aprendizaje", "lernen"),
    "music": ("musica", "musicista", "musique", "musicien", "música", "músico", "musik", "musiker"),
    "naval": ("navale", "nautica", "naval", "nautique", "náutica", "schiffbau"),
    "physics": ("fisica", "fisico", "physique", "physicien", "física", "físico", "physik", "physiker"),
    "presence": ("presenza", "présence", "presencia", "anwesenheit", "presença"),
    "psychology": ("psicologia", "psicologo", "psychologie", "psychologue", "psicología", "psicólogo",
                   "psychologe", "psicólogo"),
    "robotics": ("robotica", "robotique", "robótica", "robotik"),
    "security": ("cybersecurity", "cybersicurezza", "cybersécurité", "ciberseguridad"),   # "agente di sicurezza" = a guard
    "society": ("società", "cultura", "société", "culture", "sociedad", "gesellschaft", "kultur", "sociedade"),
    "sysadmin": ("sistemista", "amministratore", "administrateur", "administrador", "systemadministrator"),
    "teacher": ("insegnante", "tutor", "professore", "maestro", "enseignant", "professeur", "profesor", "lehrer",
                "professor"),
    "translation": ("traduzione", "traduttore", "traduction", "traducteur", "traducción", "traductor",
                    "übersetzung", "übersetzer", "tradução", "tradutor"),
    "travel": ("acquisti", "achats", "compras", "einkauf"),        # "agente di viaggio" is a person, not this agent
    "vehicles": ("veicoli", "automobile", "véhicules", "vehículos", "fahrzeuge", "veículos"),
    "writing": ("scrittura", "scrittore", "comunicazione", "écriture", "écrivain", "escritura", "escritor",
                "schreiben", "schriftsteller", "escrita"),
}


def _common(first: str, second: str) -> int:
    """How closely two words match by stem: a large number when equal, the common prefix when the stem rule holds,
    0 otherwise."""
    a, b = first.lower(), second.lower()
    if a == b:
        return 1000
    common = 0
    for x, y in zip(a, b):
        if x != y:
            break
        common += 1
    return common if common >= STEM_MIN and common >= min(len(a), len(b)) - STEM_SLACK else 0


def stem_match(first: str, second: str) -> bool:
    return _common(first, second) > 0


def best_fit(word: str, agents: list[tuple[str, set[str]]]) -> str | None:
    """The agent whose vocabulary matches the word most closely (equal words first, then the longer stem); None
    when none matches or two match equally well (never a guess between two)."""
    if len(word) < STEM_MIN:
        return None
    scored = sorted(((max((_common(word, known) for known in words), default=0), name) for name, words in agents),
                    reverse=True)
    if not scored or scored[0][0] == 0 or (len(scored) > 1 and scored[1][0] == scored[0][0]):
        return None
    return scored[0][1]


def vocabulary(name: str, label: str = "", triggers: Iterable[str] = ()) -> set[str]:
    """The single words an agent is called by (lower-case). Every turn asks it of every candidate agent: worked out
    once per (name, label, triggers) and copied (a caller may change its set)."""
    key = triggers if isinstance(triggers, tuple) else tuple(triggers)
    try:
        return set(_vocabulary(name, label, key))
    except TypeError:                       # an unhashable trigger: worked out without the cache
        return set(_vocabulary.__wrapped__(name, label, key))


@lru_cache(maxsize=1024)
def _vocabulary(name: str, label: str, triggers: tuple) -> frozenset[str]:
    words = {name.lower()} | set(FIELD_NAMES.get(name, ()))
    words |= {word.lower() for word in WORD.findall(label or "") if len(word) >= STEM_MIN}
    words |= {str(t).lower() for t in triggers
              if t and not str(t).startswith("re:") and " " not in str(t).strip() and len(str(t)) >= STEM_MIN}
    return frozenset(words)


def named_in(text: str, agents: list[tuple[str, set[str]]]) -> list[str]:
    """
    The agents (name, vocabulary) the message names in words, in the order it names them (each once). After the
    agent noun the first content word must name an agent; more fields follow only after a joiner ("e", "and", ",").
    """
    clean = (text or "").replace("’", "'")
    named: list[str] = []
    for match in AFTER_NOUN.finditer(clean):
        tokens = re.findall(r"[^\W\d_][\w-]*|,", match.group(1).replace("'", " "))
        expecting = True                        # right after the noun, or after a joiner
        for token in tokens:
            lowered = token.lower()
            if lowered in FILLER or lowered in QUALIFIERS:
                continue
            if lowered in JOINERS:
                expecting = True
                continue
            if not expecting:
                break
            found = best_fit(token, agents)
            if found is None:
                break
            if found not in named:
                named.append(found)
            expecting = False
    for match in BEFORE_NOUN.finditer(clean):
        if match.group(1).lower() in QUALIFIERS:
            continue
        found = best_fit(match.group(1), agents)
        if found is not None and found not in named:
            named.append(found)
    return named


def closest(name: str, agents: list[tuple[str, set[str]]]) -> str | None:
    """The one agent a near name means, or None (none fits, or two do)."""
    return best_fit(str(name or "").strip().lower(), agents)
