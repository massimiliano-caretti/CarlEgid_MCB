"""
The slides kind's motion: a slide's transition (how it comes on screen in the presentation) and its builds (its text
boxes, charts and shapes coming in one click at a time), as in Google Slides. Stored in the outline, played by the
presentation (assets/slides_show.js; prefers-reduced-motion keeps the steps and drops the movement), set from the
editor (assets/slides_motion_edit.js), exported to PowerPoint as real transitions and animations
(slides_pptx_motion.py); a printed deck, its PDF and its pictures show every slide whole.

slides.md, on the slide:
  <!-- transition: fade -->                              none | fade | slide | zoom
  <!-- build: title appear, body fly each -->           the text boxes that come in, in this order: region effect
                                                         (appear | fade | fly: flies in from the bottom), "each": a
                                                         paragraph (a list's item) at a time
  <!-- shape: rect ... build=fade -->  ```chart column ... build=fly    a chart or a shape comes in too, after the
                                                         text boxes, in the order they are stacked
slides.json, on the slide: "transition": "fade", "build": "title appear, body fly each" (or a list of
{"region", "effect", "each"}); on an object: "build": "fade".

  TRANSITIONS, EFFECTS
  clean_transition(value) -> str          "" for none or anything unknown
  clean_effect(value) -> str              "" for none or anything unknown
  clean_builds(value, regions) -> list    [{"region", "effect", "each"?}] of known regions, each once, in order
  builds_text(builds) -> str              the build directive's value
  section_attributes(transition) / region_attributes(builds, region)   the page's data-* attributes
"""

from __future__ import annotations

import re

TRANSITIONS = ("fade", "slide", "zoom")
EFFECTS = ("appear", "fade", "fly")
_ALIASES = {"push": "slide", "slide-in": "slide", "dissolve": "fade", "fade-in": "fade", "fly-in": "fly",
            "flyin": "fly", "fadein": "fade", "show": "appear", "zoom-in": "zoom"}
_EACH = ("each", "by-paragraph", "paragraphs", "items", "one-by-one")


def _word(value) -> str:
    text = str(value or "").strip().lower().replace("_", "-").replace(" ", "-")
    return _ALIASES.get(text, text)


def clean_transition(value) -> str:
    word = _word(value)
    return word if word in TRANSITIONS else ""


def clean_effect(value) -> str:
    word = _word(value)
    return word if word in EFFECTS else ""


def clean_builds(value, regions=None) -> list[dict]:
    """The builds of a slide: from the directive's text ("title appear, body fly each") or a JSON list; regions of
    `regions` only (any when None), each region once (the first wins), unknown effects dropped."""
    entries: list[tuple[str, str, bool]] = []
    if isinstance(value, str):
        for part in value.split(","):
            words = part.split()
            if len(words) >= 2:
                entries.append((words[0].lower(), words[1], any(word.lower() in _EACH for word in words[2:])))
    elif isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                entries.append((str(item.get("region") or item.get("target") or "").strip().lower(),
                                item.get("effect"), bool(item.get("each") or item.get("by") == "paragraph")))
    out, seen = [], set()
    for region, effect, each in entries:
        effect = clean_effect(effect)
        if not effect or region in seen or not re.fullmatch(r"[a-z]{1,20}", region):
            continue
        if regions is not None and region not in regions:
            continue
        seen.add(region)
        out.append({"region": region, "effect": effect, **({"each": True} if each else {})})
    return out


def builds_text(builds: list[dict]) -> str:
    return ", ".join(f"{item['region']} {item['effect']}" + (" each" if item.get("each") else "") for item in builds)


def section_attributes(transition: str) -> str:
    return f' data-transition="{transition}"' if transition in TRANSITIONS else ""


def region_attributes(builds: list[dict], region: str) -> str:
    for at, item in enumerate(builds, 1):
        if item["region"] == region:
            return (f' data-build="{item["effect"]}" data-build-at="{at}"'
                    + (' data-build-each=""' if item.get("each") else ""))
    return ""
