"""
Findings the deterministic layer can make on its own (source "lexical"): only marker families precise enough to
name a technique without a model, each with a modest confidence; everything else stays a language signal that the
model passes may use. Confidences were set on the development corpus (eval/argus) so that neutral and legitimate
controls keep few findings; the LLM passes (and the sceptic) refine them.
"""

from __future__ import annotations

import re

from engine.domains.humanities.argus.findings import LEXICAL, Finding, Quote
from engine.domains.humanities.argus.lexical import Hit, LexicalProfile

# marker family -> (technique, confidence, explanation)
DIRECT: dict[str, tuple[str, float, str]] = {
    "analyser_injection": ("analyser_injection", 0.9, "the text addresses an AI reader with instructions; they were "
                                                      "not followed"),
    "vague_attribution": ("vague_attribution", 0.55, "a claim attributed to unnamed experts, studies or people"),
    "false_consensus": ("false_consensus", 0.5, "agreement is asserted instead of shown"),
    "thought_terminating": ("thought_terminating_cliche", 0.5, "a stock phrase that closes the discussion"),
    "whataboutism": ("whataboutism", 0.3, "a criticism is answered by pointing elsewhere"),
    "conspiracy": ("conspiracy_framing", 0.35, "a cue of hidden plans or suppressed truth"),
    "milieu_control": ("milieu_control", 0.5, "the audience is told whom not to listen to"),
    "bandwagon": ("appeal_to_popularity", 0.4, "agreement or numbers of followers offered as the reason"),
    "fear_target": ("fear_appeal", 0.4, "a threat aimed at the reader's own group or family"),
    "loaded_question": ("loaded_question", 0.4, "a question whose premise (they lie, they hide) is taken for granted"),
    "false_dilemma": ("false_dilemma", 0.4, "an 'either ... or' that leaves out every other option"),
    "authority_title": ("testimonial", 0.3, "a title or a celebrity voice outside its field (the model checks relevance)"),
    "glittering": ("glittering_generality", 0.35, "virtue words that win assent without content"),
    "anecdote": ("anecdote_to_generalisation", 0.35, "one person's story offered as proof"),
    "since_when": ("false_cause", 0.3, "'ever since X, always Y': sequence offered as cause"),
    "group_label": ("name_calling", 0.4, "a group labelled with a disparaging adjective"),
    "straw_cue": ("straw_man", 0.3, "the opponents' view restated 'in substance' in a weaker form"),
    "plain_folks": ("plain_folks", 0.4, "the speaker presents as 'one of you' instead of giving reasons"),
    "slippery": ("slippery_slope", 0.4, "'first ... then ... then': a chain of consequences asserted, not shown"),
    "euphemism_phrase": ("euphemism", 0.4, "a managerial phrase that hides cuts or dismissals"),
    "us_them_contrast": ("us_them_polarisation", 0.4, "'we' set against 'they' in one breath"),
    "weasel": ("weasel_words", 0.3, "a vague qualifier that suggests more than it commits to"),
    "dysphemism": ("dysphemism", 0.45, "a derogatory term where a neutral one exists"),
    "euphemism": ("euphemism", 0.35, "a softening term that can hide what happened"),
    "relative_risk_only": ("relative_risk_only", 0.4, "a relative change with no absolute figure in the sentence"),
    "statistic_without_base": ("statistic_without_base", 0.3, "a number with no base, period or source in its sentence"),
    # 2026-11-20, the step of an argument (lexicon "*_cue"; measured on the public sets, docs/ARGUS.md section 8)
    "ad_hominem_cue": ("ad_hominem", 0.45, "the person is attacked or dismissed instead of the claim"),
    "hypocrisy_cue": ("appeal_to_hypocrisy", 0.4, "the critic's own conduct offered as the answer (you too)"),
    "tradition_cue": ("appeal_to_tradition", 0.35, "age or habit offered as the reason it is right"),
    "nature_cue": ("appeal_to_nature", 0.35, "'natural' offered as the reason it is good (or 'unnatural' as bad)"),
    "ignorance_cue": ("appeal_to_ignorance", 0.4, "not disproved offered as proof"),
    "sweeping_cue": ("hasty_generalisation", 0.35, "a whole group judged from a label or a single case"),
    "circular_cue": ("begging_the_question", 0.4, "the conclusion offered as its own reason"),
}
# marker family -> (technique, confidence, explanation, minimum hits per 100 words)
DENSITY: dict[str, tuple[str, float, str, float]] = {
    "urgency": ("appeal_to_time", 0.35, "repeated pressure to act at once", 0.8),
    "dehumanising": ("dehumanisation", 0.35, "words that liken people to animals, disease or floods", 0.6),
    "absolutes": ("absolute_language", 0.35, "universal words beyond what a text can support", 2.5),
    "boosters": ("booster_certainty", 0.35, "certainty asserted rather than shown", 1.5),
    "fear": ("fear_appeal", 0.3, "a high density of threat words", 2.0),
}
MAX_QUOTES = 4
# Agentless passives of verbs of responsibility ("mistakes were made", "sono state prese decisioni"): a finding;
# other passives stay language signals
RESPONSIBILITY = re.compile(r"\b(?:made|taken|committed|decided|cut|closed|raised|lost|ignored|approved|sold|"
                            r"commess\w|pres[eio]|decis[eio]|tagliat\w|chius[eio]|ignorat\w|fatt[eio]|pers[eio]|"
                            r"sbagliat\w|approvat\w|vendut\w|svendut\w)$", re.IGNORECASE)


def _quotes(hits: list[Hit]) -> list[Quote]:
    return [Quote(hit.text, hit.start, hit.end, LEXICAL) for hit in hits[:MAX_QUOTES]]


def findings(lexical: LexicalProfile) -> list[Finding]:
    """The rule findings of one profile (each with its exact spans)."""
    found: list[Finding] = []
    for family, (technique, confidence, why) in DIRECT.items():
        hits = lexical.hits.get(family) or []
        if hits:
            found.append(Finding(technique, confidence, _quotes(hits), why, "questionable", source="lexical"))
    for family, (technique, confidence, why, minimum) in DENSITY.items():
        hits = lexical.hits.get(family) or []
        if hits and lexical.per100(len(hits)) >= minimum and len(hits) >= 2:
            found.append(Finding(technique, confidence, _quotes(hits), why, "questionable", source="lexical"))
    passives = [hit for hit in lexical.hits.get("agentless_passive", []) if RESPONSIBILITY.search(hit.text)]
    if passives:
        found.append(Finding("agentless_passive", 0.35, _quotes(passives), "who did it is left out of the sentence",
                             "questionable", source="lexical"))
    if lexical.repeated:
        phrase, count, hits = lexical.repeated[0]
        found.append(Finding("repetition", 0.45 if count >= 4 else 0.35, _quotes(hits),
                             f"the phrase is repeated {count} times", "questionable", source="lexical"))
    emotive_rate = lexical.per100(lexical.emotive)
    if emotive_rate >= 3.0 and lexical.emotive >= 4:
        found.append(Finding("loaded_language", 0.4, _quotes(lexical.hits.get("emotive") or []),
                             "a high density of strongly charged words", "questionable", source="lexical"))
    shouting = lexical.exclamations + lexical.caps_words
    if lexical.per100_floor(shouting) >= 3.0 and shouting >= 4:
        spans = [hit for hit in lexical.hits.get("emotive", [])][:2]
        quotes = _quotes(spans) or [Quote(*_first_exclamation(lexical), LEXICAL)]
        found.append(Finding("emotive_intensifier", 0.45, quotes, "exclamations and capitals raise the temperature",
                             "questionable", source="lexical"))
    polar = lexical.polarisation()
    if polar["us"] >= 3 and polar["them"] >= 3 and lexical.emotive_negative >= 2:
        found.append(Finding("us_them_polarisation", 0.35, _quotes((lexical.hits.get("them") or [])[:2]),
                             "in-group and out-group pronouns next to negative charge", "questionable",
                             source="lexical"))
    return [finding for finding in found if finding.quotes]


def _first_exclamation(lexical: LexicalProfile) -> tuple[str, int, int]:
    """The sentence with the first exclamation mark (a span of the text)."""
    position = lexical.text.find("!")
    for start, end in lexical.sentences:
        if start <= position <= end + 1:
            return lexical.text[start:end + 1].rstrip(), start, min(len(lexical.text), end + 1)
    return "!", max(0, position), max(0, position) + 1
