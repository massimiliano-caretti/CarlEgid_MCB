"""
JSON schemas of the model passes (Ollama `format`: decoding constrained to them; structured.py validates and retries).
Short property names and few nested levels: a small model follows a compact schema better, and it costs fewer tokens.
"""

from __future__ import annotations

from engine.domains.humanities.argus.findings import LEGITIMACY
from engine.domains.humanities.argus.taxonomy import FAMILIES

STRING = {"type": "string"}
NUMBER = {"type": "number"}
STRINGS = {"type": "array", "items": STRING}
FAMILY = {"type": "string", "enum": [family for family in FAMILIES if family != "security"]}
VERDICTS = ("keep", "downgrade", "reject")
OMISSION_KINDS = ("perspective", "evidence", "counterargument", "context", "agent")
FOUNDATIONS = ("care", "fairness", "loyalty", "authority", "sanctity", "liberty")


def _object(properties: dict, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": properties, "required": required or list(properties)}


READING_SCHEMA = _object({"digest": STRING, "claims": STRINGS, "actors": STRINGS})


def extract_schema(max_spans: int) -> dict:
    """Step 2a: candidate spans of one chunk."""
    span = _object({"quote": STRING, "cue": STRING, "family": FAMILY})
    return _object({"spans": {"type": "array", "items": span, "maxItems": max_spans}})


def classify_schema(ids: list[str]) -> dict:
    """Pass 2: each candidate span classified against the catalogue (ids restricted to the families offered)."""
    item = _object({"span": {"type": "integer"}, "technique": {"type": "string", "enum": ids}, "confidence": NUMBER,
                    "legitimacy": {"type": "string", "enum": list(LEGITIMACY)}, "reasoning": STRING,
                    "alternative": STRING}, ["span", "technique", "confidence", "legitimacy", "reasoning"])
    return _object({"findings": {"type": "array", "items": item}})


def fast_schema(ids: list[str], max_spans: int) -> dict:
    """Fast depth: passes 1 and 2 in one call."""
    item = _object({"quote": STRING, "technique": {"type": "string", "enum": ids}, "confidence": NUMBER,
                    "legitimacy": {"type": "string", "enum": list(LEGITIMACY)}, "reasoning": STRING})
    return _object({"digest": STRING, "findings": {"type": "array", "items": item, "maxItems": max_spans}})


def _list(items: dict, most: int) -> dict:
    return {"type": "array", "items": items, "maxItems": most}


ARGUMENT_VERDICTS = ("sound", "weak", "fallacious")


def argument_schema(kinds: tuple[str, ...], failures: tuple[str, ...], most: int) -> dict:
    """The argument pass: each argument laid out (quotes), its inference kind and abstract form, the check it fails,
    the verdict and, when it fails, the technique and the quote of the flaw."""
    item = _object({"conclusion": STRING, "premises": _list(STRING, 3),
                    "inference": {"type": "string", "enum": list(kinds)}, "form": STRING, "failed_check": STRING,
                    "verdict": {"type": "string", "enum": list(ARGUMENT_VERDICTS)},
                    "technique": {"type": "string", "enum": ["none", *failures]}, "quote": STRING,
                    "confidence": NUMBER, "legitimacy": {"type": "string", "enum": list(LEGITIMACY)},
                    "reasoning": STRING},
                   ["conclusion", "premises", "inference", "form", "failed_check", "verdict", "technique"])
    return _object({"arguments": _list(item, most)})


# Compact on purpose (2026-11-19: the sceptic and the synthesis were 83 % of a full analysis): few fields, bounded
# lists; the report fills the rest from the rules (inoculation tips, standing limitations)
SCEPTIC_SCHEMA = _object({"reviews": _list(_object({
    "finding": {"type": "integer"}, "verdict": {"type": "string", "enum": list(VERDICTS)}, "confidence": NUMBER,
    "benign_reading": STRING}), 20)})

_ROLE = _object({"actor": STRING, "quote": STRING})
SYNTHESIS_SCHEMA = _object({
    "summary": STRING,
    "persuasion_vs_manipulation": STRING,
    "framing": _object({"problem_definition": STRING, "causal_interpretation": STRING, "moral_evaluation": STRING,
                        "treatment": STRING, "frames": _list(STRING, 4),
                        "episodic_or_thematic": {"type": "string", "enum": ["episodic", "thematic", "mixed", "none"]},
                        "moral_foundations": _list({"type": "string", "enum": list(FOUNDATIONS)}, 3),
                        "foregrounded": STRING, "made_invisible": STRING, "quotes": _list(STRING, 3)}),
    "discourse": _object({"text": STRING, "discursive_practice": STRING, "social_practice": STRING,
                          "agency": _list(_object({"actor": STRING, "role": {"type": "string", "enum": [
                              "agent", "patient", "absent"]}, "quote": STRING}), 4),
                          "identity_groups": _list(STRING, 3), "implicit_ideology": STRING}),
    "narrative": _object({"heroes": _list(_ROLE, 3), "villains": _list(_ROLE, 3), "victims": _list(_ROLE, 3),
                          "arc": STRING, "moral": STRING}),
    "omissions": _list(_object({"kind": {"type": "string", "enum": list(OMISSION_KINDS)}, "hypothesis": STRING,
                                "question": STRING}), 4),
    "sections": _list(_object({"section": {"type": "integer"}, "assessment": STRING}), 8),
    "recommendations": _list(STRING, 4),
})

COMPARE_SCHEMA = _object({
    "overview": STRING,
    "sources": {"type": "array", "items": _object({"source": {"type": "integer"}, "frame": STRING,
                                                   "emphasises": STRING, "omits": STRING, "tone": STRING})},
    "shared_facts": STRINGS, "disputed_points": STRINGS, "reader_advice": STRINGS,
})

OPPOSITE_SCHEMA = _object({
    "opposite_frame": STRING, "steelman": STRING, "claims_to_check": STRINGS, "what_the_source_leaves_out": STRINGS,
})
