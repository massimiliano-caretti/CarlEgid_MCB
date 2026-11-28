"""
Argus's scores, computed by code from the verified findings and the lexical profile (docs/ARGUS.md section 5). The
formula is reproducible: the same findings and text give the same numbers; FORMULA travels in every report.
"""

from __future__ import annotations

from collections import Counter

from engine.domains.humanities.argus.findings import LEGITIMACY_WEIGHT, Finding
from engine.domains.humanities.argus.lexical import LexicalProfile

HALF = 1.5                   # raw density at which the score is 50: a slow curve, so heavy texts stay below 90
LEXICAL_WEIGHT = 0.05       # weight of the lexical intensity next to the findings' density
RULES_ONLY = 0.5             # a finding of the rules alone weighs half: a signal, not a reading (under-estimation)
MODEL_ONLY = 0.6             # a model finding no rule backs: right about 1 time in 3 on the 2026-11-20 night run,
                             # against 40 in 43 for the backed ones (docs/ARGUS.md section 9)
LENGTH_FULL = 120            # words from which the length no longer lowers the confidence
BANDS = ((80, "very high"), (60, "high"), (40, "moderate"), (20, "low"), (0, "minimal"))
BANDS_IT = {"very high": "molto alto", "high": "alto", "moderate": "moderato", "low": "basso", "minimal": "minimo"}

FORMULA = ("w = severity(1-3) x confidence x legitimacy(manipulative 1, questionable 0.5, legitimate 0.1) "
           f"x {RULES_ONLY} when only the rules found it, x {MODEL_ONLY} when only the model found it; "
           "model-only findings counted at the mean w of all model-only ones (held back included); D = sum(w) / max(1, words/100); L = min(10, (emotive + absolutes + boosters + exclamations + caps) per "
           f"max(100, words) words); R = D + {LEXICAL_WEIGHT} L; overall = round(100 x R / (R + {HALF})); subtlety = "
           "round(100 x sum(w x subtlety) / sum(w) x (1 - 0.5 x overtness)); confidence = mean(confidence) x "
           f"min(1, words/{LENGTH_FULL}) x (1 - dropped/proposed)")


def weight(finding: Finding) -> float:
    base = finding.entry.severity * float(finding.confidence) * LEGITIMACY_WEIGHT.get(finding.legitimacy, 0.5)
    if finding.source == "lexical":
        return base * RULES_ONLY
    return base * (1.0 if finding.backed else MODEL_ONLY)


def band(score: int) -> str:
    return next(name for limit, name in BANDS if score >= limit)


def total_weight(findings: list[Finding], held: list[Finding] = ()) -> float:
    """Sum of the weights; the counted model-only findings weigh the MEAN of every model-only one, the held-back
    possible signals included: which ones the budget keeps no longer moves the score (mirrored texts stay close)."""
    alone = [item for item in findings if item.source == "model" and not item.backed]
    total = sum(weight(item) for item in findings if item.source != "model" or item.backed)
    pool = alone + list(held)
    return total + (len(alone) * sum(weight(item) for item in pool) / len(pool) if alone else 0.0)


def overall(findings: list[Finding], lexical: LexicalProfile, held: list[Finding] = ()) -> tuple[int, float]:
    """(score 0-100, density D); `held` = the model-only findings past the budget (findings.budget)."""
    density = total_weight(findings, held) / max(1.0, lexical.words / 100.0)
    raw = density + LEXICAL_WEIGHT * lexical.lexical_intensity
    return int(round(100 * raw / (raw + HALF))), round(density, 3)


def subtlety(findings: list[Finding], lexical: LexicalProfile) -> int:
    total = sum(weight(item) for item in findings)
    if total <= 0:
        return 0
    hidden = sum(weight(item) * item.entry.subtlety for item in findings) / total
    return int(round(100 * hidden * (1 - 0.5 * lexical.overtness)))


def confidence(findings: list[Finding], lexical: LexicalProfile, proposed: int, dropped: int,
               failed_calls: int = 0, calls: int = 0) -> float:
    """How far the report can be trusted: the findings' own confidence, the text's length, the model's reliability."""
    base = sum(float(item.confidence) for item in findings) / len(findings) if findings else 0.6
    length = min(1.0, lexical.words / LENGTH_FULL)
    reliability = 1.0 - (dropped / proposed if proposed else 0.0)
    if calls:
        reliability *= 1.0 - 0.5 * failed_calls / calls
    return round(max(0.0, min(1.0, base * length * max(0.2, reliability))), 2)


def technique_density(findings: list[Finding], words: int) -> dict[str, float]:
    counts = Counter(item.technique for item in findings)
    return {key: round(100.0 * value / max(1, words), 2) for key, value in counts.most_common()}


def emotional_ratio(findings: list[Finding], lexical: LexicalProfile) -> dict:
    """The lexical estimate plus the emotion-appeal findings (E) and the evidence-like ones (R)."""
    base = lexical.emotional_rational()
    # every emotional appeal found (by the rules or the model) counts twice its confidence: the markers alone miss
    # the appeals carried by whole sentences ("a threat to our families", "we love this land; they love money")
    appeals = sum(2 * float(item.confidence) for item in findings
                  if item.technique in EMOTION_APPEALS and item.legitimacy != "legitimate")
    emotional = base["emotional_markers"] + appeals
    rational = base["rational_markers"]
    total = emotional + rational
    share = round(emotional / total, 2) if total else None
    base.update({"emotional_markers": round(emotional, 1), "emotional_share": share,
                 "rational_share": None if share is None else round(1 - share, 2),
                 "label": "undetermined" if share is None else "mostly rational" if share < 0.35
                 else "balanced" if share <= 0.6 else "mostly emotional",
                 "model": "Elaboration Likelihood Model (Petty & Cacioppo 1986): peripheral vs central route cues"})
    return base


EMOTION_APPEALS = frozenset({"fear_appeal", "appeal_to_emotion", "appeal_to_pity", "loaded_language",
                             "flag_waving", "dehumanisation", "demonisation", "identifiable_victim", "affect_heuristic",
                             "emotional_control", "appeal_to_time", "scapegoating", "emotive_intensifier",
                             "name_calling", "us_them_polarisation", "black_and_white_moralising",
                             "glittering_generality", "plain_folks", "appeal_to_popularity", "slippery_slope",
                             "loaded_question", "anecdote_to_generalisation", "ad_hominem", "dysphemism",
                             "moral_grandstanding", "virtue_signalling", "appeal_to_values"})
