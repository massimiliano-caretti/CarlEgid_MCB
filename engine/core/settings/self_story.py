"""
The settings of the self's story (personality.story: engine/assistant/personality/story.py, story_words.py,
story_activity.py; TODO_PERSONALITY R8.3, R7 item 9, R13.6): off by default; off = no call, notes and state
byte-identical.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class StorySettings:
    """
    The self's VERSIONED life story (R8.3; the owner lifted PD25 for the self-story only, 2026-10-13): an outline built
    by RULES from its records (interests, the episodes that mattered most, measured changes, lessons from mistakes,
    its plans), written as prose by the small model only while the computer is idle, inside the ONE compute cap (an
    activity KIND of the runner: it needs personality.activity_runner); every sentence is checked against the records
    it names and the rules sentence replaces one that fails. Versions in the panel; a sentence of the current story
    may come up, sparingly, in a personal chat with the owner (never coding).
    """
    enabled: bool = False                    # opt-in: its own story, rewritten from time to time
    model: str = ""                          # the model that writes the prose; "" = the fast model (router.fast_model)
    max_compute_share: float = 0.05          # its own share of each hour (inside activities_compute_share)
    min_idle_s: float = 900                  # it writes only after the computer was idle this long (no turn, no job)
    rewrite_days: float = 7                  # a new version at most this often (sooner after a long time off)
    max_versions: int = 8                    # versions kept (the oldest go first)
    turning_min: float = 0.6                 # an episode this important (0-1) is a turning point of its story
    tell_owner: bool = True                  # a sentence of the current story may come up in a personal chat...
    tell_every_h: float = 24                 # ...at most this often (hours)
    retrospective: bool = False              # a weekly "looking back" part (retrospect.py): what she likes in herself,
                                             # would improve, how she changed; every line rests on records (2026-10-16)
    self_defining: bool = False              # R17.6 (self_defining.py): her "firsts" flagged and kept longer, and at
                                             # most 7 self-defining memories that lead her story's turning points
    chapters: bool = False                   # R17.7 (chapters.py): the periods of her life from her records (what she
                                             # read, her body's seasons, your talks), told by the story as "back then"

    def __post_init__(self) -> None:
        for name in ("max_compute_share", "turning_min"):
            if not 0.0 <= float(getattr(self, name)) <= 1.0:
                raise ValueError(f"personality.story.{name} must be between 0 and 1")
        for name in ("min_idle_s", "tell_every_h"):
            if float(getattr(self, name)) < 0:
                raise ValueError(f"personality.story.{name} must be >= 0")
        if float(self.rewrite_days) <= 0:
            raise ValueError("personality.story.rewrite_days must be > 0")
        if not 1 <= int(self.max_versions) <= 50:
            raise ValueError("personality.story.max_versions must be between 1 and 50")


def story_settings(value) -> StorySettings:
    """The YAML sub-section personality.story (a dict) as its settings object; unknown keys raise."""
    if value is None:
        return StorySettings()
    if isinstance(value, dict):
        unknown = sorted(set(value) - set(StorySettings.__dataclass_fields__))
        if unknown:
            raise ValueError(f"Unknown settings in personality.story: {', '.join(map(str, unknown))}")
        return StorySettings(**value)
    return value


__all__ = ["StorySettings", "story_settings"]
