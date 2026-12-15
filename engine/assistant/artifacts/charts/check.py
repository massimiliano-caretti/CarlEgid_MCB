"""
The readability verdicts of a chart's colours, measured, never guessed.

  check(colours, background, mode, pairs, wrap, text)
        a Verdict: each mark's WCAG contrast against the real background (>= 3:1, SC 1.4.11), each text's (>= 4.5:1,
        3:1 for large text), the worst pair for normal vision (Delta E >= 15) and under protanopia, deuteranopia and
        tritanopia (>= 8 told apart at a glance; 6-8 only with a legend or labels: a warning; below 6 a failure), at
        most 8 categories (then "Other"), never red against green alone (a red and a green told apart by hue only)
        pairs="adjacent": neighbours only (bars, lines, stacks; wrap=True closes the ring of a pie);
        pairs="all": every pair (scatter: any two marks can sit side by side)
  suggest(count, mode, pairs)   the theme's first `count` slots, or as many as stay distinct under `pairs`
  readable_palette(colours, count, pairs, wrap)
        what a render path calls for colours a model wrote: them, when they pass on the light AND the dark surface;
        else the theme's own slots (None) and the reasons, for the small note the artifact shows
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from html import escape

from engine.assistant.artifacts.charts import colour, palette
from engine.core.i18n import mark

MARK_CONTRAST = 3.0
TEXT_CONTRAST = 4.5
LARGE_TEXT_CONTRAST = 3.0
NORMAL_DELTA_E = 15.0                 # neighbours easy to tell apart with full colour vision: a hard floor
TARGET_DELTA_E = 8.0                  # under a simulated deficiency: told apart at a glance
FLOOR_DELTA_E = 6.0                   # 6-8: legal only with a second channel (legend, direct labels): a warning
RED_GREEN_CONTRAST = 1.5              # a red and a green closer than this in luminance differ by hue alone
MAX_CATEGORIES = palette.SLOTS
VISIONS = ("normal", *colour.DEFICIENCIES)


@dataclass
class Verdict:
    mode: str
    background: str
    colours: list[str]
    pairs: str
    marks: list[dict] = field(default_factory=list)          # {colour, contrast, ok}
    worst: list[dict] = field(default_factory=list)          # per vision: {vision, colours, delta_e, needed, level}
    text: list[dict] = field(default_factory=list)           # {colour, background, contrast, needed, ok}
    problems: list[str] = field(default_factory=list)        # failures: the palette must change
    warnings: list[str] = field(default_factory=list)        # legal only with a legend or labels

    @property
    def ok(self) -> bool:
        return not self.problems

    def as_dict(self) -> dict:
        return {"ok": self.ok, "mode": self.mode, "background": self.background, "colours": self.colours,
                "pairs": self.pairs, "marks": self.marks, "worst_pairs": self.worst, "text": self.text,
                "problems": self.problems, "warnings": self.warnings}


# --------------------------------------------------------------------------- #
# The verdicts
# --------------------------------------------------------------------------- #

def _pairs(count: int, pairs: str, wrap: bool) -> list[tuple[int, int]]:
    if pairs == "all":
        return list(itertools.combinations(range(count), 2))
    found = [(index, index + 1) for index in range(count - 1)]
    return found + [(count - 1, 0)] if wrap and count > 2 else found


def _seen(rgb: tuple[int, int, int]) -> dict[str, tuple[float, float, float]]:
    seen = {"normal": colour.oklab(rgb)}
    seen.update((name, colour.simulate(rgb, name)) for name in colour.DEFICIENCIES)
    return seen


def check(colours, background: str | None = None, *, mode: str | None = None, pairs: str = "adjacent",
          wrap: bool = False, text=()) -> Verdict:
    """The verdict of a categorical palette (in assignment order) on a background; `text`: (colour, background or
    None = the chart's, large) triples of the chart's own texts."""
    mode = mode or (palette.mode_of(background) if background else "light")
    background = background or palette.surfaces(mode)["surface"]
    pairs = "all" if pairs == "all" else "adjacent"
    back = colour.rgb(background)
    verdict = Verdict(mode, colour.hex_of(back), [], pairs)
    seen: list[dict] = []
    for given in colours:
        try:
            rgb = colour.over(str(given), background)
        except colour.ColourError as error:
            verdict.problems.append(str(error))
            continue
        name = colour.hex_of(rgb)
        ratio = colour.contrast(rgb, back)
        verdict.colours.append(name)
        verdict.marks.append({"colour": name, "contrast": round(ratio, 2), "ok": ratio >= MARK_CONTRAST})
        if ratio < MARK_CONTRAST:
            verdict.problems.append(f"{name} on {verdict.background}: contrast {ratio:.2f}:1 (marks need "
                                    f"{MARK_CONTRAST:g}:1)")
        seen.append({"rgb": rgb, "name": name, **_seen(rgb)})
    if len(seen) > MAX_CATEGORIES:
        verdict.problems.append(f"{len(seen)} categories: at most {MAX_CATEGORIES}, fold the rest into \"Other\"")
    _distinct(verdict, seen[:MAX_CATEGORIES], wrap)
    for item in text:
        _text(verdict, *item)
    return verdict


def _distinct(verdict: Verdict, seen: list[dict], wrap: bool) -> None:
    """The worst pair per vision, and the red / green rule."""
    pairs = _pairs(len(seen), verdict.pairs, wrap)
    if not pairs:
        return
    for vision in VISIONS:
        distance, i, j = min((colour.delta_e(seen[i][vision], seen[j][vision]), i, j) for i, j in pairs)
        names = [seen[i]["name"], seen[j]["name"]]
        if vision == "normal":
            needed, level = NORMAL_DELTA_E, "ok" if distance >= NORMAL_DELTA_E else "fail"
        else:
            needed = TARGET_DELTA_E
            level = "ok" if distance >= TARGET_DELTA_E else "warn" if distance >= FLOOR_DELTA_E else "fail"
        verdict.worst.append({"vision": vision, "colours": names, "delta_e": round(distance, 1), "needed": needed,
                              "level": level})
        where = "for normal vision" if vision == "normal" else f"with {vision}"
        line = f"{names[0]} / {names[1]} {where}: Delta E {distance:.1f} (at least {needed:g})"
        if level == "fail":
            verdict.problems.append(line + (" - too alike" if vision == "normal" else ""))
        elif level == "warn":
            verdict.warnings.append(line + ": tell them apart with a legend or labels too")
    for i, j in pairs:
        first, second = seen[i], seen[j]
        if {colour.hue_family(first["rgb"]), colour.hue_family(second["rgb"])} != {"red", "green"}:
            continue
        alike = colour.contrast(first["rgb"], second["rgb"]) < RED_GREEN_CONTRAST
        confused = min(colour.delta_e(first[name], second[name]) for name in ("protanopia", "deuteranopia"))
        if alike or confused < TARGET_DELTA_E:
            verdict.problems.append(f"{first['name']} / {second['name']}: red against green by hue alone (change "
                                    "the lightness of one, or use another hue)")


def _text(verdict: Verdict, ink: str, background: str | None = None, large: bool = False) -> None:
    back = colour.rgb(background) if background else colour.rgb(verdict.background)
    try:
        rgb = colour.over(str(ink), colour.hex_of(back))
    except colour.ColourError as error:
        verdict.problems.append(str(error))
        return
    ratio = colour.contrast(rgb, back)
    needed = LARGE_TEXT_CONTRAST if large else TEXT_CONTRAST
    verdict.text.append({"colour": colour.hex_of(rgb), "background": colour.hex_of(back), "contrast": round(ratio, 2),
                         "needed": needed, "ok": ratio >= needed})
    if ratio < needed:
        verdict.problems.append(f"text {colour.hex_of(rgb)} on {colour.hex_of(back)}: contrast {ratio:.2f}:1 "
                                f"(needs {needed:g}:1)")


# --------------------------------------------------------------------------- #
# What to use instead
# --------------------------------------------------------------------------- #

def suggest(count: int, mode: str = "light", pairs: str = "adjacent", background: str | None = None) -> list[str]:
    """The theme's first `count` slots (at most 8), cut to as many as pass `pairs` on the background."""
    slots = palette.categorical(mode)[:max(1, min(int(count), MAX_CATEGORIES))]
    while len(slots) > 1 and not check(slots, background, mode=mode, pairs=pairs).ok:
        slots = slots[:-1]
    return slots


@dataclass
class Decision:
    colours: list[str] | None                  # the given colours to use, or None: the theme's slots
    reasons: list[str] = field(default_factory=list)

    @property
    def replaced(self) -> bool:
        return bool(self.reasons)


def readable_palette(colours, count: int, pairs: str = "adjacent", wrap: bool = False) -> Decision:
    """The given colours for `count` series when they pass on both themes' surfaces, else None and why."""
    given = [str(item) for item in colours or [] if str(item).strip()]
    if not given:
        return Decision(None)
    count = max(1, min(int(count), MAX_CATEGORIES))
    if len(given) < count:
        return Decision(None, [f"{len(given)} colours for {count} series"])
    reasons: list[str] = []
    for mode in palette.MODES:
        verdict = check(given[:count], palette.surfaces(mode)["surface"], mode=mode, pairs=pairs, wrap=wrap)
        reasons += [f"{mode} theme: {problem}" for problem in verdict.problems]
        if not verdict.colours and not verdict.problems:
            reasons.append(f"{mode} theme: no colour")
    if reasons:
        return Decision(None, list(dict.fromkeys(reasons)))
    return Decision([colour.hex_of(colour.parse(item)) for item in given[:count]])


NOTE = mark("Colours replaced by a checked palette: the given ones failed the contrast or colour-blind check")


def note_html(reasons: list[str]) -> str:
    """The small note an artifact shows where its colours were replaced (the reasons in its tooltip)."""
    if not reasons:
        return ""
    detail = escape("; ".join(reasons[:6]), quote=True)
    return (f'<p class="chart-note" role="note" title="{detail}"><span data-t="{escape(NOTE, quote=True)}">'
            f"{escape(NOTE)}</span></p>")
