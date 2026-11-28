"""
The prompt of a photo in the language of real photography (the owner, 2026-11-25: "3D realistic portrait" must never
reach the image model when a photo was asked).

  photo_prompt(prompt, edit, person)  the model's prompt with its 3D / render / CGI / illustration style words replaced
                                     or removed, and the photography words it lacks added (in English, the language
                                     FLUX 3 reads best): a candid photograph, natural light, a 50mm lens, shallow
                                     depth of field, real skin texture with visible pores for a person, real
                                     materials. An edit (edit=True) gets no lens and no depth of field: the picture's
                                     own framing stays.

Only style words change: what the picture shows (the person's content) is kept as written. Idempotent: a photo prompt
given again comes back unchanged. Called only when photo_intent.wants_photo said so: another medium the person asked
for is never touched.
"""

from __future__ import annotations

import re

# Style words that never belong to a photo, removed first (render engines, art sites, "cartoon style", "3D", "CGI")
REMOVED = (
    r"\b(?:trending\s+on\s+)?(?:artstation|deviantart)\b|\bconcept\s+art\b|\bmatte\s+painting\b|"
    r"\b(?:octane|unreal\s+engine(?:\s*\d)?|blender|cinema\s*4d|c4d|v-?ray|redshift|keyshot)(?:\s+render(?:ed|ing)?)?\b|"
    r"\b(?:in\s+)?(?:a\s+)?(?:cartoon|anime|pixar|disney|comic|cel[\s-]?shaded|video\s*game|game)\s+style\b|"
    r"\bstyli[sz]ed\b|\billustrated\b|\bray[\s-]?trac(?:ed|ing)\b|\bunrealistic\b"
)
# A comma-separated tag made only of such words ("digital art", "3D render", "CGI") is dropped as a whole
STYLE_TAG = re.compile(r"^\s*(?:(?:hyper|ultra|photo)?-?realistic\s+)?(?:3-?d|cgi|cg|digital|computer[\s-]generated)?"
                       r"\s*(?:render(?:ed|ing)?|cgi|art(?:work)?|illustration|graphics)?\s*$",
                       re.IGNORECASE)
# (pattern, replacement) inside a sentence: the medium nouns become "photograph", the longest forms first
REPLACEMENTS = (
    (r"\b(?:hyper|ultra|photo)?-?realistic\s+3-?d\s+(?:render(?:ing)?|cgi|model|art(?:work)?|image|illustration)\b",
     "photograph"),
    (r"\b3-?d[\s-]+(?:render(?:ed|ing)?|cgi|model(?:l?ed)?|art(?:work)?|animation|graphics|illustration|image)\b",
     "photograph"),
    (r"\b(?:digital|cg|computer[\s-]generated)\s+(?:art(?:work)?|painting|illustration|render(?:ing)?|image)\b",
     "photograph"),
    (r"\b(?:rendering|render)\s+3-?d\b|\b(?:illustrazione|arte digitale)\b", "photograph"),
    (r"\b(?:rendering|render|illustration|cgi image)\b", "photograph"),
    (r"\brendered\b", "photographed"),
    (r"\b(?:smooth|flawless|perfect)\s+(?:plastic\s+|porcelain\s+)?skin\b|\bplastic\s+skin\b|\bairbrushed\b|"
     r"\bdoll-?like\b|\bwax(?:y|en)\s+skin\b", "natural skin"),
    (r"\bcgi\b|\bin\s+3-?d\b|\b3-?d\b(?![\s-]*(?:print|glasses|scan))", ""),
)
_REMOVED = re.compile(REMOVED, re.IGNORECASE)
_REPLACE = tuple((re.compile(pattern, re.IGNORECASE), text) for pattern, text in REPLACEMENTS)

PHOTO_NOUN = re.compile(r"\b(?:photo\w*|snapshot|selfie|shot on|dslr)\b", re.IGNORECASE)
LENS = re.compile(r"\b\d{2,3}\s?mm\b|\blens\b", re.IGNORECASE)
LIGHT = re.compile(r"\b(?:natural|real|window|ambient|available|soft|warm|golden[\s-]hour|day|sun|morning|evening)"
                   r"\s*-?light\w*\b|\bdaylight\b|\bsunlight\b|\bgolden hour\b", re.IGNORECASE)
DEPTH = re.compile(r"\bdepth of field\b|\bbokeh\b", re.IGNORECASE)
SKIN = re.compile(r"\bpores\b|\bskin texture\b", re.IGNORECASE)
MATERIALS = re.compile(r"\breal materials\b", re.IGNORECASE)
PERSON = re.compile(r"\b(?:wom[ae]n|m[ae]n|person|people|girl|boy|child|children|lady|gentleman|face|portrait|"
                    r"self-?portrait|selfie|she|he|her|his|herself|himself|image 1|couple|family|friends?)\b",
                    re.IGNORECASE)

LEAD = "A candid real photograph: "
LENS_WORDS = "shot with a 50mm lens"
LIGHT_WORDS = "natural light"
DEPTH_WORDS = "shallow depth of field"
SKIN_WORDS = "real skin texture with visible pores"
MATERIAL_WORDS = "real materials and textures"


def _tidy(text: str) -> str:
    text = re.sub(r"\ban(\s+photograph)", r"a\1", text, flags=re.IGNORECASE)
    text = re.sub(r"\b(photograph(?:ed)?)(?:\s+\1)+\b", r"\1", text, flags=re.IGNORECASE)
    text = re.sub(r"\s+([,.;:])", r"\1", text)
    text = re.sub(r"([,;:])(?:\s*[,;:])+", r"\1", text)
    text = re.sub(r"\s{2,}", " ", text)
    return text.strip(" ,;:")


def cleaned(prompt: str) -> str:
    """The prompt without its non-photo style words (replaced by their photo counterparts, or removed)."""
    text = _REMOVED.sub("", str(prompt or ""))
    text = ",".join(tag for tag in text.split(",") if tag.strip() == "" or not STYLE_TAG.match(tag)) \
        if "," in text else text
    for pattern, replacement in _REPLACE:
        text = pattern.sub(replacement, text)
    return _tidy(text)


def photo_prompt(prompt: str, edit: bool = False, person: bool = False) -> str:
    """The photo prompt (see the module docstring); person=True: a person is in it even when no word says so (a
    picture of the person herself: her face comes from image 1)."""
    text = cleaned(prompt)
    missing = []
    if not edit and not LENS.search(text):
        missing.append(LENS_WORDS)
    if not LIGHT.search(text):
        missing.append(LIGHT_WORDS)
    if not edit and not DEPTH.search(text):
        missing.append(DEPTH_WORDS)
    if (person or PERSON.search(text)) and not SKIN.search(text):
        missing.append(SKIN_WORDS)
    if not MATERIALS.search(text):
        missing.append(MATERIAL_WORDS)
    if not PHOTO_NOUN.search(text):
        text = LEAD + text
    if missing:
        text = text.rstrip(" .") + ", " + ", ".join(missing)
    return text


__all__ = ["cleaned", "photo_prompt"]
