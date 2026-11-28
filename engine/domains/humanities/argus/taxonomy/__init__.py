"""
Argus's catalogue (docs/ARGUS.md section 2), as data:

  model.py       the Technique entry and the FAMILIES
  propaganda.py  A  propaganda techniques (IPA, SemEval-2020/2023, modern)
  discourse.py   B, C, D  critical discourse analysis, framing, slanted language
  reasoning.py   E  fallacies and Walton's argumentation schemes with critical questions
  mind.py        F, G, I, J  cognitive biases (Cialdini), narrative, indoctrination (Lifton, BITE), sources,
                 and the analyser-injection finding

CATALOGUE: id -> Technique. ALIASES maps the names a model may write ("bandwagon", "tu quoque") to ids.
"""

from __future__ import annotations

from engine.domains.humanities.argus.taxonomy.discourse import DISCOURSE, FRAMING, LANGUAGE
from engine.domains.humanities.argus.taxonomy.mind import BIASES, EPISTEMIC, INDOCTRINATION, NARRATIVE, SECURITY
from engine.domains.humanities.argus.taxonomy.model import FAMILIES, Technique
from engine.domains.humanities.argus.taxonomy.propaganda import PROPAGANDA
from engine.domains.humanities.argus.taxonomy.reasoning import FALLACIES, SCHEMES

ALL: tuple[Technique, ...] = (PROPAGANDA + DISCOURSE + FRAMING + LANGUAGE + FALLACIES + SCHEMES + BIASES + NARRATIVE
                              + INDOCTRINATION + EPISTEMIC + SECURITY)
CATALOGUE: dict[str, Technique] = {item.id: item for item in ALL}

ALIASES: dict[str, str] = {
    "bandwagon": "appeal_to_popularity", "tu_quoque": "appeal_to_hypocrisy", "labelling": "name_calling",
    "labeling": "name_calling", "reductio_ad_hitlerum": "guilt_by_association", "doubt": "casting_doubt",
    "fear": "fear_appeal", "appeal_to_fear": "fear_appeal", "appeal_to_fear_prejudice": "fear_appeal",
    "conversation_killer": "thought_terminating_cliche", "exaggeration": "exaggeration_minimisation",
    "minimisation": "exaggeration_minimisation", "obfuscation_vagueness_confusion": "obfuscation",
    "black_and_white_fallacy": "false_dilemma", "false_dichotomy": "false_dilemma", "strawman": "straw_man",
    "post_hoc": "false_cause", "correlation_causation": "false_cause", "appeal_to_authority_fallacy": "appeal_to_authority",
    "manichaean_simplification": "black_and_white_moralising", "manichaeism": "black_and_white_moralising", "false_authority": "testimonial", "grandstanding": "moral_grandstanding", "passive_voice": "agentless_passive", "us_vs_them": "us_them_polarisation",
    "polarisation": "us_them_polarisation", "polarization": "us_them_polarisation", "emotional_appeal": "appeal_to_emotion",
    "prompt_injection": "analyser_injection", "scapegoat": "scapegoating", "metaphor": "conceptual_metaphor_frame",
    "loaded_words": "loaded_language", "generalisation": "hasty_generalisation", "generalization": "hasty_generalisation",
    "appeal_to_urgency": "appeal_to_time", "urgency": "appeal_to_time", "dehumanization": "dehumanisation",
    "nominalization": "nominalisation", "slogans": "slogan", "cliche": "thought_terminating_cliche",
}


def resolve(name: str) -> Technique | None:
    """The entry a model's (or a user's) name means: an id, an alias, or a label in English or Italian."""
    key = "_".join(str(name or "").strip().lower().replace("-", " ").replace("/", " ").split())
    if key in CATALOGUE:
        return CATALOGUE[key]
    if key in ALIASES:
        return CATALOGUE[ALIASES[key]]
    folded = str(name or "").strip().lower()
    return next((item for item in ALL if folded in (item.en.lower(), item.it.lower())), None)


def of_family(family: str) -> tuple[Technique, ...]:
    return tuple(item for item in ALL if item.family == family)


def family_label(family: str, language: str) -> str:
    en, it = FAMILIES.get(family, (family, family))
    return it if language == "it" else en


__all__ = ["ALIASES", "ALL", "CATALOGUE", "FAMILIES", "Technique", "family_label", "of_family", "resolve"]
