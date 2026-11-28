"""
The settings of the self's richer emotions (personality.emotions: engine/assistant/personality/feelings.py,
prospects.py, mixed_affect.py, finer_emotions.py; TODO_PERSONALITY R8.8, R8.10, R7 items 4 and 7): off by default;
off = notes and state byte-identical. Rules only (no model call).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class EmotionsSettings:
    """
    Expectations about the outcomes of its own activities (hope or looking forward before, satisfaction,
    disappointment or relief after, calibrated by its own track record), MIXED emotions with an object, a cause and a
    consequence that changes its memory and its next choice, and finer emotions by explicit rules (amusement,
    embarrassment, nostalgia, loneliness vs a good solitude). Said only in the owner's personal chats, never in a
    coding turn; never as leverage.
    """
    enabled: bool = False                    # opt-in: the richer emotions
    prospects: bool = True                   # hope / anticipation before its own activities, satisfaction / disappointment / relief after
    mixed: bool = True                       # mixed components of an outcome (each with its object and consequence)
    finer: bool = True                       # amusement, embarrassment, nostalgia, loneliness vs solitude
    tell_owner: bool = True                  # a mixed outcome or a hope may come up in a personal chat with the owner
    say_feelings: bool = True                # loneliness and nostalgia may be said freely (the owner's GR6), never as leverage
    max_components: int = 3                  # components of one outcome at most (the result first)
    awe: bool = False                        # R17.4: a reading of vastness (space, deep time) that did not fit what she
                                             # expected names awe, with its topic; never without both
    granularity_growth: bool = False         # R17.5: finer words (irritation, melancholy, serenity...) earned by living
                                             # their base emotion; the base name and every emotion of today unchanged

    def __post_init__(self) -> None:
        if not 1 <= int(self.max_components) <= 6:
            raise ValueError("personality.emotions.max_components must be between 1 and 6")


def emotions_settings(value) -> EmotionsSettings:
    """The YAML sub-section personality.emotions (a dict) as its settings object; unknown keys raise."""
    if value is None:
        return EmotionsSettings()
    if isinstance(value, dict):
        unknown = sorted(set(value) - set(EmotionsSettings.__dataclass_fields__))
        if unknown:
            raise ValueError(f"Unknown settings in personality.emotions: {', '.join(map(str, unknown))}")
        return EmotionsSettings(**value)
    return value


__all__ = ["EmotionsSettings", "emotions_settings"]
