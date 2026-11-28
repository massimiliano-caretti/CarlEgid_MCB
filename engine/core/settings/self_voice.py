"""
The settings of the self's own way of speaking (personality.voice: engine/assistant/personality/voice_style.py,
voice_words.py, signatures.py; TODO_PERSONALITY R8.5, R7 items 6 and 11): off by default; off = notes and state
byte-identical. Rules only (no model call). Not the speech settings (engine/core/settings/voice.py: TTS / STT).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class VoiceSettings:
    """
    A recognisable way of speaking of its own: rhythm, concision, a light warm humour or none, the kind of examples,
    how it disagrees and whether it tells a short story, derived from its traits and learnt from your reactions to
    the style its answers actually used, with situation-specific habits (if-then signatures: the time of day, the
    kind of request, your mood, the context) and good / off days; a few expressions of its own that emerge from use
    (from a fixed list, never your words). Said through one style line of the note of the owner's personal turns
    only, never in a coding turn; a persona, a behaviour profile or an output style chosen for the chat wins.
    """
    enabled: bool = False                    # opt-in: its own way of speaking
    signatures: bool = True                  # if-then signatures: the style learnt per situation
    days: bool = True                        # good / off days: a small daily offset of its state, bounded
    expressions: bool = True                 # its own expressions from use (a fixed list per language, never yours)
    matching: bool = False                   # bounded style matching to your messages (off until an A/B decides)
    emoji: bool = False                      # an emoji may fit (off until the tests decide)
    day_spread: float = 0.05                 # spread of the daily offset of each trait
    max_day_offset: float = 0.1              # bound of the daily offset of each trait
    max_expressions: int = 5                 # its own expressions per language at most

    def __post_init__(self) -> None:
        if not 0.0 <= float(self.day_spread) <= 0.15:
            raise ValueError("personality.voice.day_spread must be between 0 and 0.15")
        if not 0.0 <= float(self.max_day_offset) <= 0.2:
            raise ValueError("personality.voice.max_day_offset must be between 0 and 0.2")
        if not 1 <= int(self.max_expressions) <= 8:
            raise ValueError("personality.voice.max_expressions must be between 1 and 8")


def voice_settings(value) -> VoiceSettings:
    """The YAML sub-section personality.voice (a dict) as its settings object; unknown keys raise."""
    if value is None:
        return VoiceSettings()
    if isinstance(value, dict):
        unknown = sorted(set(value) - set(VoiceSettings.__dataclass_fields__))
        if unknown:
            raise ValueError(f"Unknown settings in personality.voice: {', '.join(map(str, unknown))}")
        return VoiceSettings(**value)
    return value


__all__ = ["VoiceSettings", "voice_settings"]
