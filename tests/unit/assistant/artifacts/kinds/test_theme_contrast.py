"""The shared theme's accent reaches WCAG AA: links and outlines (--accent) on the page background, white text on a
primary button or badge (--accent-fill), in both themes; and no kind's stylesheet puts white text on --accent."""

from __future__ import annotations

import re

from engine.assistant.artifacts.kinds.base import ASSETS
from engine.assistant.artifacts.kinds.theme import DARK_COLOURS, LIGHT_COLOURS

WHITE = "#ffffff"
# the kinds another change owns (their white-on-accent buttons move to --accent-fill there)
NOT_HERE = ("explainer.css", "audiosummary.css")


def _luminance(colour: str) -> float:
    def channel(value: int) -> float:
        value /= 255
        return value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4
    r, g, b = (int(colour[i:i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def ratio(a: str, b: str) -> float:
    x, y = _luminance(a), _luminance(b)
    return (max(x, y) + 0.05) / (min(x, y) + 0.05)


def test_the_accent_reaches_aa_in_both_themes():
    for colours in (LIGHT_COLOURS, DARK_COLOURS):
        assert ratio(WHITE, colours["accent-fill"]) >= 4.5
        assert ratio(colours["accent"], colours["bg"]) >= 4.5
        assert ratio(colours["accent"], colours["surface"]) >= 4.5
    assert ratio(LIGHT_COLOURS["accent"], "#2a78d6") < 1.2                       # the look barely moves


def test_no_white_text_on_the_plain_accent():
    rule = re.compile(r"\{[^}]*\}", re.S)
    for sheet in sorted(ASSETS.glob("*.css")):
        if sheet.name in NOT_HERE:
            continue
        for block in rule.findall(sheet.read_text(encoding="utf-8")):
            if re.search(r"color:\s*(#fff\b|#ffffff|white)", block):
                assert "background: var(--accent)" not in block, (sheet.name, block)
